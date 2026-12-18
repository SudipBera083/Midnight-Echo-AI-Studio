# YouTube Upload Failure & Recovery Audit (Phase E.7.59)

> [!IMPORTANT]
> **Audit-Only Deliverable**: Evaluates the reliability, idempotency, and recovery mechanisms of the E.7.55–E.7.58 upload engine for real-world YouTube Data API v3 failure modes.

---

## 1. Failure Scenario Matrix

| Scenario | Current Simulation Support | Real-Provider Readiness | Gap / Required Remediation |
|---|---|---|---|
| **Worker restart mid-upload** | **Verified**: `CELERY_TASK_ACKS_LATE=True`, `CELERY_TASK_REJECT_ON_WORKER_LOST=True`, byte offsets persisted per chunk. | **Partial**: Offset persistence works; periodic beat sweep missing. | Schedule `studio.publish_reconcile` in `CELERY_BEAT_SCHEDULE` (e.g., every 5 min). |
| **Network interruption / timeout** | **Verified**: `_handle_upload_error` pauses (`UPLOAD_PAUSED`), increments `retry_count`, sets exponential backoff. | **Partial**: `RealYouTubeUploadProvider` must map `ConnectionError`/`Timeout`/`5xx` to `RETRYABLE`. | Implement `query_offset()` (`PUT Content-Range: bytes */<total>`) in real provider. |
| **Expired upload session (404/410)** | **Verified**: `publish_reconcile_task` detects `session_expired=True` and pauses or fails after `max_retries`. | **Partial**: Must check channel uploads (`videos.list` / `search.list`) before re-initiating. | Add channel video lookup before re-initiation on 404/410. |
| **Expired access token (401)** | **N/A in simulation** | **Missing (Real)**: `YouTubeOAuthManager.load_channel_tokens()` does not auto-refresh & re-save `YouTubeChannelConnection`. | Implement per-channel token refresh on `401` and persist refreshed ciphertext to `YouTubeChannelConnection`. |
| **Revoked refresh token (`invalid_grant`)** | **Verified (Model)**: `revoke_channel_connection()` wipes tokens and sets `REVOKED`. | **Partial**: Must map `RefreshError` (`invalid_grant`) to `AUTHENTICATION_REQUIRED` + `revoke_channel_connection()`. | Wire `RefreshError` handler in `RealYouTubeUploadProvider`. |
| **Ambiguous upload completion** | **Verified**: Transitions to `PUBLICATION_UNKNOWN`; `reconcile` preserves `PUBLICATION_UNKNOWN` until evidence. | **Partial**: Real reconciliation needs `videos.list` verification. | Never blindly retry `AMBIGUOUS`; probe YouTube first. |
| **Quota exhaustion (403 `quotaExceeded`)** | **Verified**: `_handle_upload_error` transitions `QUOTA_EXCEEDED` to `UPLOAD_PAUSED` without retry loop. | **Verified (Mapping needed)** | Map `HttpError` 403 `quotaExceeded` / `uploadLimitExceeded` to `UploadErrorClassification.QUOTA_EXCEEDED`. |
| **DB update failure after chunk/final** | **Verified**: Reconciles provider offset before next chunk. | **Verified (Protocol)**: Real provider `query_offset()` syncs DB offset. | Keep idempotent `YouTubeVideo` upsert keyed by `youtube_video_id`. |
| **Duplicate task delivery / Concurrent requests** | **Verified**: `cache.add` lock + `select_for_update(of=("self",))` + `idempotency_key` + `uniq_active_publishing_job_per_release_channel`. | **Verified**: Database & Redis locks are provider-agnostic. | None. |
| **YouTube processing failure** | **Verified**: `PROCESSING_FAILED` transitions to `FAILED` (`MEDIA_INVALID`). | **Partial**: Needs `processingDetails.processingFailureReason` mapping. | Map YouTube `processingStatus` (`failed`/`terminated`) in `RealYouTubeUploadProvider`. |

---

## 2. Emergency Shutdown & Safe Abort Procedure

1. **Immediate Kill-Switch**: Keep `YOUTUBE_PUBLISHING_ENABLED = False` (or revert env/config and restart `web`, `worker`, `beat`).
2. **Drain In-Flight Workers**: Send `SIGTERM` to Celery worker (`stop_grace_period: 60s` in `docker-compose.staging.yml`) so `acks_late` re-queues or leaves `UPLOADING` jobs safely paused at `last_confirmed_offset`.
3. **Cancel Queued/Paused Jobs**: Use `POST /api/v1/publishing/console/<job_id>/cancel/` for `PENDING_CONFIRMATION`, `QUEUED`, or `UPLOAD_PAUSED` jobs.
4. **Revoke Compromised Channel**: Call `POST /api/v1/youtube/channels/<id>/disconnect/` (and revoke at Google Account Permissions if needed).
