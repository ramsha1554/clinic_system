from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

from app.core.database import get_db


async def test_health_endpoint(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_endpoint_hits_database(client: AsyncClient) -> None:
    response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


async def test_ready_returns_503_when_database_unavailable(app) -> None:
    class BrokenSession:
        async def execute(self, _statement):
            raise OperationalError("SELECT 1", {}, Exception("db down"))

    async def broken_db():
        yield BrokenSession()

    app.dependency_overrides[get_db] = broken_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/ready")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "not_ready"
    assert error["request_id"] == response.headers["x-request-id"]
    assert response.headers["retry-after"] == "5"
