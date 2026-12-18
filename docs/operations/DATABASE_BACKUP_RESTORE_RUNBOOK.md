# Database Backup & Restore Runbook (Phase E.7.63)

## 1. Backup Procedure (`Verified` / `Tested in Disposable Environment`)
```bash
docker exec <db_container> sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > backup_$(date +%Y%m%d_%H%M%S).sql
```
- Verify file is non-empty and ends with `-- PostgreSQL database dump complete`.
- Also back up the `media_data` Docker volume alongside database dumps.

## 2. Disposable Restoration Verification (`Tested in Disposable Environment`)
1. Create a disposable database: `CREATE DATABASE disposable_restore_test;`
2. Restore with strict error stop: `psql -U "$POSTGRES_USER" -d disposable_restore_test -v ON_ERROR_STOP=1 < backup.sql`
3. Verify row counts (`studio_productionproject`, `studio_youtubereleasepackage`, `studio_publishingjob`).
4. Drop the disposable database: `DROP DATABASE disposable_restore_test;`

## 3. Production Restore Sequence (`Documentation Only`)
1. Stop `web`, `worker`, `beat` containers (`docker compose stop web worker beat`).
2. Restore PostgreSQL dump into target DB.
3. Run `python manage.py migrate --noinput` (if needed) and `python manage.py check`.
4. Start `web`, `worker`, `beat` and verify `/api/v1/healthz/`.
