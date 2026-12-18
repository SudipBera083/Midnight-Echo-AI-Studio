# YouTube API Error Handling Matrix (Phase E.7.61)

| HTTP / Reason | Classification | Behavior |
|---|---|---|
| `400` | `NON_RETRYABLE` | Permanent validation failure; no retry. |
| `401` | `AUTHENTICATION_REQUIRED` | Refresh channel token once via `YouTubeOAuthManager.refresh_channel_tokens()`; stop if second `401`. |
| `403 quotaExceeded` | `QUOTA_EXCEEDED` | Pause upload (`UPLOAD_PAUSED`) without retry loop. |
| `403 forbidden` | `PERMISSION_DENIED` | Permanent permission failure. |
| `404` / `410` | `RETRYABLE` (`session_expired=True`) | Reconcile before re-initiation. |
| `408` / `409` / `504` | `AMBIGUOUS` / `RETRYABLE` | Reconcile remote offset/state before retrying. |
| `429` | `RETRYABLE` | Respect `Retry-After` header. |
| `500` / `502` / `503` | `RETRYABLE` | Bounded exponential backoff. |
