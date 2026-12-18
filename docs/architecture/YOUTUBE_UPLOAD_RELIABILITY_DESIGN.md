# YouTube Upload Reliability & Idempotency Design — Midnight Echo AI Studio (Phase E.7.53)

> [!IMPORTANT]
> **Design & Readiness Only**: No Celery tasks, upload retries, or YouTube API calls are executed in Phase E.7.53.

---

## 1. Celery Task Flow & Resumable Upload State Machine

```mermaid
flowchart TD
    T1["studio.publish_preflight"] -->|"Valid"| T2["studio.publish_initiate"]
    T1 -->|"Invalid"| FAIL["FAILED (Non-Retryable)"]
    T2 -->|"Save resumable_upload_uri"| T3["studio.publish_upload_chunks"]
    T3 -->|"308 Resume Incomplete"| T3
    T3 -->|"200/201 videoId returned"| T4["studio.publish_verify_processing"]
    T3 -->|"5xx / Timeout / 401"| REC["studio.publish_reconcile"]
    REC -->|"URI valid, offset < total"| T3
    REC -->|"404 URI expired"| T2
    REC -->|"Video found on channel"| T4
    T4 -->|"succeeded"| T5["studio.publish_verify_publication"]
    T4 -->|"processing"| T4
    T5 -->|"YouTubeVideo verified"| PUB["PUBLISHED"]
```

---

## 2. Error-Handling & Retry Matrix

| Failure Scenario | HTTP / Exception | Retryable? | Strategy |
|---|---|---|---|
| **Network drop / timeout** | `ConnectionError`, `Timeout`, `500/502/503/504` | Yes | Query `PUT resumable_upload_uri` with `Content-Range: bytes */<total>` (`308` returns `Range: bytes=0-<last>`). Resume from `<last>+1`. |
| **Worker restart mid-upload** | Celery `WorkerLostError` / SIGTERM | Yes | `acks_late=True`; startup/beat sweep finds `UPLOADING` jobs stale >5 min and enqueues `studio.publish_reconcile`. |
| **Expired OAuth access token** | HTTP `401 Unauthorized` | Yes (once) | Refresh via `refresh_token`, re-encrypt into `YouTubeChannelConnection`, resume chunk upload using existing `resumable_upload_uri`. |
| **Revoked OAuth refresh token** | `RefreshError` (`invalid_grant`) | **No** | Mark `YouTubeChannelConnection.status = REVOKED`, set job `FAILED`, require operator re-authorization. |
| **Upload session expired (>1 week or 404/410)** | HTTP `404` / `410` on `resumable_upload_uri` | Conditional | First run `publish_reconcile` to check if video already exists; only if absent, reset `bytes_uploaded=0` and re-initiate once. |
| **Duplicate Celery task delivery** | Same `PublishingJob.id` / `idempotency_key` | **No-op** | Acquire `select_for_update()` row lock + Redis lock (`publish:lock:{job_id}`); exit immediately if status is already `PROCESSING`, `PUBLISHED`, or `CANCELLED`. |
| **Ambiguous final chunk response** | Timeout on final `200`/`201` response | Reconcile | **Never** blindly re-upload; query `resumable_upload_uri` and `videos.list` / `channels` uploads playlist to check if `videoId` was created. |
| **Upload succeeded, DB update failed** | Local DB error after `videoId` returned | Reconcile | Reconciliation queries channel uploads by title/metadata or `resumable_upload_uri` status, creates `YouTubeVideo`, and marks `PUBLISHED`. |
| **YouTube processing delays** | `processingStatus = "processing"` | Yes | Poll `videos.list(part="status,processingDetails")` with exponential backoff (15s → 30s → 60s → 120s, max 30 min). |
| **Quota exhaustion** | HTTP `403` `quotaExceeded` / `uploadLimitExceeded` | **No (pause)** | Transition job to `UPLOAD_PAUSED` with clear quota-reset message; do not burn remaining quota with retries. |
| **Invalid metadata / rejected video** | HTTP `400` (`badRequest`) | **No** | Transition job to `FAILED` with redacted error; return `ReleasePackageStatus` to `PUBLISH_AUTHORIZED` for operator fix. |

---

## 3. Idempotency & Reconciliation Guarantees
1. **Deterministic Idempotency Key**: `sha256(f"release:{release_package_id}:v{version_number}:channel:{channel_id}")` enforced via `UNIQUE` constraint.
2. **Single Active Job Lock**: PostgreSQL partial unique constraint prevents two concurrent active `PublishingJob`s for the same `YouTubeReleasePackage`.
3. **Byte-Offset Persistence**: After every 5–10 MB chunk (`308 Resume Incomplete`), `bytes_uploaded` and `upload_progress` are committed to PostgreSQL so a worker restart resumes from the exact byte offset without re-uploading from 0%.
4. **Never Blindly Re-Upload**: Any ambiguous failure triggers `studio.publish_reconcile`, which probes the `resumable_upload_uri` and YouTube channel before creating a new upload session.
