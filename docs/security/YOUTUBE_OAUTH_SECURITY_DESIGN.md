# YouTube OAuth 2.0 & Security Architecture — Midnight Echo AI Studio (Phase E.7.53)

> [!IMPORTANT]
> **Design & Readiness Only**: No OAuth flow, credential generation, or token exchange is executed in Phase E.7.53.

---

## 1. OAuth 2.0 Scopes & Least Privilege

Based on existing constants in [youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py#L25-L35):
- **Upload & Metadata**: `https://www.googleapis.com/auth/youtube.upload` (minimum scope for `videos.insert` and `thumbnails.set`).
- **Channel Identity & Verification**: `https://www.googleapis.com/auth/youtube.readonly` (to verify `channels.list(mine=True)` and `videos.list(part="status,processingDetails")` without broad account-deletion privileges).
- **Analytics (existing)**: `https://www.googleapis.com/auth/yt-analytics.readonly`.
- **Recommendation**: Request `youtube.upload` + `youtube.readonly` (+ `yt-analytics.readonly` when analytics is enabled) instead of full `youtube` scope unless comment-pinning (`comments.insert` / `commentThreads.insert`) is explicitly enabled by the operator.

---

## 2. Encrypted `YouTubeChannelConnection` Model

Replace the single-row `SystemSetting` (`youtube_oauth_credentials_encrypted`) with a dedicated `YouTubeChannelConnection` model:
- `channel_id` (unique string, e.g. `UC...`)
- `channel_title`, `channel_handle`
- `encrypted_credentials` (`TextField`, Fernet ciphertext containing `token`, `refresh_token`, `token_uri`, `client_id`, `scopes`, `expiry` — **never** `client_secret` persisted in DB if loaded from env/secrets file, and **never** plaintext tokens)
- `encryption_key_version` (supports zero-downtime key rotation via `MultiFernet`)
- `status`: `CONNECTED` | `EXPIRED` | `REVOKED` | `DISCONNECTED`
- `connected_by` (operator username), `connected_at`, `last_verified_at`, `revoked_at`

### Encryption & Secret Rotation
- Primary key: `YOUTUBE_TOKEN_ENCRYPTION_KEY` (32-byte URL-safe base64 Fernet key from environment/secrets manager, **not** derived from `DJANGO_SECRET_KEY` in production).
- Rotation: Use `cryptography.fernet.MultiFernet([new_key, old_key])` so existing `YouTubeChannelConnection` rows decrypt cleanly and re-encrypt on next token refresh.
- Redaction: Reuse `redact_sensitive_text` from [security.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/security.py) in all error logs and Celery failure messages; serializers must **never** include `encrypted_credentials` or raw tokens.

---

## 3. Two-Stage Human Authorization Boundary

```mermaid
sequenceDiagram
    actor Op as Authorized Operator
    participant UI as Release Studio UI
    participant API as Django DRF (CSRF + SessionAuth)
    participant DB as PostgreSQL
    participant YT as YouTube Data API v3

    Note over Op,DB: Stage 1 — Release Approval & Publish Authorization
    Op->>UI: Approve Release Package
    UI->>API: POST /release/status/ (approved)
    Op->>UI: Authorize Publish
    UI->>API: POST /release/authorize-publish/ (PUBLISH_AUTHORIZED)

    Note over Op,YT: Stage 2 — Explicit Final Publish Confirmation
    Op->>UI: Select Channel, Privacy, Schedule & Confirm
    UI->>API: POST /projects/:id/publish/confirm/ (with X-CSRFToken)
    API->>DB: Verify Operator + PUBLISH_AUTHORIZED + Channel + Master
    API->>DB: Create PublishingJob (QUEUED) + Audit Log
    API-->>YT: Asynchronous Celery Upload (only after Stage 2)
```

### Stage 2 Mandatory Server-Side Checks
1. Authenticated user (`IsAuthenticated`) and operator role (`IsStudioOperator`).
2. Valid CSRF token (`CsrfViewMiddleware`).
3. `YouTubeReleasePackage.status == PUBLISH_AUTHORIZED` and `readiness_score == 100.0`.
4. `YouTubeChannelConnection.status == CONNECTED` and channel ID matches confirmation payload.
5. Video master file (`V3`/`V4`) and selected `Thumbnail` exist on disk and pass integrity checks.
6. Privacy status (`private`, `unlisted`, `public`) and optional future UTC `scheduled_publish_at` validated.
7. Explicit `confirm_publish: true` flag + `final_confirmation_operator` + timestamp recorded in `YouTubeReleaseAuditLog`.
8. Background Celery tasks **must** re-verify `PublishingJob.final_confirmation_operator` is non-empty before touching YouTube APIs.

---

## 4. API Quota & Cost Controls
- **Zero-cost API**: YouTube Data API v3 is free within the standard project quota (default `10,000` units/day).
- **Estimated Quota per Release**:
  - `videos.insert`: `1,600` units
  - `thumbnails.set`: `50` units
  - `videos.list` (processing check, ~3–5 polls): `1` unit each (~`5` units)
  - `commentThreads.insert` (optional pinned comment): `50` units
  - **Total per video**: ~`1,705` units (~5 full uploads/day within default 10,000-unit quota).
- **Quota Guardrails**: Never auto-retry `videos.insert` on `quotaExceeded` (HTTP 403); pause job and surface exact quota-reset guidance to the operator.
