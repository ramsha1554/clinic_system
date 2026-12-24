import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import jwt
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.logging import JsonFormatter
from app.core.security import (
    JWT_ALGORITHM,
    decode_access_token,
    verify_password,
)
from app.main import create_app
from app.models.refresh_token import RefreshToken
from app.models.user import User
from tests.helpers import (
    DEFAULT_PASSWORD,
    auth_headers,
    create_user,
    login,
    register_patient,
)


async def test_register_creates_patient_and_hashes_secrets(client: AsyncClient) -> None:
    response = await register_patient(client, email="New.Patient@Example.com")
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["role"] == "patient"
    assert body["user"]["email"] == "new.patient@example.com"
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 15 * 60
    assert "password" not in body
    assert "password_hash" not in body["user"]

    async with SessionLocal() as session:
        db_user = await session.scalar(select(User).where(User.email == "new.patient@example.com"))
        assert db_user is not None
        assert db_user.password_hash != DEFAULT_PASSWORD
        assert db_user.password_hash.startswith("$argon2")
        assert verify_password(DEFAULT_PASSWORD, db_user.password_hash)
        db_token = await session.scalar(
            select(RefreshToken).where(RefreshToken.user_id == db_user.id)
        )
        assert db_token is not None
        assert db_token.token_hash == sha256(body["refresh_token"].encode()).hexdigest()
        assert db_token.token_hash != body["refresh_token"]

    me = await client.get("/api/v1/auth/me", headers=auth_headers(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["id"] == body["user"]["id"]


async def test_register_rejects_role_field_and_hides_input(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "x@example.com",
            "password": "hunter2",
            "full_name": "X Y",
            "role": "admin",
        },
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["request_id"] == response.headers["x-request-id"]
    assert any(detail["loc"] == "body.role" for detail in error["details"])
    assert any(detail["loc"] == "body.password" for detail in error["details"])
    assert "hunter2" not in response.text


async def test_register_duplicate_email_conflict(client: AsyncClient) -> None:
    first = await register_patient(client, email="dupe@example.com")
    assert first.status_code == 201
    second = await register_patient(client, email="DUPE@example.com")
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "email_already_registered"


async def test_login_and_invalid_credentials(client: AsyncClient) -> None:
    await register_patient(client, email="login@example.com")
    ok = await login(client, "LOGIN@example.com")
    assert ok.status_code == 200
    assert ok.json()["user"]["role"] == "patient"

    wrong = await login(client, "login@example.com", "wrong-password")
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"

    unknown = await login(client, "nobody@example.com", "wrong-password")
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "invalid_credentials"
    assert "request_id" in unknown.json()["error"]


async def test_login_rejects_inactive_user(client: AsyncClient) -> None:
    await create_user("inactive@example.com", is_active=False)
    response = await login(client, "inactive@example.com")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_me_requires_valid_access_token(client: AsyncClient, app) -> None:
    missing = await client.get("/api/v1/auth/me")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "unauthorized"
    assert missing.headers["www-authenticate"] == "Bearer"

    malformed = await client.get("/api/v1/auth/me", headers=auth_headers("not-a-jwt"))
    assert malformed.status_code == 401

    registered = await register_patient(client, email="expired@example.com")
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "expired@example.com"))
    assert user is not None
    settings = app.state.settings
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": now - timedelta(hours=1),
            "exp": now - timedelta(minutes=1),
            "jti": "expired-jti",
        },
        settings.secret_key,
        algorithm=JWT_ALGORITHM,
    )
    response = await client.get("/api/v1/auth/me", headers=auth_headers(expired))
    assert response.status_code == 401

    wrong_secret = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
            "jti": "wrong-secret-jti",
        },
        "another-secret-key-that-is-long-enough-123456",
        algorithm=JWT_ALGORITHM,
    )
    forged = await client.get("/api/v1/auth/me", headers=auth_headers(wrong_secret))
    assert forged.status_code == 401
    assert registered.status_code == 201


async def test_deactivated_user_token_rejected(client: AsyncClient) -> None:
    response = await register_patient(client, email="deact@example.com")
    token = response.json()["access_token"]
    refresh_token = response.json()["refresh_token"]
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == "deact@example.com"))
        assert user is not None
        user.is_active = False
        await session.commit()

    me = await client.get("/api/v1/auth/me", headers=auth_headers(token))
    assert me.status_code == 401
    refreshed = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert refreshed.status_code == 401


async def test_refresh_rotates_and_reuse_revokes_family(client: AsyncClient) -> None:
    registered = await register_patient(client, email="rotate@example.com")
    first_refresh = registered.json()["refresh_token"]
    first = await client.post("/api/v1/auth/refresh", json={"refresh_token": first_refresh})
    assert first.status_code == 200
    second = first.json()
    assert second["refresh_token"] != first_refresh
    assert second["token_type"] == "bearer"

    me = await client.get("/api/v1/auth/me", headers=auth_headers(second["access_token"]))
    assert me.status_code == 200

    third_response = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": second["refresh_token"]}
    )
    assert third_response.status_code == 200
    third_refresh = third_response.json()["refresh_token"]

    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": first_refresh})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "invalid_refresh_token"

    after_reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": third_refresh})
    assert after_reuse.status_code == 401


async def test_refresh_rejects_unknown_and_expired_tokens(client: AsyncClient) -> None:
    unknown = await client.post("/api/v1/auth/refresh", json={"refresh_token": "a" * 64})
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "invalid_refresh_token"

    too_short = await client.post("/api/v1/auth/refresh", json={"refresh_token": "short"})
    assert too_short.status_code == 422

    registered = await register_patient(client, email="expired-refresh@example.com")
    async with SessionLocal() as session:
        token_row = await session.scalar(
            select(RefreshToken).join(User).where(User.email == "expired-refresh@example.com")
        )
        assert token_row is not None
        token_row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    expired = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": registered.json()["refresh_token"]},
    )
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "invalid_refresh_token"


async def test_concurrent_refresh_allows_single_rotation(client: AsyncClient) -> None:
    registered = await register_patient(client, email="race@example.com")
    raw_token = registered.json()["refresh_token"]
    first, second = await asyncio.gather(
        client.post("/api/v1/auth/refresh", json={"refresh_token": raw_token}),
        client.post("/api/v1/auth/refresh", json={"refresh_token": raw_token}),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 401]
    winner = first if first.status_code == 200 else second
    after = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": winner.json()["refresh_token"]},
    )
    assert after.status_code == 401


async def test_logout_revokes_refresh_token_family(client: AsyncClient) -> None:
    registered = await register_patient(client, email="logout@example.com")
    access = registered.json()["access_token"]
    refresh_token = registered.json()["refresh_token"]

    out = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
        headers=auth_headers(access),
    )
    assert out.status_code == 204
    assert out.content == b""

    again = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert again.status_code == 401


async def test_logout_requires_access_token(client: AsyncClient) -> None:
    registered = await register_patient(client, email="logout2@example.com")
    out = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": registered.json()["refresh_token"]},
    )
    assert out.status_code == 401
    assert out.json()["error"]["code"] == "unauthorized"


async def test_logout_with_other_users_token_does_not_revoke(client: AsyncClient) -> None:
    victim = await register_patient(client, email="victim@example.com")
    attacker = await register_patient(client, email="attacker@example.com")
    out = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": victim.json()["refresh_token"]},
        headers=auth_headers(attacker.json()["access_token"]),
    )
    assert out.status_code == 204
    still_valid = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": victim.json()["refresh_token"]},
    )
    assert still_valid.status_code == 200


async def test_login_rate_limit_returns_429_with_retry_after(settings) -> None:
    strict_settings = settings.model_copy(
        update={
            "login_rate_limit_attempts": 3,
            "login_rate_limit_window_seconds": 60,
        }
    )
    app = create_app(strict_settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await register_patient(client, email="limited@example.com")
        for _ in range(3):
            failed = await login(client, "limited@example.com", "wrong-password")
            assert failed.status_code == 401
        blocked = await login(client, "limited@example.com")
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limited"
        assert int(blocked.headers["retry-after"]) > 0


async def test_successful_login_resets_rate_limit_counter(settings) -> None:
    strict_settings = settings.model_copy(
        update={
            "login_rate_limit_attempts": 3,
            "login_rate_limit_window_seconds": 60,
        }
    )
    app = create_app(strict_settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await register_patient(client, email="reset@example.com")
        for _ in range(2):
            assert (await login(client, "reset@example.com", "bad-password")).status_code == 401
        assert (await login(client, "reset@example.com")).status_code == 200
        for _ in range(3):
            assert (await login(client, "reset@example.com", "bad-password")).status_code == 401
        assert (await login(client, "reset@example.com")).status_code == 429


async def test_structured_logs_do_not_leak_secrets(client: AsyncClient, caplog) -> None:
    email = "secret@example.com"
    password = "super-secret-password-123"
    with caplog.at_level(logging.INFO):
        registered = await register_patient(client, email=email, password=password)
        assert registered.status_code == 201
        body = registered.json()
        await client.get("/api/v1/auth/me", headers=auth_headers(body["access_token"]))
        refreshed = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}
        )
        assert refreshed.status_code == 200
    dumped = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "request_completed" in dumped
    for secret in (
        email,
        password,
        body["access_token"],
        body["refresh_token"],
        refreshed.json()["access_token"],
        refreshed.json()["refresh_token"],
    ):
        assert secret not in dumped


async def test_request_id_header_and_error_payload_match(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == request_id
    assert error["details"] is None


async def test_incoming_request_id_is_echoed_or_replaced(client: AsyncClient) -> None:
    echoed = await client.get("/health", headers={"X-Request-ID": "client-req-12345"})
    assert echoed.headers["x-request-id"] == "client-req-12345"
    replaced = await client.get("/health", headers={"X-Request-ID": "bad id!"})
    assert replaced.headers["x-request-id"] != "bad id!"
    assert len(replaced.headers["x-request-id"]) == 32


async def test_unhandled_exception_returns_consistent_error(app) -> None:
    @app.get("/test/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("kaboom-secret")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/test/boom")
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["request_id"] == response.headers["x-request-id"]
    assert "kaboom" not in response.text


def test_decode_access_token_rejects_wrong_type_and_missing_type(app) -> None:
    settings = app.state.settings
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    base = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": "jti-value",
    }
    wrong_type = jwt.encode(
        {**base, "type": "refresh"}, settings.secret_key, algorithm=JWT_ALGORITHM
    )
    assert decode_access_token(wrong_type, settings) is None
    missing_type = jwt.encode(base, settings.secret_key, algorithm=JWT_ALGORITHM)
    assert decode_access_token(missing_type, settings) is None
    valid = jwt.encode({**base, "type": "access"}, settings.secret_key, algorithm=JWT_ALGORITHM)
    claims = decode_access_token(valid, settings)
    assert claims is not None
    assert claims.user_id == user_id
