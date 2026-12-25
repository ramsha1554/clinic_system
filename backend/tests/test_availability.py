from datetime import time, timedelta
from uuid import uuid4

from httpx import AsyncClient

import app.services.availability_service as availability_service
from app.core.config import Settings
from app.core.timezone import clinic_today, combine_clinic
from app.models.appointment import AppointmentStatus
from app.models.user import UserRole
from tests.helpers import (
    access_token_for,
    add_schedule,
    auth_headers,
    create_appointment,
    create_doctor,
    create_user,
    next_weekday_date,
)


async def test_slots_follow_schedule_and_exclude_active_bookings(
    client: AsyncClient, settings: Settings
) -> None:
    target = next_weekday_date(0)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    await create_appointment(
        doctor.id,
        patient.id,
        token_number=1,
        appointment_date=target,
        slot_time=time(9, 30),
    )
    await create_appointment(
        doctor.id,
        patient.id,
        token_number=2,
        appointment_date=target,
        slot_time=time(10, 0),
        status=AppointmentStatus.CANCELLED,
    )

    response = await client.get(
        f"/api/v1/doctors/{doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=patient_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["doctor_id"] == str(doctor.id)
    assert body["date"] == target.isoformat()
    assert [slot["starts_at"] for slot in body["slots"]] == [
        combine_clinic(target, time(hour, minute)).isoformat()
        for hour, minute in ((9, 0), (10, 0), (10, 30), (11, 0), (11, 30))
    ]
    assert body["slots"][0]["ends_at"] == combine_clinic(target, time(9, 30)).isoformat()


async def test_slots_empty_for_past_unscheduled_and_holiday_dates(
    client: AsyncClient, settings: Settings
) -> None:
    target = next_weekday_date(0)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))
    admin = await create_user("9811100400", role=UserRole.ADMIN, full_name="Admin User")
    admin_headers = auth_headers(access_token_for(admin.id, settings))
    url = f"/api/v1/doctors/{doctor.id}/slots"

    past_date = clinic_today() - timedelta(days=1)
    past = await client.get(url, params={"date": past_date.isoformat()}, headers=patient_headers)
    assert past.status_code == 200
    assert past.json()["slots"] == []

    unscheduled = await client.get(
        url, params={"date": (target + timedelta(days=1)).isoformat()}, headers=patient_headers
    )
    assert unscheduled.status_code == 200
    assert unscheduled.json()["slots"] == []

    holiday = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": target.isoformat(), "name": "Clinic Holiday"},
    )
    assert holiday.status_code == 201, holiday.text

    on_holiday = await client.get(url, params={"date": target.isoformat()}, headers=patient_headers)
    assert on_holiday.status_code == 200
    assert on_holiday.json()["slots"] == []

    deleted = await client.delete(f"/api/v1/holidays/{target.isoformat()}", headers=admin_headers)
    assert deleted.status_code == 204

    restored = await client.get(url, params={"date": target.isoformat()}, headers=patient_headers)
    assert restored.status_code == 200
    assert len(restored.json()["slots"]) == 6


async def test_slots_reject_inactive_and_unknown_doctors(
    client: AsyncClient, settings: Settings
) -> None:
    target = next_weekday_date(0)
    inactive_doctor = await create_doctor(phone="9820451201", is_active=False)
    await add_schedule(inactive_doctor.id, target.weekday())
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    inactive = await client.get(
        f"/api/v1/doctors/{inactive_doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=patient_headers,
    )
    assert inactive.status_code == 422
    assert inactive.json()["error"]["code"] == "doctor_inactive"

    missing = await client.get(
        f"/api/v1/doctors/{uuid4()}/slots",
        params={"date": target.isoformat()},
        headers=patient_headers,
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "doctor_not_found"


async def test_slots_exclude_today_slots_that_have_already_started(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    target = next_weekday_date(0)
    fixed_now = combine_clinic(target, time(10, 0))
    monkeypatch.setattr(availability_service, "clinic_now", lambda: fixed_now)
    monkeypatch.setattr(availability_service, "clinic_today", lambda: target)

    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    response = await client.get(
        f"/api/v1/doctors/{doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=patient_headers,
    )
    assert response.status_code == 200, response.text
    assert [slot["starts_at"] for slot in response.json()["slots"]] == [
        combine_clinic(target, time(10, 30)).isoformat(),
        combine_clinic(target, time(11, 0)).isoformat(),
        combine_clinic(target, time(11, 30)).isoformat(),
    ]
