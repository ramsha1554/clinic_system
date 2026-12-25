from datetime import date, time, timedelta
from typing import Any
from uuid import UUID

from httpx import AsyncClient, Response

import app.services.appointment_service as appointment_service
import app.services.availability_service as availability_service
from app.core.config import Settings
from app.core.timezone import combine_clinic
from app.models.user import UserRole
from tests.helpers import (
    access_token_for,
    add_schedule,
    auth_headers,
    create_doctor,
    create_user,
    next_weekday_date,
    slot_isoformat,
)


async def _role_headers(settings: Settings) -> dict[str, Any]:
    admin = await create_user("9811100100", role=UserRole.ADMIN, full_name="Admin User")
    receptionist = await create_user(
        "9820451210", role=UserRole.RECEPTIONIST, full_name="Reception User"
    )
    doctor = await create_doctor(phone="9820451200")
    patient_a = await create_user("9820451290", password=None, full_name="Patient A")
    patient_b = await create_user("9820451291", password=None, full_name="Patient B")
    return {
        "admin": auth_headers(access_token_for(admin.id, settings)),
        "reception": auth_headers(access_token_for(receptionist.id, settings)),
        "doctor": auth_headers(access_token_for(doctor.user_id, settings)),
        "patient_a": auth_headers(access_token_for(patient_a.id, settings)),
        "patient_b": auth_headers(access_token_for(patient_b.id, settings)),
        "doctor_id": doctor.id,
        "doctor_user_id": doctor.user_id,
        "patient_a_id": patient_a.id,
        "patient_b_id": patient_b.id,
    }


def _freeze_today(monkeypatch) -> date:
    fixed_date = next_weekday_date(0)
    fixed_now = combine_clinic(fixed_date, time(8, 0))
    monkeypatch.setattr(availability_service, "clinic_now", lambda: fixed_now)
    monkeypatch.setattr(availability_service, "clinic_today", lambda: fixed_date)
    monkeypatch.setattr(appointment_service, "clinic_today", lambda: fixed_date)
    return fixed_date


async def _book(
    client: AsyncClient,
    headers: dict[str, str],
    doctor_id: UUID,
    slot_date: date,
    slot_time: time,
) -> Response:
    return await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={"doctor_id": str(doctor_id), "starts_at": slot_isoformat(slot_date, slot_time)},
    )


async def test_admin_only_management_for_doctors_schedules_and_holidays(
    client: AsyncClient, settings: Settings
) -> None:
    headers = await _role_headers(settings)
    doctor_id = headers["doctor_id"]
    admin = headers["admin"]
    patient = headers["patient_a"]
    reception = headers["reception"]
    doctor = headers["doctor"]
    holiday_date = (next_weekday_date(0) + timedelta(days=10)).isoformat()

    doctor_payload = {
        "phone": "9820451299",
        "password": "another-secret-123",
        "full_name": "New Doctor",
    }
    assert (await client.post("/api/v1/doctors", json=doctor_payload)).status_code == 401
    for role_headers in (patient, reception, doctor):
        denied = await client.post("/api/v1/doctors", headers=role_headers, json=doctor_payload)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
    assert (await client.get(f"/api/v1/doctors/{doctor_id}", headers=patient)).status_code == 200
    assert (await client.get("/api/v1/doctors", headers=reception)).status_code == 200
    assert (
        await client.patch(
            f"/api/v1/doctors/{doctor_id}", headers=doctor, json={"full_name": "Denied"}
        )
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/doctors/{doctor_id}", headers=admin, json={"specialty": "General"}
        )
    ).status_code == 200

    schedule_url = f"/api/v1/doctors/{doctor_id}/schedules"
    schedule_payload = {
        "entries": [
            {
                "day_of_week": 0,
                "start_time": "09:00:00",
                "end_time": "12:00:00",
                "slot_duration_minutes": 30,
            }
        ]
    }
    assert (await client.get(schedule_url)).status_code == 401
    assert (await client.put(schedule_url, json=schedule_payload)).status_code == 401
    for role_headers in (patient, reception, doctor):
        denied = await client.put(schedule_url, headers=role_headers, json=schedule_payload)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
        assert (await client.get(schedule_url, headers=role_headers)).status_code == 200
    assert (await client.put(schedule_url, headers=admin, json=schedule_payload)).status_code == 200

    holiday_payload = {"date": holiday_date, "name": "Holiday"}
    assert (await client.get("/api/v1/holidays")).status_code == 401
    assert (await client.post("/api/v1/holidays", json=holiday_payload)).status_code == 401
    for role_headers in (patient, reception, doctor):
        denied = await client.post("/api/v1/holidays", headers=role_headers, json=holiday_payload)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
        assert (await client.get("/api/v1/holidays", headers=role_headers)).status_code == 200
    created = await client.post("/api/v1/holidays", headers=admin, json=holiday_payload)
    assert created.status_code == 201, created.text

    holiday_url = f"/api/v1/holidays/{holiday_date}"
    assert (await client.delete(holiday_url)).status_code == 401
    for role_headers in (patient, reception, doctor):
        denied = await client.delete(holiday_url, headers=role_headers)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
    assert (await client.delete(holiday_url, headers=admin)).status_code == 204


async def test_booking_walk_in_and_cancel_role_permissions(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_today(monkeypatch)
    headers = await _role_headers(settings)
    doctor_id = headers["doctor_id"]
    await add_schedule(doctor_id, today.weekday(), time(9, 0), time(12, 0), 30)
    admin = headers["admin"]
    patient = headers["patient_a"]
    reception = headers["reception"]
    doctor = headers["doctor"]
    patient_id = headers["patient_a_id"]

    slot_payload = {"doctor_id": str(doctor_id), "starts_at": slot_isoformat(today, time(9, 0))}
    assert (await client.post("/api/v1/appointments", json=slot_payload)).status_code == 401
    for role_headers in (admin, reception, doctor):
        denied = await client.post("/api/v1/appointments", headers=role_headers, json=slot_payload)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"
    booked = await client.post("/api/v1/appointments", headers=patient, json=slot_payload)
    assert booked.status_code == 201, booked.text

    walk_in_payload = {
        "doctor_id": str(doctor_id),
        "starts_at": slot_isoformat(today, time(9, 30)),
        "patient_id": str(patient_id),
    }
    assert (
        await client.post("/api/v1/appointments/walk-in", json=walk_in_payload)
    ).status_code == 401
    for role_headers in (patient, doctor):
        denied = await client.post(
            "/api/v1/appointments/walk-in", headers=role_headers, json=walk_in_payload
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"

    reception_walk_in = await client.post(
        "/api/v1/appointments/walk-in", headers=reception, json=walk_in_payload
    )
    assert reception_walk_in.status_code == 201, reception_walk_in.text

    admin_walk_in_payload = {
        "doctor_id": str(doctor_id),
        "starts_at": slot_isoformat(today, time(10, 0)),
        "patient_id": str(patient_id),
    }
    admin_walk_in = await client.post(
        "/api/v1/appointments/walk-in", headers=admin, json=admin_walk_in_payload
    )
    assert admin_walk_in.status_code == 201, admin_walk_in.text

    appointment_id = booked.json()["id"]
    assert (await client.post(f"/api/v1/appointments/{appointment_id}/cancel")).status_code == 401
    doctor_cancel = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", headers=doctor
    )
    assert doctor_cancel.status_code == 403
    assert doctor_cancel.json()["error"]["code"] == "forbidden"
    doctor_reschedule = await client.patch(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        headers=doctor,
        json={"starts_at": slot_isoformat(today, time(10, 30))},
    )
    assert doctor_reschedule.status_code == 403
    assert doctor_reschedule.json()["error"]["code"] == "forbidden"

    reception_cancel = await client.post(
        f"/api/v1/appointments/{admin_walk_in.json()['id']}/cancel", headers=reception
    )
    assert reception_cancel.status_code == 200, reception_cancel.text
    admin_cancel = await client.post(
        f"/api/v1/appointments/{reception_walk_in.json()['id']}/cancel", headers=admin
    )
    assert admin_cancel.status_code == 200, admin_cancel.text


async def test_patients_cannot_view_or_change_each_others_appointments(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_today(monkeypatch)
    headers = await _role_headers(settings)
    doctor_id = headers["doctor_id"]
    await add_schedule(doctor_id, today.weekday(), time(9, 0), time(12, 0), 30)
    patient_a = headers["patient_a"]
    patient_b = headers["patient_b"]

    booked_a = await _book(client, patient_a, doctor_id, today, time(9, 0))
    booked_b = await _book(client, patient_b, doctor_id, today, time(9, 30))
    assert booked_a.status_code == 201 and booked_b.status_code == 201
    appointment_a = booked_a.json()
    appointment_b = booked_b.json()
    appointment_a_id = appointment_a["id"]

    listed_a = await client.get("/api/v1/appointments", headers=patient_a)
    assert listed_a.status_code == 200
    assert [entry["id"] for entry in listed_a.json()] == [appointment_a_id]

    filtered_a = await client.get(
        "/api/v1/appointments",
        params={"doctor_id": str(doctor_id), "status": "booked"},
        headers=patient_a,
    )
    assert filtered_a.status_code == 200
    assert [entry["id"] for entry in filtered_a.json()] == [appointment_a_id]

    listed_b = await client.get("/api/v1/appointments", headers=patient_b)
    assert listed_b.status_code == 200
    assert [entry["id"] for entry in listed_b.json()] == [appointment_b["id"]]

    assert (await client.get(f"/api/v1/appointments/{appointment_a_id}")).status_code == 401
    assert (await client.get("/api/v1/appointments")).status_code == 401
    assert (
        await client.get(f"/api/v1/appointments/{appointment_a_id}", headers=patient_a)
    ).status_code == 200

    view_other = await client.get(f"/api/v1/appointments/{appointment_a_id}", headers=patient_b)
    assert view_other.status_code == 404
    assert view_other.json()["error"]["code"] == "appointment_not_found"

    reschedule_other = await client.patch(
        f"/api/v1/appointments/{appointment_a_id}/reschedule",
        headers=patient_b,
        json={"starts_at": slot_isoformat(today, time(10, 0))},
    )
    assert reschedule_other.status_code == 404
    assert reschedule_other.json()["error"]["code"] == "appointment_not_found"

    cancel_other = await client.post(
        f"/api/v1/appointments/{appointment_a_id}/cancel", headers=patient_b
    )
    assert cancel_other.status_code == 404
    assert cancel_other.json()["error"]["code"] == "appointment_not_found"

    unchanged = await client.get(f"/api/v1/appointments/{appointment_a_id}", headers=patient_a)
    assert unchanged.status_code == 200
    assert unchanged.json()["slot_time"] == "09:00:00"
    assert unchanged.json()["status"] == "booked"


async def test_staff_visibility_reschedule_and_cancel_scope(
    client: AsyncClient, settings: Settings
) -> None:
    today = next_weekday_date(0)
    headers = await _role_headers(settings)
    doctor_one_id = headers["doctor_id"]
    doctor_two = await create_doctor(phone="9820451201", full_name="Doctor Two")
    await add_schedule(doctor_one_id, today.weekday(), time(9, 0), time(12, 0), 30)
    await add_schedule(doctor_two.id, today.weekday(), time(9, 0), time(12, 0), 30)
    doctor_one_headers = auth_headers(access_token_for(headers["doctor_user_id"], settings))
    doctor_two_headers = auth_headers(access_token_for(doctor_two.user_id, settings))
    patient_a = headers["patient_a"]
    patient_b = headers["patient_b"]
    reception = headers["reception"]
    admin = headers["admin"]

    booked_one = await _book(client, patient_a, doctor_one_id, today, time(9, 0))
    booked_two = await _book(client, patient_b, doctor_two.id, today, time(9, 30))
    assert booked_one.status_code == 201 and booked_two.status_code == 201
    appointment_one_id = booked_one.json()["id"]
    appointment_two_id = booked_two.json()["id"]

    doctor_one_list = await client.get("/api/v1/appointments", headers=doctor_one_headers)
    assert doctor_one_list.status_code == 200
    assert [entry["id"] for entry in doctor_one_list.json()] == [appointment_one_id]

    doctor_one_filtered = await client.get(
        "/api/v1/appointments",
        params={"doctor_id": str(doctor_two.id)},
        headers=doctor_one_headers,
    )
    assert doctor_one_filtered.status_code == 200
    assert doctor_one_filtered.json() == []

    doctor_one_view_other = await client.get(
        f"/api/v1/appointments/{appointment_two_id}", headers=doctor_one_headers
    )
    assert doctor_one_view_other.status_code == 404
    assert doctor_one_view_other.json()["error"]["code"] == "appointment_not_found"
    assert (
        await client.get(f"/api/v1/appointments/{appointment_two_id}", headers=doctor_two_headers)
    ).status_code == 200

    reception_list = await client.get("/api/v1/appointments", headers=reception)
    assert reception_list.status_code == 200
    assert {entry["id"] for entry in reception_list.json()} == {
        appointment_one_id,
        appointment_two_id,
    }
    admin_list = await client.get("/api/v1/appointments", headers=admin)
    assert admin_list.status_code == 200
    assert len(admin_list.json()) == 2

    rescheduled = await client.patch(
        f"/api/v1/appointments/{appointment_one_id}/reschedule",
        headers=reception,
        json={"starts_at": slot_isoformat(today, time(10, 0))},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["slot_time"] == "10:00:00"
    assert rescheduled.json()["token_number"] == 2

    cancelled = await client.post(
        f"/api/v1/appointments/{appointment_two_id}/cancel", headers=admin
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
