from datetime import date, datetime, time, timedelta
from uuid import UUID

from httpx import AsyncClient, Response
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.phone import normalize_phone
from app.core.security import create_access_token, hash_password
from app.core.symptoms import is_urgent_symptom_text
from app.core.timezone import clinic_today, combine_clinic
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorSchedule
from app.models.queue_event import QueueEvent
from app.models.user import User, UserRole

DEFAULT_PASSWORD = "correct-horse-battery"


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def access_token_for(user_id: UUID, settings: Settings) -> str:
    token, _ = create_access_token(user_id, settings)
    return token


async def register_patient(
    client: AsyncClient,
    phone: str = "9820451290",
    password: str = DEFAULT_PASSWORD,
    full_name: str = "Pat Patient",
) -> Response:
    return await client.post(
        "/api/v1/auth/register",
        json={"phone": phone, "password": password, "full_name": full_name},
    )


async def login(
    client: AsyncClient,
    phone: str,
    password: str = DEFAULT_PASSWORD,
) -> Response:
    return await client.post(
        "/api/v1/auth/login",
        json={"phone": phone, "password": password},
    )


async def token_for(
    client: AsyncClient,
    phone: str,
    password: str = DEFAULT_PASSWORD,
) -> str:
    response = await login(client, phone, password)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def create_user(
    phone: str,
    password: str | None = DEFAULT_PASSWORD,
    role: UserRole = UserRole.PATIENT,
    full_name: str = "Test User",
    is_active: bool = True,
) -> User:
    async with SessionLocal() as session:
        user = User(
            phone=normalize_phone(phone),
            password_hash=None if password is None else hash_password(password),
            full_name=full_name,
            role=role,
            is_active=is_active,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


async def create_doctor(
    phone: str = "9820451200",
    full_name: str = "Dana Doctor",
    specialty: str | None = "General Medicine",
    is_active: bool = True,
    password: str = DEFAULT_PASSWORD,
) -> Doctor:
    user = await create_user(
        phone,
        password=password,
        role=UserRole.DOCTOR,
        full_name=full_name,
        is_active=is_active,
    )
    async with SessionLocal() as session:
        doctor = Doctor(user_id=user.id, specialty=specialty)
        session.add(doctor)
        await session.commit()
        await session.refresh(doctor)
        return doctor


async def add_schedule(
    doctor_id: UUID,
    day_of_week: int,
    start_time: time = time(9, 0),
    end_time: time = time(12, 0),
    slot_duration_minutes: int = 30,
) -> DoctorSchedule:
    async with SessionLocal() as session:
        schedule = DoctorSchedule(
            doctor_id=doctor_id,
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
            slot_duration_minutes=slot_duration_minutes,
        )
        session.add(schedule)
        await session.commit()
        await session.refresh(schedule)
        return schedule


def next_weekday_date(weekday: int, *, min_days_ahead: int = 1) -> date:
    candidate = clinic_today() + timedelta(days=min_days_ahead)
    while candidate.weekday() != weekday:
        candidate += timedelta(days=1)
    return candidate


def slot_isoformat(slot_date: date, slot_time: time) -> str:
    return combine_clinic(slot_date, slot_time).isoformat()


async def create_appointment(
    doctor_id: UUID,
    patient_id: UUID,
    *,
    token_number: int = 1,
    appointment_date: date | None = None,
    status: AppointmentStatus = AppointmentStatus.BOOKED,
    queue_position: int | None = None,
    is_walk_in: bool = False,
    slot_time: time | None = None,
    symptom_text: str | None = None,
    is_urgent: bool | None = None,
) -> Appointment:
    slot_date = appointment_date or clinic_today()
    if slot_time is None:
        slot_start = datetime.combine(slot_date, time(9, 0)) + timedelta(
            minutes=30 * (token_number - 1)
        )
        slot_time = slot_start.time()
    starts_at = combine_clinic(slot_date, slot_time)
    appointment = Appointment(
        doctor_id=doctor_id,
        patient_id=patient_id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=30),
        slot_date=slot_date,
        slot_time=slot_time,
        token_number=token_number,
        queue_position=queue_position,
        status=status,
        is_walk_in=is_walk_in,
        symptom_text=symptom_text,
        is_urgent=is_urgent_symptom_text(symptom_text) if is_urgent is None else is_urgent,
    )
    async with SessionLocal() as session:
        session.add(appointment)
        await session.commit()
        await session.refresh(appointment)
        return appointment


async def queue_events_for(
    doctor_id: UUID,
    *,
    appointment_id: UUID | None = None,
) -> list[QueueEvent]:
    query = select(QueueEvent).where(QueueEvent.doctor_id == doctor_id)
    if appointment_id is not None:
        query = query.where(QueueEvent.appointment_id == appointment_id)
    query = query.order_by(QueueEvent.created_at.asc(), QueueEvent.id.asc())
    async with SessionLocal() as session:
        return list((await session.scalars(query)).all())
