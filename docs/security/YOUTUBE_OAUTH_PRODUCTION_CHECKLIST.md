# YouTube OAuth & Google Cloud Production Checklist (Phase E.7.59)

> [!IMPORTANT]
> **Documentation-Only Deliverable**: Defines external Google Cloud Console and production Django/Docker configuration requirements. Do not apply to staging or create cloud resources in this phase.

---

## 1. Google Cloud Console Configuration

| Requirement | Specification | Current Staging State |
|---|---|---|
| **API Enablement** | Enable **YouTube Data API v3** and **YouTube Analytics API** in the target Google Cloud Project. | Not enabled / empty key (`YOUTUBE_API_KEY=""`) |
| **OAuth Client Type** | **Web application** OAuth 2.0 Client ID (`client_secret.json` mounted read-only as secret, never committed to Git). | Unconfigured (`YOUTUBE_OAUTH_CLIENT_SECRETS_FILE=""`) |
| **Authorized Redirect URIs** | Exact HTTPS callback URL: `https://<production-domain>/api/v1/youtube/oauth-callback/` (no wildcards, no HTTP in prod). | Staging default is `http://127.0.0.1:8000/...` |
| **OAuth Consent Screen** | External or Internal app with Privacy Policy, Terms of Service, and authorized domain verified. | Not configured |
| **App Verification Status** | **Published / Verified** for `youtube.upload` (sensitive/restricted scope review). *Note*: Unverified apps in "Testing" mode force all uploaded videos to `private` and cap test users at 100. | N/A |
| **Least-Privilege OAuth Scopes** | `https://www.googleapis.com/auth/youtube.upload`, `https://www.googleapis.com/auth/youtube.readonly`, `https://www.googleapis.com/auth/yt-analytics.readonly` | Legacy code still requests broad `youtube` scope |
| **Daily API Quota** | Default `10,000` units/day (~`1,705` units per full upload ≈ 5 uploads/day). Request quota increase if higher volume is required. | `YOUTUBE_DAILY_QUOTA_LIMIT=10000` |

---

## 2. Production Environment & Secret Hardening

| Setting | Staging Value | Production Requirement |
|---|---|---|
| `DJANGO_DEBUG` | `False` | `False` |
| `DJANGO_USE_HTTPS` | `False` | `True` (enables `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS) |
| `YOUTUBE_PUBLISHING_ENABLED` | `False` | `False` until all P0 blockers pass; flip to `True` only via controlled change |
| `YOUTUBE_UPLOAD_PROVIDER` | `"simulation"` | `"youtube_v3"` (only when `YOUTUBE_PUBLISHING_ENABLED=True`) |
| `YOUTUBE_TOKEN_ENCRYPTION_KEYS` | Unset (falls back to `SECRET_KEY`) | Explicit comma-separated Fernet key(s) from secrets manager |
| `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY` | `False` | `True` (must fail fast if encryption key is missing) |
| `CSRF_TRUSTED_ORIGINS` | `http://127.0.0.1:8080` | `https://<production-domain>` |
| `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` | `""` | Mounted secret file path outside `/app/media` and `/app/core` |

---

## 3. Credential Rotation Procedure

1. Generate a new 32-byte URL-safe base64 Fernet key.
2. Prepend the new key to `YOUTUBE_TOKEN_ENCRYPTION_KEYS="<new_key>,<old_key>"` and deploy.
3. Run a management command calling `YouTubeOAuthManager().rotate_channel_tokens(conn)` for all non-revoked `YouTubeChannelConnection` rows (`encryption_key_version` increments).
4. Remove `<old_key>` from `YOUTUBE_TOKEN_ENCRYPTION_KEYS` after verifying all rows decrypt cleanly.
