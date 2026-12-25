from uuid import UUID

from fastapi import APIRouter, status

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.schemas.doctor import DoctorCreateRequest, DoctorResponse, DoctorUpdateRequest
from app.services.doctor_service import DoctorService

router = APIRouter()


@router.post("", response_model=DoctorResponse, status_code=status.HTTP_201_CREATED)
async def create_doctor(
    payload: DoctorCreateRequest,
    _admin: AdminUser,
    db: DbSession,
) -> DoctorResponse:
    return await DoctorService(db).create_doctor(payload)


@router.get("", response_model=list[DoctorResponse])
async def list_doctors(_user: CurrentUser, db: DbSession) -> list[DoctorResponse]:
    return await DoctorService(db).list_doctors()


@router.get("/{doctor_id}", response_model=DoctorResponse)
async def get_doctor(doctor_id: UUID, _user: CurrentUser, db: DbSession) -> DoctorResponse:
    return await DoctorService(db).get_doctor(doctor_id)


@router.patch("/{doctor_id}", response_model=DoctorResponse)
async def update_doctor(
    doctor_id: UUID,
    payload: DoctorUpdateRequest,
    _admin: AdminUser,
    db: DbSession,
) -> DoctorResponse:
    return await DoctorService(db).update_doctor(doctor_id, payload)
