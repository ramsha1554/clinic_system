import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal, engine
from app.core.errors import AppError
from app.core.phone import normalize_phone
from app.core.rate_limit import InMemoryRateLimiter
from app.core.security import hash_password, verify_password
from app.models.user import User
from tests.helpers import DEFAULT_PASSWORD


def test_password_hash_roundtrip_and_rejects_wrong_password() -> None:
    hashed = hash_password(DEFAULT_PASSWORD)
    assert hashed.startswith("$argon2id$")
    assert hashed != DEFAULT_PASSWORD
    assert verify_password(DEFAULT_PASSWORD, hashed)
    assert not verify_password("wrong-password", hashed)
    assert not verify_password(DEFAULT_PASSWORD, "not-a-valid-hash")


def test_normalize_phone_accepts_indian_numbers() -> None:
    assert normalize_phone("9820451290") == "+919820451290"
    assert normalize_phone("+91 98204 51290") == "+919820451290"
    assert normalize_phone("91-98204-51290") == "+919820451290"
    assert normalize_phone("(98204) 51290") == "+919820451290"
    for invalid in ("12345", "5820451290", "98204512901", "98204abcde", ""):
        with pytest.raises(ValueError, match="10-digit Indian mobile"):
            normalize_phone(invalid)


async def test_users_phone_check_constraint() -> None:
    async with SessionLocal() as session:
        session.add(User(phone="9820451290", password_hash="x", full_name="Bad Format"))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        session.add(User(phone="+915820451290", password_hash="x", full_name="Bad Prefix"))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_rate_limiter_window_expires() -> None:
    now = [0.0]
    limiter = InMemoryRateLimiter(2, 60, clock=lambda: now[0])
    await limiter.hit("key")
    await limiter.hit("key")
    with pytest.raises(AppError) as exc_info:
        await limiter.hit("key")
    assert exc_info.value.status_code == 429
    assert exc_info.value.code == "rate_limited"
    now[0] = 61.0
    await limiter.hit("key")


async def test_pgvector_extension_is_enabled() -> None:
    async with engine.connect() as conn:
        extension = await conn.scalar(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        )
    assert extension == "vector"
