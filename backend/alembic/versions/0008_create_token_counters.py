"""create doctor token counters table

Revision ID: 0008_create_token_counters
Revises: 0007_create_holidays
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_create_token_counters"
down_revision: str | None = "0007_create_holidays"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "doctor_token_counters",
        sa.Column("doctor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_date", sa.Date(), nullable=False),
        sa.Column("last_token", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "last_token >= 0",
            name="ck_doctor_token_counters_last_token_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["doctor_id"],
            ["doctors.id"],
            name="fk_doctor_token_counters_doctor_id_doctors",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("doctor_id", "token_date", name="pk_doctor_token_counters"),
    )


def downgrade() -> None:
    op.drop_table("doctor_token_counters")
