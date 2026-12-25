import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.rate_limit import InMemoryRateLimiter
from app.core.security import (
    create_access_token,
    dummy_verify,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.refresh_token import RefreshToken
from app.models.user import User, UserRole
from app.schemas.auth import AuthResponse, LoginRequest, RegisterRequest, TokenPair
from app.schemas.user import UserResponse

logger = logging.getLogger(__name__)


def _invalid_credentials() -> AppError:
    return AppError(401, "invalid_credentials", "Invalid phone or password")


def _invalid_refresh_token() -> AppError:
    return AppError(401, "invalid_refresh_token", "Invalid or expired refresh token")


def _phone_conflict(existing: User | None) -> AppError:
    if existing is not None and existing.password_hash is None:
        return AppError(
            409,
            "phone_verification_required",
            "This phone already has a clinic record. Please verify at reception to activate your account.",
        )
    return AppError(409, "phone_already_registered", "An account with this phone already exists")


class AuthService:
    def __init__(
        self,
        db: AsyncSession,
        settings: Settings,
        rate_limiter: InMemoryRateLimiter | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._rate_limiter = rate_limiter

    async def register(self, payload: RegisterRequest) -> AuthResponse:
        existing = await self._db.scalar(select(User).where(User.phone == payload.phone))
        if existing is not None:
            raise _phone_conflict(existing)
        user = User(
            phone=payload.phone,
            password_hash=await asyncio.to_thread(hash_password, payload.password),
            full_name=payload.full_name,
            role=UserRole.PATIENT,
        )
        self._db.add(user)
        try:
            await self._db.flush()
            tokens, _ = await self._issue_tokens(user)
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            existing = await self._db.scalar(select(User).where(User.phone == payload.phone))
            raise _phone_conflict(existing) from exc
        await self._db.refresh(user)
        logger.info("user_registered", extra={"event": "user_registered", "user_id": str(user.id)})
        return AuthResponse(**tokens.model_dump(), user=UserResponse.model_validate(user))

    async def login(self, payload: LoginRequest, client_ip: str) -> AuthResponse:
        rate_key = f"{client_ip}:{payload.phone}"
        if self._rate_limiter is not None:
            await self._rate_limiter.hit(rate_key)
        user = await self._db.scalar(select(User).where(User.phone == payload.phone))
        if user is None or user.password_hash is None:
            await asyncio.to_thread(dummy_verify, payload.password)
            raise _invalid_credentials()
        password_ok = await asyncio.to_thread(verify_password, payload.password, user.password_hash)
        if not password_ok or not user.is_active:
            raise _invalid_credentials()
        tokens, _ = await self._issue_tokens(user)
        await self._db.commit()
        if self._rate_limiter is not None:
            await self._rate_limiter.reset(rate_key)
        logger.info("user_logged_in", extra={"event": "user_logged_in", "user_id": str(user.id)})
        return AuthResponse(**tokens.model_dump(), user=UserResponse.model_validate(user))

    async def refresh(self, raw_refresh_token: str) -> TokenPair:
        now = datetime.now(UTC)
        token = await self._db.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw_refresh_token))
            .with_for_update()
        )
        if token is None:
            raise _invalid_refresh_token()
        if token.revoked_at is not None:
            await self._revoke_family(token.family_id, now)
            await self._db.commit()
            logger.warning(
                "refresh_token_reuse_detected",
                extra={
                    "event": "refresh_token_reuse_detected",
                    "user_id": str(token.user_id),
                    "family_id": str(token.family_id),
                },
            )
            raise _invalid_refresh_token()
        if token.expires_at <= now:
            token.revoked_at = now
            await self._db.commit()
            raise _invalid_refresh_token()
        user = await self._db.get(User, token.user_id)
        if user is None or not user.is_active:
            token.revoked_at = now
            await self._db.commit()
            raise _invalid_refresh_token()
        pair, new_token = await self._issue_tokens(user, family_id=token.family_id)
        token.revoked_at = now
        token.replaced_by_id = new_token.id
        await self._db.commit()
        logger.info("token_refreshed", extra={"event": "token_refreshed", "user_id": str(user.id)})
        return pair

    async def logout(self, user: User, raw_refresh_token: str) -> None:
        token = await self._db.scalar(
            select(RefreshToken)
            .where(RefreshToken.token_hash == hash_refresh_token(raw_refresh_token))
            .with_for_update()
        )
        if token is None or token.user_id != user.id:
            return
        await self._revoke_family(token.family_id, datetime.now(UTC))
        await self._db.commit()
        logger.info("user_logged_out", extra={"event": "user_logged_out", "user_id": str(user.id)})

    async def _issue_tokens(
        self, user: User, family_id: UUID | None = None
    ) -> tuple[TokenPair, RefreshToken]:
        access_token, expires_in = create_access_token(user.id, self._settings)
        raw_refresh_token = generate_refresh_token()
        now = datetime.now(UTC)
        db_token = RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh_token),
            family_id=family_id or uuid4(),
            expires_at=now + timedelta(days=self._settings.refresh_token_expire_days),
        )
        self._db.add(db_token)
        await self._db.flush()
        pair = TokenPair(
            access_token=access_token,
            refresh_token=raw_refresh_token,
            expires_in=expires_in,
        )
        return pair, db_token

    async def _revoke_family(self, family_id: UUID, now: datetime) -> None:
        await self._db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
            .execution_options(synchronize_session=False)
        )
