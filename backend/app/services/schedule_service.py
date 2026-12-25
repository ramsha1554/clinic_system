from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorSchedule
from app.schemas.schedule import ScheduleEntry, ScheduleReplaceRequest, ScheduleResponse


def _doctor_not_found() -> AppError:
    return AppError(404, "doctor_not_found", "Doctor not found")


def _schedule_response(doctor_id: UUID, rows: list[DoctorSchedule]) -> ScheduleResponse:
    entries = [ScheduleEntry.model_validate(row) for row in rows]
    entries.sort(key=lambda entry: entry.day_of_week)
    return ScheduleResponse(doctor_id=doctor_id, entries=entries)


class ScheduleService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_schedules(self, doctor_id: UUID) -> ScheduleResponse:
        doctor = await self._db.get(Doctor, doctor_id)
        if doctor is None:
            raise _doctor_not_found()
        rows = await self._list_rows(doctor_id)
        return _schedule_response(doctor.id, rows)

    async def replace_schedules(
        self, doctor_id: UUID, payload: ScheduleReplaceRequest
    ) -> ScheduleResponse:
        doctor = await self._db.scalar(
            select(Doctor).where(Doctor.id == doctor_id).with_for_update()
        )
        if doctor is None:
            raise _doctor_not_found()
        await self._db.execute(delete(DoctorSchedule).where(DoctorSchedule.doctor_id == doctor_id))
        for entry in payload.entries:
            self._db.add(
                DoctorSchedule(
                    doctor_id=doctor_id,
                    day_of_week=entry.day_of_week,
                    start_time=entry.start_time,
                    end_time=entry.end_time,
                    slot_duration_minutes=entry.slot_duration_minutes,
                )
            )
        await self._db.commit()
        rows = await self._list_rows(doctor_id)
        return _schedule_response(doctor.id, rows)

    async def _list_rows(self, doctor_id: UUID) -> list[DoctorSchedule]:
        result = await self._db.scalars(
            select(DoctorSchedule)
            .where(DoctorSchedule.doctor_id == doctor_id)
            .order_by(DoctorSchedule.day_of_week.asc())
        )
        return list(result.all())
