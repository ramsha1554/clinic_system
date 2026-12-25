import os

_TEST_ENV = {
    "DATABASE_URL": os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://clinic:clinic@localhost:5432/clinic_test",
    ),
    "SECRET_KEY": "test-secret-key-that-is-at-least-32-characters-long",
    "CORS_ORIGINS": "http://localhost:3000",
    "ACCESS_TOKEN_EXPIRE_MINUTES": "15",
    "REFRESH_TOKEN_EXPIRE_DAYS": "30",
    "LOGIN_RATE_LIMIT_ATTEMPTS": "5",
    "LOGIN_RATE_LIMIT_WINDOW_SECONDS": "300",
}
os.environ.update(_TEST_ENV)

from collections.abc import AsyncIterator  # noqa: E402

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.core.database import engine  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(autouse=True)
async def clean_database() -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE queue_events, appointments, doctor_token_counters, holidays, "
                "doctor_schedules, doctors, refresh_tokens, users RESTART IDENTITY CASCADE"
            )
        )
    yield
    await engine.dispose()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", timeout=30.0
    ) as async_client:
        yield async_client
