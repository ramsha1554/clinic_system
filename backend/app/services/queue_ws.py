import asyncio
import contextlib
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from fastapi import WebSocket

from app.models.user import UserRole
from app.schemas.queue import PatientQueueEvent, QueueStateResponse

QueueKey = tuple[UUID, date]


@dataclass(eq=False)
class QueueConnection:
    websocket: WebSocket
    user_id: UUID
    role: UserRole


class QueueConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[QueueKey, set[QueueConnection]] = defaultdict(set)
        self._locks: dict[QueueKey, asyncio.Lock] = defaultdict(asyncio.Lock)

    def register(self, doctor_id: UUID, queue_date: date, connection: QueueConnection) -> None:
        self._connections[(doctor_id, queue_date)].add(connection)

    def unregister(self, doctor_id: UUID, queue_date: date, connection: QueueConnection) -> None:
        key = (doctor_id, queue_date)
        connections = self._connections.get(key)
        if connections is None:
            return
        connections.discard(connection)
        if not connections:
            self._connections.pop(key, None)

    def connection_count(self, doctor_id: UUID, queue_date: date) -> int:
        return len(self._connections.get((doctor_id, queue_date), ()))

    @asynccontextmanager
    async def subscription_lock(self, doctor_id: UUID, queue_date: date) -> AsyncIterator[None]:
        lock = self._locks[(doctor_id, queue_date)]
        async with lock:
            yield

    @staticmethod
    def staff_payload(state: QueueStateResponse) -> dict[str, object]:
        return {"type": "queue_update", **state.model_dump(mode="json")}

    def payload_for(
        self, state: QueueStateResponse, connection: QueueConnection
    ) -> dict[str, object]:
        if connection.role in (
            UserRole.RECEPTIONIST,
            UserRole.ADMIN,
            UserRole.DOCTOR,
        ):
            return self.staff_payload(state)
        event = PatientQueueEvent(
            doctor_id=state.doctor_id,
            date=state.date,
            current_token=state.current_token,
            your_position=self._patient_position(state, connection.user_id),
        )
        return event.model_dump(mode="json")

    async def broadcast(self, state: QueueStateResponse) -> None:
        key = (state.doctor_id, state.date)
        lock = self._locks[key]
        async with lock:
            for connection in list(self._connections.get(key, ())):
                payload = self.payload_for(state, connection)
                try:
                    await connection.websocket.send_json(payload)
                except Exception:
                    self.unregister(key[0], key[1], connection)

    async def close_all(self) -> None:
        for (doctor_id, queue_date), connections in list(self._connections.items()):
            for connection in list(connections):
                with contextlib.suppress(Exception):
                    await connection.websocket.close()
                self.unregister(doctor_id, queue_date, connection)

    @staticmethod
    def _patient_position(state: QueueStateResponse, patient_id: UUID) -> int | None:
        if state.in_consultation is not None and state.in_consultation.patient_id == patient_id:
            return 0
        for entry in state.waiting:
            if entry.patient_id == patient_id:
                return entry.position
        return None
