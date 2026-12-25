"""allow passwordless patient accounts

Revision ID: 0004_allow_passwordless_patients
Revises: 0003_enable_pgvector
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_allow_passwordless_patients"
down_revision: str | None = "0003_enable_pgvector"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=True)
    op.create_check_constraint(
        "ck_users_staff_require_password",
        "users",
        "role = 'patient' OR password_hash IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_users_staff_require_password", "users", type_="check")
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=False)
