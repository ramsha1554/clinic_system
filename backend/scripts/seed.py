import asyncio
import os

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import SessionLocal, dispose_engine
from app.core.security import hash_password
from app.models.doctor import Doctor
from app.models.user import User, UserRole

DOCTOR_ACCOUNT_PHONE = "+919800000002"
DOCTOR_SPECIALTY = "General Medicine"

STAFF_ACCOUNTS = (
    {
        "phone": "+919800000001",
        "full_name": "Rita Reception",
        "role": UserRole.RECEPTIONIST,
    },
    {
        "phone": DOCTOR_ACCOUNT_PHONE,
        "full_name": "Dana Doctor",
        "role": UserRole.DOCTOR,
    },
    {
        "phone": "+919800000003",
        "full_name": "Alex Admin",
        "role": UserRole.ADMIN,
    },
)


async def seed_staff(session: AsyncSession, password: str) -> list[tuple[str, bool]]:
    if len(password) < 8:
        raise ValueError("seed password must be at least 8 characters")
    results: list[tuple[str, bool]] = []
    for account in STAFF_ACCOUNTS:
        existing_id = await session.scalar(select(User.id).where(User.phone == account["phone"]))
        if existing_id is not None:
            results.append((account["phone"], False))
            continue
        password_hash = await asyncio.to_thread(hash_password, password)
        session.add(
            User(
                phone=account["phone"],
                full_name=account["full_name"],
                role=account["role"],
                password_hash=password_hash,
            )
        )
        results.append((account["phone"], True))
    await session.flush()
    doctor_user = await session.scalar(select(User).where(User.phone == DOCTOR_ACCOUNT_PHONE))
    if doctor_user is not None:
        profile_id = await session.scalar(select(Doctor.id).where(Doctor.user_id == doctor_user.id))
        if profile_id is None:
            session.add(Doctor(user_id=doctor_user.id, specialty=DOCTOR_SPECIALTY))
    await session.commit()
    return results


async def main() -> None:
    password = os.environ.get("SEED_PASSWORD", "")
    if len(password) < 8:
        raise SystemExit("SEED_PASSWORD must be set to at least 8 characters")
    async with SessionLocal() as session:
        results = await seed_staff(session, password)
    for phone, created in results:
        print(f"{'created' if created else 'exists '} {phone}")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
