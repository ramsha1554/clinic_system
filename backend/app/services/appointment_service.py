from datetime import UTC, date, datetime, time
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.symptoms import is_urgent_symptom_text
from app.core.timezone import CLINIC_TZ, clinic_today, utc_now
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.token_counter import DoctorTokenCounter
from app.models.user import User, UserRole
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentRescheduleRequest,
    AppointmentResponse,
    WalkInCreateRequest,
)
from app.services.availability_service import get_bookable_doctor, validate_bookable_slot


def _slot_conflict() -> AppError:
    return AppError(409, "slot_already_booked", "This slot has already been booked")


def _appointment_not_found() -> AppError:
    return AppError(404, "appointment_not_found", "Appointment not found")


def _invalid_status() -> AppError:
    return AppError(
        409,
        "invalid_appointment_status",
        "Appointment cannot be changed in its current status",
    )


def _phone_conflict() -> AppError:
    return AppError(409, "phone_already_registered", "An account with this phone already exists")


async def _next_token(db: AsyncSession, doctor_id: UUID, slot_date: date) -> int:
    statement = (
        pg_insert(DoctorTokenCounter)
        .values(doctor_id=doctor_id, token_date=slot_date, last_token=1)
        .on_conflict_do_update(
            index_elements=["doctor_id", "token_date"],
            set_={
                "last_token": DoctorTokenCounter.last_token + 1,
                "updated_at": func.now(),
            },
        )
        .returning(DoctorTokenCounter.last_token)
    )
    token = await db.scalar(statement)
    if token is None:  # pragma: no cover - returning always yields a row
        raise AppError(500, "internal_error", "Failed to allocate token")
    return token


async def _active_appointment_for_slot(
    db: AsyncSession,
    doctor_id: UUID,
    slot_date: date,
    slot_time: time,
    *,
    exclude_id: UUID | None = None,
) -> UUID | None:
    query = select(Appointment.id).where(
        Appointment.doctor_id == doctor_id,
        Appointment.slot_date == slot_date,
        Appointment.slot_time == slot_time,
        Appointment.status != AppointmentStatus.CANCELLED,
    )
    if exclude_id is not None:
        query = query.where(Appointment.id != exclude_id)
    return await db.scalar(query.limit(1))


class AppointmentService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def book_patient(
        self, patient: User, payload: AppointmentCreateRequest
    ) -> AppointmentResponse:
        return await self._create_appointment(
            doctor_id=payload.doctor_id,
            starts_at=payload.starts_at,
            patient_id=patient.id,
            is_walk_in=False,
            symptom_text=payload.symptom_text,
        )

    async def create_walk_in(self, payload: WalkInCreateRequest) -> AppointmentResponse:
        patient_id = await self._resolve_walk_in_patient(payload)
        return await self._create_appointment(
            doctor_id=payload.doctor_id,
            starts_at=payload.starts_at,
            patient_id=patient_id,
            is_walk_in=True,
            symptom_text=payload.symptom_text,
        )

    async def list_appointments(
        self,
        user: User,
        *,
        appointment_date: date | None = None,
        doctor_id: UUID | None = None,
        status: AppointmentStatus | None = None,
    ) -> list[AppointmentResponse]:
        query = select(Appointment)
        if user.role == UserRole.PATIENT:
            query = query.where(Appointment.patient_id == user.id)
        elif user.role == UserRole.DOCTOR:
            profile_id = await self._db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
            if profile_id is None:
                return []
            query = query.where(Appointment.doctor_id == profile_id)
        if appointment_date is not None:
            query = query.where(Appointment.slot_date == appointment_date)
        if doctor_id is not None:
            query = query.where(Appointment.doctor_id == doctor_id)
        if status is not None:
            query = query.where(Appointment.status == status)
        query = query.order_by(Appointment.starts_at.asc(), Appointment.token_number.asc())
        appointments = (await self._db.scalars(query)).all()
        return [AppointmentResponse.model_validate(item) for item in appointments]

    async def get_appointment(self, user: User, appointment_id: UUID) -> AppointmentResponse:
        appointment = await self._db.get(Appointment, appointment_id)
        if appointment is None:
            raise _appointment_not_found()
        if user.role == UserRole.PATIENT and appointment.patient_id != user.id:
            raise _appointment_not_found()
        if user.role == UserRole.DOCTOR:
            profile_id = await self._db.scalar(select(Doctor.id).where(Doctor.user_id == user.id))
            if profile_id is None or appointment.doctor_id != profile_id:
                raise _appointment_not_found()
        return AppointmentResponse.model_validate(appointment)

    async def reschedule(
        self,
        user: User,
        appointment_id: UUID,
        payload: AppointmentRescheduleRequest,
    ) -> AppointmentResponse:
        appointment = await self._lock_appointment(appointment_id)
        if user.role == UserRole.PATIENT and appointment.patient_id != user.id:
            raise _appointment_not_found()
        if appointment.status != AppointmentStatus.BOOKED:
            raise _invalid_status()
        if payload.starts_at.astimezone(UTC) == appointment.starts_at.astimezone(UTC):
            return AppointmentResponse.model_validate(appointment)
        doctor = await get_bookable_doctor(self._db, appointment.doctor_id)
        slot = await validate_bookable_slot(self._db, doctor, payload.starts_at)
        occupied_id = await _active_appointment_for_slot(
            self._db,
            doctor.id,
            slot.slot_date,
            slot.slot_time,
            exclude_id=appointment.id,
        )
        if occupied_id is not None:
            raise _slot_conflict()
        token = await _next_token(self._db, doctor.id, slot.slot_date)
        appointment.starts_at = slot.starts_at
        appointment.ends_at = slot.ends_at
        appointment.slot_date = slot.slot_date
        appointment.slot_time = slot.slot_time
        appointment.token_number = token
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _slot_conflict() from exc
        await self._db.refresh(appointment)
        return AppointmentResponse.model_validate(appointment)

    async def cancel(self, user: User, appointment_id: UUID) -> AppointmentResponse:
        appointment = await self._lock_appointment(appointment_id)
        if user.role == UserRole.PATIENT and appointment.patient_id != user.id:
            raise _appointment_not_found()
        if appointment.status == AppointmentStatus.CANCELLED:
            return AppointmentResponse.model_validate(appointment)
        if appointment.status != AppointmentStatus.BOOKED:
            raise _invalid_status()
        appointment.status = AppointmentStatus.CANCELLED
        appointment.cancelled_at = utc_now()
        await self._db.commit()
        await self._db.refresh(appointment)
        return AppointmentResponse.model_validate(appointment)

    async def _create_appointment(
        self,
        *,
        doctor_id: UUID,
        starts_at: datetime,
        patient_id: UUID,
        is_walk_in: bool,
        symptom_text: str | None,
    ) -> AppointmentResponse:
        doctor = await get_bookable_doctor(self._db, doctor_id)
        if is_walk_in and starts_at.astimezone(CLINIC_TZ).date() != clinic_today():
            raise AppError(
                422,
                "walk_in_not_today",
                "Walk-in appointments must be for today",
            )
        slot = await validate_bookable_slot(self._db, doctor, starts_at)
        occupied_id = await _active_appointment_for_slot(
            self._db, doctor.id, slot.slot_date, slot.slot_time
        )
        if occupied_id is not None:
            raise _slot_conflict()
        token = await _next_token(self._db, doctor.id, slot.slot_date)
        appointment = Appointment(
            doctor_id=doctor.id,
            patient_id=patient_id,
            starts_at=slot.starts_at,
            ends_at=slot.ends_at,
            slot_date=slot.slot_date,
            slot_time=slot.slot_time,
            token_number=token,
            status=AppointmentStatus.BOOKED,
            is_walk_in=is_walk_in,
            symptom_text=symptom_text,
            is_urgent=is_urgent_symptom_text(symptom_text),
        )
        self._db.add(appointment)
        try:
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _slot_conflict() from exc
        await self._db.refresh(appointment)
        return AppointmentResponse.model_validate(appointment)

    async def _resolve_walk_in_patient(self, payload: WalkInCreateRequest) -> UUID:
        if payload.patient_id is not None:
            patient = await self._db.get(User, payload.patient_id)
            if patient is None or patient.role != UserRole.PATIENT:
                raise AppError(404, "patient_not_found", "Patient not found")
            if not patient.is_active:
                raise AppError(422, "patient_inactive", "Patient is not active")
            return patient.id
        new_patient = payload.new_patient
        if new_patient is None:  # pragma: no cover - schema enforces exactly one source
            raise AppError(422, "validation_error", "Patient details are required")
        existing_id = await self._db.scalar(select(User.id).where(User.phone == new_patient.phone))
        if existing_id is not None:
            raise _phone_conflict()
        user = User(
            id=uuid4(),
            phone=new_patient.phone,
            password_hash=None,
            full_name=new_patient.full_name,
            role=UserRole.PATIENT,
        )
        self._db.add(user)
        try:
            await self._db.flush()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _phone_conflict() from exc
        return user.id

    async def _lock_appointment(self, appointment_id: UUID) -> Appointment:
        appointment = await self._db.scalar(
            select(Appointment)
            .where(Appointment.id == appointment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if appointment is None:
            raise _appointment_not_found()
        return appointment
