# YouTube Token Refresh Concurrency Audit (Phase E.7.62)

- **Row-Level Locking**: `YouTubeOAuthManager.refresh_channel_tokens()` acquires `select_for_update()` on `YouTubeChannelConnection` inside `transaction.atomic()`.
- **Single-401 Retry**: `RealYouTubeUploadProvider._request_with_auth()` refreshes at most once per request and fails closed (`AUTHENTICATION_REQUIRED`) on a second `401`.
- **Revocation Persistence**: `RefreshError` (`invalid_grant`) revokes the connection **outside** the rolled-back `transaction.atomic()` block so `REVOKED` and token wipe persist reliably.
- **Cross-Channel Isolation**: Each `RealYouTubeUploadProvider` instance is bound to a single `YouTubeChannelConnection`.
