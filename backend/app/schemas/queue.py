from datetime import date as Date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.timezone import clinic_today
from app.models.appointment import AppointmentStatus


class QueueEntryResponse(BaseModel):
    appointment_id: UUID
    patient_id: UUID
    patient_name: str
    token_number: int
    status: AppointmentStatus
    is_walk_in: bool
    position: int | None


class QueueStateResponse(BaseModel):
    doctor_id: UUID
    date: Date
    current_token: int | None
    in_consultation: QueueEntryResponse | None
    waiting: list[QueueEntryResponse]


class QueueReorderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: Date = Field(default_factory=clinic_today)
    appointment_ids: list[UUID]

    @field_validator("appointment_ids")
    @classmethod
    def unique_appointment_ids(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("appointment_ids must not contain duplicates")
        return value


class PatientQueueEvent(BaseModel):
    type: Literal["queue_update"] = "queue_update"
    doctor_id: UUID
    date: Date
    current_token: int | None
    your_position: int | None
