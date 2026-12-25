from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from app.api.deps import DbSession, QueueStaff
from app.core.timezone import clinic_today
from app.schemas.queue import QueueReorderRequest, QueueStateResponse
from app.services.queue_service import QueueService

router = APIRouter()


def _resolve_date(value: date | None) -> date:
    return value if value is not None else clinic_today()


async def _broadcast(request: Request, state: QueueStateResponse) -> None:
    await request.app.state.queue_manager.broadcast(state)


@router.get("/{doctor_id}/queue", response_model=QueueStateResponse)
async def get_queue(
    doctor_id: UUID,
    user: QueueStaff,
    db: DbSession,
    queue_date: Annotated[date | None, Query(alias="date")] = None,
) -> QueueStateResponse:
    return await QueueService(db).get_queue(user, doctor_id, _resolve_date(queue_date))


@router.post("/{doctor_id}/queue/call-next", response_model=QueueStateResponse)
async def call_next(
    doctor_id: UUID,
    user: QueueStaff,
    db: DbSession,
    request: Request,
    queue_date: Annotated[date | None, Query(alias="date")] = None,
) -> QueueStateResponse:
    state = await QueueService(db).call_next(user, doctor_id, _resolve_date(queue_date))
    await _broadcast(request, state)
    return state


@router.put("/{doctor_id}/queue/order", response_model=QueueStateResponse)
async def reorder_queue(
    doctor_id: UUID,
    payload: QueueReorderRequest,
    user: QueueStaff,
    db: DbSession,
    request: Request,
) -> QueueStateResponse:
    state = await QueueService(db).reorder(user, doctor_id, payload.date, payload.appointment_ids)
    await _broadcast(request, state)
    return state


@router.post("/{doctor_id}/queue/{appointment_id}/check-in", response_model=QueueStateResponse)
async def check_in(
    doctor_id: UUID,
    appointment_id: UUID,
    user: QueueStaff,
    db: DbSession,
    request: Request,
) -> QueueStateResponse:
    state = await QueueService(db).check_in(user, doctor_id, appointment_id)
    await _broadcast(request, state)
    return state


@router.post("/{doctor_id}/queue/{appointment_id}/skip", response_model=QueueStateResponse)
async def skip(
    doctor_id: UUID,
    appointment_id: UUID,
    user: QueueStaff,
    db: DbSession,
    request: Request,
) -> QueueStateResponse:
    state = await QueueService(db).skip(user, doctor_id, appointment_id)
    await _broadcast(request, state)
    return state


@router.post("/{doctor_id}/queue/{appointment_id}/complete", response_model=QueueStateResponse)
async def complete(
    doctor_id: UUID,
    appointment_id: UUID,
    user: QueueStaff,
    db: DbSession,
    request: Request,
) -> QueueStateResponse:
    state = await QueueService(db).complete(user, doctor_id, appointment_id)
    await _broadcast(request, state)
    return state


@router.post("/{doctor_id}/queue/{appointment_id}/no-show", response_model=QueueStateResponse)
async def no_show(
    doctor_id: UUID,
    appointment_id: UUID,
    user: QueueStaff,
    db: DbSession,
    request: Request,
) -> QueueStateResponse:
    state = await QueueService(db).no_show(user, doctor_id, appointment_id)
    await _broadcast(request, state)
    return state
