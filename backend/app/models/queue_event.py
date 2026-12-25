import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Integer
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.models.appointment import AppointmentStatus, appointment_status_enum
from app.models.base import Base


class QueueEventType(StrEnum):
    CHECKED_IN = "checked_in"
    CALLED = "called"
    SKIPPED = "skipped"
    COMPLETED = "completed"
    NO_SHOW = "no_show"
    REORDERED = "reordered"


queue_event_type_enum = Enum(
    QueueEventType,
    name="queue_event_type",
    native_enum=True,
    values_callable=lambda enum_cls: [member.value for member in enum_cls],
    validate_strings=True,
)


class QueueEvent(Base):
    __tablename__ = "queue_events"
    __table_args__ = (
        CheckConstraint(
            "from_position IS NULL OR from_position > 0", name="from_position_positive"
        ),
        CheckConstraint("to_position IS NULL OR to_position > 0", name="to_position_positive"),
        Index("ix_queue_events_appointment_id_created_at", "appointment_id", "created_at"),
        Index(
            "ix_queue_events_doctor_id_queue_date_created_at",
            "doctor_id",
            "queue_date",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    appointment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "appointments.id",
            ondelete="RESTRICT",
            name="fk_queue_events_appointment_id_appointments",
        ),
        nullable=False,
    )
    doctor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("doctors.id", ondelete="RESTRICT", name="fk_queue_events_doctor_id_doctors"),
        nullable=False,
    )
    queue_date: Mapped[date] = mapped_column(Date, nullable=False)
    event_type: Mapped[QueueEventType] = mapped_column(queue_event_type_enum, nullable=False)
    from_status: Mapped[AppointmentStatus | None] = mapped_column(
        appointment_status_enum, nullable=True
    )
    to_status: Mapped[AppointmentStatus] = mapped_column(appointment_status_enum, nullable=False)
    from_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    to_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_queue_events_actor_user_id_users"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
