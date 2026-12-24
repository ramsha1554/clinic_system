import pytest
from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.security import verify_password
from app.models.user import User, UserRole
from scripts.seed import seed_staff

SEED_PASSWORD = "made-up-staff-password"


async def test_seed_staff_creates_staff_idempotently() -> None:
    async with SessionLocal() as session:
        first = await seed_staff(session, SEED_PASSWORD)
        assert len(first) == 3
        assert all(created for _, created in first)
        count = await session.scalar(select(func.count()).select_from(User))
        assert count == 3
        users = (await session.scalars(select(User))).all()
        by_email = {user.email: user for user in users}
        assert by_email["receptionist@clinic.example"].role == UserRole.RECEPTIONIST
        assert by_email["doctor@clinic.example"].role == UserRole.DOCTOR
        assert by_email["admin@clinic.example"].role == UserRole.ADMIN
        for user in users:
            assert user.password_hash != SEED_PASSWORD
            assert verify_password(SEED_PASSWORD, user.password_hash)
        first_admin_hash = by_email["admin@clinic.example"].password_hash

    async with SessionLocal() as session:
        second = await seed_staff(session, "a-different-staff-password")
        assert len(second) == 3
        assert not any(created for _, created in second)
        count = await session.scalar(select(func.count()).select_from(User))
        assert count == 3
        admin = await session.scalar(select(User).where(User.email == "admin@clinic.example"))
        assert admin is not None
        assert admin.password_hash == first_admin_hash
        assert verify_password(SEED_PASSWORD, admin.password_hash)


async def test_seed_staff_rejects_short_password() -> None:
    async with SessionLocal() as session:
        with pytest.raises(ValueError, match="at least 8"):
            await seed_staff(session, "short")
