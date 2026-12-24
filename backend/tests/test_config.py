import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE = {
    "database_url": "postgresql+asyncpg://user:pass@localhost:5432/db",
    "secret_key": "x" * 40,
    "cors_origins": "http://localhost:3000",
    "access_token_expire_minutes": 15,
    "refresh_token_expire_days": 30,
}


def make_settings(**overrides) -> Settings:
    values = {**BASE, **overrides}
    return Settings(_env_file=None, **values)


def test_missing_secret_key_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    values = {key: value for key, value in BASE.items() if key != "secret_key"}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_missing_database_url_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    values = {key: value for key, value in BASE.items() if key != "database_url"}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_missing_token_lifetime_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACCESS_TOKEN_EXPIRE_MINUTES", raising=False)
    values = {key: value for key, value in BASE.items() if key != "access_token_expire_minutes"}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_rejects_short_secret_key() -> None:
    with pytest.raises(ValidationError):
        make_settings(secret_key="too-short")


def test_rejects_non_postgres_database_url() -> None:
    with pytest.raises(ValidationError):
        make_settings(database_url="sqlite+aiosqlite:///./test.db")


@pytest.mark.parametrize(
    "origin",
    ["*", "http://localhost:3000,*", "localhost:3000", "http://localhost:3000/app"],
)
def test_rejects_invalid_cors_origins(origin: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(cors_origins=origin)


def test_cors_origins_are_parsed() -> None:
    settings = make_settings(cors_origins="http://localhost:3000, https://clinic.example/")
    assert settings.cors_origins_list == ["http://localhost:3000", "https://clinic.example"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("access_token_expire_minutes", 0),
        ("refresh_token_expire_days", 0),
        ("login_rate_limit_attempts", 0),
    ],
)
def test_rejects_non_positive_limits(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{field: value})
