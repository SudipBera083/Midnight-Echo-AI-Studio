# Phase 9.4 — YouTube OAuth & Publishing Readiness Report

**Project:** Midnight Echo AI Studio  
**Phase:** 9.4 — YouTube OAuth & Publishing Readiness  
**Branch:** `feature/phase-7-integration`  
**Date:** 2026-12-09  

---

## 1. Architecture

The YouTube OAuth and publishing readiness architecture builds on the existing Django/DRF, Celery, and Google API client integration:

- **OAuth & Token Lifecycle (`core/ai_providers/youtube_oauth.py`)**:
  - `YouTubeOAuthManager` manages authorization URL generation, OAuth state validation, code-to-token exchange, Fernet-encrypted token storage in `SystemSetting`, token expiry detection, automatic refresh, and token revocation/disconnection.
  - `YouTubePublisher` wraps `googleapiclient.discovery.build("youtube", "v3", ...)` with resumable chunked video upload (`MediaFileUpload`, 5 MB chunks), thumbnail attachment (`.png` / `.jpg` / `.jpeg` mimetype detection), playlist assignment, and HTTP error classification (`ProviderQuotaError`, `ProviderError`).
- **Publishing Readiness & Safe Upload (`core/agents/publishing.py`)**:
  - **Validation (`validate_publishing_readiness`)**: Pure read-only validation of video existence/format/size/duration, thumbnail existence/format/size/dimensions, SEO metadata (title length, description length, tag count/character limit, YouTube category mapping via `resolve_youtube_category_id`), visibility (`private`, `unlisted`, `public`), and future `scheduled_for` timestamp.
  - **Upload Preparation (`prepare_publishing_upload`)**: Validates readiness, assigns `idempotency_key` if missing, records `upload_preparation` metadata and an `upload_prepared` audit entry in `PublishingJob.provider_metadata` without modifying `is_approved` or initiating any upload.
  - **Actual Publishing (`PublishingAgent`)**: Enforces explicit `PublishingJob.is_approved`, `VideoGeneration.is_approved`, `Thumbnail.validation_passed`, and `SEOData` approval/validation before upload. Tracks `upload_attempts`, `upload_progress`, `resumable_upload_uri`, structured errors (`last_error`), and `upload_audit` history.
- **Background Execution (`core/studio/tasks.py`)**:
  - `publish_youtube_task` acquires a Redis cache lock (`midnight_echo:lock:publish:job:{id}`) and delegates to `PublishingAgent`, which refuses execution unless `job.is_approved` is `True`.

---

## 2. OAuth Security

- **CSRF & State Validation**: `create_authorization_url()` generates a 32-byte URL-safe state (`secrets.token_urlsafe(32)`) persisted with a UTC timestamp in `SystemSetting` (`youtube_oauth_pending_state`). `exchange_code()` validates state with constant-time `secrets.compare_digest`, rejects missing or malformed timestamps, enforces a 600-second TTL (`STATE_TTL_SECONDS`), and deletes the state after use.
- **Encrypted Token Storage**: Access and refresh tokens are serialized as JSON, encrypted with `cryptography.fernet.Fernet` using `YOUTUBE_TOKEN_ENCRYPTION_KEY` (or a SHA-256 `SECRET_KEY`-derived fallback), and stored in `SystemSetting` (`youtube_oauth_credentials_encrypted`).
- **Secret Redaction & Non-Exposure**:
  - `SecretRedactingFilter` and `redact_sensitive_text()` in `core/studio/security.py` strip Google API keys (`AIza...`), OAuth access tokens (`ya29....`), refresh tokens (`1//...`), Bearer tokens, and `client_secret`/`refresh_token`/`access_token` values from logs and persisted error messages.
  - `SystemSettingViewSet` excludes `youtube_oauth_credentials_encrypted` and `youtube_oauth_pending_state` from its queryset.
  - React/frontend never receives OAuth client secrets, access tokens, or refresh tokens.
- **Graceful Unconfigured Handling**: Missing `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` yields `oauth_status: "UNCONFIGURED"` on readiness checks and raises `ProviderUnavailableError` (HTTP 400) on connect without crashing.
- **Corrupted/Undecryptable Token Detection**: If encrypted token data exists in the database but fails Fernet decryption, `get_readiness_status()` reports `oauth_status: "TOKEN_INVALID"`, `token_valid: false`, and `upload_capable: false`.
- **RBAC Enforcement (Phase 9.1 Preserved)**: All YouTube OAuth, readiness, `PublishingJobViewSet` (`readiness`, `prepare`, `retry`), `YouTubeVideoViewSet`, and `ProductionProjectViewSet` publishing actions (`approve-publishing`, `publish`) require `IsAuthenticated` + `IsStudioOperator`. Normal authenticated users (including project owners) receive `403 Forbidden`; unauthenticated requests receive `401 Unauthorized`.

---

## 3. Environment Variables

| Variable | Purpose | Staging Value / Behavior |
|---|---|---|
| `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` | Path to Google OAuth 2.0 client secrets JSON | `""` (empty in staging -> `UNCONFIGURED`) |
| `YOUTUBE_OAUTH_REDIRECT_URI` | OAuth callback URL | `http://127.0.0.1:8000/api/v1/youtube/oauth-callback/` (default) |
| `YOUTUBE_TOKEN_ENCRYPTION_KEY` | Optional Fernet key for OAuth token encryption | Optional; falls back to `SECRET_KEY`-derived Fernet key |
| `YOUTUBE_API_KEY` | YouTube Data API v3 key for research | `""` (empty in staging) |
| `YOUTUBE_DAILY_QUOTA_LIMIT` | Daily YouTube Data API quota limit | `10000` (default) |

---

## 4. API Endpoints

| Method & Path | Permission | Purpose |
|---|---|---|
| `GET /api/v1/youtube/readiness/` | `IsAuthenticated`, `IsStudioOperator` | Secret-free OAuth & channel upload readiness (`UNCONFIGURED`, `DISCONNECTED`, `TOKEN_INVALID`, `EXPIRED`, `CONNECTED`) |
| `GET /api/v1/youtube/connection-status/` | `IsAuthenticated`, `IsStudioOperator` | Connection status, channel identity, scopes, and expiry |
| `POST /api/v1/youtube/connect/` | `IsAuthenticated`, `IsStudioOperator` | Generate Google OAuth authorization URL + CSRF state |
| `GET /api/v1/youtube/oauth-callback/` | `IsAuthenticated`, `IsStudioOperator` | Validate state/code/error and exchange authorization code for encrypted tokens |
| `POST /api/v1/youtube/disconnect/` | `IsAuthenticated`, `IsStudioOperator` | Revoke token at Google OAuth endpoint and delete local encrypted credentials |
| `GET /api/v1/publishing-jobs/{id}/readiness/` | `IsAuthenticated`, `IsStudioOperator` | Validate video, thumbnail, SEO metadata, category, visibility, and schedule |
| `POST /api/v1/publishing-jobs/{id}/prepare/` | `IsAuthenticated`, `IsStudioOperator` | Prepare resumable upload metadata and idempotency record without approving or uploading |
| `POST /api/v1/publishing-jobs/{id}/retry/` | `IsAuthenticated`, `IsStudioOperator` | Retry upload via `PublishingAgent` (blocked unless `is_approved=True`) |
| `POST /api/v1/projects/{id}/approve-publishing/` | `IsAuthenticated`, `IsStudioOperator` | Explicitly approve a `PublishingJob` |
| `POST /api/v1/projects/{id}/publish/` | `IsAuthenticated`, `IsStudioOperator` | Execute `PublishingAgent` upload (requires explicit approval) |

---

## 5. Publishing Workflow

1. **Validation (`validate_publishing_readiness`)**: Operator checks `GET /api/v1/publishing-jobs/{id}/readiness/` to verify media files, thumbnail dimensions (>= 640x360), title (1–100 chars), description (1–5000 chars), tags (<= 30 tags, <= 500 chars), category, visibility, and future schedule.
2. **Upload Preparation (`prepare_publishing_upload`)**: Operator calls `POST /api/v1/publishing-jobs/{id}/prepare/` to generate/verify `idempotency_key` and record `upload_preparation` + `upload_prepared` audit event. `is_approved` remains `False`.
3. **Explicit Operator Approval**: Operator explicitly approves via `POST /api/v1/projects/{id}/approve-publishing/` (`is_approved = True`).
4. **Resumable Upload & Recovery (`PublishingAgent`)**:
   - Tracks `status` (`RUNNING` -> `COMPLETED` / `FAILED`), `upload_attempts`, `upload_progress` (`0`–`100`), and `resumable_upload_uri`.
   - On failure, persists redacted `last_error` (`error_code`, `retryable`, `message`, `attempt`, `failed_at`) and appends an `upload_failed` entry to `upload_audit`.
   - On retry, requires `is_approved=True` (never auto-publishes), records `resumed_from_uri`, clears `resumable_upload_uri` on success, and enforces idempotency if `youtube_video` is already `COMPLETED`.

---

## 6. Automated Test Results

Executed with `core\venv\Scripts\python.exe -m pytest core\studio\test_phase9_4_youtube.py core\studio\test_e2e_publishing.py core\studio\test_phase9_1_security.py core\studio\test_phase9_2_tls.py core\studio\test_phase9_3_providers.py -v` (all Google API calls mocked; no live YouTube API calls made):

- **Result:** `35 passed in 36.44s`
  - `core/studio/test_phase9_4_youtube.py`: 9 passed
    - Missing OAuth credentials -> `UNCONFIGURED`
    - Invalid/expired/timestamp-less OAuth state & callback errors rejected
    - Token redaction, readiness secret non-exposure, and `SystemSettingViewSet` exclusion
    - Token expiry detection and redacted refresh failure
    - YouTube endpoints and project publishing endpoints enforce operator RBAC (401/403 for unauthenticated & non-operator project owners)
    - Validation catches invalid video, thumbnail, metadata (title, category), and past schedule
    - Upload preparation does not auto-approve or auto-publish; `PublishingAgent` blocks unapproved uploads
    - Interrupted upload captures `resumable_upload_uri`, records structured `last_error`, recovers on retry with `resumed_from_uri=True`, and enforces idempotency
  - `core/studio/test_e2e_publishing.py`: 2 passed
  - `core/studio/test_phase9_1_security.py`: 12 passed
  - `core/studio/test_phase9_2_tls.py`: 5 passed
  - `core/studio/test_phase9_3_providers.py`: 7 passed

---

## 7. Live Staging Evidence

Verified against the running `midnight-echo-staging` Docker Compose stack (`db`, `redis`, `web`, `worker`, `beat`, `frontend`):

- **Migrations:** `python manage.py migrate --check` -> `No changes detected` (exit code 0).
- **Container Health:** All 6 staging services (`db`, `redis`, `web`, `worker`, `beat`, `frontend`) running; `db`, `redis`, and `web` healthy.
- **Liveness Probe:** `GET http://127.0.0.1:8080/api/v1/healthz/` -> `200 {"status":"ok"}`.
- **RBAC & Readiness:**
  - Unauthenticated `GET http://127.0.0.1:8080/api/v1/youtube/readiness/` -> `401 Unauthorized`.
  - Authenticated non-operator `GET /api/v1/youtube/readiness/` -> `403 Forbidden`.
  - Authenticated operator `GET /api/v1/youtube/readiness/` -> `200 OK` with `oauth_status: "UNCONFIGURED"`, `connected: false`, `client_secrets_configured: false`, `upload_capable: false`, `missing_requirements: ["YOUTUBE_OAUTH_CLIENT_SECRETS_FILE", "YOUTUBE_TOKEN_ENCRYPTION_KEY (optional; falling back to SECRET_KEY-derived key)"]`.
- **Docker Volumes:** All existing volumes (`codebase_media_data`, `codebase_postgres_data`, `codebase_redis_data`, `midnight_echo_staging_media_data`, `midnight_echo_staging_postgres_data`, `midnight_echo_staging_redis_data`, `midnight_echo_staging_static_data`) preserved intact.
- **Safety:** No real YouTube OAuth connection, no video upload, and no publishing executed.

---

## 8. Remaining External Prerequisites

1. Create/download a Google Cloud OAuth 2.0 Web Application client secrets JSON file (`YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`) with YouTube Data API v3 and YouTube Analytics API v2 enabled.
2. Configure `YOUTUBE_OAUTH_REDIRECT_URI` to match the authorized redirect URI in Google Cloud Console for the target environment.
3. Generate and set a dedicated Fernet key in `YOUTUBE_TOKEN_ENCRYPTION_KEY` for production deployments.
4. Have an authorized studio operator complete the OAuth consent flow in the target environment when ready to enable live publishing.

---

## 9. Known Limitations

- Live Google OAuth token exchange, live resumable chunk upload to YouTube, and live channel metadata retrieval were not executed against Google's servers in this phase (verified via mocked Google API responses only).
- In `core/studio/views.py`, legacy duplicate method definitions inside `ProductionProjectViewSet` / `LyricsVersionViewSet` / `VideoSceneViewSet` / `VideoGenerationViewSet` from earlier phases remain untouched outside the active Phase 9.4 endpoints to avoid unintended regressions.
