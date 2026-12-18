# YouTube OAuth Legacy Deprecation Audit (Phase E.7.60)

| Symbol / Key | Location | Classification | Action Taken |
|---|---|---|---|
| `youtube_oauth_credentials_encrypted` (`TOKEN_SETTING_KEY`) | `youtube_oauth.py` | **Deprecated & Inactive** | `save_encrypted_tokens()` raises `ProviderUnavailableError`; `load_encrypted_tokens()` retained read-only; `delete_encrypted_tokens()` cleans up. |
| `youtube_oauth_pending_state` (`STATE_SETTING_KEY`) | `youtube_oauth.py` | **Deprecated & Inactive** | Replaced by `YouTubeOAuthState` model; global state writes removed. |
| `create_authorization_url()`, `exchange_code()`, `get_credentials()` | `YouTubeOAuthManager` | **Deprecated & Disabled** | Raise `ProviderUnavailableError`; replaced by `create_channel_authorization_url()`, `exchange_channel_code()`, `get_channel_credentials()`. |
| `youtube_connect`, `youtube_oauth_callback` | `core/studio/views.py` | **Active & Gated** | Return `501` while `YOUTUBE_PUBLISHING_ENABLED=False`; require `channel_connection_id` and `YouTubeChannelConnection` state. |
| `test_phase5.py`, `test_phase6.py`, `test_phase9_4_youtube.py`, `test_e2e_publishing.py` | `core/studio/` | **Legacy Test-Only** | Historical tests referencing deprecated global helpers; superseded by `test_phase_e7_60_oauth_security.py` and `test_phase_e7_54_publishing_foundation.py`. |
