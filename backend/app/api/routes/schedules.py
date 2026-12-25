from uuid import UUID

from fastapi import APIRouter

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.schemas.schedule import ScheduleReplaceRequest, ScheduleResponse
from app.services.schedule_service import ScheduleService

router = APIRouter()


@router.get("/{doctor_id}/schedules", response_model=ScheduleResponse)
async def get_schedules(
    doctor_id: UUID,
    _user: CurrentUser,
    db: DbSession,
) -> ScheduleResponse:
    return await ScheduleService(db).get_schedules(doctor_id)


@router.put("/{doctor_id}/schedules", response_model=ScheduleResponse)
async def replace_schedules(
    doctor_id: UUID,
    payload: ScheduleReplaceRequest,
    _admin: AdminUser,
    db: DbSession,
) -> ScheduleResponse:
    return await ScheduleService(db).replace_schedules(doctor_id, payload)
