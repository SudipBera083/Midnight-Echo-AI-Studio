# Production Deployment Runbook (Phase E.7.63)

1. **Pre-Deployment Checks**: Verify Git clean/tagged release, run `pytest` and `npm run build` (`Verified`).
2. **Backup Verification**: Create and verify `pg_dump` + `media_data` snapshot (`Tested in Disposable Environment`).
3. **Environment & Secret Provisioning**: Populate production env (`DJANGO_DEBUG=False`, `DJANGO_USE_HTTPS=True`, `YOUTUBE_PUBLISHING_ENABLED=False`, `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`, `YOUTUBE_TOKEN_ENCRYPTION_KEYS`).
4. **Database & Redis Provisioning**: Verify `pg_isready` and `redis-cli ping` (`noeviction`, AOF enabled).
5. **Container Deployment**: `docker compose build` and `up -d` (`Documentation Only`).
6. **Migration Execution**: `python manage.py migrate --noinput` (reviewing any new migrations first).
7. **Static Asset Collection**: `python manage.py collectstatic --noinput`.
8. **Health & Security Verification**: `python manage.py check --deploy` (0 issues), `GET /api/v1/healthz/` (`200 OK`), `celery -A config inspect ping` (`pong`).
9. **Publishing Safety Verification**: Confirm `GET /api/v1/publishing/simulation-status/` reports `youtube_publishing_enabled: false`.
10. **Go / No-Go & Rollback**: If any check fails, stop `web`/`worker`/`beat`, restore pre-deploy DB backup, and revert image tag.
