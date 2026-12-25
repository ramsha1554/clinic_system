from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.timezone import CLINIC_TZ, clinic_now, clinic_today, combine_clinic
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorSchedule
from app.models.holiday import Holiday
from app.models.user import User
from app.schemas.availability import AvailabilityResponse, SlotResponse


@dataclass(frozen=True)
class BookableSlot:
    starts_at: datetime
    ends_at: datetime
    slot_date: date
    slot_time: time


async def get_bookable_doctor(db: AsyncSession, doctor_id: UUID) -> Doctor:
    doctor = await db.get(Doctor, doctor_id)
    if doctor is None:
        raise AppError(404, "doctor_not_found", "Doctor not found")
    user = await db.get(User, doctor.user_id)
    if user is None or not user.is_active:
        raise AppError(422, "doctor_inactive", "Doctor is not available for booking")
    return doctor


def _generate_slots(entry: DoctorSchedule, slot_date: date) -> list[BookableSlot]:
    window_start = combine_clinic(slot_date, entry.start_time)
    window_end = combine_clinic(slot_date, entry.end_time)
    duration = timedelta(minutes=entry.slot_duration_minutes)
    slots: list[BookableSlot] = []
    current = window_start
    while current + duration <= window_end:
        slots.append(
            BookableSlot(
                starts_at=current,
                ends_at=current + duration,
                slot_date=slot_date,
                slot_time=current.time(),
            )
        )
        current += duration
    return slots


async def validate_bookable_slot(
    db: AsyncSession, doctor: Doctor, starts_at: datetime
) -> BookableSlot:
    local_start = starts_at.astimezone(CLINIC_TZ)
    if local_start <= clinic_now():
        raise AppError(422, "slot_in_past", "This slot is in the past")
    slot_date = local_start.date()
    holiday_id = await db.scalar(select(Holiday.id).where(Holiday.holiday_date == slot_date))
    if holiday_id is not None:
        raise AppError(
            422,
            "slot_on_holiday",
            "The clinic is closed on this date",
            details={"date": slot_date.isoformat()},
        )
    entry = await db.scalar(
        select(DoctorSchedule).where(
            DoctorSchedule.doctor_id == doctor.id,
            DoctorSchedule.day_of_week == slot_date.weekday(),
        )
    )
    if entry is None:
        raise AppError(422, "slot_outside_schedule", "Doctor is not available at this time")
    for slot in _generate_slots(entry, slot_date):
        if slot.starts_at == local_start:
            return slot
    raise AppError(422, "slot_outside_schedule", "Doctor is not available at this time")


async def list_available_slots(
    db: AsyncSession, doctor_id: UUID, slot_date: date
) -> AvailabilityResponse:
    doctor = await get_bookable_doctor(db, doctor_id)
    empty = AvailabilityResponse(doctor_id=doctor.id, date=slot_date, slots=[])
    if slot_date < clinic_today():
        return empty
    holiday_id = await db.scalar(select(Holiday.id).where(Holiday.holiday_date == slot_date))
    if holiday_id is not None:
        return empty
    entry = await db.scalar(
        select(DoctorSchedule).where(
            DoctorSchedule.doctor_id == doctor.id,
            DoctorSchedule.day_of_week == slot_date.weekday(),
        )
    )
    if entry is None:
        return empty
    booked_times = set(
        (
            await db.scalars(
                select(Appointment.slot_time).where(
                    Appointment.doctor_id == doctor.id,
                    Appointment.slot_date == slot_date,
                    Appointment.status != AppointmentStatus.CANCELLED,
                )
            )
        ).all()
    )
    now = clinic_now()
    slots = [
        SlotResponse(starts_at=slot.starts_at, ends_at=slot.ends_at)
        for slot in _generate_slots(entry, slot_date)
        if slot.starts_at > now and slot.slot_time not in booked_times
    ]
    return AvailabilityResponse(doctor_id=doctor.id, date=slot_date, slots=slots)
