# Disaster Recovery Plan (Phase E.7.63)

## 1. Recovery Objectives (`Documentation Only`)
- **RPO (Recovery Point Objective)**: <= 24 hours (daily automated `pg_dump` + `media_data` snapshot; <= 1 hour recommended before active publishing).
- **RTO (Recovery Time Objective)**: <= 30 minutes for container/DB restoration.

## 2. Backup Scope & Retention
- **PostgreSQL**: Daily `pg_dump` (verified in disposable DB; retain 14 daily, 4 weekly).
- **Media Storage (`media_data`)**: Daily volume snapshot alongside DB dump.
- **Secrets (`YOUTUBE_TOKEN_ENCRYPTION_KEYS`, `client_secret.json`, `DJANGO_SECRET_KEY`)**: Stored in external secrets manager (never in DB dumps or Git).
- **Redis**: AOF persistence (`--appendonly yes`); ephemeral queues can be reconstructed from PostgreSQL `PublishingJob` state.

## 3. Incident Response Procedures (`Documentation Only`)
1. **OAuth / Encryption Key Compromise**: Execute Emergency Shutdown, rotate `YOUTUBE_TOKEN_ENCRYPTION_KEYS` via `MultiFernet`, revoke compromised `YouTubeChannelConnection`s, and re-authenticate.
2. **Unauthorized / Unexpected Public Publication**: Set `YOUTUBE_PUBLISHING_ENABLED=False`, cancel active jobs, set video to `private` in YouTube Studio, and audit `PublishingJobEvent` / `YouTubeReleaseAuditLog`.
3. **Database / Media / Worker Outage**: Stop `web`/`worker`/`beat`, restore latest verified backup, run `manage.py check`, restart services, and run `publish_reconcile` for any `UPLOADING`/`PUBLICATION_UNKNOWN` jobs.
