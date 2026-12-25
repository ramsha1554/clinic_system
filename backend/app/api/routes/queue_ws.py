from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.core.security import decode_access_token
from app.core.timezone import clinic_today
from app.models.user import User
from app.services.queue_service import authorize_queue_doctor, build_queue_snapshot
from app.services.queue_ws import QueueConnection, QueueConnectionManager

router = APIRouter()


def _extract_token(websocket: WebSocket) -> str | None:
    token = websocket.query_params.get("token")
    if token:
        return token
    authorization = websocket.headers.get("authorization")
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


@router.websocket("/doctors/{doctor_id}/queue")
async def queue_websocket(
    websocket: WebSocket,
    doctor_id: UUID,
    queue_date: Annotated[date | None, Query(alias="date")] = None,
) -> None:
    await websocket.accept()
    settings = websocket.app.state.settings
    raw_token = _extract_token(websocket)
    claims = decode_access_token(raw_token, settings) if raw_token else None
    if claims is None:
        await websocket.close(code=4401)
        return
    target_date = queue_date or clinic_today()
    async with SessionLocal() as db:
        user = await db.get(User, claims.user_id)
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return
        try:
            doctor = await authorize_queue_doctor(db, user, doctor_id, allow_patient=True)
        except AppError as exc:
            close_code = 4404 if exc.code == "doctor_not_found" else 4403
            await websocket.close(code=close_code)
            return
        user_id = user.id
        user_role = user.role
        resolved_doctor_id = doctor.id
    manager: QueueConnectionManager = websocket.app.state.queue_manager
    connection = QueueConnection(websocket=websocket, user_id=user_id, role=user_role)
    try:
        async with manager.subscription_lock(resolved_doctor_id, target_date):
            async with SessionLocal() as snapshot_db:
                state = await build_queue_snapshot(snapshot_db, resolved_doctor_id, target_date)
            manager.register(resolved_doctor_id, target_date, connection)
            try:
                await websocket.send_json(manager.payload_for(state, connection))
            except Exception:
                return
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        manager.unregister(resolved_doctor_id, target_date, connection)
