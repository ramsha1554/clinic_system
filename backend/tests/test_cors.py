from httpx import AsyncClient


async def test_cors_allows_only_configured_origins(client: AsyncClient) -> None:
    allowed = await client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    disallowed = await client.get("/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in disallowed.headers

    preflight = await client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"

    bad_preflight = await client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert bad_preflight.status_code == 400
    assert "access-control-allow-origin" not in bad_preflight.headers

    not_found = await client.get("/nope", headers={"Origin": "http://localhost:3000"})
    assert not_found.status_code == 404
    assert not_found.headers.get("access-control-allow-origin") == "http://localhost:3000"
