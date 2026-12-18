# Production Activation Gates (Phase E.7.63)

Real YouTube publishing (`YOUTUBE_PUBLISHING_ENABLED = True`) MUST remain disabled until **all** gates below are signed off by the owner:

1. **Simulation & Protocol Verification**: E.7.55–E.7.62 suites passing (`Verified`).
2. **OAuth Security**: Channel-specific `YouTubeChannelConnection` + `YouTubeOAuthState` + `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True` (`Verified`).
3. **Google Cloud Console**: YouTube Data API v3 enabled, Web OAuth client configured, HTTPS redirect URI registered, OAuth consent screen verified/published (`Not Externally Verified`).
4. **Production TLS**: Valid TLS 1.2/1.3 certificate active with `nginx.prod.tls.conf` and `DJANGO_USE_HTTPS=True` (`Not Externally Verified`).
5. **Celery Beat Reconciliation**: `studio.publish_reconcile` scheduled in `CELERY_BEAT_SCHEDULE` (`Documentation Only`).
6. **Verified Backups**: Automated `pg_dump` + `media_data` backups tested for restoration (`Tested in Disposable Environment`).
7. **Explicit Owner Sign-Off**: Written approval to flip `YOUTUBE_PUBLISHING_ENABLED = True` and `YOUTUBE_UPLOAD_PROVIDER = "youtube_v3"`.
