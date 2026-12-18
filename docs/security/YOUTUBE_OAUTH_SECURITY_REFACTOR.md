# YouTube OAuth Security Refactor (Phase E.7.60)

## 1. Architecture Changes
- Replaced legacy single-row `SystemSetting` OAuth token and state persistence (`youtube_oauth_credentials_encrypted`, `youtube_oauth_pending_state`) with channel-specific `YouTubeChannelConnection` and `YouTubeOAuthState` (`studio.0019_youtubeoauthstate`).
- Added atomic, one-time, user- and channel-bound OAuth state tokens stored as SHA-256 hashes (`YouTubeOAuthState.state_hash`) with 600s TTL and `select_for_update()` replay protection.
- Removed `client_secret` from database token payloads; server-side `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` is now the sole source of client credentials.
- Narrowed `YOUTUBE_OAUTH_SCOPES` to `youtube.upload` and `youtube.readonly` (excluding broad `https://www.googleapis.com/auth/youtube`; `yt-analytics.readonly` is requested only when explicitly required).
- Hardened `publish_initiate_task` to re-verify `final_confirmation_operator`, `final_confirmed_at`, and `confirmation_snapshot` inside `select_for_update(of=("self",))` before any provider initiation.
