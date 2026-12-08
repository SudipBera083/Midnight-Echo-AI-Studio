# Phase 8.9 — Controlled Staging Acceptance Plan

**Repository**: `https://github.com/SudipBera083/Midnight-Echo-AI-Studio.git`  
**Branch**: `feature/phase-7-integration`  
**Phase 8 Consolidation Commit**: `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4`  
**Target Mode**: Private / Controlled Staging (non-public, non-billable verification first)

---

## 1. Prerequisites
- **Host / VM**: Linux host (Ubuntu 22.04/24.04 LTS recommended) with Docker Engine (`>= 24`) and Docker Compose v2 (`docker compose`).
- **Minimum Resources**: 2 vCPU, 4 GB RAM, 20+ GB persistent SSD storage (images total ~`1.3 GB`+ shared layers; FFmpeg/media assembly requires scratch + volume space).
- **Domain & TLS**: Staging hostname (e.g., `staging.studio.example.com`) with valid TLS certificate terminated at a host reverse proxy (Caddy, host Nginx, or Traefik) or VPN/tunnel (Tailscale / Cloudflare Access).
- **Access Controls**: Firewall restricts SSH (`22`), exposes only `443` (and `80` → `443` redirect) to authorized staging operators/VPN; PostgreSQL (`5432`) and Redis (`6379`) remain unexposed on internal Docker network only.
- **Safety Guardrails**:
  - Keep `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false` during staging acceptance to prevent accidental paid generation.
  - Do not connect live production YouTube channels or trigger `PublishingJob` uploads during staging acceptance.
  - Keep `core/.env`, TLS private keys, and OAuth secrets out of Git.

---

## 2. Deployment Architecture
```text
[Authorized Operator / VPN]
        │ HTTPS (443, TLS + optional Basic/SSO Auth)
        ▼
[Host TLS Reverse Proxy (Caddy / Nginx)]
        │ HTTP (127.0.0.1:8080 -> container:80, X-Forwarded-Proto: https)
        ▼
[frontend (nginx:1.27-alpine)]
  ├── /        ──▶ Static SPA (/usr/share/nginx/html)
  ├── /media/  ──▶ Shared volume media_data:/app/media:ro (switch to internal; + X-Accel-Redirect for private assets)
  └── /api/    ──▶ proxy_pass http://web:8000/api/
                       │
                       ▼
                 [web (Gunicorn, 3 workers, non-root appuser)]
                       │
        ┌──────────────┼──────────────┐
        ▼              ▼              ▼
[db: postgres:16]  [redis:7]    [worker (Celery, concurrency=2)]
(postgres_data)    (redis_data)  [beat (Celery Beat, 1 instance)]
```

**Important Pre-Staging Config Notes Identified in Audit**:
1. **Bind `frontend` to Loopback Only**: `docker-compose.yml` currently maps `frontend` as `80:80`. In staging, override this (e.g., `127.0.0.1:8080:80`) so public clients **cannot** connect directly to `frontend` and spoof `X-Forwarded-Proto` or bypass host proxy authentication.
2. **Controlled `X-Forwarded-Proto` Trust**: `frontend/nginx.conf` currently sets `proxy_set_header X-Forwarded-Proto $scheme;`. When TLS terminates at the host proxy (Caddy/Nginx), the host proxy must strip/overwrite any client-supplied `X-Forwarded-Proto` header with the true TLS scheme (`https`), and `frontend/nginx.conf` must only accept traffic from the controlled host proxy (via `127.0.0.1:8080:80`) and forward `$http_x_forwarded_proto` (defaulting to `$scheme` if unset):
   ```nginx
   # Host TLS proxy (example Caddy / Nginx):
   # - Listens on 443 (TLS) and 80 (redirect to 443)
   # - Overwrites X-Forwarded-Proto with "https" (rejecting/ignoring client spoofing)
   # - Proxies to 127.0.0.1:8080

   # Container frontend/nginx.conf (http/server block):
   map $http_x_forwarded_proto $forwarded_proto {
       default $http_x_forwarded_proto;
       ""      $scheme;
   }
   # In location /api/:
   proxy_set_header X-Forwarded-Proto $forwarded_proto;
   ```
   Because `frontend` is unreachable from the public internet directly, untrusted clients cannot spoof `X-Forwarded-Proto: https` to bypass `DJANGO_SECURE_SSL_REDIRECT=True`.

---

## 3. Staging Environment Variable Checklist (`core/.env` & Compose `.env`)
Never commit actual secret values. Populate these on the staging host only:

| Category | Variable(s) | Staging Requirement |
| --- | --- | --- |
| **Django Core** | `DJANGO_SECRET_KEY` | **Required**: Unique random secret `>= 50` characters (enforced by `validate_production_settings()`). |
| **Debug Mode** | `DJANGO_DEBUG` | **Required**: `False` |
| **Allowed Hosts** | `DJANGO_ALLOWED_HOSTS` | **Required**: Explicit staging hostname(s), e.g., `staging.studio.example.com,web,localhost` (no `*`). |
| **HTTPS / Origins** | `DJANGO_USE_HTTPS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` | **Required**: `DJANGO_USE_HTTPS=True`; set origins to `https://staging.studio.example.com`. |
| **PostgreSQL** | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL`, `DB_CONN_MAX_AGE` | **Required**: Strong `POSTGRES_PASSWORD`; `DATABASE_URL=postgres://<user>:<password>@db:5432/<db>`; `DB_CONN_MAX_AGE=600`. |
| **Redis / Celery** | `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER`, `CELERY_WORKER_CONCURRENCY` | **Required**: `redis://redis:6379/0` and `/1`; `CELERY_TASK_ALWAYS_EAGER=False`; `CELERY_WORKER_CONCURRENCY=2`. |
| **YouTube OAuth** | `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`, `YOUTUBE_OAUTH_REDIRECT_URI`, `YOUTUBE_API_KEY` | **Optional in staging**: Leave unset unless testing OAuth consent; if set, use staging HTTPS callback `https://staging.studio.example.com/api/v1/youtube/oauth-callback/`. |
| **Token Encryption** | `YOUTUBE_TOKEN_ENCRYPTION_KEY` | **Recommended if OAuth enabled**: Dedicated Fernet key (otherwise derived from `DJANGO_SECRET_KEY`). |
| **AI Providers** | `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_DAILY_REQUEST_LIMIT`, `OLLAMA_BASE_URL`, `LYRIA_ENABLED`, `VEO_ENABLED`, `IMAGE_GEN_ENABLED` | **Safe Defaults**: `GEMINI_API_KEY` optional for non-billable `models.get` health check; keep `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false`. |
| **SMTP Alerts** | `EMAIL_BACKEND` / `MAILERS` | **Optional**: Required **only** if production email alerts are enabled; default `console.EmailBackend` is safe for DB-backed monitoring alerts. |

---

## 4. Deployment Sequence
1. **Provision Host & Directories**: Create `/opt/midnight-echo` (repo checkout at `feature/phase-7-integration` commit `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4`) and `/opt/midnight-echo/backups`.
2. **Create `core/.env` & Compose `.env`**: Populate the staging checklist above with `chmod 600`.
3. **Validate Compose Config**:
   ```bash
   docker compose config --quiet
   ```
4. **Build Images**:
   ```bash
   docker compose build
   ```
5. **Start Stateful Backing Services First**:
   ```bash
   docker compose up -d db redis
   ```
   Wait until `docker compose ps` reports both `db` and `redis` as `(healthy)`.
6. **Run Django Deployment Check & Migrations**:
   ```bash
   docker compose run --rm web python manage.py check --deploy
   docker compose run --rm web python manage.py migrate --noinput
   docker compose run --rm web python manage.py collectstatic --noinput
   ```
7. **Create Operator Superuser (for RBAC Monitoring Endpoints)**:
   ```bash
   docker compose run --rm web python manage.py createsuperuser
   ```
8. **Start Application Services (Single Beat Instance)**:
   ```bash
   docker compose up -d web worker beat frontend
   ```
9. **Enable Host TLS Proxy**: Start Caddy/Nginx on `443` forwarding to `frontend` with `X-Forwarded-Proto: https` and access restriction (VPN / IP allowlist / proxy auth).

---

## 5. Health Checks
- **Container Status**: `docker compose ps` shows all 6 services (`db`, `redis`, `web`, `worker`, `beat`, `frontend`) `Up` (`db`, `redis`, `web` `healthy`).
- **HTTPS SPA & Proxy**:
  - `GET https://<staging-host>/` → `HTTP 200` (React SPA).
  - `GET https://<staging-host>/api/v1/health/` → `HTTP 200` (`database: online`, `redis: online`, `celery: online`).
  - `GET https://<staging-host>/api/v1/command-center/summary/` → `HTTP 200`.
  - `GET https://<staging-host>/api/v1/monitoring/summary/` → `HTTP 200`.
- **TLS & Security Headers**: Verify `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and HTTP→HTTPS redirect (`301`/`308`).
- **Secret Redaction Check**: Inspect `docker compose logs web worker beat --tail=100` to confirm no API keys, passwords, or tokens appear.

---

## 6. Database Migration Checks
- `docker compose exec -T web python manage.py showmigrations studio` → all `studio` migrations `[X]` (8 migrations applied).
- `docker compose exec -T db psql -U midnight_echo -d midnight_echo -c "\dt studio_*"` → 27 `studio_*` tables present.
- `docker compose exec -T db psql -U midnight_echo -d midnight_echo -c "\di unique_active_incident_fingerprint"` → partial unique index present.

---

## 7. Worker and Beat Checks
- **Worker Ping**:
  ```bash
  docker compose exec -T web celery -A config inspect ping
  ```
  Expect `OK -> pong` from active worker(s).
- **Non-Billable Task Round-Trip**:
  ```bash
  docker compose exec -T web python -c "from studio.tasks import health_ping; print(health_ping.delay().get(timeout=15))"
  ```
  Expect `ok`.
- **Single Beat Verification**:
  ```bash
  docker compose logs beat --tail=50
  ```
  Confirm `Scheduler: Sending due task periodic-system-monitoring` and `periodic-provider-health-check` with **only 1** `beat` container running.

---

## 8. Authentication Tests
- **Unauthenticated Operator Action Blocked**:
  - `POST https://<staging-host>/api/v1/monitoring/run/` (unauthenticated) → `HTTP 403 Forbidden`.
  - `POST https://<staging-host>/api/v1/monitoring/incidents/1/acknowledge/` (unauthenticated) → `HTTP 403 Forbidden`.
- **Non-Staff Authenticated User Blocked**:
  - Authenticated standard user without `is_staff` or `studio.change_monitoringincident` → `HTTP 403 Forbidden` on state-changing monitoring endpoints.
- **Staff / Operator User Allowed**:
  - Authenticated staff user → `HTTP 200` on `POST /api/v1/monitoring/run/` (with `CSRF` token and `Secure; HttpOnly` session cookie).
- **Dashboard Boundary**:
  - Verify external access to read-only `/api/v1/` and `/` is gated by VPN, IP allowlist, or reverse-proxy authentication in staging.

---

## 9. Media Authorization Tests
- **Static/Media Hardening**:
  - `GET https://<staging-host>/media/` → `HTTP 404` (directory listing disabled).
  - `GET https://<staging-host>/media/probe.php` (and `.py`, `.sh`, `.exe`) → `HTTP 403` (blocked by Nginx).
  - Permitted test file in `media_data` → `HTTP 200` with `X-Content-Type-Options: nosniff`.
- **Private Media Requirement**:
  - If staging stores unreleased private audio/video in `/app/media` for multi-user access, verify Nginx `/media/` is configured with `internal;` and served only through authenticated Django `X-Accel-Redirect` views (unauthenticated direct `GET /media/<private-file>` must return `404` or `403`).

---

## 10. Rollback Procedure
1. **Pre-Deploy Snapshot**: Before pulling or migrating on an existing staging DB, take a custom-format backup:
   ```bash
   docker compose exec -T db pg_dump -U midnight_echo -d midnight_echo -Fc > backups/pre_staging_$(date +%Y%m%d_%H%M%S).dump
   ```
2. **Application Rollback**:
   - Stop app containers (`docker compose stop web worker beat frontend` — do **not** run `down -v`).
   - Check out previous verified commit (`git checkout 405362a` or `418f6e1`), rebuild (`docker compose build web worker beat frontend`), and start (`docker compose up -d`).
3. **Database Rollback (Isolated Restore First — Explicit Operator Approval Required)**:
   - Never run an in-place destructive `pg_restore --clean` against the live staging database by default.
   - Restore the pre-deploy `.dump` into a **separate disposable database** first:
     ```bash
     docker compose exec -T db psql -U midnight_echo -d postgres -c "CREATE DATABASE midnight_echo_rollback_verify;"
     docker compose exec -T db pg_restore -U midnight_echo -d midnight_echo_rollback_verify < backups/pre_staging_<timestamp>.dump
     ```
   - Verify schema, `studio` migrations, and row counts in `midnight_echo_rollback_verify` before any cutover.
   - **Explicit Operator Approval Gate**: Only after verification and explicit operator approval, stop `web worker beat`, perform a controlled database cutover (e.g., rename/swap databases or restore after taking a fresh backup of the failed state), restart `web worker beat`, and drop the disposable verification database once confirmed.

---

## 11. Acceptance Criteria
Staging deployment is accepted when **all** of the following pass:
- [ ] `docker compose ps` shows all 6 services healthy/up; `beat` count = `1`.
- [ ] HTTPS active with valid TLS certificate, HSTS, `Secure`/`HttpOnly` cookies, and proxy auth/VPN boundary enforced.
- [ ] `manage.py check --deploy` shows 0 `security.W*` / SSL / secret-key errors (only `mail.E001` if SMTP is intentionally disabled).
- [ ] `studio` migrations (8) and tables (27) verified in PostgreSQL.
- [ ] Celery `health_ping` returns `ok` and Beat executes periodic monitoring without duplicate-task warnings.
- [ ] Unauthenticated `POST /api/v1/monitoring/run/` returns `403`; authenticated staff request succeeds.
- [ ] Media directory listing returns `404`, executable extensions return `403`, and private-media policy is enforced if applicable.
- [ ] Zero secrets in logs; zero paid AI calls; zero YouTube uploads; pre-deploy backup verified.

---

## 12. Known Limitations
- Live paid AI generation (Lyria, Veo, Imagen) and live YouTube OAuth/Data/Analytics APIs are intentionally excluded from initial staging acceptance.
- `frontend/Dockerfile` uses root-master `nginx:1.27-alpine` (unprivileged Nginx on port `8080` is a future hardening option).
- PostgreSQL outage returns HTTP `500` without tracebacks/secrets when `DJANGO_DEBUG=False` (safe `503 Service Unavailable` middleware is a future hardening option).
- `frontend/nginx.conf` must preserve upstream `X-Forwarded-Proto` when TLS terminates at an external host proxy.
