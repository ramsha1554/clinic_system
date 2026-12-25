"""add live queue fields and queue events

Revision ID: 0010_add_live_queue
Revises: 0009_create_appointments
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0010_add_live_queue"
down_revision: str | None = "0009_create_appointments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

appointment_status = postgresql.ENUM(
    "booked",
    "checked_in",
    "in_consultation",
    "completed",
    "cancelled",
    "no_show",
    name="appointment_status",
    create_type=False,
)
queue_event_type = postgresql.ENUM(
    "checked_in",
    "called",
    "skipped",
    "completed",
    "no_show",
    "reordered",
    name="queue_event_type",
    create_type=False,
)


def upgrade() -> None:
    queue_event_type.create(op.get_bind(), checkfirst=True)
    op.add_column("appointments", sa.Column("queue_position", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_appointments_queue_position_positive",
        "appointments",
        "queue_position IS NULL OR queue_position > 0",
    )
    op.create_index(
        "ix_appointments_doctor_id_slot_date_status_queue_position",
        "appointments",
        ["doctor_id", "slot_date", "status", "queue_position"],
        unique=False,
    )
    op.create_index(
        "uq_appointments_active_consultation",
        "appointments",
        ["doctor_id"],
        unique=True,
        postgresql_where=sa.text("status = 'in_consultation'"),
    )
    op.create_table(
        "queue_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("appointment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("doctor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("queue_date", sa.Date(), nullable=False),
        sa.Column("event_type", queue_event_type, nullable=False),
        sa.Column("from_status", appointment_status, nullable=True),
        sa.Column("to_status", appointment_status, nullable=False),
        sa.Column("from_position", sa.Integer(), nullable=True),
        sa.Column("to_position", sa.Integer(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "from_position IS NULL OR from_position > 0",
            name="ck_queue_events_from_position_positive",
        ),
        sa.CheckConstraint(
            "to_position IS NULL OR to_position > 0",
            name="ck_queue_events_to_position_positive",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_queue_events_actor_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["appointment_id"],
            ["appointments.id"],
            name="fk_queue_events_appointment_id_appointments",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["doctor_id"],
            ["doctors.id"],
            name="fk_queue_events_doctor_id_doctors",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_queue_events"),
    )
    op.create_index(
        "ix_queue_events_appointment_id_created_at",
        "queue_events",
        ["appointment_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_queue_events_doctor_id_queue_date_created_at",
        "queue_events",
        ["doctor_id", "queue_date", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_queue_events_doctor_id_queue_date_created_at", table_name="queue_events")
    op.drop_index("ix_queue_events_appointment_id_created_at", table_name="queue_events")
    op.drop_table("queue_events")
    op.drop_index("uq_appointments_active_consultation", table_name="appointments")
    op.drop_index(
        "ix_appointments_doctor_id_slot_date_status_queue_position",
        table_name="appointments",
    )
    op.drop_constraint(
        "ck_appointments_queue_position_positive",
        "appointments",
        type_="check",
    )
    op.drop_column("appointments", "queue_position")
    queue_event_type.drop(op.get_bind(), checkfirst=True)
