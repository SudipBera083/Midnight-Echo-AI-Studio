# YouTube Token Encryption Policy (Phase E.7.60)

- **Mandatory Dedicated Keys**: `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY = True` by default. `_get_fernets()` in [youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py) requires `YOUTUBE_TOKEN_ENCRYPTION_KEYS` or `YOUTUBE_TOKEN_ENCRYPTION_KEY` and **never** falls back to `DJANGO_SECRET_KEY`.
- **Fail-Closed Behavior**: Missing keys, malformed keys, or corrupt ciphertext raise `TokenEncryptionError` with no plaintext fallback.
- **Zero-Downtime Key Rotation**: Configure `YOUTUBE_TOKEN_ENCRYPTION_KEYS="<new_key>,<old_key>"`, call `YouTubeOAuthManager().rotate_channel_tokens(conn)` to re-encrypt and increment `encryption_key_version`, then remove `<old_key>`.
- **Client Secret Separation**: `client_secret` is never encrypted into database rows; it is read exclusively from `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`.
