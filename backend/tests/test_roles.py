from typing import Annotated

from fastapi import Depends
from httpx import AsyncClient

from app.api.deps import require_roles
from app.models.user import User, UserRole
from tests.helpers import auth_headers, create_user, login, register_patient


def add_role_routes(app) -> None:
    @app.get("/test/admin-only")
    async def admin_only(
        user: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
    ) -> dict[str, str]:
        return {"id": str(user.id)}

    @app.get("/test/staff-only")
    async def staff_only(
        user: Annotated[User, Depends(require_roles(UserRole.RECEPTIONIST, UserRole.DOCTOR))],
    ) -> dict[str, str]:
        return {"id": str(user.id)}


async def test_role_dependency_allows_and_denies(client: AsyncClient, app) -> None:
    add_role_routes(app)
    await create_user("admin@example.com", role=UserRole.ADMIN)
    await create_user("doctor@example.com", role=UserRole.DOCTOR)
    await create_user("reception@example.com", role=UserRole.RECEPTIONIST)
    patient = await register_patient(client, email="patient@example.com")
    assert patient.status_code == 201

    async def token_for(email: str) -> str:
        response = await login(client, email)
        assert response.status_code == 200
        return response.json()["access_token"]

    admin = auth_headers(await token_for("admin@example.com"))
    doctor = auth_headers(await token_for("doctor@example.com"))
    reception = auth_headers(await token_for("reception@example.com"))
    patient_headers = auth_headers(patient.json()["access_token"])

    unauthenticated = await client.get("/test/admin-only")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["error"]["code"] == "unauthorized"

    denied_admin = await client.get("/test/admin-only", headers=patient_headers)
    assert denied_admin.status_code == 403
    assert denied_admin.json()["error"]["code"] == "forbidden"

    denied_staff = await client.get("/test/staff-only", headers=patient_headers)
    assert denied_staff.status_code == 403

    doctor_admin = await client.get("/test/admin-only", headers=doctor)
    assert doctor_admin.status_code == 403

    assert (await client.get("/test/staff-only", headers=doctor)).status_code == 200
    assert (await client.get("/test/staff-only", headers=reception)).status_code == 200
    assert (await client.get("/test/admin-only", headers=admin)).status_code == 200
