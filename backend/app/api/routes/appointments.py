from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api.deps import (
    AppointmentManager,
    CurrentUser,
    DbSession,
    PatientUser,
    ReceptionistOrAdmin,
)
from app.core.symptoms import URGENT_SYMPTOM_MESSAGE, is_urgent_symptom_text
from app.models.appointment import AppointmentStatus
from app.schemas.appointment import (
    AppointmentCreateRequest,
    AppointmentRescheduleRequest,
    AppointmentResponse,
    SymptomCheckRequest,
    SymptomCheckResponse,
    WalkInCreateRequest,
)
from app.services.appointment_service import AppointmentService

router = APIRouter()


@router.post("", response_model=AppointmentResponse, status_code=status.HTTP_201_CREATED)
async def book_appointment(
    payload: AppointmentCreateRequest,
    user: PatientUser,
    db: DbSession,
) -> AppointmentResponse:
    return await AppointmentService(db).book_patient(user, payload)


@router.post("/walk-in", response_model=AppointmentResponse, status_code=status.HTTP_201_CREATED)
async def create_walk_in(
    payload: WalkInCreateRequest,
    _staff: ReceptionistOrAdmin,
    db: DbSession,
) -> AppointmentResponse:
    return await AppointmentService(db).create_walk_in(payload)


@router.post("/symptom-check", response_model=SymptomCheckResponse)
async def check_symptoms(
    payload: SymptomCheckRequest,
    _user: CurrentUser,
) -> SymptomCheckResponse:
    is_urgent = is_urgent_symptom_text(payload.symptom_text)
    return SymptomCheckResponse(
        is_urgent=is_urgent,
        urgent_message=URGENT_SYMPTOM_MESSAGE if is_urgent else None,
    )


@router.get("", response_model=list[AppointmentResponse])
async def list_appointments(
    user: CurrentUser,
    db: DbSession,
    date_filter: Annotated[date | None, Query(alias="date")] = None,
    doctor_id: Annotated[UUID | None, Query()] = None,
    appointment_status: Annotated[AppointmentStatus | None, Query(alias="status")] = None,
) -> list[AppointmentResponse]:
    return await AppointmentService(db).list_appointments(
        user,
        appointment_date=date_filter,
        doctor_id=doctor_id,
        status=appointment_status,
    )


@router.get("/{appointment_id}", response_model=AppointmentResponse)
async def get_appointment(
    appointment_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> AppointmentResponse:
    return await AppointmentService(db).get_appointment(user, appointment_id)


@router.patch("/{appointment_id}/reschedule", response_model=AppointmentResponse)
async def reschedule_appointment(
    appointment_id: UUID,
    payload: AppointmentRescheduleRequest,
    user: AppointmentManager,
    db: DbSession,
) -> AppointmentResponse:
    return await AppointmentService(db).reschedule(user, appointment_id, payload)


@router.post("/{appointment_id}/cancel", response_model=AppointmentResponse)
async def cancel_appointment(
    appointment_id: UUID,
    user: AppointmentManager,
    db: DbSession,
) -> AppointmentResponse:
    return await AppointmentService(db).cancel(user, appointment_id)
