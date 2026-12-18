# Production Environment Checklist (Phase E.7.63)

> [!CAUTION]
> Never commit `.env` or secret values to Git. Provision all secrets via your secret manager or mounted read-only secret files.

| Variable | Production Requirement | Staging State | Verification |
|---|---|---|---|
| `DJANGO_DEBUG` | `False` | `False` | `Verified` |
| `DJANGO_SECRET_KEY` | >= 50-char random non-default secret | Set in `.env.staging` | `Verified` (`validate_production_settings`) |
| `DJANGO_ALLOWED_HOSTS` | Explicit domain(s), no `*` | `localhost,127.0.0.1,web` | `Verified` |
| `DJANGO_USE_HTTPS` | `True` | `False` (HTTP staging) | `Verified` |
| `CSRF_TRUSTED_ORIGINS` | `https://<prod-domain>` | `http://127.0.0.1:8080` | `Verified` |
| `DATABASE_URL` | PostgreSQL 16 TLS/private network | `postgres://...@db:5432/...` | `Verified` |
| `CELERY_BROKER_URL` | `redis://redis:6379/0` (auth/private net) | `redis://redis:6379/0` | `Verified` |
| `CELERY_RESULT_BACKEND` | `redis://redis:6379/1` | `redis://redis:6379/1` | `Verified` |
| `YOUTUBE_PUBLISHING_ENABLED` | `False` (until activation gates pass) | `False` | `Verified` |
| `YOUTUBE_UPLOAD_PROVIDER` | `"simulation"` (or `"youtube_v3"` when enabled) | `"simulation"` | `Verified` |
| `YOUTUBE_TOKEN_ENCRYPTION_KEYS` | Explicit Fernet key(s) | Required for real OAuth | `Verified` |
| `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY` | `True` | `True` | `Verified` |
| `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` | Mounted read-only path (outside `/app/media`) | `""` | `Verified` |
