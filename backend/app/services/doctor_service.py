import asyncio
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import hash_password
from app.models.doctor import Doctor
from app.models.user import User, UserRole
from app.schemas.doctor import DoctorCreateRequest, DoctorResponse, DoctorUpdateRequest


def _phone_conflict() -> AppError:
    return AppError(409, "phone_already_registered", "An account with this phone already exists")


def _doctor_not_found() -> AppError:
    return AppError(404, "doctor_not_found", "Doctor not found")


def _doctor_response(doctor: Doctor, user: User) -> DoctorResponse:
    return DoctorResponse(
        id=doctor.id,
        user_id=doctor.user_id,
        phone=user.phone,
        full_name=user.full_name,
        specialty=doctor.specialty,
        is_active=user.is_active,
        created_at=doctor.created_at,
        updated_at=doctor.updated_at,
    )


class DoctorService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def create_doctor(self, payload: DoctorCreateRequest) -> DoctorResponse:
        existing_id = await self._db.scalar(select(User.id).where(User.phone == payload.phone))
        if existing_id is not None:
            raise _phone_conflict()
        password_hash = await asyncio.to_thread(hash_password, payload.password)
        user = User(
            id=uuid4(),
            phone=payload.phone,
            password_hash=password_hash,
            full_name=payload.full_name,
            role=UserRole.DOCTOR,
        )
        doctor = Doctor(id=uuid4(), user_id=user.id, specialty=payload.specialty)
        self._db.add(user)
        try:
            await self._db.flush()
            self._db.add(doctor)
            await self._db.commit()
        except IntegrityError as exc:
            await self._db.rollback()
            raise _phone_conflict() from exc
        await self._db.refresh(doctor)
        await self._db.refresh(user)
        return _doctor_response(doctor, user)

    async def list_doctors(self) -> list[DoctorResponse]:
        result = await self._db.execute(
            select(Doctor, User)
            .join(User, Doctor.user_id == User.id)
            .order_by(User.full_name.asc(), User.phone.asc())
        )
        return [_doctor_response(doctor, user) for doctor, user in result.all()]

    async def get_doctor(self, doctor_id: UUID) -> DoctorResponse:
        doctor, user = await self._get_doctor_and_user(doctor_id)
        return _doctor_response(doctor, user)

    async def update_doctor(self, doctor_id: UUID, payload: DoctorUpdateRequest) -> DoctorResponse:
        doctor, user = await self._get_doctor_and_user(doctor_id)
        if "full_name" in payload.model_fields_set and payload.full_name is not None:
            user.full_name = payload.full_name
        if "specialty" in payload.model_fields_set:
            doctor.specialty = payload.specialty
        if "is_active" in payload.model_fields_set and payload.is_active is not None:
            user.is_active = payload.is_active
        await self._db.commit()
        await self._db.refresh(doctor)
        await self._db.refresh(user)
        return _doctor_response(doctor, user)

    async def _get_doctor_and_user(self, doctor_id: UUID) -> tuple[Doctor, User]:
        result = await self._db.execute(
            select(Doctor, User).join(User, Doctor.user_id == User.id).where(Doctor.id == doctor_id)
        )
        row = result.one_or_none()
        if row is None:
            raise _doctor_not_found()
        doctor, user = row
        return doctor, user
