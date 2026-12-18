# Production Runbook — Midnight Echo AI Studio

## 1. Health Verification
- **Django & DB**: `GET /api/v1/monitoring/summary/` and `GET /api/v1/providers/health/`
- **Celery Worker**: `celery -A config inspect ping`
- **Redis**: `redis-cli ping`
- **Celery Beat**: Confirm exactly one Beat process is running (`ps aux | grep "celery.*beat"`).

## 2. Graceful Shutdown & Restart
- **Web**: `SIGTERM` to Gunicorn allows active requests to finish within `stop_grace_period`.
- **Worker**: `SIGTERM` allows running tasks to complete before exit (`CELERY_TASK_ACKS_LATE=True` requeues unacknowledged tasks if interrupted).
- **Beat**: Stop cleanly before starting a replacement to prevent duplicate scheduled dispatches.

## 3. Troubleshooting
- **Stuck Stage Incident (`STAGE_TIMEOUT`)**:
  1. Open `/monitoring` in the dashboard.
  2. Inspect the execution and provider health (`/provider-health`).
  3. Acknowledge the incident, verify whether the worker is still running, and use **Retry Stage** (requires authenticated staff operator).
- **Redis Unavailable**:
  - Monitoring tasks fail safely without crashing. Restore Redis, then run `POST /api/v1/monitoring/run/` (authenticated staff) to reconcile incidents.
- **Exhausted Retries (`RETRY_EXHAUSTED`)**:
  - Do not bypass retry limits. Inspect the root cause (e.g., missing FFmpeg, expired YouTube OAuth, provider quota) before resolving the incident.
