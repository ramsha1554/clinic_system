from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.rate_limit import InMemoryRateLimiter
from app.core.security import decode_access_token
from app.models.user import User, UserRole

bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_login_rate_limiter(request: Request) -> InMemoryRateLimiter:
    return request.app.state.login_rate_limiter


AppSettings = Annotated[Settings, Depends(get_app_settings)]
LoginRateLimiter = Annotated[InMemoryRateLimiter, Depends(get_login_rate_limiter)]


def _unauthorized() -> AppError:
    return AppError(
        401,
        "unauthorized",
        "Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
    settings: AppSettings,
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    claims = decode_access_token(credentials.credentials, settings)
    if claims is None:
        raise _unauthorized()
    user = await db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise _unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: UserRole) -> Callable[..., Awaitable[User]]:
    async def check_role(user: CurrentUser) -> User:
        if user.role not in allowed_roles:
            raise AppError(
                403,
                "forbidden",
                "You do not have permission to perform this action",
            )
        return user

    return check_role


AdminUser = Annotated[User, Depends(require_roles(UserRole.ADMIN))]
ReceptionistOrAdmin = Annotated[User, Depends(require_roles(UserRole.RECEPTIONIST, UserRole.ADMIN))]
PatientUser = Annotated[User, Depends(require_roles(UserRole.PATIENT))]
AppointmentManager = Annotated[
    User,
    Depends(require_roles(UserRole.PATIENT, UserRole.RECEPTIONIST, UserRole.ADMIN)),
]
QueueStaff = Annotated[
    User,
    Depends(require_roles(UserRole.RECEPTIONIST, UserRole.DOCTOR, UserRole.ADMIN)),
]
