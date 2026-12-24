from fastapi import APIRouter, Request, Response, status

from app.api.deps import AppSettings, CurrentUser, DbSession, LoginRateLimiter
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
)
from app.schemas.user import UserResponse
from app.services.auth_service import AuthService

router = APIRouter()


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: DbSession, settings: AppSettings) -> AuthResponse:
    return await AuthService(db, settings).register(payload)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    rate_limiter: LoginRateLimiter,
) -> AuthResponse:
    client_ip = request.client.host if request.client else "unknown"
    return await AuthService(db, settings, rate_limiter).login(payload, client_ip=client_ip)


@router.post("/refresh", response_model=TokenPair)
async def refresh(payload: RefreshRequest, db: DbSession, settings: AppSettings) -> TokenPair:
    return await AuthService(db, settings).refresh(payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def logout(
    payload: LogoutRequest,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
) -> Response:
    await AuthService(db, settings).logout(user, payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserResponse)
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)
