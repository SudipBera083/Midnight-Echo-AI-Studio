# Phase 8.5 — Full Local Stack Verification

## 1. Container Status (All 6 Services)
- `codebase-db-1` (`postgres:16-alpine`): `healthy` (`5432/tcp` internal)
- `codebase-redis-1` (`redis:7-alpine`): `healthy` (`6379/tcp` internal)
- `codebase-web-1` (`codebase-web`, Gunicorn `23.0.0`, 3 sync workers): `healthy` (`127.0.0.1:8000->8000/tcp`)
- `codebase-worker-1` (`codebase-worker`, Celery `5.7.0`, `--concurrency=2`): running
- `codebase-beat-1` (`codebase-beat`, `PersistentScheduler`): running (single Beat instance)
- `codebase-frontend-1` (`codebase-frontend`, Nginx `1.27-alpine`): running (`0.0.0.0:80->80/tcp`)

## 2. Gunicorn & Django Backend Verification (`DJANGO_DEBUG=False`)
- Updated `docker-compose.yml` to pass `DJANGO_USE_HTTPS` (default `False` for local HTTP Compose) and `web` in `DJANGO_ALLOWED_HOSTS` (`localhost,127.0.0.1,web`).
- `GET http://127.0.0.1:8000/api/v1/system/health/` → `200`
- `GET http://127.0.0.1:8000/api/v1/providers/health/` → `200`
- `GET http://127.0.0.1:8000/api/v1/command-center/summary/` → `200`
- `GET http://127.0.0.1:8000/api/v1/monitoring/summary/` → `200`
- `POST http://127.0.0.1:8000/api/v1/monitoring/run/` (unauthenticated) → `403` (RBAC active)

## 3. Nginx & Frontend SPA Verification
- `GET http://localhost/` → `200`
- `GET http://localhost/monitoring` → `200` (Nginx `try_files $uri $uri/ /index.html` SPA fallback)
- `GET http://localhost/provider-health` → `200`
- `GET http://localhost/api/v1/command-center/summary/` → `200` (Nginx `/api/` proxy to `web:8000`)
- Note: Playwright is not installed in the local environment, so headless browser DOM rendering against the live stack was not executed; HTTP asset/SPA/proxy routes were verified directly.

## 4. Database, Redis, Worker & Beat Connectivity
- PostgreSQL and Redis reported `healthy`.
- `worker` `celery -A config inspect ping` returned `pong` (`1 node online`); `studio.health_ping` (`78bfb21b-2c55-43b7-ad8d-e5df35b6a6c8`) executed and returned `'status': 'ok', 'echo': 'phase85'`.
- Single `beat` instance started (`beat: Starting...`) with 0 duplicate task warnings.

## 5. Static & Media Persistence Verification
- Wrote `/app/media/.phase85_probe` in `web`, verified `worker` read `ok` from the shared `codebase_media_data` volume, and removed only `.phase85_probe`.
- Note: `core/config/urls.py` uses Django's `static(settings.MEDIA_URL, ...)` helper, which only serves `/media/` when `DEBUG=True`; for production `DEBUG=False` media downloads, configure Nginx or a dedicated media-serving view/X-Accel-Redirect.

## 6. Restart & Recovery Results
- Restarted `codebase-web-1` (`docker compose restart web`) while `db`, `redis`, `worker`, `beat`, and `frontend` remained running.
- Post-restart checks succeeded:
  - `200 http://127.0.0.1:8000/api/v1/monitoring/summary/`
  - `200 http://localhost/api/v1/command-center/summary/`
  - `200 http://localhost/`
- Stopped all 6 Compose services cleanly (`docker compose stop`).

## 7. Security Observations & Limitations
- `DJANGO_DEBUG=False` enforced throughout; no secrets logged; PostgreSQL (`5432`) and Redis (`6379`) not exposed to host; `web` bound to `127.0.0.1:8000`.
- `melodyverse-n8n` and `melodyverse_n8n_data` remained untouched.
- Playwright browser rendering, live paid AI generation, and live YouTube publishing were not executed.
