# YouTube Production Security Audit (Phase E.7.59)

> [!IMPORTANT]
> **Audit-Only Deliverable**: This document records findings from a read-only security audit of Midnight Echo AI Studio. `YOUTUBE_PUBLISHING_ENABLED` remains `False` and no external OAuth or YouTube API calls were executed.

---

## 1. Executive Summary

The platform has strong **post-E.7.54–E.7.58** foundations for multi-channel encrypted token storage (`YouTubeChannelConnection`), secret redaction (`SecretRedactingFilter` / `redact_sensitive_text`), two-stage human authorization (`PublishingConsole`), and simulation state integrity (`SIMULATED_COMPLETE` vs. `PUBLICATION_UNKNOWN` vs. `PUBLISHED`).

However, **critical and high-severity blockers** remain in the legacy OAuth flow (`YouTubeOAuthManager` in [youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py)) and production configuration that **must be resolved before connecting a real YouTube channel or enabling real publishing**.

---

## 2. Severity-Ranked Findings

| ID | Severity | Component | Finding | Status |
|---|---|---|---|---|
| **SEC-01** | **CRITICAL** | `YouTubeOAuthManager` | Legacy OAuth `exchange_code()`, `get_credentials()`, `get_connection_status()`, and `disconnect()` still read/write a single global `SystemSetting` (`youtube_oauth_credentials_encrypted`) instead of `YouTubeChannelConnection`. | Missing migration from legacy flow |
| **SEC-02** | **HIGH** | `YOUTUBE_OAUTH_SCOPES` | Scope list includes broad `https://www.googleapis.com/auth/youtube` instead of least-privilege `youtube.upload` + `youtube.readonly` + `yt-analytics.readonly`. | Over-privileged |
| **SEC-03** | **HIGH** | `_get_fernets()` | `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY` defaults to `False`, allowing silent fallback to `DJANGO_SECRET_KEY`-derived Fernet key in production if `YOUTUBE_TOKEN_ENCRYPTION_KEYS` is unset. | Unsafe default |
| **SEC-04** | **HIGH** | `create_authorization_url()` / `exchange_code()` | OAuth `state` (`youtube_oauth_pending_state`) is stored in a single global `SystemSetting` row rather than bound to the initiating operator's session/user, creating a concurrent OAuth race and weak CSRF-to-user binding. | Partial control |
| **SEC-05** | **MEDIUM** | `exchange_code()` | Stores `client_secret` inside the encrypted `SystemSetting` JSON payload rather than reading it solely from server-side `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`. | Legacy artifact |
| **SEC-06** | **MEDIUM** | `publish_initiate_task` | Task checks `job.publishing_status == QUEUED` but does not explicitly re-assert `bool(job.final_confirmation_operator)` before provider initiation. | Defense-in-depth gap |
| **SEC-07** | **LOW** | `YOUTUBE_OAUTH_REDIRECT_URI` | Defaults to `http://127.0.0.1:8000/api/v1/youtube/oauth-callback/` (HTTP); production requires explicit HTTPS URI. | External/env config |

---

## 3. OAuth 2.0 Security Audit

### Verified Existing Functionality
- `YouTubeChannelConnection` ([models.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/models.py#L590-L622)) isolates `encrypted_access_token`, `encrypted_refresh_token`, `owner`, `channel_id`, `status`, and `encryption_key_version` per channel.
- `store_channel_tokens`, `load_channel_tokens`, `rotate_channel_tokens`, `revoke_channel_connection`, and `disconnect_channel_connection` ([youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py#L232-L326)) enforce per-channel isolation and wipe encrypted tokens on disconnect/revocation.
- `youtube_channels_list` and `youtube_channel_disconnect` ([channel_views.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/channel_views.py#L19-L48)) enforce owner/operator permissions and never serialize token ciphertext.
- OAuth state uses `secrets.token_urlsafe(32)`, `secrets.compare_digest`, 600s TTL, and one-time deletion on consumption.

### Partially Implemented / Missing Functionality
- **Active Legacy `SystemSetting` Flow**: `views.py:5061-5100` (`youtube_connect`, `youtube_oauth_callback`, `youtube_disconnect`) still calls the legacy `SystemSetting`-backed methods.
- **Channel Identity Binding**: OAuth callback does not yet call `channels.list(mine=True)` to bind the authorized channel's `channel_id` and `owner` to a `YouTubeChannelConnection` row.

---

## 4. Credential Encryption Audit

### Verified Existing Functionality
- `encrypt_token_value` and `decrypt_token_value` ([youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py#L77-L93)) use `Fernet` / `MultiFernet` and raise `TokenEncryptionError` on invalid keys or corrupt ciphertext—**no plaintext fallback exists**.
- `SecretRedactingFilter` and `redact_sensitive_text` ([security.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/security.py)) strip Google API keys, `ya29.` access tokens, `1//` refresh tokens, Bearer tokens, and `client_secret` from logs and persisted error messages.
- `YouTubeChannelConnectionSerializer`, `PublishingJobMonitorSerializer`, and `confirmation_snapshot` never expose encrypted tokens or `resumable_upload_uri`.

### Recommended Remediation
1. Replace legacy `SystemSetting` OAuth persistence with `YouTubeChannelConnection`-backed OAuth connect/callback/disconnect endpoints bound to `request.user` session state.
2. Enforce `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY = True` when `DEBUG = False`.
3. Narrow `YOUTUBE_OAUTH_SCOPES` to `youtube.upload`, `youtube.readonly`, and `yt-analytics.readonly`.
4. Add explicit `final_confirmation_operator` assertion inside `publish_initiate_task`.

---

## 5. Human Authorization & Publication Evidence Audit

- **Two-Stage Authorization**: Stage 1 (`APPROVED` → `PUBLISH_AUTHORIZED`) cannot trigger uploads. Stage 1 Console Prepare (`PENDING_CONFIRMATION`) creates no Celery tasks. Stage 2 Confirm requires `IsAuthenticated`, `IsStudioOperator`, CSRF, `confirm_publish=true`, and writes an immutable `confirmation_snapshot`.
- **Publication Evidence**: `resolve_publication_evidence` ([release_studio.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/agents/release_studio.py#L192-L265)) and `PublishingJobStatus` strictly separate `SIMULATED_COMPLETE`, `PUBLICATION_UNKNOWN`, and `PUBLISHED` (which requires verified `YouTubeVideo.youtube_video_id` + `published_at`).
