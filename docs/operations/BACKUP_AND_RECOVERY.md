# Backup & Disaster Recovery

**Policy**: Never overwrite or delete historical backups or generated media automatically.

## 1. PostgreSQL Backup & Restore
### Backup
```bash
pg_dump -Fc --no-owner --no-acl -U "$POSTGRES_USER" "$POSTGRES_DB" > "backup_$(date +%Y%m%d_%H%M%S).dump"
```
### Restore
```bash
pg_restore --clean --if-exists -U "$POSTGRES_USER" -d "$POSTGRES_DB" backup_YYYYMMDD_HHMMSS.dump
```

## 2. Media Storage Backup & Restore
### Backup (`MEDIA_ROOT`)
```bash
tar -czf "media_backup_$(date +%Y%m%d_%H%M%S).tar.gz" -C "$MEDIA_ROOT" .
```
### Restore
```bash
mkdir -p "$MEDIA_ROOT"
tar -xzf media_backup_YYYYMMDD_HHMMSS.tar.gz -C "$MEDIA_ROOT"
```

## 3. Environment & OAuth Recovery
- Store `core/.env` and `YOUTUBE_TOKEN_ENCRYPTION_KEY` in an encrypted password vault / secrets manager outside Git.
- If `DJANGO_SECRET_KEY` or `YOUTUBE_TOKEN_ENCRYPTION_KEY` changes, re-authorize YouTube OAuth in `/publishing` and `/analytics`.

## 4. Interrupted Production Task Recovery
1. Verify database and Redis availability.
2. Restart Celery worker (`celery -A config worker -l INFO --concurrency=2`).
3. Review `MonitoringIncident` records in `/monitoring` and retry failed stages safely via `ProductionOrchestrator`.
