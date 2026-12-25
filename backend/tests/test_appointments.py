from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4

from httpx import AsyncClient, Response
from sqlalchemy import func, select

import app.services.appointment_service as appointment_service
import app.services.availability_service as availability_service
from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.timezone import combine_clinic
from app.models.appointment import Appointment, AppointmentStatus
from app.models.doctor import Doctor
from app.models.token_counter import DoctorTokenCounter
from app.models.user import User, UserRole
from tests.helpers import (
    access_token_for,
    add_schedule,
    auth_headers,
    create_appointment,
    create_doctor,
    create_user,
    next_weekday_date,
    slot_isoformat,
)


async def _setup_scheduled_doctor(
    settings: Settings,
    *,
    doctor_phone: str = "9820451200",
    patient_phone: str = "9820451290",
    doctor_active: bool = True,
) -> tuple[Doctor, User, dict[str, str], date]:
    doctor = await create_doctor(phone=doctor_phone, is_active=doctor_active)
    target = next_weekday_date(0)
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user(patient_phone, password=None, full_name="Pat Patient")
    headers = auth_headers(access_token_for(patient.id, settings))
    return doctor, patient, headers, target


async def _patient_headers(
    settings: Settings, phone: str, full_name: str = "Pat Patient"
) -> tuple[User, dict[str, str]]:
    patient = await create_user(phone, password=None, full_name=full_name)
    return patient, auth_headers(access_token_for(patient.id, settings))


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


def _freeze_walk_in_clock(monkeypatch) -> date:
    fixed_date = next_weekday_date(0)
    fixed_now = combine_clinic(fixed_date, time(8, 0))
    monkeypatch.setattr(availability_service, "clinic_now", lambda: fixed_now)
    monkeypatch.setattr(availability_service, "clinic_today", lambda: fixed_date)
    monkeypatch.setattr(appointment_service, "clinic_today", lambda: fixed_date)
    return fixed_date


async def test_patient_books_slots_and_tokens_increment_per_doctor_and_date(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, patient, headers, target = await _setup_scheduled_doctor(settings)

    first = await _book(client, headers, doctor.id, target, time(9, 0))
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["doctor_id"] == str(doctor.id)
    assert first_body["patient_id"] == str(patient.id)
    assert first_body["starts_at"] == slot_isoformat(target, time(9, 0))
    assert first_body["ends_at"] == slot_isoformat(target, time(9, 30))
    assert first_body["slot_date"] == target.isoformat()
    assert first_body["slot_time"] == "09:00:00"
    assert first_body["token_number"] == 1
    assert first_body["status"] == "booked"
    assert first_body["is_walk_in"] is False
    assert first_body["cancelled_at"] is None

    second = await _book(client, headers, doctor.id, target, time(9, 30))
    assert second.status_code == 201, second.text
    assert second.json()["token_number"] == 2

    duplicate = await _book(client, headers, doctor.id, target, time(9, 30))
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "slot_already_booked"

    next_week = await _book(client, headers, doctor.id, target + timedelta(days=7), time(9, 0))
    assert next_week.status_code == 201, next_week.text
    assert next_week.json()["token_number"] == 1

    other_doctor, _, _, _ = await _setup_scheduled_doctor(
        settings, doctor_phone="9820451201", patient_phone="9820451291"
    )
    other_doctor_booking = await _book(client, headers, other_doctor.id, target, time(9, 0))
    assert other_doctor_booking.status_code == 201, other_doctor_booking.text
    assert other_doctor_booking.json()["token_number"] == 1

    async with SessionLocal() as session:
        count = await session.scalar(
            select(func.count()).select_from(Appointment).where(Appointment.doctor_id == doctor.id)
        )
        assert count == 3
        counter = await session.scalar(
            select(DoctorTokenCounter.last_token).where(
                DoctorTokenCounter.doctor_id == doctor.id,
                DoctorTokenCounter.token_date == target,
            )
        )
        assert counter == 2


async def test_booking_validates_doctor_slot_holiday_and_timezone(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, _, headers, target = await _setup_scheduled_doctor(settings)
    admin = await create_user("9811100100", role=UserRole.ADMIN, full_name="Admin User")
    admin_headers = auth_headers(access_token_for(admin.id, settings))

    past = await _book(client, headers, doctor.id, target - timedelta(days=7), time(9, 0))
    assert past.status_code == 422
    assert past.json()["error"]["code"] == "slot_in_past"

    holiday = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": target.isoformat(), "name": "Clinic Holiday"},
    )
    assert holiday.status_code == 201, holiday.text
    on_holiday = await _book(client, headers, doctor.id, target, time(9, 0))
    assert on_holiday.status_code == 422
    assert on_holiday.json()["error"]["code"] == "slot_on_holiday"
    assert on_holiday.json()["error"]["details"] == {"date": target.isoformat()}
    deleted = await client.delete(f"/api/v1/holidays/{target.isoformat()}", headers=admin_headers)
    assert deleted.status_code == 204

    wrong_day = await _book(client, headers, doctor.id, target + timedelta(days=1), time(9, 0))
    assert wrong_day.status_code == 422
    assert wrong_day.json()["error"]["code"] == "slot_outside_schedule"

    unaligned = await _book(client, headers, doctor.id, target, time(9, 15))
    assert unaligned.status_code == 422
    assert unaligned.json()["error"]["code"] == "slot_outside_schedule"

    outside_window = await _book(client, headers, doctor.id, target, time(12, 0))
    assert outside_window.status_code == 422
    assert outside_window.json()["error"]["code"] == "slot_outside_schedule"

    unknown_doctor = await _book(client, headers, uuid4(), target, time(9, 0))
    assert unknown_doctor.status_code == 404
    assert unknown_doctor.json()["error"]["code"] == "doctor_not_found"

    inactive_doctor, _, _, _ = await _setup_scheduled_doctor(
        settings,
        doctor_phone="9820451201",
        patient_phone="9820451291",
        doctor_active=False,
    )
    inactive = await _book(client, headers, inactive_doctor.id, target, time(9, 0))
    assert inactive.status_code == 422
    assert inactive.json()["error"]["code"] == "doctor_inactive"

    naive = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": datetime.combine(target, time(9, 0)).isoformat(),
        },
    )
    assert naive.status_code == 422
    assert naive.json()["error"]["code"] == "validation_error"


async def test_booking_rejects_a_slot_that_has_already_started(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    doctor, _, headers, target = await _setup_scheduled_doctor(settings)
    fixed_now = combine_clinic(target, time(9, 0))
    monkeypatch.setattr(availability_service, "clinic_now", lambda: fixed_now)

    at_now = await _book(client, headers, doctor.id, target, time(9, 0))
    assert at_now.status_code == 422
    assert at_now.json()["error"]["code"] == "slot_in_past"

    later = await _book(client, headers, doctor.id, target, time(9, 30))
    assert later.status_code == 201, later.text


async def test_patient_reschedules_own_appointment_and_old_slot_reopens(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, patient, headers, target = await _setup_scheduled_doctor(settings)
    _, other_headers = await _patient_headers(settings, "9820451291", "Other Patient")

    booked = await _book(client, headers, doctor.id, target, time(9, 0))
    assert booked.status_code == 201, booked.text
    appointment_id = booked.json()["id"]

    rescheduled = await client.patch(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(10, 0))},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    body = rescheduled.json()
    assert body["id"] == appointment_id
    assert body["patient_id"] == str(patient.id)
    assert body["starts_at"] == slot_isoformat(target, time(10, 0))
    assert body["ends_at"] == slot_isoformat(target, time(10, 30))
    assert body["slot_time"] == "10:00:00"
    assert body["token_number"] == 2

    same_slot = await client.patch(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(10, 0))},
    )
    assert same_slot.status_code == 200, same_slot.text
    assert same_slot.json()["token_number"] == 2

    available = await client.get(
        f"/api/v1/doctors/{doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=headers,
    )
    starts = [slot["starts_at"] for slot in available.json()["slots"]]
    assert slot_isoformat(target, time(9, 0)) in starts
    assert slot_isoformat(target, time(10, 0)) not in starts

    other_booking = await _book(client, other_headers, doctor.id, target, time(10, 30))
    assert other_booking.status_code == 201, other_booking.text

    conflict = await client.patch(
        f"/api/v1/appointments/{appointment_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(10, 30))},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "slot_already_booked"

    unchanged = await client.get(f"/api/v1/appointments/{appointment_id}", headers=headers)
    assert unchanged.status_code == 200
    assert unchanged.json()["slot_time"] == "10:00:00"
    assert unchanged.json()["token_number"] == 2

    async with SessionLocal() as session:
        count = await session.scalar(select(func.count()).select_from(Appointment))
        assert count == 2
        counter = await session.scalar(
            select(DoctorTokenCounter.last_token).where(
                DoctorTokenCounter.doctor_id == doctor.id,
                DoctorTokenCounter.token_date == target,
            )
        )
        assert counter == 3


async def test_reschedule_rejects_other_patients_invalid_slots_and_statuses(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, patient, headers, target = await _setup_scheduled_doctor(settings)
    _, other_headers = await _patient_headers(settings, "9820451291", "Other Patient")

    own = await _book(client, headers, doctor.id, target, time(9, 0))
    other = await _book(client, other_headers, doctor.id, target, time(9, 30))
    assert own.status_code == 201 and other.status_code == 201
    own_id = own.json()["id"]

    hijack = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=other_headers,
        json={"starts_at": slot_isoformat(target, time(10, 0))},
    )
    assert hijack.status_code == 404
    assert hijack.json()["error"]["code"] == "appointment_not_found"

    occupied = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(9, 30))},
    )
    assert occupied.status_code == 409
    assert occupied.json()["error"]["code"] == "slot_already_booked"

    past = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target - timedelta(days=7), time(9, 0))},
    )
    assert past.status_code == 422
    assert past.json()["error"]["code"] == "slot_in_past"

    outside = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target + timedelta(days=1), time(9, 0))},
    )
    assert outside.status_code == 422
    assert outside.json()["error"]["code"] == "slot_outside_schedule"

    admin = await create_user("9811100100", role=UserRole.ADMIN, full_name="Admin User")
    admin_headers = auth_headers(access_token_for(admin.id, settings))
    holiday_date = target + timedelta(days=7)
    holiday = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": holiday_date.isoformat(), "name": "Clinic Holiday"},
    )
    assert holiday.status_code == 201, holiday.text
    on_holiday = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(holiday_date, time(9, 0))},
    )
    assert on_holiday.status_code == 422
    assert on_holiday.json()["error"]["code"] == "slot_on_holiday"

    missing = await client.patch(
        f"/api/v1/appointments/{uuid4()}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(10, 0))},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "appointment_not_found"

    cancelled = await client.post(f"/api/v1/appointments/{own_id}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    after_cancel = await client.patch(
        f"/api/v1/appointments/{own_id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(10, 0))},
    )
    assert after_cancel.status_code == 409
    assert after_cancel.json()["error"]["code"] == "invalid_appointment_status"

    completed = await create_appointment(
        doctor.id,
        patient.id,
        token_number=10,
        appointment_date=target,
        slot_time=time(11, 0),
        status=AppointmentStatus.COMPLETED,
    )
    completed_reschedule = await client.patch(
        f"/api/v1/appointments/{completed.id}/reschedule",
        headers=headers,
        json={"starts_at": slot_isoformat(target, time(11, 30))},
    )
    assert completed_reschedule.status_code == 409
    assert completed_reschedule.json()["error"]["code"] == "invalid_appointment_status"


async def test_patients_only_cancel_their_own_and_cancelled_slots_can_be_rebooked(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, _, headers, target = await _setup_scheduled_doctor(settings)
    _, other_headers = await _patient_headers(settings, "9820451291", "Other Patient")

    booked = await _book(client, headers, doctor.id, target, time(9, 0))
    assert booked.status_code == 201, booked.text
    appointment_id = booked.json()["id"]

    hijack = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", headers=other_headers
    )
    assert hijack.status_code == 404
    assert hijack.json()["error"]["code"] == "appointment_not_found"

    cancelled = await client.post(f"/api/v1/appointments/{appointment_id}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    cancelled_at = cancelled.json()["cancelled_at"]
    assert cancelled_at is not None

    cancelled_again = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", headers=headers
    )
    assert cancelled_again.status_code == 200
    assert cancelled_again.json()["cancelled_at"] == cancelled_at

    available = await client.get(
        f"/api/v1/doctors/{doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=headers,
    )
    assert slot_isoformat(target, time(9, 0)) in [
        slot["starts_at"] for slot in available.json()["slots"]
    ]

    rebooked = await _book(client, other_headers, doctor.id, target, time(9, 0))
    assert rebooked.status_code == 201, rebooked.text
    rebooked_body = rebooked.json()
    assert rebooked_body["id"] != appointment_id
    assert rebooked_body["token_number"] == 2
    assert rebooked_body["status"] == "booked"

    available_after = await client.get(
        f"/api/v1/doctors/{doctor.id}/slots",
        params={"date": target.isoformat()},
        headers=headers,
    )
    assert slot_isoformat(target, time(9, 0)) not in [
        slot["starts_at"] for slot in available_after.json()["slots"]
    ]

    async with SessionLocal() as session:
        rows = list(
            (
                await session.scalars(
                    select(Appointment).where(
                        Appointment.doctor_id == doctor.id,
                        Appointment.slot_date == target,
                        Appointment.slot_time == time(9, 0),
                    )
                )
            ).all()
        )
        assert sorted((row.token_number, row.status) for row in rows) == [
            (1, AppointmentStatus.CANCELLED),
            (2, AppointmentStatus.BOOKED),
        ]


async def test_cancel_rejects_missing_and_non_booked_appointments(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, patient, headers, target = await _setup_scheduled_doctor(settings)

    missing = await client.post(f"/api/v1/appointments/{uuid4()}/cancel", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "appointment_not_found"

    checked_in = await create_appointment(
        doctor.id,
        patient.id,
        token_number=1,
        appointment_date=target,
        slot_time=time(9, 0),
        status=AppointmentStatus.CHECKED_IN,
    )
    invalid = await client.post(f"/api/v1/appointments/{checked_in.id}/cancel", headers=headers)
    assert invalid.status_code == 409
    assert invalid.json()["error"]["code"] == "invalid_appointment_status"


async def test_receptionist_creates_walk_ins_for_existing_patients(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_walk_in_clock(monkeypatch)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, today.weekday(), time(9, 0), time(12, 0), 30)
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    reception_headers = auth_headers(access_token_for(receptionist.id, settings))
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    inactive_patient = await create_user(
        "9820451291", password=None, full_name="Inactive Patient", is_active=False
    )

    created = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "patient_id": str(patient.id),
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["doctor_id"] == str(doctor.id)
    assert body["patient_id"] == str(patient.id)
    assert body["slot_date"] == today.isoformat()
    assert body["slot_time"] == "09:00:00"
    assert body["is_walk_in"] is True
    assert body["status"] == "booked"
    assert body["token_number"] == 1

    tomorrow = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today + timedelta(days=1), time(9, 0)),
            "patient_id": str(patient.id),
        },
    )
    assert tomorrow.status_code == 422
    assert tomorrow.json()["error"]["code"] == "walk_in_not_today"

    inactive = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 30)),
            "patient_id": str(inactive_patient.id),
        },
    )
    assert inactive.status_code == 422
    assert inactive.json()["error"]["code"] == "patient_inactive"

    non_patient = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 30)),
            "patient_id": str(doctor.user_id),
        },
    )
    assert non_patient.status_code == 404
    assert non_patient.json()["error"]["code"] == "patient_not_found"

    unknown_patient = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 30)),
            "patient_id": str(uuid4()),
        },
    )
    assert unknown_patient.status_code == 404
    assert unknown_patient.json()["error"]["code"] == "patient_not_found"


async def test_walk_in_creates_passwordless_patient_and_blocks_duplicates(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_walk_in_clock(monkeypatch)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, today.weekday(), time(9, 0), time(12, 0), 30)
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    reception_headers = auth_headers(access_token_for(receptionist.id, settings))

    created = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "new_patient": {"phone": "+91 98204 51299", "full_name": "  Walk   In "},
        },
    )
    assert created.status_code == 201, created.text
    patient_id = created.json()["patient_id"]
    assert created.json()["is_walk_in"] is True

    async with SessionLocal() as session:
        patient = await session.get(User, patient_id)
        assert patient is not None
        assert patient.phone == "+919820451299"
        assert patient.full_name == "Walk In"
        assert patient.role == UserRole.PATIENT
        assert patient.password_hash is None

    duplicate = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 30)),
            "new_patient": {"phone": "9820451299", "full_name": "Duplicate Walk In"},
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "phone_already_registered"

    existing = await create_user("9820451298", password=None, full_name="Existing Patient")
    occupied = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(10, 0)),
            "patient_id": str(existing.id),
        },
    )
    assert occupied.status_code == 201, occupied.text

    fresh_phone = "9820451297"
    conflict = await client.post(
        "/api/v1/appointments/walk-in",
        headers=reception_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(10, 0)),
            "new_patient": {"phone": fresh_phone, "full_name": "Fresh Patient"},
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "slot_already_booked"

    async with SessionLocal() as session:
        leaked = await session.scalar(select(User.id).where(User.phone == "+919820451297"))
        assert leaked is None


async def test_walk_in_request_validation(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_walk_in_clock(monkeypatch)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, today.weekday(), time(9, 0), time(12, 0), 30)
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    reception_headers = auth_headers(access_token_for(receptionist.id, settings))
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")

    invalid_payloads = [
        {
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
        },
        {
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "patient_id": str(patient.id),
            "new_patient": {"phone": "9820451291", "full_name": "Both"},
        },
        {
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "new_patient": {"phone": "12345", "full_name": "Bad Phone"},
        },
        {
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "new_patient": {"phone": "9820451291", "full_name": "   "},
        },
    ]
    for payload in invalid_payloads:
        response = await client.post(
            "/api/v1/appointments/walk-in", headers=reception_headers, json=payload
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"
