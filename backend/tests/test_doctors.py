from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import SessionLocal
from app.models.user import User, UserRole
from tests.helpers import (
    DEFAULT_PASSWORD,
    access_token_for,
    auth_headers,
    create_user,
    login,
)


async def _admin_headers(settings: Settings, phone: str = "9811100100") -> dict[str, str]:
    admin = await create_user(phone, role=UserRole.ADMIN, full_name="Admin User")
    return auth_headers(access_token_for(admin.id, settings))


async def test_admin_creates_updates_lists_and_gets_doctors(
    client: AsyncClient, settings: Settings
) -> None:
    admin_headers = await _admin_headers(settings)

    created = await client.post(
        "/api/v1/doctors",
        headers=admin_headers,
        json={
            "phone": "+91 98204 51200",
            "password": "doctor-secret-123",
            "full_name": "  Dr. Asha   Rao ",
            "specialty": "  Cardiology  ",
        },
    )
    assert created.status_code == 201, created.text
    doctor = created.json()
    assert doctor["phone"] == "+919820451200"
    assert doctor["full_name"] == "Dr. Asha Rao"
    assert doctor["specialty"] == "Cardiology"
    assert doctor["is_active"] is True
    assert doctor["id"] != doctor["user_id"]

    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.phone == "+919820451200"))
        assert user is not None
        assert user.role == UserRole.DOCTOR
        assert user.full_name == "Dr. Asha Rao"

    doctor_login = await login(client, "9820451200", "doctor-secret-123")
    assert doctor_login.status_code == 200, doctor_login.text
    assert doctor_login.json()["user"]["role"] == "doctor"

    duplicate = await client.post(
        "/api/v1/doctors",
        headers=admin_headers,
        json={
            "phone": "9820451200",
            "password": "another-secret-123",
            "full_name": "Duplicate Doctor",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "phone_already_registered"

    updated = await client.patch(
        f"/api/v1/doctors/{doctor['id']}",
        headers=admin_headers,
        json={"full_name": "Dr. Asha Rao-Sharma", "specialty": None, "is_active": False},
    )
    assert updated.status_code == 200, updated.text
    updated_body = updated.json()
    assert updated_body["full_name"] == "Dr. Asha Rao-Sharma"
    assert updated_body["specialty"] is None
    assert updated_body["is_active"] is False

    patient = await create_user("9820451290", password=None, full_name="Pat Patient")
    patient_headers = auth_headers(access_token_for(patient.id, settings))

    listed = await client.get("/api/v1/doctors", headers=patient_headers)
    assert listed.status_code == 200
    assert [entry["id"] for entry in listed.json()] == [doctor["id"]]

    fetched = await client.get(f"/api/v1/doctors/{doctor['id']}", headers=patient_headers)
    assert fetched.status_code == 200
    assert fetched.json() == updated_body

    missing = await client.get(f"/api/v1/doctors/{uuid4()}", headers=patient_headers)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "doctor_not_found"


async def test_doctor_create_validates_input_and_conflicts_with_existing_accounts(
    client: AsyncClient, settings: Settings
) -> None:
    admin_headers = await _admin_headers(settings, phone="9811100101")
    await create_user("9820451290", password=None, full_name="Existing Patient")

    conflict = await client.post(
        "/api/v1/doctors",
        headers=admin_headers,
        json={
            "phone": "9820451290",
            "password": DEFAULT_PASSWORD,
            "full_name": "Conflicting Doctor",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "phone_already_registered"

    invalid_payloads = [
        {"phone": "12345", "password": DEFAULT_PASSWORD, "full_name": "Bad Phone"},
        {"phone": "9820451291", "password": "short", "full_name": "Short Password"},
        {"phone": "9820451292", "password": DEFAULT_PASSWORD, "full_name": "   "},
        {
            "phone": "9820451293",
            "password": DEFAULT_PASSWORD,
            "full_name": "Extra Field",
            "is_active": True,
        },
    ]
    for payload in invalid_payloads:
        response = await client.post("/api/v1/doctors", headers=admin_headers, json=payload)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"

    updated_missing = await client.patch(
        f"/api/v1/doctors/{uuid4()}", headers=admin_headers, json={"full_name": "Nobody"}
    )
    assert updated_missing.status_code == 404
    assert updated_missing.json()["error"]["code"] == "doctor_not_found"

    empty_update = await client.post(
        "/api/v1/doctors",
        headers=admin_headers,
        json={
            "phone": "9820451294",
            "password": DEFAULT_PASSWORD,
            "full_name": "Valid Doctor",
        },
    )
    assert empty_update.status_code == 201
    doctor_id = empty_update.json()["id"]

    no_fields = await client.patch(f"/api/v1/doctors/{doctor_id}", headers=admin_headers, json={})
    assert no_fields.status_code == 422
    assert no_fields.json()["error"]["code"] == "validation_error"
