# Celery & Redis Operational Audit (Phase E.7.63)

## 1. Verified Configuration ([settings.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/config/settings.py#L242-L289))
- **Redis**: `redis:7-alpine` with `--appendonly yes` (AOF persistence) and `maxmemory_policy: noeviction` (`Tested in Staging`).
- **Broker & Result Backend**: `redis://redis:6379/0` and `/1`.
- **Reliability Flags**:
  - `CELERY_TASK_ACKS_LATE = True`
  - `CELERY_TASK_REJECT_ON_WORKER_LOST = True`
  - `CELERY_WORKER_PREFETCH_MULTIPLIER = 1`
  - `CELERY_BROKER_TRANSPORT_OPTIONS = {'visibility_timeout': 3600}`
  - `CELERY_TASK_SOFT_TIME_LIMIT = 840`, `CELERY_TASK_TIME_LIMIT = 900`

## 2. Graceful Worker Restart & Shutdown (`Verified`)
- `docker-compose.staging.yml` sets `stop_grace_period: 60s` on `worker`.
- Sending `SIGTERM` allows active tasks to finish or be safely re-queued (`acks_late=True`), while `PublishingJob` chunk offsets remain persisted in PostgreSQL.

## 3. Operational Gap (`Documentation Only`)
- Schedule `studio.publish_reconcile` in `CELERY_BEAT_SCHEDULE` (e.g., every 300s) before enabling real YouTube uploads.
