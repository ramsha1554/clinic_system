import logging
from datetime import date, time

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

import app.services.appointment_service as appointment_service
import app.services.availability_service as availability_service
from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.logging import JsonFormatter
from app.core.symptoms import URGENT_SYMPTOM_MESSAGE, is_urgent_symptom_text
from app.core.timezone import combine_clinic
from app.models.appointment import Appointment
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


@pytest.mark.parametrize(
    "text",
    [
        "I have chest pain",
        "CHEST PAIN!!!",
        "Pain in my chest when I breathe",
        "My chest hurts badly",
        "I am having difficulty breathing",
        "I can't catch my breath",
        "I'm short of breath",
        "There is heavy bleeding",
        "Bleeding won't stop after my injury",
        "I feel faint",
        "I passed out for a moment",
        "I have sudden weakness in my left arm",
        "Weakness on one side of my body",
        "I suddenly feel weak",
        "My chest feels tight",
    ],
)
def test_urgent_symptom_rule_matches_categories_capitalization_and_wordings(text: str) -> None:
    assert is_urgent_symptom_text(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Mild headache and runny nose",
        "Sore throat and cough for two days",
        "Pain in my knee after walking",
        "I am bleeding a little after a small cut",
        "Chest X-ray report is normal",
        "I feel weak after not eating",
        "Breathing normally, no cough",
        "I have chest congestion",
    ],
)
def test_urgent_symptom_rule_does_not_flag_unrelated_text(text: str) -> None:
    assert is_urgent_symptom_text(text) is False


async def test_urgent_symptom_check_endpoint_requires_login_and_flags_text(
    client: AsyncClient, settings: Settings
) -> None:
    payload = {"symptom_text": "I have CHEST PAIN and can't breathe"}
    assert (
        await client.post("/api/v1/appointments/symptom-check", json=payload)
    ).status_code == 401

    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    headers = auth_headers(access_token_for(patient.id, settings))

    urgent = await client.post(
        "/api/v1/appointments/symptom-check",
        headers=headers,
        json=payload,
    )
    assert urgent.status_code == 200, urgent.text
    assert urgent.json() == {
        "is_urgent": True,
        "urgent_message": "Seek emergency care now or call 112.",
    }

    benign = await client.post(
        "/api/v1/appointments/symptom-check",
        headers=headers,
        json={"symptom_text": "Mild headache and runny nose"},
    )
    assert benign.status_code == 200, benign.text
    assert benign.json() == {"is_urgent": False, "urgent_message": None}

    empty = await client.post(
        "/api/v1/appointments/symptom-check",
        headers=headers,
        json={},
    )
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"is_urgent": False, "urgent_message": None}

    too_long = await client.post(
        "/api/v1/appointments/symptom-check",
        headers=headers,
        json={"symptom_text": "a" * 501},
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"


async def _setup_scheduled_doctor(
    settings: Settings,
    *,
    doctor_phone: str = "9820451200",
    patient_phone: str = "9820451290",
) -> tuple:
    doctor = await create_doctor(phone=doctor_phone)
    target = next_weekday_date(0)
    await add_schedule(doctor.id, target.weekday(), time(9, 0), time(12, 0), 30)
    patient = await create_user(patient_phone, password=None, full_name="Pat Patient")
    headers = auth_headers(access_token_for(patient.id, settings))
    return doctor, patient, headers, target


async def test_patient_booking_stores_original_text_returns_warning_and_does_not_block(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, patient, headers, target = await _setup_scheduled_doctor(settings)
    original_text = "  I have CHEST PAIN and can't breathe!  "

    urgent = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(target, time(9, 0)),
            "symptom_text": original_text,
        },
    )
    assert urgent.status_code == 201, urgent.text
    urgent_body = urgent.json()
    assert urgent_body["status"] == "booked"
    assert urgent_body["symptom_text"] == original_text
    assert urgent_body["is_urgent"] is True
    assert urgent_body["urgent_message"] == URGENT_SYMPTOM_MESSAGE

    benign = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(target, time(9, 30)),
            "symptom_text": "Mild cold and sore throat",
        },
    )
    assert benign.status_code == 201, benign.text
    benign_body = benign.json()
    assert benign_body["status"] == "booked"
    assert benign_body["symptom_text"] == "Mild cold and sore throat"
    assert benign_body["is_urgent"] is False
    assert benign_body["urgent_message"] is None

    without_text = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(target, time(10, 0)),
        },
    )
    assert without_text.status_code == 201, without_text.text
    assert without_text.json()["symptom_text"] is None
    assert without_text.json()["is_urgent"] is False
    assert without_text.json()["urgent_message"] is None

    async with SessionLocal() as session:
        stored = await session.get(Appointment, urgent_body["id"])
        assert stored is not None
        assert stored.patient_id == patient.id
        assert stored.symptom_text == original_text
        assert stored.is_urgent is True


async def test_booking_symptom_text_length_limit_does_not_consume_slot(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, _, headers, target = await _setup_scheduled_doctor(settings)
    starts_at = slot_isoformat(target, time(9, 0))

    too_long = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": starts_at,
            "symptom_text": "a" * 501,
        },
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"

    at_limit = await client.post(
        "/api/v1/appointments",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": starts_at,
            "symptom_text": "a" * 500,
        },
    )
    assert at_limit.status_code == 201, at_limit.text
    assert at_limit.json()["symptom_text"] == "a" * 500


def _freeze_walk_in_clock(monkeypatch) -> date:
    fixed_date = next_weekday_date(0)
    fixed_now = combine_clinic(fixed_date, time(8, 0))
    monkeypatch.setattr(availability_service, "clinic_now", lambda: fixed_now)
    monkeypatch.setattr(availability_service, "clinic_today", lambda: fixed_date)
    monkeypatch.setattr(appointment_service, "clinic_today", lambda: fixed_date)
    return fixed_date


async def test_walk_in_stores_symptom_text_and_returns_warning(
    client: AsyncClient, settings: Settings, monkeypatch
) -> None:
    today = _freeze_walk_in_clock(monkeypatch)
    doctor = await create_doctor(phone="9820451200")
    await add_schedule(doctor.id, today.weekday(), time(9, 0), time(12, 0), 30)
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    patient = await create_user("9820451290", password=None, full_name="Walk In Patient")
    original_text = "Heavy bleeding and feeling faint"

    flagged = await client.post(
        "/api/v1/appointments/walk-in",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 0)),
            "patient_id": str(patient.id),
            "symptom_text": original_text,
        },
    )
    assert flagged.status_code == 201, flagged.text
    body = flagged.json()
    assert body["is_walk_in"] is True
    assert body["status"] == "booked"
    assert body["symptom_text"] == original_text
    assert body["is_urgent"] is True
    assert body["urgent_message"] == URGENT_SYMPTOM_MESSAGE

    too_long = await client.post(
        "/api/v1/appointments/walk-in",
        headers=headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(today, time(9, 30)),
            "patient_id": str(patient.id),
            "symptom_text": "b" * 501,
        },
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "validation_error"

    async with SessionLocal() as session:
        stored = await session.get(Appointment, body["id"])
        assert stored is not None
        assert stored.symptom_text == original_text
        assert stored.is_urgent is True
        count = await session.scalar(select(func.count()).select_from(Appointment))
        assert count == 1


async def test_only_patient_their_doctor_and_authorized_staff_can_read_symptom_text(
    client: AsyncClient, settings: Settings
) -> None:
    doctor, _patient_a, patient_a_headers, target = await _setup_scheduled_doctor(settings)
    other_doctor = await create_doctor(phone="9820451201", full_name="Other Doctor")
    receptionist = await create_user(
        "9820451210", role=UserRole.RECEPTIONIST, full_name="Reception User"
    )
    admin = await create_user("9811100100", role=UserRole.ADMIN, full_name="Admin User")
    patient_b = await create_user("9820451291", password=None, full_name="Patient B")
    secret_text = "I have chest pain and shortness of breath"

    booked = await client.post(
        "/api/v1/appointments",
        headers=patient_a_headers,
        json={
            "doctor_id": str(doctor.id),
            "starts_at": slot_isoformat(target, time(9, 0)),
            "symptom_text": secret_text,
        },
    )
    assert booked.status_code == 201, booked.text
    appointment_id = booked.json()["id"]

    doctor_headers = auth_headers(access_token_for(doctor.user_id, settings))
    other_doctor_headers = auth_headers(access_token_for(other_doctor.user_id, settings))
    patient_b_headers = auth_headers(access_token_for(patient_b.id, settings))
    reception_headers = auth_headers(access_token_for(receptionist.id, settings))
    admin_headers = auth_headers(access_token_for(admin.id, settings))

    for headers in (
        patient_a_headers,
        doctor_headers,
        reception_headers,
        admin_headers,
    ):
        read = await client.get(f"/api/v1/appointments/{appointment_id}", headers=headers)
        assert read.status_code == 200, read.text
        assert read.json()["symptom_text"] == secret_text
        assert read.json()["is_urgent"] is True
        assert read.json()["urgent_message"] == URGENT_SYMPTOM_MESSAGE
        listed = await client.get("/api/v1/appointments", headers=headers)
        assert listed.status_code == 200, listed.text
        assert any(
            item["id"] == appointment_id and item["symptom_text"] == secret_text
            for item in listed.json()
        )

    for headers in (patient_b_headers, other_doctor_headers):
        denied = await client.get(f"/api/v1/appointments/{appointment_id}", headers=headers)
        assert denied.status_code == 404
        assert denied.json()["error"]["code"] == "appointment_not_found"
        assert secret_text not in denied.text
        listed = await client.get("/api/v1/appointments", headers=headers)
        assert listed.status_code == 200
        assert listed.json() == []
        assert secret_text not in listed.text

    cancelled = await client.post(
        f"/api/v1/appointments/{appointment_id}/cancel", headers=patient_a_headers
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["symptom_text"] == secret_text
    assert cancelled.json()["is_urgent"] is True
    assert cancelled.json()["urgent_message"] == URGENT_SYMPTOM_MESSAGE


async def test_symptom_text_is_never_logged(
    client: AsyncClient, settings: Settings, caplog
) -> None:
    doctor, _, headers, target = await _setup_scheduled_doctor(settings)
    booking_marker = "booking-secret-marker-9472"
    check_marker = "check-secret-marker-9472"

    with caplog.at_level(logging.INFO):
        booked = await client.post(
            "/api/v1/appointments",
            headers=headers,
            json={
                "doctor_id": str(doctor.id),
                "starts_at": slot_isoformat(target, time(9, 0)),
                "symptom_text": f"{booking_marker} chest pain",
            },
        )
        assert booked.status_code == 201, booked.text
        checked = await client.post(
            "/api/v1/appointments/symptom-check",
            headers=headers,
            json={"symptom_text": f"{check_marker} difficulty breathing"},
        )
        assert checked.status_code == 200, checked.text

    dumped = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "request_completed" in dumped
    assert booking_marker not in dumped
    assert check_marker not in dumped
    assert "chest pain" not in dumped
    assert "difficulty breathing" not in dumped
