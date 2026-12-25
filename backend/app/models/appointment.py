import uuid
from datetime import date, datetime, time
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.symptoms import MAX_SYMPTOM_TEXT_LENGTH
from app.models.base import Base


class AppointmentStatus(StrEnum):
    BOOKED = "booked"
    CHECKED_IN = "checked_in"
    IN_CONSULTATION = "in_consultation"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


appointment_status_enum = Enum(
    AppointmentStatus,
    name="appointment_status",
    native_enum=True,
    values_callable=lambda enum_cls: [member.value for member in enum_cls],
    validate_strings=True,
)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
        CheckConstraint("token_number > 0", name="token_positive"),
        CheckConstraint(
            f"symptom_text IS NULL OR char_length(symptom_text) <= {MAX_SYMPTOM_TEXT_LENGTH}",
            name="symptom_text_length",
        ),
        CheckConstraint(
            "queue_position IS NULL OR queue_position > 0",
            name="queue_position_positive",
        ),
        CheckConstraint(
            "slot_date = (starts_at AT TIME ZONE 'Asia/Kolkata')::date",
            name="slot_date_matches_start",
        ),
        CheckConstraint(
            "slot_time = (starts_at AT TIME ZONE 'Asia/Kolkata')::time",
            name="slot_time_matches_start",
        ),
        UniqueConstraint(
            "doctor_id",
            "slot_date",
            "token_number",
            name="uq_appointments_doctor_id_slot_date_token_number",
        ),
        Index(
            "uq_appointments_active_slot",
            "doctor_id",
            "slot_date",
            "slot_time",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index("ix_appointments_doctor_id_starts_at", "doctor_id", "starts_at"),
        Index("ix_appointments_patient_id_starts_at", "patient_id", "starts_at"),
        Index(
            "ix_appointments_doctor_id_slot_date_status_queue_position",
            "doctor_id",
            "slot_date",
            "status",
            "queue_position",
        ),
        Index(
            "uq_appointments_active_consultation",
            "doctor_id",
            unique=True,
            postgresql_where=text("status = 'in_consultation'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doctor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("doctors.id", ondelete="RESTRICT", name="fk_appointments_doctor_id_doctors"),
        nullable=False,
    )
    patient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_appointments_patient_id_users"),
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    slot_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    token_number: Mapped[int] = mapped_column(Integer, nullable=False)
    queue_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[AppointmentStatus] = mapped_column(
        appointment_status_enum,
        nullable=False,
        default=AppointmentStatus.BOOKED,
        server_default=text("'booked'"),
    )
    is_walk_in: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    symptom_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_urgent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
