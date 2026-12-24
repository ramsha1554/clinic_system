# Clinic Appointment and Live Queue System

One patient mobile app, one staff web app, one backend. Single clinic, English only.

This repository currently contains **Week 1: Foundation** in `backend/`. Mobile and web apps come later.

## Stack

FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL 16 + pgvector, Docker Compose.

## Run with Docker

1. `cp .env.example .env` and replace the placeholder secrets (`SECRET_KEY`, `POSTGRES_PASSWORD`, `SEED_PASSWORD`). Keep `POSTGRES_PASSWORD` URL-safe.
2. `docker compose up --build`
   - API: `http://localhost:8000`
   - Liveness: `GET /health`, readiness (database check): `GET /ready`
   - Alembic migrations run automatically before the API starts.
3. Create made-up staff accounts (receptionist, doctor, admin):

   ```bash
   docker compose exec api python -m scripts.seed
   ```

   Public registration only ever creates patients.

## API

Base path: `/api/v1`

| Method | Path            | Auth                          | Notes                                                |
| ------ | --------------- | ----------------------------- | ---------------------------------------------------- |
| POST   | `/auth/register`| none                          | Creates a patient and returns a token pair           |
| POST   | `/auth/login`   | none                          | Rate-limited; returns a token pair                   |
| POST   | `/auth/refresh` | refresh token in JSON body    | Rotates the refresh token                            |
| POST   | `/auth/logout`  | Bearer access + refresh token | Revokes the refresh token family                     |
| GET    | `/auth/me`      | Bearer access token           | Current user                                         |

`GET /health` and `GET /ready` live outside `/api/v1`.

Every error uses one shape:

```json
{
  "error": {
    "code": "invalid_credentials",
    "message": "Invalid email or password",
    "details": null,
    "request_id": "..."
  }
}
```

## Security notes

- Argon2id password hashes.
- Short-lived HS256 JWT access tokens (default 15 minutes).
- Opaque refresh tokens stored only as SHA-256 hashes; rotation with reuse detection revokes the whole token family.
- Logout revokes the refresh family. Already-issued access tokens expire within their short lifetime.
- Reusable role checks: `require_roles(...)` in `app/api/deps.py`.
- Login rate limiting is in memory per process, keyed by client IP + email. Move it to a shared store before running multiple workers.
- CORS uses the explicit `CORS_ORIGINS` allow-list (no wildcards).
- Structured JSON logs include a request ID (`X-Request-ID`); passwords, tokens, emails and request bodies are never logged.
- Config comes from environment variables and fails at startup if required values are missing or invalid.

## Local development

Requirements: Python 3.12+ and PostgreSQL 16 with pgvector (or the compose `db` service).

```bash
cp .env.example .env
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

The backend reads `.env` from the repository root when run locally.

### Tests

Tests run against a real PostgreSQL database selected by `TEST_DATABASE_URL` (default `postgresql+asyncpg://clinic:clinic@localhost:5432/clinic_test`). They truncate `users` and `refresh_tokens` between tests, so never point `TEST_DATABASE_URL` at data you care about.

```bash
docker compose up -d db
docker compose exec db createdb -U clinic clinic_test

cd backend
# Point TEST_DATABASE_URL at the test database, for example:
# postgresql+asyncpg://clinic:<POSTGRES_PASSWORD>@localhost:5432/clinic_test
export TEST_DATABASE_URL=...
alembic upgrade head
pytest -q
```

Lint and format:

```bash
ruff check .
ruff format --check .
```

GitHub Actions runs Ruff and the tests against `pgvector/pgvector:pg16` on every push and pull request.

## Layout

```
backend/
  app/
    api/        routes and dependencies
    core/       config, database, security, errors, logging, rate limiting
    models/     SQLAlchemy models
    schemas/    Pydantic request/response models
    services/   business rules
  alembic/      migrations
  scripts/      seed script
  tests/        pytest suite
docker-compose.yml
```
