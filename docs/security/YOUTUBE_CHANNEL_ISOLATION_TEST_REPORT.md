# YouTube Channel Isolation Test Report (Phase E.7.60)

Verified in [test_phase_e7_60_oauth_security.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/test_phase_e7_60_oauth_security.py):
- **OAuth State Security**: Missing state, incorrect state, expired state, replayed state, cross-user state, and cross-channel state all fail closed.
- **Token Isolation**: `load_channel_tokens(acting_user=...)` denies cross-user access; `YouTubeChannelConnection` isolates tokens per channel row.
- **Lifecycle & Concurrency**: Concurrent `refresh_channel_tokens()` calls are serialized via `select_for_update()`; `RefreshError` revokes the connection and wipes tokens.
- **Authorization Revalidation**: `publish_initiate_task` rejects `QUEUED` jobs missing `final_confirmation_operator`, `final_confirmed_at`, or matching `confirmation_snapshot`.
