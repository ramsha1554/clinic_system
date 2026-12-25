from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.schemas.availability import AvailabilityResponse
from app.services.availability_service import list_available_slots

router = APIRouter()


@router.get("/{doctor_id}/slots", response_model=AvailabilityResponse)
async def get_doctor_slots(
    doctor_id: UUID,
    _user: CurrentUser,
    db: DbSession,
    slot_date: Annotated[date, Query(alias="date")],
) -> AvailabilityResponse:
    return await list_available_slots(db, doctor_id, slot_date)
