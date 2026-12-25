from uuid import uuid4

from httpx import AsyncClient

from app.core.config import Settings
from app.models.user import UserRole
from tests.helpers import access_token_for, auth_headers, create_doctor, create_user


async def _admin_headers(settings: Settings, phone: str = "9811100200") -> dict[str, str]:
    admin = await create_user(phone, role=UserRole.ADMIN, full_name="Admin User")
    return auth_headers(access_token_for(admin.id, settings))


async def test_admin_replaces_schedules_and_get_returns_sorted_entries(
    client: AsyncClient, settings: Settings
) -> None:
    admin_headers = await _admin_headers(settings)
    doctor = await create_doctor(phone="9820451200")
    base = f"/api/v1/doctors/{doctor.id}/schedules"

    replaced = await client.put(
        base,
        headers=admin_headers,
        json={
            "entries": [
                {
                    "day_of_week": 2,
                    "start_time": "10:00:00",
                    "end_time": "13:00:00",
                    "slot_duration_minutes": 30,
                },
                {
                    "day_of_week": 0,
                    "start_time": "09:00:00",
                    "end_time": "12:00:00",
                    "slot_duration_minutes": 30,
                },
            ]
        },
    )
    assert replaced.status_code == 200, replaced.text
    body = replaced.json()
    assert body["doctor_id"] == str(doctor.id)
    assert [entry["day_of_week"] for entry in body["entries"]] == [0, 2]
    assert body["entries"][0] == {
        "day_of_week": 0,
        "start_time": "09:00:00",
        "end_time": "12:00:00",
        "slot_duration_minutes": 30,
    }

    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    fetched = await client.get(base, headers=patient_headers)
    assert fetched.status_code == 200
    assert fetched.json() == body

    replaced_again = await client.put(
        base,
        headers=admin_headers,
        json={
            "entries": [
                {
                    "day_of_week": 4,
                    "start_time": "14:00:00",
                    "end_time": "17:00:00",
                    "slot_duration_minutes": 60,
                }
            ]
        },
    )
    assert replaced_again.status_code == 200, replaced_again.text
    assert [entry["day_of_week"] for entry in replaced_again.json()["entries"]] == [4]

    cleared = await client.put(base, headers=admin_headers, json={"entries": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["entries"] == []

    fetched_cleared = await client.get(base, headers=patient_headers)
    assert fetched_cleared.status_code == 200
    assert fetched_cleared.json()["entries"] == []


async def test_schedule_validation_and_missing_doctor(
    client: AsyncClient, settings: Settings
) -> None:
    admin_headers = await _admin_headers(settings, phone="9811100201")
    doctor = await create_doctor(phone="9820451200")
    base = f"/api/v1/doctors/{doctor.id}/schedules"

    invalid_payloads = [
        {
            "entries": [
                {
                    "day_of_week": 7,
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 30,
                }
            ]
        },
        {
            "entries": [
                {
                    "day_of_week": 0,
                    "start_time": "10:00:00",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 30,
                }
            ]
        },
        {
            "entries": [
                {
                    "day_of_week": 0,
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 25,
                }
            ]
        },
        {
            "entries": [
                {
                    "day_of_week": 0,
                    "start_time": "09:00:30",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 30,
                }
            ]
        },
        {
            "entries": [
                {
                    "day_of_week": 0,
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 4,
                }
            ]
        },
        {
            "entries": [
                {
                    "day_of_week": 1,
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "slot_duration_minutes": 30,
                },
                {
                    "day_of_week": 1,
                    "start_time": "11:00:00",
                    "end_time": "12:00:00",
                    "slot_duration_minutes": 30,
                },
            ]
        },
    ]
    for payload in invalid_payloads:
        response = await client.put(base, headers=admin_headers, json=payload)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"

    missing_id = uuid4()
    missing_get = await client.get(f"/api/v1/doctors/{missing_id}/schedules", headers=admin_headers)
    assert missing_get.status_code == 404
    assert missing_get.json()["error"]["code"] == "doctor_not_found"

    missing_put = await client.put(
        f"/api/v1/doctors/{missing_id}/schedules",
        headers=admin_headers,
        json={"entries": []},
    )
    assert missing_put.status_code == 404
    assert missing_put.json()["error"]["code"] == "doctor_not_found"
