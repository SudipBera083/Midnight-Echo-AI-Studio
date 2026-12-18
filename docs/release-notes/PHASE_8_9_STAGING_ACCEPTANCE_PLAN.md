# Phase 8.9 — Isolated Zero-Cost Local Staging Acceptance Plan

**Repository**: `https://github.com/SudipBera083/Midnight-Echo-AI-Studio.git`
**Branch**: `feature/phase-7-integration`
**Latest Published Phase 8 Commit**: `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4`
**Target Mode**: Isolated Local Docker Desktop Staging (`midnight-echo-staging`, loopback-only, non-billable)

---

## 1. Prerequisites & Isolation Guarantees
- **Host / Runtime**: Windows host with Docker Desktop (`4.99.0`), Docker Engine (`29.9.3`), Docker Compose (`v5.7.0`).
- **Host Resource Budget**: ~`7.65 GB` total RAM (~`1.03 GB` free physical RAM at audit). Staging uses conservative limits (`--workers 1`, `--concurrency=1 --prefetch-multiplier=1`).
- **Volume Isolation**:
  - Staging creates three dedicated volumes:
    - `midnight_echo_staging_postgres_data`
    - `midnight_echo_staging_redis_data`
    - `midnight_echo_staging_media_data`
  - Existing development volumes (`codebase_postgres_data`, `codebase_redis_data`, `codebase_media_data`) are **never** referenced, modified, or deleted.
- **Safety Guardrails**:
  - `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false`
  - `YOUTUBE_API_KEY=""`, `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE=""`
  - Never run `docker compose down -v`, `docker volume prune`, or `docker system prune`.

---

## 2. Architecture & Service Topology (`docker-compose.staging.yml`)
```text
[Local Operator Browser / curl]
        │ HTTP (127.0.0.1:8080 only)
        ▼
[frontend (nginx:1.27-alpine + frontend/nginx.staging.conf)]
  ├── /        ──▶ Static SPA (/usr/share/nginx/html)
  ├── /media/  ──▶ midnight_echo_staging_media_data:/app/media:ro
  └── /api/    ──▶ proxy_pass http://web:8000/api/ (X-Forwarded-Proto: $scheme)
                       │
                       ▼
                 [web (Gunicorn, 1 worker, 127.0.0.1:8000:8000)]
                       │
        ┌──────────────┼──────────────┐
        ▼              ▼              ▼
[db: postgres:16]  [redis:7]    [worker (Celery, concurrency=1, prefetch=1)]
(staging_postgres) (staging_redis) [beat (Celery Beat, 1 service instance)]
```

- **No fixed `container_name` values**: Compose automatically namespaces containers under `midnight-echo-staging-*`.
- **Port Bindings**:
  - `frontend`: `127.0.0.1:8080:80`
  - `web`: `127.0.0.1:8000:8000`
  - `db` (`5432`) & `redis` (`6379`): internal Compose network only (no host ports).

---

## 3. Staging Environment Setup (`.env.staging.example` → `.env.staging`)
1. Copy `.env.staging.example` to `.env.staging` (`.env.staging` is gitignored via `.env.*`).
2. Replace placeholders with staging-only values (never commit `.env.staging`):
   - `DJANGO_SECRET_KEY`: unique random secret `>= 50` characters.
   - `POSTGRES_PASSWORD`: strong staging-only **URL-safe alphanumeric** password (`A-Z`, `a-z`, `0-9` only; avoid `@`, `:`, `/`, `?`, `#`, `%`, `&`) so `DATABASE_URL` (`postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB}`) cannot break `dj_database_url` parsing.
   - `DJANGO_DEBUG=False`
   - `DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,web`
   - `DJANGO_USE_HTTPS=False` (local HTTP staging; prevents HTTPS redirect loops)
   - `CORS_ALLOWED_ORIGINS=http://127.0.0.1:8080,http://localhost:8080`
   - `CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8080,http://localhost:8080`
   - `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false`
   - `DJANGO_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` (uses `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`; leave credentials empty if email alerts are disabled; local dev preserves `console.EmailBackend`).
3. **Important Compose Interpolation Rule**: Docker Compose does **not** automatically load `.env.staging` for `${VAR}` interpolation. Always pass `--env-file .env.staging`:
   ```powershell
   docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml config
   ```

---

## 4. Controlled Staged Startup Sequence (Wait for Approval Before Executing)
Never use `docker compose down -v`. Preserve all existing `codebase_*` development volumes.

### STAGE A — Start PostgreSQL and Redis Only
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml config --quiet
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml up -d db redis
```

### STAGE B — Verify Both Health Checks
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml ps
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T db pg_isready -U midnight_echo_staging -d midnight_echo_staging
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T redis redis-cli ping
```
Confirm both `db` and `redis` report `healthy` / `PONG` before proceeding.

### STAGE C — Run Django Migrations Using the Staging Environment
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml run --rm web python manage.py check --deploy
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml run --rm web python manage.py migrate --noinput
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml run --rm web python manage.py collectstatic --noinput
```

### STAGE D — Start `web` and `frontend`
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml up -d web frontend
```

### STAGE E — Verify Backend and Frontend HTTP Health
```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/v1/monitoring/summary/ | Select-Object StatusCode
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/v1/system/health/ | Select-Object StatusCode
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8080/ | Select-Object StatusCode
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8080/api/v1/system/health/ | Select-Object StatusCode
```
Confirm `200` on backend and frontend routes before starting background workers.

### STAGE F — Start Celery `worker` and Verify Connectivity
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml up -d worker
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T web celery -A config inspect ping
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T web python -c "from studio.tasks import health_ping_task; result=health_ping_task.delay(); print(result.get(timeout=15))"
```
Confirm `OK -> pong` and `ok` before starting Celery Beat.

### STAGE G — Start Exactly One Celery `beat` Instance
Only after Stages A–F pass:
```powershell
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml up -d beat
docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml ps beat
```

---

## 5. Health & Acceptance Verification Commands
- **Container & Single-Beat Check**:
  ```powershell
  docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml ps
  ```
- **HTTP Frontend & API Routes (Loopback Only)**:
  - `GET http://127.0.0.1:8080/` → `200` (SPA)
  - `GET http://127.0.0.1:8000/api/v1/system/health/` → `200` (backend system health)
  - `GET http://127.0.0.1:8080/api/v1/system/health/` → `200` (frontend-proxied system health)
  - `GET http://127.0.0.1:8080/api/v1/monitoring/summary/` → `200`
  - `GET http://127.0.0.1:8080/media/` → `404` (`autoindex off`)
  - `GET http://127.0.0.1:8080/media/test.php` → `403`
- **Authentication Boundary**:
  - Unauthenticated `POST http://127.0.0.1:8080/api/v1/monitoring/run/` → `403 Forbidden`
- **Celery Worker & Beat**:
  ```powershell
  docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T web celery -A config inspect ping
  docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T web python -c "from studio.tasks import health_ping_task; result=health_ping_task.delay(); print(result.get(timeout=15))"
  ```

---

## 6. Rollback Procedure (Preserves All Volumes)
1. **Pre-Change Backup**:
   ```powershell
   docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml exec -T db pg_dump -U midnight_echo_staging -d midnight_echo_staging -Fc > backups/staging_pre_rollback.dump
   ```
2. **Stop Staging Services Without Deleting Volumes**:
   ```powershell
   docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml stop
   ```
   *(Never run `down -v`.)*
3. **Database Rollback (Isolated Restore First — Explicit Operator Approval Required)**:
   - Restore `.dump` into a separate disposable database (`midnight_echo_staging_rollback_verify`) first, verify schema/migrations/row counts, and obtain explicit operator approval before any database cutover.

---

## 7. Security Restrictions, Verification Status & Unverified Items
- **Security Restrictions**: Loopback-only bindings (`127.0.0.1:8000`, `127.0.0.1:8080`), `frontend/nginx.staging.conf` sets `X-Forwarded-Proto $scheme;` (no client header spoofing), `/static/` served read-only from `midnight_echo_staging_static_data` without SPA fallback, paid AI disabled, YouTube OAuth/publishing disabled.
- **Verified in Staging**:
  - `db`, `redis`, `web`, `worker`, single `beat`, and `frontend` running on isolated `midnight_echo_staging_*` volumes.
  - `GET /static/rest_framework/css/bootstrap.min.css` → `200` (`text/css`, 121,457 B); missing `/static/` → `404`; `GET /` → `200` (`text/html`).
  - Beat dispatched `studio.run_system_monitoring` and `studio.beat_heartbeat`; `GET /api/v1/system/health/` reports `6` `HEALTHY` (`database`, `redis`, `celery_workers`, `celery_beat`, `ffmpeg`, `ffprobe`), `1` `UNAVAILABLE` (`opencv` — unused), `0` `UNKNOWN`.
  - `manage.py check --deploy` exited `0` (`0` errors; 4 expected HTTP-only warnings); `24 passed in 12.10s` across `test_phase7_5.py`, `test_production_readiness.py`, `test_e2e_recovery.py`, `test_phase7_7.py`.
- **Partially Verified / Unverified Items**:
  - Live staging operator RBAC `POST` tests and multi-user `X-Accel-Redirect` private-media authorization (covered by unit tests / Nginx config; not yet exercised live against staging).
  - Public HTTPS/TLS termination (`DJANGO_USE_HTTPS=False` in local HTTP staging).
  - Live paid AI generation (Lyria, Veo, Imagen) and live YouTube OAuth/Data/Analytics APIs.
