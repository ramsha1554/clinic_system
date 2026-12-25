from datetime import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ScheduleEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    day_of_week: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    slot_duration_minutes: int = Field(ge=5, le=240)

    @field_validator("start_time", "end_time")
    @classmethod
    def require_whole_minutes(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("time must not include a timezone")
        if value.second != 0 or value.microsecond != 0:
            raise ValueError("time must align to whole minutes")
        return value

    @model_validator(mode="after")
    def validate_window(self) -> "ScheduleEntry":
        if self.start_time >= self.end_time:
            raise ValueError("end_time must be after start_time")
        start_minutes = self.start_time.hour * 60 + self.start_time.minute
        end_minutes = self.end_time.hour * 60 + self.end_time.minute
        window_minutes = end_minutes - start_minutes
        if window_minutes % self.slot_duration_minutes != 0:
            raise ValueError("window duration must be divisible by slot_duration_minutes")
        return self


class ScheduleReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[ScheduleEntry] = Field(default_factory=list, max_length=7)

    @field_validator("entries")
    @classmethod
    def unique_days(cls, entries: list[ScheduleEntry]) -> list[ScheduleEntry]:
        days = [entry.day_of_week for entry in entries]
        if len(set(days)) != len(days):
            raise ValueError("each day_of_week may appear only once")
        return entries


class ScheduleResponse(BaseModel):
    doctor_id: UUID
    entries: list[ScheduleEntry]
