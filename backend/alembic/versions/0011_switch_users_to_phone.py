"""switch users from email to phone

Revision ID: 0011_switch_users_to_phone
Revises: 0010_add_live_queue
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_switch_users_to_phone"
down_revision: str | None = "0010_add_live_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(length=13), nullable=True))
    op.execute(
        """
        WITH numbered AS (
            SELECT id,
                   row_number() OVER (ORDER BY created_at, id) AS rn
            FROM users
        )
        UPDATE users AS u
        SET phone = CASE u.email
            WHEN 'receptionist@clinic.example' THEN '+919800000001'
            WHEN 'doctor@clinic.example' THEN '+919800000002'
            WHEN 'admin@clinic.example' THEN '+919800000003'
            ELSE '+919' || lpad(numbered.rn::text, 9, '0')
        END
        FROM numbered
        WHERE u.id = numbered.id
        """
    )
    op.alter_column("users", "phone", existing_type=sa.String(length=13), nullable=False)
    op.create_unique_constraint("uq_users_phone", "users", ["phone"])
    op.create_check_constraint(
        "ck_users_phone_format",
        "users",
        "phone ~ '^[+]91[6-9][0-9]{9}$'",
    )
    op.drop_constraint("ck_users_email_lowercase", "users", type_="check")
    op.drop_constraint("uq_users_email", "users", type_="unique")
    op.drop_column("users", "email")


def downgrade() -> None:
    op.add_column("users", sa.Column("email", sa.String(length=255), nullable=True))
    op.execute(
        """
        UPDATE users
        SET email = CASE phone
            WHEN '+919800000001' THEN 'receptionist@clinic.example'
            WHEN '+919800000002' THEN 'doctor@clinic.example'
            WHEN '+919800000003' THEN 'admin@clinic.example'
            ELSE 'user-' || substring(phone from 4) || '@phone.invalid'
        END
        """
    )
    op.alter_column("users", "email", existing_type=sa.String(length=255), nullable=False)
    op.create_unique_constraint("uq_users_email", "users", ["email"])
    op.create_check_constraint(
        "ck_users_email_lowercase",
        "users",
        "email = lower(email)",
    )
    op.drop_constraint("ck_users_phone_format", "users", type_="check")
    op.drop_constraint("uq_users_phone", "users", type_="unique")
    op.drop_column("users", "phone")
