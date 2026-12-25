import asyncio
from collections import Counter
from datetime import timedelta
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import SessionLocal
from app.core.timezone import clinic_today
from app.models.appointment import Appointment, AppointmentStatus
from app.models.queue_event import QueueEvent, QueueEventType
from app.models.user import UserRole
from tests.helpers import (
    access_token_for,
    auth_headers,
    create_appointment,
    create_doctor,
    create_user,
    queue_events_for,
)


def _waiting_ids(state: dict) -> list[str]:
    return [entry["appointment_id"] for entry in state["waiting"]]


def _event(events: list[QueueEvent], event_type: QueueEventType) -> QueueEvent:
    matching = [event for event in events if event.event_type == event_type]
    assert len(matching) == 1
    return matching[0]


async def test_queue_lifecycle_logs_events_and_updates_positions(
    client: AsyncClient, settings: Settings
) -> None:
    doctor = await create_doctor(email="doctor@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    queue_date = clinic_today()
    patients = [
        await create_user(
            f"patient{index}@example.com",
            password=None,
            role=UserRole.PATIENT,
            full_name=f"Patient {index}",
        )
        for index in range(1, 4)
    ]
    appointments = [
        await create_appointment(
            doctor.id,
            patient.id,
            token_number=index,
            appointment_date=queue_date,
        )
        for index, patient in enumerate(patients, start=1)
    ]
    appointment_ids = [str(appointment.id) for appointment in appointments]
    base = f"/api/v1/doctors/{doctor.id}/queue"

    initial = await client.get(base, headers=headers)
    assert initial.status_code == 200
    assert initial.json() == {
        "doctor_id": str(doctor.id),
        "date": queue_date.isoformat(),
        "current_token": None,
        "in_consultation": None,
        "waiting": [],
    }

    for index, appointment in enumerate(appointments, start=1):
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text
        state = response.json()
        assert _waiting_ids(state) == appointment_ids[:index]
        assert [entry["position"] for entry in state["waiting"]] == list(range(1, index + 1))
        assert state["current_token"] is None

    first_events = await queue_events_for(doctor.id, appointment_id=appointments[0].id)
    checked_in = _event(first_events, QueueEventType.CHECKED_IN)
    assert checked_in.from_status == AppointmentStatus.BOOKED
    assert checked_in.to_status == AppointmentStatus.CHECKED_IN
    assert checked_in.from_position is None
    assert checked_in.to_position == 1
    assert checked_in.actor_user_id == receptionist.id
    assert checked_in.queue_date == queue_date

    reorder = await client.put(
        f"{base}/order",
        headers=headers,
        json={
            "date": queue_date.isoformat(),
            "appointment_ids": [appointment_ids[2], appointment_ids[0], appointment_ids[1]],
        },
    )
    assert reorder.status_code == 200, reorder.text
    reordered_state = reorder.json()
    assert _waiting_ids(reordered_state) == [
        appointment_ids[2],
        appointment_ids[0],
        appointment_ids[1],
    ]
    assert [entry["position"] for entry in reordered_state["waiting"]] == [1, 2, 3]

    reorder_events: dict = {}
    for appointment in appointments:
        events = await queue_events_for(doctor.id, appointment_id=appointment.id)
        reorder_events[appointment.id] = _event(events, QueueEventType.REORDERED)
    assert (
        reorder_events[appointments[0].id].from_position,
        reorder_events[appointments[0].id].to_position,
    ) == (1, 2)
    assert (
        reorder_events[appointments[1].id].from_position,
        reorder_events[appointments[1].id].to_position,
    ) == (2, 3)
    assert (
        reorder_events[appointments[2].id].from_position,
        reorder_events[appointments[2].id].to_position,
    ) == (3, 1)

    called = await client.post(f"{base}/call-next", headers=headers)
    assert called.status_code == 200, called.text
    called_state = called.json()
    assert called_state["current_token"] == 3
    assert called_state["in_consultation"]["appointment_id"] == appointment_ids[2]
    assert _waiting_ids(called_state) == [appointment_ids[0], appointment_ids[1]]
    assert [entry["position"] for entry in called_state["waiting"]] == [1, 2]

    called_events = await queue_events_for(doctor.id, appointment_id=appointments[2].id)
    called_event = _event(called_events, QueueEventType.CALLED)
    assert called_event.from_status == AppointmentStatus.CHECKED_IN
    assert called_event.to_status == AppointmentStatus.IN_CONSULTATION
    assert called_event.from_position == 1
    assert called_event.to_position is None

    skipped = await client.post(f"{base}/{appointments[2].id}/skip", headers=headers)
    assert skipped.status_code == 200, skipped.text
    skipped_state = skipped.json()
    assert skipped_state["current_token"] is None
    assert skipped_state["in_consultation"] is None
    assert _waiting_ids(skipped_state) == appointment_ids
    assert [entry["position"] for entry in skipped_state["waiting"]] == [1, 2, 3]

    skipped_events = await queue_events_for(doctor.id, appointment_id=appointments[2].id)
    skipped_event = _event(skipped_events, QueueEventType.SKIPPED)
    assert skipped_event.from_status == AppointmentStatus.IN_CONSULTATION
    assert skipped_event.to_status == AppointmentStatus.CHECKED_IN
    assert skipped_event.from_position is None
    assert skipped_event.to_position == 3

    second_call = await client.post(f"{base}/call-next", headers=headers)
    assert second_call.status_code == 200, second_call.text
    second_state = second_call.json()
    assert second_state["current_token"] == 1
    assert second_state["in_consultation"]["appointment_id"] == appointment_ids[0]
    assert _waiting_ids(second_state) == [appointment_ids[1], appointment_ids[2]]
    assert [entry["position"] for entry in second_state["waiting"]] == [1, 2]

    completed = await client.post(f"{base}/{appointments[0].id}/complete", headers=headers)
    assert completed.status_code == 200, completed.text
    completed_state = completed.json()
    assert completed_state["current_token"] is None
    assert completed_state["in_consultation"] is None
    assert _waiting_ids(completed_state) == [appointment_ids[1], appointment_ids[2]]

    no_show = await client.post(f"{base}/{appointments[1].id}/no-show", headers=headers)
    assert no_show.status_code == 200, no_show.text
    final_state = no_show.json()
    assert final_state["current_token"] is None
    assert final_state["in_consultation"] is None
    assert _waiting_ids(final_state) == [appointment_ids[2]]
    assert final_state["waiting"][0]["position"] == 1

    async with SessionLocal() as session:
        rows = {
            row.id: row
            for row in (
                await session.scalars(select(Appointment).where(Appointment.doctor_id == doctor.id))
            ).all()
        }
    assert rows[appointments[0].id].status == AppointmentStatus.COMPLETED
    assert rows[appointments[0].id].queue_position is None
    assert rows[appointments[1].id].status == AppointmentStatus.NO_SHOW
    assert rows[appointments[1].id].queue_position is None
    assert rows[appointments[2].id].status == AppointmentStatus.CHECKED_IN
    assert rows[appointments[2].id].queue_position == 1

    all_events = await queue_events_for(doctor.id)
    assert len(all_events) == 11
    event_counts = Counter((event.appointment_id, event.event_type) for event in all_events)
    assert event_counts[appointments[0].id, QueueEventType.CHECKED_IN] == 1
    assert event_counts[appointments[0].id, QueueEventType.REORDERED] == 1
    assert event_counts[appointments[0].id, QueueEventType.CALLED] == 1
    assert event_counts[appointments[0].id, QueueEventType.COMPLETED] == 1
    assert event_counts[appointments[1].id, QueueEventType.CHECKED_IN] == 1
    assert event_counts[appointments[1].id, QueueEventType.REORDERED] == 1
    assert event_counts[appointments[1].id, QueueEventType.NO_SHOW] == 1
    assert event_counts[appointments[2].id, QueueEventType.CHECKED_IN] == 1
    assert event_counts[appointments[2].id, QueueEventType.REORDERED] == 1
    assert event_counts[appointments[2].id, QueueEventType.CALLED] == 1
    assert event_counts[appointments[2].id, QueueEventType.SKIPPED] == 1


async def test_queue_is_scoped_by_doctor_and_date(client: AsyncClient, settings: Settings) -> None:
    doctor_one = await create_doctor(email="doctor1@example.com")
    doctor_two = await create_doctor(email="doctor2@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    patient_one = await create_user(
        "patient1@example.com", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    patient_two = await create_user(
        "patient2@example.com", password=None, role=UserRole.PATIENT, full_name="Patient Two"
    )
    today = clinic_today()
    tomorrow = today + timedelta(days=1)
    doctor_one_today = await create_appointment(
        doctor_one.id, patient_one.id, token_number=1, appointment_date=today
    )
    doctor_one_tomorrow = await create_appointment(
        doctor_one.id, patient_one.id, token_number=1, appointment_date=tomorrow
    )
    doctor_two_today = await create_appointment(
        doctor_two.id, patient_two.id, token_number=1, appointment_date=today
    )

    for appointment, doctor_id in (
        (doctor_one_today, doctor_one.id),
        (doctor_one_tomorrow, doctor_one.id),
        (doctor_two_today, doctor_two.id),
    ):
        response = await client.post(
            f"/api/v1/doctors/{doctor_id}/queue/{appointment.id}/check-in",
            headers=headers,
        )
        assert response.status_code == 200, response.text

    base_one = f"/api/v1/doctors/{doctor_one.id}/queue"
    base_two = f"/api/v1/doctors/{doctor_two.id}/queue"

    today_response = await client.get(base_one, headers=headers, params={"date": today.isoformat()})
    assert today_response.status_code == 200
    assert _waiting_ids(today_response.json()) == [str(doctor_one_today.id)]
    assert today_response.json()["date"] == today.isoformat()

    tomorrow_response = await client.get(
        base_one, headers=headers, params={"date": tomorrow.isoformat()}
    )
    assert tomorrow_response.status_code == 200
    assert _waiting_ids(tomorrow_response.json()) == [str(doctor_one_tomorrow.id)]
    assert tomorrow_response.json()["date"] == tomorrow.isoformat()

    default_response = await client.get(base_one, headers=headers)
    assert default_response.status_code == 200
    assert default_response.json()["date"] == today.isoformat()
    assert _waiting_ids(default_response.json()) == [str(doctor_one_today.id)]

    other_doctor_response = await client.get(base_two, headers=headers)
    assert other_doctor_response.status_code == 200
    assert _waiting_ids(other_doctor_response.json()) == [str(doctor_two_today.id)]

    call_tomorrow = await client.post(
        f"{base_one}/call-next", headers=headers, params={"date": tomorrow.isoformat()}
    )
    assert call_tomorrow.status_code == 200, call_tomorrow.text
    assert call_tomorrow.json()["in_consultation"]["appointment_id"] == str(doctor_one_tomorrow.id)

    today_after = await client.get(base_one, headers=headers, params={"date": today.isoformat()})
    assert today_after.status_code == 200
    assert today_after.json()["in_consultation"] is None
    assert _waiting_ids(today_after.json()) == [str(doctor_one_today.id)]
    assert today_after.json()["waiting"][0]["position"] == 1

    other_doctor_after = await client.get(base_two, headers=headers)
    assert other_doctor_after.status_code == 200
    assert other_doctor_after.json()["in_consultation"] is None
    assert _waiting_ids(other_doctor_after.json()) == [str(doctor_two_today.id)]


async def test_reorder_requires_exact_waiting_set_and_logs_only_changes(
    client: AsyncClient, settings: Settings
) -> None:
    doctor = await create_doctor(email="doctor@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    today = clinic_today()
    patients = [
        await create_user(
            f"patient{index}@example.com",
            password=None,
            role=UserRole.PATIENT,
            full_name=f"Patient {index}",
        )
        for index in range(1, 5)
    ]
    appointments = [
        await create_appointment(doctor.id, patient.id, token_number=index, appointment_date=today)
        for index, patient in enumerate(patients, start=1)
    ]
    base = f"/api/v1/doctors/{doctor.id}/queue"
    waiting = appointments[:3]
    booked = appointments[3]

    for appointment in waiting:
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text

    same_order = await client.put(
        f"{base}/order",
        headers=headers,
        json={"appointment_ids": [str(item.id) for item in waiting]},
    )
    assert same_order.status_code == 200, same_order.text
    assert _waiting_ids(same_order.json()) == [str(item.id) for item in waiting]
    assert all(
        event.event_type != QueueEventType.REORDERED for event in await queue_events_for(doctor.id)
    )

    duplicate = await client.put(
        f"{base}/order",
        headers=headers,
        json={
            "date": today.isoformat(),
            "appointment_ids": [str(waiting[0].id), str(waiting[0].id), str(waiting[2].id)],
        },
    )
    assert duplicate.status_code == 422
    assert duplicate.json()["error"]["code"] == "validation_error"

    invalid_sets = [
        [str(waiting[0].id), str(waiting[1].id)],
        [str(waiting[0].id), str(waiting[1].id), str(booked.id)],
        [str(waiting[0].id), str(waiting[1].id), str(uuid4())],
    ]
    for appointment_ids in invalid_sets:
        response = await client.put(
            f"{base}/order",
            headers=headers,
            json={"date": today.isoformat(), "appointment_ids": appointment_ids},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_reorder"
    assert all(
        event.event_type != QueueEventType.REORDERED for event in await queue_events_for(doctor.id)
    )

    changed_order = [str(waiting[2].id), str(waiting[0].id), str(waiting[1].id)]
    reordered = await client.put(
        f"{base}/order",
        headers=headers,
        json={"date": today.isoformat(), "appointment_ids": changed_order},
    )
    assert reordered.status_code == 200, reordered.text
    state = reordered.json()
    assert _waiting_ids(state) == changed_order
    assert [entry["position"] for entry in state["waiting"]] == [1, 2, 3]

    expected_positions = {
        waiting[0].id: (1, 2),
        waiting[1].id: (2, 3),
        waiting[2].id: (3, 1),
    }
    for appointment in waiting:
        events = await queue_events_for(doctor.id, appointment_id=appointment.id)
        event = _event(events, QueueEventType.REORDERED)
        assert (event.from_position, event.to_position) == expected_positions[appointment.id]
        assert event.from_status == AppointmentStatus.CHECKED_IN
        assert event.to_status == AppointmentStatus.CHECKED_IN
        assert event.actor_user_id == receptionist.id
        assert event.queue_date == today

    repeat = await client.put(
        f"{base}/order",
        headers=headers,
        json={"date": today.isoformat(), "appointment_ids": changed_order},
    )
    assert repeat.status_code == 200, repeat.text
    for appointment in waiting:
        events = await queue_events_for(doctor.id, appointment_id=appointment.id)
        assert len([event for event in events if event.event_type == QueueEventType.REORDERED]) == 1

    called = await client.post(f"{base}/call-next", headers=headers)
    assert called.status_code == 200, called.text
    assert called.json()["in_consultation"]["appointment_id"] == str(waiting[2].id)

    stale_order = await client.put(
        f"{base}/order",
        headers=headers,
        json={"date": today.isoformat(), "appointment_ids": changed_order},
    )
    assert stale_order.status_code == 422
    assert stale_order.json()["error"]["code"] == "invalid_reorder"
    after = await client.get(base, headers=headers)
    assert _waiting_ids(after.json()) == [str(waiting[0].id), str(waiting[1].id)]


async def test_skip_checked_in_moves_to_end_and_no_show_works_from_booked(
    client: AsyncClient, settings: Settings
) -> None:
    doctor = await create_doctor(email="doctor@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    today = clinic_today()
    patients = [
        await create_user(
            f"patient{index}@example.com",
            password=None,
            role=UserRole.PATIENT,
            full_name=f"Patient {index}",
        )
        for index in range(1, 5)
    ]
    appointments = [
        await create_appointment(doctor.id, patient.id, token_number=index, appointment_date=today)
        for index, patient in enumerate(patients, start=1)
    ]
    base = f"/api/v1/doctors/{doctor.id}/queue"
    waiting_appointments = appointments[:3]
    booked = appointments[3]
    for appointment in waiting_appointments:
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text

    skip_second = await client.post(f"{base}/{waiting_appointments[1].id}/skip", headers=headers)
    assert skip_second.status_code == 200, skip_second.text
    after_second = skip_second.json()
    assert _waiting_ids(after_second) == [
        str(waiting_appointments[0].id),
        str(waiting_appointments[2].id),
        str(waiting_appointments[1].id),
    ]
    assert [entry["position"] for entry in after_second["waiting"]] == [1, 2, 3]
    skip_events = await queue_events_for(doctor.id, appointment_id=waiting_appointments[1].id)
    skip_event = _event(skip_events, QueueEventType.SKIPPED)
    assert skip_event.from_status == AppointmentStatus.CHECKED_IN
    assert skip_event.to_status == AppointmentStatus.CHECKED_IN
    assert (skip_event.from_position, skip_event.to_position) == (2, 3)

    skip_first = await client.post(f"{base}/{waiting_appointments[0].id}/skip", headers=headers)
    assert skip_first.status_code == 200, skip_first.text
    after_first = skip_first.json()
    assert _waiting_ids(after_first) == [
        str(waiting_appointments[2].id),
        str(waiting_appointments[1].id),
        str(waiting_appointments[0].id),
    ]
    assert [entry["position"] for entry in after_first["waiting"]] == [1, 2, 3]
    first_skip_events = await queue_events_for(doctor.id, appointment_id=waiting_appointments[0].id)
    first_skip = _event(first_skip_events, QueueEventType.SKIPPED)
    assert (first_skip.from_position, first_skip.to_position) == (1, 3)

    no_show = await client.post(f"{base}/{booked.id}/no-show", headers=headers)
    assert no_show.status_code == 200, no_show.text
    assert _waiting_ids(no_show.json()) == [
        str(waiting_appointments[2].id),
        str(waiting_appointments[1].id),
        str(waiting_appointments[0].id),
    ]
    assert no_show.json()["in_consultation"] is None
    no_show_events = await queue_events_for(doctor.id, appointment_id=booked.id)
    assert len(no_show_events) == 1
    no_show_event = no_show_events[0]
    assert no_show_event.event_type == QueueEventType.NO_SHOW
    assert no_show_event.from_status == AppointmentStatus.BOOKED
    assert no_show_event.to_status == AppointmentStatus.NO_SHOW
    assert no_show_event.from_position is None
    assert no_show_event.to_position is None
    async with SessionLocal() as session:
        stored = await session.get(Appointment, booked.id)
        assert stored is not None
        assert stored.status == AppointmentStatus.NO_SHOW
        assert stored.queue_position is None


async def test_queue_rejects_invalid_transitions_without_logging(
    client: AsyncClient, settings: Settings
) -> None:
    doctor = await create_doctor(email="doctor@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    today = clinic_today()
    patient = await create_user(
        "patient@example.com", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    booked = await create_appointment(doctor.id, patient.id, token_number=1, appointment_date=today)
    cancelled = await create_appointment(
        doctor.id,
        patient.id,
        token_number=2,
        appointment_date=today,
        status=AppointmentStatus.CANCELLED,
    )
    base = f"/api/v1/doctors/{doctor.id}/queue"

    complete_booked = await client.post(f"{base}/{booked.id}/complete", headers=headers)
    assert complete_booked.status_code == 409
    assert complete_booked.json()["error"]["code"] == "invalid_appointment_status"
    assert complete_booked.json()["error"]["details"] == {
        "from_status": "booked",
        "to_status": "completed",
    }

    skip_booked = await client.post(f"{base}/{booked.id}/skip", headers=headers)
    assert skip_booked.status_code == 409
    assert skip_booked.json()["error"]["code"] == "invalid_appointment_status"

    empty_call = await client.post(f"{base}/call-next", headers=headers)
    assert empty_call.status_code == 409
    assert empty_call.json()["error"]["code"] == "no_waiting_patients"

    cancelled_check_in = await client.post(f"{base}/{cancelled.id}/check-in", headers=headers)
    assert cancelled_check_in.status_code == 409
    assert cancelled_check_in.json()["error"]["code"] == "invalid_appointment_status"

    cancelled_no_show = await client.post(f"{base}/{cancelled.id}/no-show", headers=headers)
    assert cancelled_no_show.status_code == 409
    assert cancelled_no_show.json()["error"]["code"] == "invalid_appointment_status"

    assert await queue_events_for(doctor.id) == []

    checked_in = await client.post(f"{base}/{booked.id}/check-in", headers=headers)
    assert checked_in.status_code == 200, checked_in.text

    duplicate_check_in = await client.post(f"{base}/{booked.id}/check-in", headers=headers)
    assert duplicate_check_in.status_code == 409
    assert duplicate_check_in.json()["error"]["code"] == "invalid_appointment_status"

    active = await client.post(f"{base}/call-next", headers=headers)
    assert active.status_code == 200, active.text

    second_call = await client.post(f"{base}/call-next", headers=headers)
    assert second_call.status_code == 409
    assert second_call.json()["error"]["code"] == "consultation_already_active"

    active_no_show = await client.post(f"{base}/{booked.id}/no-show", headers=headers)
    assert active_no_show.status_code == 409
    assert active_no_show.json()["error"]["code"] == "invalid_appointment_status"

    completed = await client.post(f"{base}/{booked.id}/complete", headers=headers)
    assert completed.status_code == 200, completed.text

    for action in ("check-in", "complete", "skip", "no-show"):
        response = await client.post(f"{base}/{booked.id}/{action}", headers=headers)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "invalid_appointment_status"

    empty_again = await client.post(f"{base}/call-next", headers=headers)
    assert empty_again.status_code == 409
    assert empty_again.json()["error"]["code"] == "no_waiting_patients"

    events = await queue_events_for(doctor.id)
    assert Counter(event.event_type for event in events) == Counter(
        [
            QueueEventType.CHECKED_IN,
            QueueEventType.CALLED,
            QueueEventType.COMPLETED,
        ]
    )


async def test_queue_permissions_enforced(client: AsyncClient, settings: Settings) -> None:
    doctor_one = await create_doctor(email="doctor1@example.com", full_name="Doctor One")
    doctor_two = await create_doctor(email="doctor2@example.com", full_name="Doctor Two")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    admin = await create_user("admin@example.com", role=UserRole.ADMIN)
    patient = await create_user(
        "patient@example.com", password=None, role=UserRole.PATIENT, full_name="Patient One"
    )
    today = clinic_today()
    appointment_one = await create_appointment(
        doctor_one.id, patient.id, token_number=1, appointment_date=today
    )
    appointment_two = await create_appointment(
        doctor_two.id, patient.id, token_number=1, appointment_date=today
    )
    doctor_one_headers = auth_headers(access_token_for(doctor_one.user_id, settings))
    doctor_two_headers = auth_headers(access_token_for(doctor_two.user_id, settings))
    reception_headers = auth_headers(access_token_for(receptionist.id, settings))
    admin_headers = auth_headers(access_token_for(admin.id, settings))
    patient_headers = auth_headers(access_token_for(patient.id, settings))
    base_one = f"/api/v1/doctors/{doctor_one.id}/queue"
    base_two = f"/api/v1/doctors/{doctor_two.id}/queue"

    assert (await client.get(base_one)).status_code == 401
    assert (
        await client.get(base_one, headers=auth_headers("not-a-valid-token"))
    ).status_code == 401

    patient_get = await client.get(base_one, headers=patient_headers)
    assert patient_get.status_code == 403
    assert patient_get.json()["error"]["code"] == "forbidden"
    patient_call = await client.post(f"{base_one}/call-next", headers=patient_headers)
    assert patient_call.status_code == 403
    patient_check_in = await client.post(
        f"{base_one}/{appointment_one.id}/check-in", headers=patient_headers
    )
    assert patient_check_in.status_code == 403
    assert patient_check_in.json()["error"]["code"] == "forbidden"
    assert await queue_events_for(doctor_one.id) == []

    doctor_two_get = await client.get(base_one, headers=doctor_two_headers)
    assert doctor_two_get.status_code == 403
    assert doctor_two_get.json()["error"]["code"] == "forbidden"
    doctor_two_call = await client.post(f"{base_one}/call-next", headers=doctor_two_headers)
    assert doctor_two_call.status_code == 403
    doctor_two_check_in = await client.post(
        f"{base_one}/{appointment_one.id}/check-in", headers=doctor_two_headers
    )
    assert doctor_two_check_in.status_code == 403

    doctor_one_get = await client.get(base_one, headers=doctor_one_headers)
    assert doctor_one_get.status_code == 200
    doctor_one_other_appointment = await client.post(
        f"{base_one}/{appointment_two.id}/check-in", headers=doctor_one_headers
    )
    assert doctor_one_other_appointment.status_code == 404
    assert doctor_one_other_appointment.json()["error"]["code"] == "appointment_not_found"

    own_check_in = await client.post(
        f"{base_one}/{appointment_one.id}/check-in", headers=doctor_one_headers
    )
    assert own_check_in.status_code == 200, own_check_in.text
    own_call = await client.post(f"{base_one}/call-next", headers=doctor_one_headers)
    assert own_call.status_code == 200, own_call.text
    own_complete = await client.post(
        f"{base_one}/{appointment_one.id}/complete", headers=doctor_one_headers
    )
    assert own_complete.status_code == 200, own_complete.text

    reception_get = await client.get(base_one, headers=reception_headers)
    assert reception_get.status_code == 200
    admin_check_in = await client.post(
        f"{base_two}/{appointment_two.id}/check-in", headers=admin_headers
    )
    assert admin_check_in.status_code == 200, admin_check_in.text
    reception_call = await client.post(f"{base_two}/call-next", headers=reception_headers)
    assert reception_call.status_code == 200, reception_call.text
    admin_complete = await client.post(
        f"{base_two}/{appointment_two.id}/complete", headers=admin_headers
    )
    assert admin_complete.status_code == 200, admin_complete.text

    unknown_doctor = await client.get(f"/api/v1/doctors/{uuid4()}/queue", headers=reception_headers)
    assert unknown_doctor.status_code == 404
    assert unknown_doctor.json()["error"]["code"] == "doctor_not_found"


async def test_concurrent_call_next_allows_only_one_consultation(
    client: AsyncClient, settings: Settings
) -> None:
    doctor = await create_doctor(email="doctor@example.com")
    receptionist = await create_user("receptionist@example.com", role=UserRole.RECEPTIONIST)
    headers = auth_headers(access_token_for(receptionist.id, settings))
    today = clinic_today()
    patients = [
        await create_user(
            f"patient{index}@example.com",
            password=None,
            role=UserRole.PATIENT,
            full_name=f"Patient {index}",
        )
        for index in range(1, 3)
    ]
    appointments = [
        await create_appointment(doctor.id, patient.id, token_number=index, appointment_date=today)
        for index, patient in enumerate(patients, start=1)
    ]
    base = f"/api/v1/doctors/{doctor.id}/queue"
    for appointment in appointments:
        response = await client.post(f"{base}/{appointment.id}/check-in", headers=headers)
        assert response.status_code == 200, response.text

    responses = await asyncio.gather(
        client.post(f"{base}/call-next", headers=headers),
        client.post(f"{base}/call-next", headers=headers),
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "consultation_already_active"
    success = next(response for response in responses if response.status_code == 200).json()

    async with SessionLocal() as session:
        rows = list(
            (
                await session.scalars(select(Appointment).where(Appointment.doctor_id == doctor.id))
            ).all()
        )
    in_consultation = [row for row in rows if row.status == AppointmentStatus.IN_CONSULTATION]
    waiting = sorted(
        (row for row in rows if row.status == AppointmentStatus.CHECKED_IN),
        key=lambda row: row.queue_position or 0,
    )
    assert len(in_consultation) == 1
    assert in_consultation[0].queue_position is None
    assert len(waiting) == 1
    assert waiting[0].queue_position == 1
    assert success["current_token"] == in_consultation[0].token_number
    assert success["in_consultation"]["appointment_id"] == str(in_consultation[0].id)
    assert _waiting_ids(success) == [str(waiting[0].id)]
    assert success["waiting"][0]["position"] == 1

    events = await queue_events_for(doctor.id)
    called_events = [event for event in events if event.event_type == QueueEventType.CALLED]
    assert len(called_events) == 1
    assert called_events[0].appointment_id == in_consultation[0].id
