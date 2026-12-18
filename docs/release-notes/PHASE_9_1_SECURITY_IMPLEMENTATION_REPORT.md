# Phase 9.1 — Operator RBAC and Private Media Authorization Report

**Repository**: `Midnight-Echo-AI-Studio`
**Branch**: `feature/phase-7-integration`
**Base Commit**: `06ac45a8fdb53396124a9a56806b0f6b2b29deab` (Phase 8.9)
**Status**: **IMPLEMENTED, UNIT/INTEGRATION TESTED & LIVE STAGING AUTH/RBAC VERIFIED**

---

## 1. Initial Security Findings (Audit)

Prior to Phase 9.1, inspection of `core/config/settings.py`, `core/config/urls.py`, `core/studio/`, and `frontend/nginx*.conf` identified the following authorization gaps:

1. **Permissive DRF Default**: `REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES']` was set to `['rest_framework.permissions.AllowAny']` with no explicit `DEFAULT_AUTHENTICATION_CLASSES`.
2. **Unprotected Operator & Admin Endpoints**:
   - `ProviderConfigurationViewSet`, `SystemSettingViewSet`, `AgentExecutionViewSet`, `PublishingJobViewSet`, `YouTubeVideoViewSet`, and `AnalyticsSnapshotViewSet` in `core/studio/views.py` lacked authentication and operator permission checks.
   - `dashboard_overview`, `agents_registry`, `system_health`, `youtube_*`, and `analytics_*` `@api_view` endpoints in `core/studio/views.py` were unauthenticated.
   - All 5 endpoints in `core/studio/health_views.py` and all 5 endpoints in `core/studio/command_center_views.py` were unauthenticated.
   - All 6 `GET` endpoints in `core/studio/monitoring_views.py` (`monitoring_summary`, `monitoring_incidents_list`, `monitoring_incident_detail`, `monitoring_executions_list`, `monitoring_reliability`, `monitoring_project_detail`) were unauthenticated (only the 5 `POST` actions enforced `IsMonitoringOperator`).
3. **Missing Project Ownership Model**: `ProductionProject` had no `owner` foreign key, preventing per-user project and media isolation.
4. **Publicly Exposed Private Media**:
   - `frontend/nginx.staging.conf` and `frontend/nginx.conf` exposed `location /media/ { alias /app/media/; ... }` directly without authentication.
   - `core/config/urls.py` unconditionally appended `static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)`.
   - `MusicGenerationViewSet.audio`, `VideoGenerationViewSet.stream`, and `ThumbnailViewSet.image` performed path-traversal checks but had no authentication/ownership/RBAC enforcement and did not support Nginx `X-Accel-Redirect`.
5. **Docker Healthcheck Coupling**: `docker-compose.staging.yml` probed `/api/v1/monitoring/summary/` without credentials, which would break once monitoring endpoints required operator authentication.

---

## 2. Files Changed

- `core/config/settings.py` — Enforced `IsAuthenticated` default permission, explicit `BasicAuthentication` + `SessionAuthentication` (consistent HTTP 401/403), and added `USE_X_ACCEL_REDIRECT` / `X_ACCEL_MEDIA_PREFIX`.
- `core/config/urls.py` — Restricted `static(settings.MEDIA_URL, ...)` to `if settings.DEBUG:` only.
- `core/studio/models.py` — Added nullable `owner` (`ForeignKey(AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)`) to `ProductionProject`.
- `core/studio/migrations/0009_productionproject_owner.py` — Database migration for `ProductionProject.owner`.
- `core/studio/permissions.py` — Centralized RBAC module (`is_operator_user`, `filter_queryset_for_user`, `resolve_project_from_object`, `IsStudioOperator`, `IsMonitoringOperator`, `IsProjectOwnerOrOperator`).
- `core/studio/serializers.py` — Marked `owner` as `read_only_fields` in `ProductionProjectSerializer` to prevent payload spoofing.
- `core/studio/storage.py` — Added `serve_protected_media()` for unified path-traversal validation, `X-Accel-Redirect` header emission, and `FileResponse` fallback with `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`.
- `core/studio/views.py` — Enforced `IsStudioOperator` on operator ViewSets/views, `IsProjectOwnerOrOperator` + queryset scoping on project/artifact ViewSets, `perform_create` owner assignment, `serve_protected_media()` on media actions, and added `/api/v1/healthz/`, `/api/v1/auth/login/`, `/api/v1/auth/logout/`, and `/api/v1/auth/me/`.
- `core/studio/urls.py` — Registered `healthz/`, `auth/login/`, `auth/logout/`, and `auth/me/`.
- `core/studio/monitoring_views.py` — Reused `IsMonitoringOperator` from `studio.permissions` and enforced it on all `GET` monitoring endpoints.
- `core/studio/health_views.py` — Enforced `[IsAuthenticated, IsStudioOperator]` on all 5 provider/system health endpoints.
- `core/studio/command_center_views.py` — Enforced `[IsAuthenticated, IsStudioOperator]` on all 5 command-center endpoints.
- `frontend/nginx.staging.conf` & `frontend/nginx.conf` — Denied direct `/media/` requests (`return 403;`) and added `location /_internal_media/` with `internal; alias /app/media/;`.
- `docker-compose.staging.yml` — Enabled `USE_X_ACCEL_REDIRECT: "True"` and `X_ACCEL_MEDIA_PREFIX: "/_internal_media/"` on `web`, and switched `web` healthcheck to `/api/v1/healthz/`.
- `core/studio/test_phase9_1_security.py` — Added 12 dedicated Phase 9.1 RBAC and private media security tests.
- Existing API test suites (`tests.py`, `test_e2e_approvals.py`, `test_e2e_data_integrity.py`, `test_phase2.py`, `test_phase3.py`, `test_phase4.py`, `test_phase5.py`, `test_phase6.py`, `test_phase7.py`, `test_phase7_5.py`, `test_phase7_6.py`, `test_phase7_hardening.py`) — Updated functional test clients to authenticate as operator/owner users where appropriate.

---

## 3. RBAC Implementation

- **Authentication**: `BasicAuthentication` followed by `SessionAuthentication` in `REST_FRAMEWORK['DEFAULT_AUTHENTICATION_CLASSES']`, ensuring unauthenticated requests receive `HTTP 401 Unauthorized` and authenticated unauthorized requests receive `HTTP 403 Forbidden`.
- **Operator Role (`IsStudioOperator` / `IsMonitoringOperator`)**: Active users with `is_staff=True`, `is_superuser=True`, membership in the `studio_operator` group, or explicit model permissions (`studio.change_productionproject` / `studio.change_monitoringincident`).
- **Project & Artifact Isolation (`IsProjectOwnerOrOperator`)**:
  - `ProductionProject.owner` is set server-side in `ProductionProjectViewSet.perform_create` and is `read_only` in `ProductionProjectSerializer`.
  - Non-operator users only see and access projects (and child artifacts) where `project.owner == request.user`. Legacy unowned projects (`owner=None`) are accessible only to operators.
- **Session Auth Endpoints**: `/api/v1/auth/login/`, `/api/v1/auth/logout/`, `/api/v1/auth/me/`, plus minimal unauthenticated `/api/v1/healthz/` for container liveness.

---

## 4. Private Media Implementation

- **Nginx Hardening**: Direct requests to `/media/*` return `403`. Internal delivery uses `location /_internal_media/ { internal; alias /app/media/; }` which Nginx only serves when instructed by Django's `X-Accel-Redirect` response header.
- **Django Authorization & Path Safety (`serve_protected_media`)**:
  - Media endpoints (`/api/v1/music-generations/<id>/audio/`, `/api/v1/video-generations/<id>/stream/`, `/api/v1/thumbnails/<id>/image/`) require `IsProjectOwnerOrOperator` object-level authorization.
  - Rejects empty paths, null bytes (`\x00`), and paths outside `(MEDIA_ROOT / <category>).resolve()` (`404`).
  - Emits `X-Accel-Redirect: /_internal_media/<rel_path>` when `USE_X_ACCEL_REDIRECT=True`, or streams via `FileResponse` in local dev, with `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`.

---

## 5. Tests Executed & Actual Results

- **Django System Check**: `core\venv\Scripts\python.exe core\manage.py check` → `System check identified no issues (0 silenced).`
- **Full Django Test Suite**: `core\venv\Scripts\python.exe core\manage.py test studio lyrics --verbosity=1` → **`Ran 117 tests in 45.084s — OK`** (includes all 12 new tests in `studio.test_phase9_1_security`, covering 401 unauthenticated, 403 non-operator, 200 operator/group/superuser, owner-spoofing block, cross-user media block, authorized media delivery + `X-Accel-Redirect`, missing/invalid media 404, path traversal + null-byte rejection, and Nginx config assertions).
- **Docker Compose Config Validation**: `docker compose --env-file .env.staging -p midnight-echo-staging -f docker-compose.staging.yml config --quiet` → exit code `0`.
- **Git Diff Check**: `git diff --check` → exit code `0`.

---

## 6. Staging Validation Results

Live validation was executed against the isolated `midnight-echo-staging` Docker Compose stack (`http://127.0.0.1:8080`, all 6 services healthy, PostgreSQL + Redis + Gunicorn + Nginx, no secrets or credentials printed):

- **Public & Unauthenticated Checks**:
  - `GET /api/v1/healthz/` → `200 OK` (`{"status": "ok"}`)
  - `GET /` (React frontend) → `200 OK`
  - `GET /media/audio/nonexistent.wav` (direct Nginx `/media/`) → `403 Forbidden`
  - `GET /api/v1/monitoring/summary/` (unauthenticated) → `401 Unauthorized`
- **Session Authentication, Role Identification, CSRF & Logout**:
  - `POST /api/v1/auth/login/` as `staging_operator` (`is_staff=True`) → `200 OK` (`is_operator=True`), `csrftoken` cookie issued
  - `GET /api/v1/auth/me/` → `200 OK` (`username="staging_operator"`)
  - `GET /api/v1/monitoring/summary/` (session cookie) → `200 OK`
  - `POST /api/v1/auth/logout/` without `X-CSRFToken` → `403 Forbidden` (`CSRF Failed: CSRF token missing.`)
  - `POST /api/v1/auth/logout/` with `X-CSRFToken` → `200 OK`
  - Post-logout `GET /api/v1/monitoring/summary/` and `GET /api/v1/auth/me/` → `401 Unauthorized`
- **Basic Authentication & Non-Operator Denial**:
  - `GET /api/v1/monitoring/summary/` (Basic auth as `staging_operator`) → `200 OK`
  - `GET /api/v1/monitoring/summary/` (Basic auth as non-staff `staging_user_a`) → `403 Forbidden`
  - `GET /api/v1/auth/me/` (Basic auth as `staging_user_a`) → `200 OK` (`is_operator=False`)
- **Project Ownership Isolation**:
  - `POST /api/v1/projects/` as `staging_user_a` → `201 Created`
  - `GET /api/v1/projects/<id>/` as `staging_user_a` (owner) → `200 OK`
  - `GET /api/v1/projects/<id>/` as `staging_user_b` (other ordinary user) → `404 Not Found`; `GET /api/v1/projects/` list returned `0` items
  - `GET /api/v1/projects/<id>/` as `staging_operator` → `200 OK`
  - Temporary test project cleaned up via `DELETE /api/v1/projects/<id>/` → `204 No Content`

---

## 7. Remaining Security Limitations

- **Frontend Login UI**: The React frontend (`frontend/src/api/client.ts`) surfaces 401/403 errors cleanly, but does not yet include an interactive login modal/page; operators authenticate via `/api/v1/auth/login/`, `/admin/`, or HTTP Basic Auth.
- **No Token/JWT Auth**: Authentication uses Django session cookies and HTTP Basic Auth; if external CLI/API clients are added later, scoped API tokens should be introduced.
- **Legacy Unowned Projects**: Existing `ProductionProject` rows with `owner=NULL` are restricted to operators only until assigned an `owner`.
