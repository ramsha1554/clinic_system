from datetime import date, datetime, time
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.phone import PhoneNumber
from app.core.symptoms import (
    MAX_SYMPTOM_TEXT_LENGTH,
    URGENT_SYMPTOM_MESSAGE,
    is_urgent_symptom_text,
)
from app.core.timezone import to_clinic_isoformat
from app.models.appointment import AppointmentStatus


class AppointmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: UUID
    starts_at: AwareDatetime
    symptom_text: str | None = Field(default=None, max_length=MAX_SYMPTOM_TEXT_LENGTH)


class AppointmentRescheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: AwareDatetime


class NewWalkInPatient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: PhoneNumber
    full_name: str = Field(min_length=1, max_length=200)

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
    symptom_text: str | None = Field(default=None, max_length=MAX_SYMPTOM_TEXT_LENGTH)

    @model_validator(mode="after")
    def require_single_patient_source(self) -> "WalkInCreateRequest":
        if (self.patient_id is None) == (self.new_patient is None):
            raise ValueError("provide exactly one of patient_id or new_patient")
        return self


class SymptomCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symptom_text: str = Field(default="", max_length=MAX_SYMPTOM_TEXT_LENGTH)


class SymptomCheckResponse(BaseModel):
    is_urgent: bool
    urgent_message: str | None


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
    symptom_text: str | None = None
    is_urgent: bool = False
    urgent_message: str | None = None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def populate_urgent_fields(self) -> "AppointmentResponse":
        if not self.is_urgent and is_urgent_symptom_text(self.symptom_text):
            self.is_urgent = True
        self.urgent_message = URGENT_SYMPTOM_MESSAGE if self.is_urgent else None
        return self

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
