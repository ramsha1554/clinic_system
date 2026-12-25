from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_serializer

from app.core.timezone import to_clinic_isoformat


class SlotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    starts_at: datetime
    ends_at: datetime

    @field_serializer("starts_at", "ends_at")
    def serialize_timestamp(self, value: datetime) -> str:
        return to_clinic_isoformat(value)


class AvailabilityResponse(BaseModel):
    doctor_id: UUID
    date: date
    slots: list[SlotResponse]
