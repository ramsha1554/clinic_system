"""add appointment symptom text and urgent flag

Revision ID: 0012_add_appointment_symptoms
Revises: 0011_switch_users_to_phone
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_add_appointment_symptoms"
down_revision: str | None = "0011_switch_users_to_phone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("appointments", sa.Column("symptom_text", sa.Text(), nullable=True))
    op.add_column(
        "appointments",
        sa.Column(
            "is_urgent",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_appointments_symptom_text_length",
        "appointments",
        "symptom_text IS NULL OR char_length(symptom_text) <= 500",
    )


def downgrade() -> None:
    op.drop_constraint("ck_appointments_symptom_text_length", "appointments", type_="check")
    op.drop_column("appointments", "is_urgent")
    op.drop_column("appointments", "symptom_text")
