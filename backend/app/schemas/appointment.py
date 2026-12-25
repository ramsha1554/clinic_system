from datetime import date, datetime, time
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.timezone import to_clinic_isoformat
from app.models.appointment import AppointmentStatus


class AppointmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: UUID
    starts_at: AwareDatetime


class AppointmentRescheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: AwareDatetime


class NewWalkInPatient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("full name must not be blank")
        return normalized


class WalkInCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: UUID
    starts_at: AwareDatetime
    patient_id: UUID | None = None
    new_patient: NewWalkInPatient | None = None

    @model_validator(mode="after")
    def require_single_patient_source(self) -> "WalkInCreateRequest":
        if (self.patient_id is None) == (self.new_patient is None):
            raise ValueError("provide exactly one of patient_id or new_patient")
        return self


class AppointmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    doctor_id: UUID
    patient_id: UUID
    starts_at: datetime
    ends_at: datetime
    slot_date: date
    slot_time: time
    token_number: int
    status: AppointmentStatus
    is_walk_in: bool
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @field_serializer("starts_at", "ends_at", "created_at", "updated_at")
    def serialize_timestamp(self, value: datetime) -> str:
        return to_clinic_isoformat(value)

    @field_serializer("cancelled_at")
    def serialize_optional_timestamp(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        return to_clinic_isoformat(value)

    @field_serializer("slot_time")
    def serialize_slot_time(self, value: time) -> str:
        return value.strftime("%H:%M:%S")
