from datetime import timedelta

from httpx import AsyncClient

from app.core.config import Settings
from app.core.timezone import clinic_today
from app.models.user import UserRole
from tests.helpers import access_token_for, auth_headers, create_user


async def _admin_headers(settings: Settings, phone: str = "9811100300") -> dict[str, str]:
    admin = await create_user(phone, role=UserRole.ADMIN, full_name="Admin User")
    return auth_headers(access_token_for(admin.id, settings))


async def test_admin_creates_lists_and_deletes_holidays(
    client: AsyncClient, settings: Settings
) -> None:
    admin_headers = await _admin_headers(settings)
    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    first_date = clinic_today() + timedelta(days=10)
    second_date = clinic_today() + timedelta(days=5)

    second = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": second_date.isoformat(), "name": "  Founders   Day "},
    )
    assert second.status_code == 201, second.text
    assert second.json()["date"] == second_date.isoformat()
    assert second.json()["name"] == "Founders Day"

    first = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": first_date.isoformat(), "name": "Festival"},
    )
    assert first.status_code == 201, first.text

    duplicate = await client.post(
        "/api/v1/holidays",
        headers=admin_headers,
        json={"date": second_date.isoformat(), "name": "Duplicate"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "holiday_already_exists"

    listed = await client.get("/api/v1/holidays", headers=patient_headers)
    assert listed.status_code == 200
    assert [holiday["date"] for holiday in listed.json()] == [
        second_date.isoformat(),
        first_date.isoformat(),
    ]

    deleted = await client.delete(
        f"/api/v1/holidays/{second_date.isoformat()}", headers=admin_headers
    )
    assert deleted.status_code == 204
    assert deleted.content == b""

    listed_after = await client.get("/api/v1/holidays", headers=patient_headers)
    assert listed_after.status_code == 200
    assert [holiday["date"] for holiday in listed_after.json()] == [first_date.isoformat()]

    missing_date = (clinic_today() + timedelta(days=30)).isoformat()
    missing = await client.delete(f"/api/v1/holidays/{missing_date}", headers=admin_headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "holiday_not_found"


async def test_holiday_validation(client: AsyncClient, settings: Settings) -> None:
    admin_headers = await _admin_headers(settings, phone="9811100301")
    holiday_date = (clinic_today() + timedelta(days=12)).isoformat()

    for payload in (
        {"date": holiday_date, "name": "   "},
        {"date": "not-a-date", "name": "Holiday"},
        {"date": holiday_date, "name": "Holiday", "extra": True},
    ):
        response = await client.post("/api/v1/holidays", headers=admin_headers, json=payload)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"
