# First Production Environment Check — Midnight Echo AI Studio

**Date:** 2026-12-13  
**Branch:** `feature/phase-7-integration`  
**HEAD:** `06ac45a` (plus uncommitted working-tree changes)  
**Staging Compose Project:** `midnight-echo-staging`  
**FINAL DECISION:** **READY FOR FIRST CONTROLLED SONG PRODUCTION**

> No real song or production project remains in staging. Temporary verification record `_tmp_staging_verify_delete_me` (pk=9) and its generated audio file under `/app/media/audio/af2e6e30-2214-4111-9239-e694b785ecbc` were removed after verification. No branches were switched, no commits/pushes/deployments/OAuth connections/paid AI calls were performed, no existing Docker volumes or media files were deleted, and no secrets were exposed.

---

## 1. Check Matrix

| # | Check | Status | Actual Runtime Evidence |
|---|---|---|---|
| 1 | Docker Engine running | **PASS** | `docker info --format 'ServerVersion={{.ServerVersion}} OS={{.OperatingSystem}}'` → `ServerVersion=29.9.3 OS=Docker Desktop` |
| 2 | Compose config validation | **PASS** | `docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml config --quiet` → `CONFIG_EXIT=0` |
| 3 | Staging stack up (no `--build`) | **PASS** | `docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml up -d` → `UP_EXIT=0`, all 6 containers running |
| 4 | PostgreSQL health & connectivity | **PASS** | `pg_isready -U midnight_echo_staging -d midnight_echo_staging` → `/run/postgresql:5432 - accepting connections`; Django connected to `PostgreSQL 16.16`; all 9 `studio` migrations applied (`0001`–`0009`) |
| 5 | Redis health & connectivity | **PASS** | `docker exec midnight-echo-staging-redis-1 redis-cli ping` → `PONG` |
| 6 | Django `web` health & ports | **PASS** | `midnight-echo-staging-web-1` `healthy` on `127.0.0.1:8000->8000/tcp`; `GET http://127.0.0.1:8000/api/v1/healthz/` → `HTTP 200` `{"status":"ok"}` |
| 7 | Celery `worker` ping & task execution | **PASS** | `celery -A config inspect ping --timeout 10` → `celery@8920e015c01f: OK (pong)` (1 node online); worker logs confirm `studio.beat_heartbeat` succeeded (`{'status': 'ok', ...}`) |
| 8 | Celery `beat` running & scheduling | **PASS** | `midnight-echo-staging-beat-1` `Up`; Beat logs show `celery-beat-heartbeat`, `periodic-system-monitoring`, `periodic-provider-health-check`, and `daily-youtube-analytics-sync` scheduled |
| 9 | Frontend HTTP & Nginx proxy | **PASS** | `midnight-echo-staging-frontend-1` `Up` on `127.0.0.1:8080->80/tcp`; `GET http://127.0.0.1:8080/` → `HTTP 200`; `GET http://127.0.0.1:8080/api/v1/healthz/` → `HTTP 200` `{"status":"ok"}` |
| 10 | FFmpeg & FFprobe in containers | **PASS** | Both `web` and `worker` execute `ffmpeg 7.1.6-0+deb13u1` and `ffprobe 7.1.6-0+deb13u1` |
| 11 | Unauthenticated endpoints → `401` | **PASS** | Live `curl` via Nginx (`8080`) & DRF `APIClient`: `/api/v1/projects/`, `/api/v1/youtube/readiness/`, `/api/v1/providers/readiness/`, `/api/v1/projects/1/gemini-workspace/` all returned `401` |
| 12 | Non-operator authenticated → `403` | **PASS** | `staging_user_a` (`is_staff=False`) received `403` on `/api/v1/youtube/readiness/`, `/api/v1/providers/readiness/`, and `/api/v1/projects/9/gemini-workspace/` |
| 13 | Authorized operator access → `200` | **PASS** | `staging_operator` (`is_active=True, is_staff=True`) received `200` on `/api/v1/youtube/readiness/`, `/api/v1/providers/readiness/`, and `/api/v1/system/health/` |
| 14 | No secrets leaked in API responses | **PASS** | `SECRET_LEAKS: []` across `/api/v1/youtube/readiness/`, `/api/v1/providers/readiness/`, and `/api/v1/system/health/` |
| 15 | Project creation (temp record) | **PASS** | `POST /api/v1/projects/` → `201 Created` (cleaned up afterward) |
| 16 | Gemini Workspace endpoints | **PASS** | `GET /gemini-workspace/` → `200` (`mode=google_ai_pro_manual_workspace`); `POST /generate-prompt/` → `201`; `POST /mark-copied/` → `200` |
| 17 | Manual import file-type safeguard | **PASS** | Uploading `malware.exe` as `asset_type=audio` → `400 Bad Request` |
| 18 | Manual import file-size safeguard | **PASS** | Uploading 5 MB + 1 KB `huge.png` as `asset_type=thumbnail` → `400 Bad Request` |
| 19 | Placeholder lyrics approval guard | **PASS** | Importing 1s FFmpeg WAV before lyrics created `placeholder_pending_lyrics`; `POST /api/v1/lyrics-versions/7/approve/` with `{"force": true}` → `400 Bad Request` |
| 20 | Pipeline pause & resume | **PASS** | `POST /api/v1/projects/9/pause/` → `200` (`PAUSED`); `POST /api/v1/projects/9/resume/` → `200` (`IDEA_RESEARCH`) |
| 21 | Paid AI providers disabled | **PASS** | Staging settings: `LYRIA_ENABLED=False`, `VEO_ENABLED=False`, `IMAGE_GEN_ENABLED=False`, `GEMINI_API_KEY_SET=False`; readiness API: `zero_cost_first=True`, `paid_execution_enabled_by_default=False` |
| 22 | YouTube OAuth `UNCONFIGURED` | **PASS** | `oauth_status: "UNCONFIGURED"`, `connected: false`, `client_secrets_configured: false`, `upload_capable: false`, `YOUTUBE_API_KEY_SET: False` |
| 23 | Staging volumes present & preserved | **PASS** | All 4 staging volumes (`midnight_echo_staging_postgres_data`, `midnight_echo_staging_redis_data`, `midnight_echo_staging_media_data`, `midnight_echo_staging_static_data`) and all 3 dev volumes (`codebase_media_data`, `codebase_postgres_data`, `codebase_redis_data`) present and untouched |
| 24 | Staging DB clean of test records | **PASS** | Post-cleanup counts: `0` across `ProductionProject`, `LyricsVersion`, `MusicGeneration`, `AudioValidation`, `VideoGeneration`, `Thumbnail`, `SEOData`, `PublishingJob`, `YouTubeVideo`, `SystemSetting`, `ProviderConfiguration` |
| 25 | Phase 9 automated suite (host venv) | **PASS** | `core\venv\Scripts\python.exe -m pytest core\studio\test_phase9_1_security.py core\studio\test_phase9_3_providers.py core\studio\test_phase9_4_youtube.py core\studio\test_phase9_5_e2e_pipeline.py -q` → `34 passed in 53.55s` |
| 26 | Local SQLite DB not used for staging | **PASS** | Staging uses PostgreSQL (`django.db.backends.postgresql`). No migrations run against `core/db.sqlite3`. |

---

## 2. Docker Containers & Volumes

**Staging (`midnight-echo-staging`) — All Running:**
- `midnight-echo-staging-db-1` (`postgres:16-alpine`) — `healthy` (`5432/tcp` internal only)
- `midnight-echo-staging-redis-1` (`redis:7-alpine`) — `healthy` (`6379/tcp` internal only)
- `midnight-echo-staging-web-1` (`midnight-echo-staging-web`) — `healthy` (`127.0.0.1:8000->8000/tcp`)
- `midnight-echo-staging-worker-1` (`midnight-echo-staging-worker`) — `Up` (`8000/tcp` internal)
- `midnight-echo-staging-beat-1` (`midnight-echo-staging-beat`) — `Up` (`8000/tcp` internal)
- `midnight-echo-staging-frontend-1` (`midnight-echo-staging-frontend`) — `Up` (`127.0.0.1:8080->80/tcp`)

**Legacy Dev (`codebase-*`) — Untouched:**
- All 6 `codebase-*` containers remain `Exited (0)`.

**Named Volumes (All 7 Intact):**
- `midnight_echo_staging_postgres_data`
- `midnight_echo_staging_redis_data`
- `midnight_echo_staging_media_data` (contains 20 preserved pre-existing files across nested UUID dirs; temp verification file cleaned up)
- `midnight_echo_staging_static_data`
- `codebase_media_data`
- `codebase_postgres_data`
- `codebase_redis_data`

---

## 3. Non-Blocking Notes & Separate Local Dev Findings

1. **Expected zero-cost staging provider states:** Inside the `worker` container, `ollama` reports `UNAVAILABLE` (`127.0.0.1:11434` connection refused) and `gemini` reports `NOT_CONFIGURED` (`GEMINI_API_KEY` empty in `.env.staging`). Creative generation for the first controlled song should use the **Google AI Pro Gemini Creative Workspace** (manual prompt + import).
2. **Local SQLite (`core/db.sqlite3`) — Separate from Staging:**
   - Not used by staging; no migrations were run against it.
   - Has existing schema drift: missing migration `0009_productionproject_owner` (`no such column: studio_productionproject.owner_id`), and `0` users/groups.
3. **Host Windows environment (outside Docker):**
   - `ffmpeg`/`ffprobe` are not installed on the Windows host PATH (not required inside Docker containers).
   - Host `media/` directory still contains leftover dev/test artifacts (preserved, untouched; staging uses `midnight_echo_staging_media_data`).
4. **Git status:** Branch `feature/phase-7-integration` (`06ac45a`) has uncommitted Phase 9 modifications and untracked reports/files as documented in the previous check.

---

## 4. Final Decision

**READY FOR FIRST CONTROLLED SONG PRODUCTION**

All 6 staging services, PostgreSQL, Redis, Celery worker/Beat, FFmpeg/FFprobe, operator RBAC, Gemini Creative Workspace, import safeguards, placeholder lyrics protection, pause/resume, paid-provider blocks, YouTube OAuth `UNCONFIGURED` state, and Docker volumes are live-verified. Do not proceed automatically — awaiting operator confirmation to begin the first controlled song production using the manual Google AI Pro workflow.
