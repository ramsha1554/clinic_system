import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import AppError
from app.schemas.health import HealthResponse, ReadyResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse)
async def ready(db: Annotated[AsyncSession, Depends(get_db)]) -> ReadyResponse:
    try:
        await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        logger.warning("readiness_check_failed", extra={"event": "readiness_check_failed"})
        raise AppError(
            503,
            "not_ready",
            "Service dependencies are not ready",
            headers={"Retry-After": "5"},
        ) from None
    return ReadyResponse(status="ready")
