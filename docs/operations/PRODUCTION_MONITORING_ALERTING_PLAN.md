# Production Monitoring & Alerting Plan (Phase E.7.63)

## 1. Existing Endpoints (`Verified` / `Tested in Staging`)
- `GET /api/v1/healthz/` — Liveness probe (`200 OK`).
- `GET /api/v1/system/health/` — DB, Redis, Celery worker, disk health.
- `GET /api/v1/monitoring/summary/`, `/api/v1/monitoring/incidents/`, `/api/v1/monitoring/reliability/`.
- `GET /api/v1/publishing/jobs/`, `/api/v1/publishing/simulation-status/`, `/api/v1/publishing/reconciliation-status/`.

## 2. Alert Thresholds & Escalation (`Documentation Only`)
- **DB / Redis / Worker Unreachable**: Alert immediately (P1) if `/api/v1/system/health/` fails 2 consecutive checks.
- **Stale Publishing Jobs**: Alert (P2) when `stale_jobs_count > 0` or `publication_unknown_count > 0`.
- **Quota Exhaustion / OAuth Revocation**: Alert (P2) on `QUOTA_EXCEEDED` or `AUTHENTICATION_REQUIRED` `PublishingJobEvent`.
- **Disk Capacity**: Alert (P2) at >= 80% usage on `media_data` / `postgres_data` volumes; P1 at >= 90%.
- **Log Redaction**: `SecretRedactingFilter` strips tokens, API keys, and `client_secret` before log emission (`Verified`).
