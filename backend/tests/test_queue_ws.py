import asyncio
import json
import socket
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import pytest
import uvicorn
from fastapi import FastAPI
from httpx import AsyncClient
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.timezone import clinic_today
from app.models.appointment import Appointment, AppointmentStatus
from app.models.queue_event import QueueEventType
from app.models.user import UserRole
from tests.helpers import (
    access_token_for,
    auth_headers,
    create_appointment,
    create_doctor,
    create_user,
    queue_events_for,
)


@pytest.fixture
async def ws_base_url(app: FastAPI) -> AsyncIterator[str]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve())
    deadline = asyncio.get_running_loop().time() + 5
    while not server.started:
        if asyncio.get_running_loop().time() > deadline:
            server.should_exit = True
            await serve_task
            raise RuntimeError("Uvicorn test server did not start")
        await asyncio.sleep(0.01)
    try:
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await serve_task


def _ws_url(
    base_url: str,
    doctor_id,
    *,
    queue_date=None,
    token: str | None = None,
) -> str:
    params: list[str] = []
    if queue_date is not None:
        params.append(f"date={queue_date.isoformat()}")
    if token is not None:
        params.append(f"token={token}")
    url = f"{base_url}/api/v1/ws/doctors/{doctor_id}/queue"
    return f"{url}?{'&'.join(params)}" if params else url


async def _receive(websocket) -> dict:
    raw = await asyncio.wait_for(websocket.recv(), timeout=3.0)
    return json.loads(raw)


async def _assert_closed(url: str, expected_code: int) -> None:
    async with connect(url, proxy=None) as websocket:
        with pytest.raises(ConnectionClosed) as exc_info:
            await asyncio.wait_for(websocket.recv(), timeout=3.0)
        close_frame = exc_info.value.rcvd
        assert close_frame is not None
        assert close_frame.code == expected_code


async def test_staff_websocket_receives_full_state_after_committed_updates(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor = await create_doctor(phone="9820451200")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    token = access_token_for(receptionist.id, settings)
    today = clinic_today()
    patient_one = await create_user(
        "9820451221", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    patient_two = await create_user(
        "9820451222", password=None, role=UserRole.PATIENT, full_name="Patient Two"
    )
    appointment_one = await create_appointment(
        doctor.id, patient_one.id, token_number=1, appointment_date=today
    )
    await create_appointment(doctor.id, patient_two.id, token_number=2, appointment_date=today)
    base = f"/api/v1/doctors/{doctor.id}/queue"
    url = _ws_url(ws_base_url, doctor.id, queue_date=today, token=token)

    async with connect(url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert initial == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": None,
            "in_consultation": None,
            "waiting": [],
        }

        check_in = await client.post(f"{base}/{appointment_one.id}/check-in", headers=headers)
        assert check_in.status_code == 200, check_in.text
        update = await _receive(websocket)
        assert update == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": None,
            "in_consultation": None,
            "waiting": [
                {
                    "appointment_id": str(appointment_one.id),
                    "patient_id": str(patient_one.id),
                    "patient_name": patient_one.full_name,
                    "token_number": 1,
                    "status": "checked_in",
                    "is_walk_in": False,
                    "position": 1,
                }
            ],
        }

        events = await queue_events_for(doctor.id, appointment_id=appointment_one.id)
        assert len(events) == 1
        assert events[0].event_type == QueueEventType.CHECKED_IN
        async with SessionLocal() as session:
            stored = await session.get(Appointment, appointment_one.id)
            assert stored is not None
            assert stored.status == AppointmentStatus.CHECKED_IN
            assert stored.queue_position == 1

        call_next = await client.post(f"{base}/call-next", headers=headers)
        assert call_next.status_code == 200, call_next.text
        called = await _receive(websocket)
        assert called["type"] == "queue_update"
        assert called["current_token"] == 1
        assert called["in_consultation"]["appointment_id"] == str(appointment_one.id)
        assert called["in_consultation"]["position"] is None
        assert called["waiting"] == []


async def test_patient_websocket_only_receives_sanitized_position(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor = await create_doctor(phone="9820451200")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    today = clinic_today()
    patient_one = await create_user(
        "9820451221", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    patient_two = await create_user(
        "9820451222", password=None, role=UserRole.PATIENT, full_name="Patient Two"
    )
    appointment_one = await create_appointment(
        doctor.id, patient_one.id, token_number=1, appointment_date=today
    )
    appointment_two = await create_appointment(
        doctor.id, patient_two.id, token_number=2, appointment_date=today
    )
    base = f"/api/v1/doctors/{doctor.id}/queue"
    for appointment in (appointment_one, appointment_two):
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text

    patient_token = access_token_for(patient_two.id, settings)
    url = _ws_url(ws_base_url, doctor.id, queue_date=today, token=patient_token)
    expected_keys = {"type", "doctor_id", "date", "current_token", "your_position"}
    async with connect(url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert set(initial) == expected_keys
        assert initial == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": None,
            "your_position": 2,
        }

        call_first = await client.post(f"{base}/call-next", headers=headers)
        assert call_first.status_code == 200, call_first.text
        called_first = await _receive(websocket)
        assert set(called_first) == expected_keys
        assert called_first == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": 1,
            "your_position": 1,
        }

        complete_first = await client.post(f"{base}/{appointment_one.id}/complete", headers=headers)
        assert complete_first.status_code == 200, complete_first.text
        completed = await _receive(websocket)
        assert set(completed) == expected_keys
        assert completed == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": None,
            "your_position": 1,
        }

        call_second = await client.post(f"{base}/call-next", headers=headers)
        assert call_second.status_code == 200, call_second.text
        called_second = await _receive(websocket)
        assert set(called_second) == expected_keys
        assert called_second == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": 2,
            "your_position": 0,
        }

    unrelated_patient = await create_user(
        "9820451223",
        password=None,
        role=UserRole.PATIENT,
        full_name="Patient Three",
    )
    unrelated_url = _ws_url(
        ws_base_url,
        doctor.id,
        queue_date=today,
        token=access_token_for(unrelated_patient.id, settings),
    )
    async with connect(unrelated_url, proxy=None) as websocket:
        unrelated = await _receive(websocket)
        assert set(unrelated) == expected_keys
        assert unrelated == {
            "type": "queue_update",
            "doctor_id": str(doctor.id),
            "date": today.isoformat(),
            "current_token": 2,
            "your_position": None,
        }


async def test_websocket_auth_and_role_close_codes(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor_one = await create_doctor(phone="9820451201")
    doctor_two = await create_doctor(phone="9820451202")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    inactive = await create_user("9820451224", role=UserRole.RECEPTIONIST, is_active=False)
    today = clinic_today()
    base = f"{ws_base_url}/api/v1/ws/doctors/{doctor_one.id}/queue"

    await _assert_closed(_ws_url(ws_base_url, doctor_one.id, queue_date=today), 4401)
    await _assert_closed(
        _ws_url(ws_base_url, doctor_one.id, queue_date=today, token="invalid-token"),
        4401,
    )
    await _assert_closed(
        _ws_url(
            ws_base_url,
            doctor_one.id,
            queue_date=today,
            token=access_token_for(uuid4(), settings),
        ),
        4401,
    )
    await _assert_closed(
        _ws_url(
            ws_base_url,
            doctor_one.id,
            queue_date=today,
            token=access_token_for(inactive.id, settings),
        ),
        4401,
    )
    await _assert_closed(
        _ws_url(
            ws_base_url,
            doctor_one.id,
            queue_date=today,
            token=access_token_for(doctor_two.user_id, settings),
        ),
        4403,
    )
    await _assert_closed(
        _ws_url(
            ws_base_url,
            uuid4(),
            queue_date=today,
            token=access_token_for(receptionist.id, settings),
        ),
        4404,
    )

    doctor_token = access_token_for(doctor_one.user_id, settings)
    async with connect(
        base,
        additional_headers={"Authorization": f"Bearer {doctor_token}"},
        proxy=None,
    ) as websocket:
        initial = await _receive(websocket)
        assert initial == {
            "type": "queue_update",
            "doctor_id": str(doctor_one.id),
            "date": today.isoformat(),
            "current_token": None,
            "in_consultation": None,
            "waiting": [],
        }


async def test_websocket_no_update_on_failed_mutation_and_connection_stays_live(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor = await create_doctor(phone="9820451200")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    token = access_token_for(receptionist.id, settings)
    headers = auth_headers(token)
    today = clinic_today()
    patient = await create_user(
        "9820451225", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    appointment = await create_appointment(
        doctor.id, patient.id, token_number=1, appointment_date=today
    )
    base = f"/api/v1/doctors/{doctor.id}/queue"
    url = _ws_url(ws_base_url, doctor.id, queue_date=today, token=token)

    async with connect(url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert initial["waiting"] == []

        failed_call = await client.post(f"{base}/call-next", headers=headers)
        assert failed_call.status_code == 409
        assert failed_call.json()["error"]["code"] == "no_waiting_patients"
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(websocket.recv(), timeout=0.5)

        failed_complete = await client.post(f"{base}/{appointment.id}/complete", headers=headers)
        assert failed_complete.status_code == 409
        assert failed_complete.json()["error"]["code"] == "invalid_appointment_status"
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(websocket.recv(), timeout=0.5)
        assert await queue_events_for(doctor.id) == []

        check_in = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert check_in.status_code == 200, check_in.text
        update = await _receive(websocket)
        assert update["waiting"][0]["appointment_id"] == str(appointment.id)
        assert update["waiting"][0]["position"] == 1
        events = await queue_events_for(doctor.id)
        assert len(events) == 1
        assert events[0].event_type == QueueEventType.CHECKED_IN


async def test_websocket_date_filter_is_respected(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor = await create_doctor(phone="9820451200")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    token = access_token_for(receptionist.id, settings)
    headers = auth_headers(token)
    today = clinic_today()
    tomorrow = today + timedelta(days=1)
    patient = await create_user(
        "9820451225", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    today_appointment = await create_appointment(
        doctor.id, patient.id, token_number=1, appointment_date=today
    )
    tomorrow_appointment = await create_appointment(
        doctor.id, patient.id, token_number=1, appointment_date=tomorrow
    )
    base = f"/api/v1/doctors/{doctor.id}/queue"
    for appointment in (today_appointment, tomorrow_appointment):
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text

    tomorrow_url = _ws_url(ws_base_url, doctor.id, queue_date=tomorrow, token=token)
    async with connect(tomorrow_url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert initial["date"] == tomorrow.isoformat()
        assert [entry["appointment_id"] for entry in initial["waiting"]] == [
            str(tomorrow_appointment.id)
        ]

        call_tomorrow = await client.post(
            f"{base}/call-next", headers=headers, params={"date": tomorrow.isoformat()}
        )
        assert call_tomorrow.status_code == 200, call_tomorrow.text
        update = await _receive(websocket)
        assert update["date"] == tomorrow.isoformat()
        assert update["in_consultation"]["appointment_id"] == str(tomorrow_appointment.id)
        assert update["waiting"] == []
        async with SessionLocal() as session:
            today_row = await session.get(Appointment, today_appointment.id)
        assert today_row is not None
        assert today_row.status == AppointmentStatus.CHECKED_IN
        assert today_row.queue_position == 1


async def test_queue_websocket_payloads_never_include_symptom_text(
    client: AsyncClient, settings: Settings, ws_base_url: str
) -> None:
    doctor = await create_doctor(phone="9820451200")
    receptionist = await create_user("9820451210", role=UserRole.RECEPTIONIST)
    staff_token = access_token_for(receptionist.id, settings)
    headers = auth_headers(staff_token)
    today = clinic_today()
    patient = await create_user(
        "9820451225", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    secret_text = "websocket-secret-marker-9472 chest pain"
    appointment = await create_appointment(
        doctor.id,
        patient.id,
        token_number=1,
        appointment_date=today,
        symptom_text=secret_text,
    )
    base = f"/api/v1/doctors/{doctor.id}/queue"

    staff_url = _ws_url(ws_base_url, doctor.id, queue_date=today, token=staff_token)
    async with connect(staff_url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert secret_text not in json.dumps(initial)
        check_in = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert check_in.status_code == 200, check_in.text
        update = await _receive(websocket)
        assert secret_text not in json.dumps(update)
        assert update["waiting"][0]["appointment_id"] == str(appointment.id)

    patient_token = access_token_for(patient.id, settings)
    patient_url = _ws_url(ws_base_url, doctor.id, queue_date=today, token=patient_token)
    async with connect(patient_url, proxy=None) as websocket:
        initial = await _receive(websocket)
        assert secret_text not in json.dumps(initial)
        call_next = await client.post(f"{base}/call-next", headers=headers)
        assert call_next.status_code == 200, call_next.text
        update = await _receive(websocket)
        assert secret_text not in json.dumps(update)
        assert update["current_token"] == 1
