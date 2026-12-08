# Phase 8.6 — Persistent Media, Database Backup & Recovery Verification

## 1. Media Persistence
- **Shared Volume**: `codebase_media_data` mounted at `/app/media` on `web`, `worker`, `beat` (rw), and `frontend` (`:ro`).
- Created `/app/media/phase86_persist_probe.txt` via `web` (`phase86-ok`), read it via `worker`, restarted both `web` and `worker` (`docker compose restart web worker`), confirmed `worker` still read `phase86-ok`, and removed only the temporary probe file.

## 2. Production Media Delivery (`DJANGO_DEBUG=False`)
- Updated `docker-compose.yml` (`frontend` mounts `media_data:/app/media:ro`) and `frontend/nginx.conf` (`alias /app/media/; autoindex off; add_header X-Content-Type-Options nosniff; try_files $uri =404;`, plus `403` block for `.php|py|sh|pl|cgi|exe|bat|cmd`).
- Rebuilt `codebase-frontend:latest` (`npm run build` succeeded in `3.44s`).
- Verified with `DJANGO_DEBUG=False`:
  - `GET http://localhost/media/phase86_persist_probe.txt` → `200` (`phase86-ok`, `X-Content-Type-Options: nosniff`)
  - `GET http://localhost/media/` → `404` (directory listing disabled)
  - `GET http://localhost/media/test.php` → `403` (executable extension blocked)
  - `GET http://localhost/api/v1/command-center/summary/` → `200` (API proxy preserved)
- **Private Media Note**: OAuth tokens are stored Fernet-encrypted in PostgreSQL (`SystemSetting`), not in `/app/media`. If private/unreleased generated audio or video in `/app/media` requires authorization in a multi-user deployment, switch `/media/` to `internal;` in Nginx and serve via Django `X-Accel-Redirect`.

## 3. PostgreSQL Custom-Format Backup
- Added `backups/` and `*.dump` to `.gitignore`.
- Command: `cmd /c "docker compose exec -T db pg_dump -U midnight_echo -d midnight_echo -Fc > backups\phase86_backup.dump"` (exited `0`).
- **Backup Location**: `backups/phase86_backup.dump` (gitignored)
- **Size**: `174,269` bytes
- **SHA-256**: `ADE86E8AED2C3F412A9666E7D2340990C64E16069A87FEDCCE3611FF009C0ED8`
- `pg_restore --list` validated the custom-format archive cleanly.

## 4. Isolated Restore Test
- Created disposable database `midnight_echo_restore_test` inside `db` (`CREATE DATABASE midnight_echo_restore_test;`).
- Restored `backups/phase86_backup.dump` via `pg_restore -U midnight_echo -d midnight_echo_restore_test`.
- **Schema & Migration Comparison**:
  - Original `midnight_echo` `studio_*` table count: `27`
  - Restored `midnight_echo_restore_test` `studio_*` table count: `27`
  - Restored `django_migrations` (`app='studio'`) count: `8`
- Ran read-only Django ORM check against `midnight_echo_restore_test`: `RESTORED_PROJECT_COUNT= 0`.
- Dropped only the disposable database (`DROP DATABASE midnight_echo_restore_test;`), preserving `midnight_echo` and `codebase_postgres_data`.

## 5. Media Backup Verification
- Created temporary sample `/app/media/phase86_backup_sample.txt`, archived it with `tar -czf /tmp/phase86_media_backup.tar.gz -C /app/media phase86_backup_sample.txt`, verified readability via `tar -tzf`, and removed both temporary files.

## 6. Security, Cleanup & Remaining Limitations
- Stopped all Compose services cleanly (`docker compose stop`).
- `melodyverse-n8n` and `melodyverse_n8n_data` remained untouched.
- No secrets exposed or committed.
- **Limitation**: Restore verification ran on an empty schema (no real production media/rows); Nginx `/media/` currently serves files without per-user auth (documented above).
