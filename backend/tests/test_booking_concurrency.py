import asyncio
from collections import Counter
from datetime import time

from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.config import Settings
from app.core.database import SessionLocal
from app.models.appointment import Appointment
from app.models.token_counter import DoctorTokenCounter
from tests.helpers import (
    access_token_for,
    add_schedule,
    auth_headers,
    create_doctor,
    create_user,
    next_weekday_date,
    slot_isoformat,
)


async def test_fifty_concurrent_requests_for_one_slot_allow_exactly_one(
    client: AsyncClient, settings: Settings
) -> None:
    target = next_weekday_date(0)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    headers = auth_headers(access_token_for(patient.id, settings))
    payload = {
        "doctor_id": str(doctor.id),
        "starts_at": slot_isoformat(target, time(9, 0)),
    }

    responses = await asyncio.gather(
        *(client.post("/api/v1/appointments", headers=headers, json=payload) for _ in range(50))
    )

    statuses = Counter(response.status_code for response in responses)
    assert statuses == {201: 1, 409: 49}, [
        (response.status_code, response.text)
        for response in responses
        if response.status_code not in (201, 409)
    ]
    conflicts = [response for response in responses if response.status_code == 409]
    assert all(response.json()["error"]["code"] == "slot_already_booked" for response in conflicts)

    async with SessionLocal() as session:
        appointments = list(
            (
                await session.scalars(
                    select(Appointment).where(
                        Appointment.doctor_id == doctor.id,
                        Appointment.slot_date == target,
                    )
                )
            ).all()
        )
        assert len(appointments) == 1
        assert appointments[0].token_number == 1
        assert appointments[0].slot_time == time(9, 0)
        assert appointments[0].status.value == "booked"
        counter = await session.scalar(
            select(DoctorTokenCounter.last_token).where(
                DoctorTokenCounter.doctor_id == doctor.id,
                DoctorTokenCounter.token_date == target,
            )
        )
        assert counter == 1


async def test_concurrent_bookings_for_different_slots_get_unique_tokens(
    client: AsyncClient, settings: Settings
) -> None:
    target = next_weekday_date(0)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(14, 0), 30)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    headers = auth_headers(access_token_for(patient.id, settings))
    slot_times = [time(9 + offset // 2, 30 * (offset % 2)) for offset in range(10)]

    responses = await asyncio.gather(
        *(
            client.post(
                "/api/v1/appointments",
                headers=headers,
                json={
                    "doctor_id": str(doctor.id),
                    "starts_at": slot_isoformat(target, slot_time),
                },
            )
            for slot_time in slot_times
        )
    )

    assert all(response.status_code == 201 for response in responses), [
        (response.status_code, response.text)
        for response in responses
        if response.status_code != 201
    ]
    tokens = sorted(response.json()["token_number"] for response in responses)
    assert tokens == list(range(1, 11))
    assert len(set(tokens)) == len(slot_times)

    async with SessionLocal() as session:
        count = await session.scalar(
            select(func.count()).select_from(Appointment).where(Appointment.doctor_id == doctor.id)
        )
        assert count == 10
        counter = await session.scalar(
            select(DoctorTokenCounter.last_token).where(
                DoctorTokenCounter.doctor_id == doctor.id,
                DoctorTokenCounter.token_date == target,
            )
        )
        assert counter == 10
