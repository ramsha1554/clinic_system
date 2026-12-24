from httpx import AsyncClient, Response

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.user import User, UserRole

DEFAULT_PASSWORD = "correct-horse-battery"


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def register_patient(
    client: AsyncClient,
    email: str = "patient@example.com",
    password: str = DEFAULT_PASSWORD,
    full_name: str = "Pat Patient",
) -> Response:
    return await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )


async def login(
    client: AsyncClient,
    email: str,
    password: str = DEFAULT_PASSWORD,
) -> Response:
    return await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )


async def create_user(
    email: str,
    password: str = DEFAULT_PASSWORD,
    role: UserRole = UserRole.PATIENT,
    full_name: str = "Test User",
    is_active: bool = True,
) -> User:
    async with SessionLocal() as session:
        user = User(
            email=email.lower(),
            password_hash=hash_password(password),
            full_name=full_name,
            role=role,
            is_active=is_active,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user
