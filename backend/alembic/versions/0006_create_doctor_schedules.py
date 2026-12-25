"""create doctor schedules table

Revision ID: 0006_create_doctor_schedules
Revises: 0005_create_doctors
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0006_create_doctor_schedules"
down_revision: str | None = "0005_create_doctors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "doctor_schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("doctor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("day_of_week", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(timezone=False), nullable=False),
        sa.Column("end_time", sa.Time(timezone=False), nullable=False),
        sa.Column("slot_duration_minutes", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "day_of_week >= 0 AND day_of_week <= 6",
            name="ck_doctor_schedules_day_of_week_range",
        ),
        sa.CheckConstraint("start_time < end_time", name="ck_doctor_schedules_start_before_end"),
        sa.CheckConstraint(
            "slot_duration_minutes > 0",
            name="ck_doctor_schedules_slot_duration_positive",
        ),
        sa.ForeignKeyConstraint(
            ["doctor_id"],
            ["doctors.id"],
            name="fk_doctor_schedules_doctor_id_doctors",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_doctor_schedules"),
        sa.UniqueConstraint(
            "doctor_id",
            "day_of_week",
            name="uq_doctor_schedules_doctor_id_day_of_week",
        ),
    )


def downgrade() -> None:
    op.drop_table("doctor_schedules")
