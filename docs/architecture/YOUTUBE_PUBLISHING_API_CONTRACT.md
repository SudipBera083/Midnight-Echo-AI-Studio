# YouTube Publishing API Contract — Midnight Echo AI Studio (Phase E.7.53)

> [!IMPORTANT]
> **Design & Readiness Only**: None of the new publishing endpoints below are implemented or active in Phase E.7.53. Existing Release Studio endpoints remain untouched.

---

## 1. Existing Verified Endpoints (Active in Staging)

| Method & Path | Purpose | Status |
|---|---|---|
| `GET /api/v1/youtube/connection-status/` | Existing YouTube connection status | Active |
| `GET /api/v1/youtube/readiness/` | Existing YouTube readiness check | Active |
| `GET, POST /api/v1/projects/<id>/release/` | Retrieve or create `YouTubeReleasePackage` | Active |
| `POST /api/v1/projects/<id>/release/status/` | Transition `draft` / `ready_for_review` / `approved` | Active |
| `POST /api/v1/projects/<id>/release/authorize-publish/` | Stage 1 Publish Authorization (`PUBLISH_AUTHORIZED`) | Active |

---

## 2. Proposed Future Publishing Endpoints (Phase E.7.54+)

All endpoints require `IsAuthenticated`, `IsStudioOperator`, and valid `X-CSRFToken` on unsafe methods.

### A. Channel Connection Management
1. `GET /api/v1/youtube/channels/` — List connected `YouTubeChannelConnection` records (redacted: `id`, `channel_id`, `channel_title`, `status`, `token_expires_at`, `last_verified_at`; **never** tokens).
2. `POST /api/v1/youtube/channels/connect/` — Initiate OAuth 2.0 consent URL with CSRF `state`.
3. `POST /api/v1/youtube/channels/<conn_id>/verify/` — Verify channel identity via `channels.list(mine=True)`.
4. `POST /api/v1/youtube/channels/<conn_id>/disconnect/` — Revoke/delete encrypted tokens.

### B. Stage 2 Publishing Confirmation & Job Control
5. `POST /api/v1/projects/<project_id>/publish/prepare/`
   - **Request**: `{ "channel_connection_id": 1, "privacy_status": "private", "scheduled_publish_at": null, "publication_timezone": "UTC" }`
   - **Response (`201`)**: Creates `PublishingJob` in `PENDING_CONFIRMATION` (does **not** start upload).
6. `POST /api/v1/projects/<project_id>/publish/confirm/`
   - **Request**: `{ "publishing_job_id": 12, "channel_id": "UC...", "privacy_status": "private", "confirm_publish": true }`
   - **Server Checks**: Operator auth + CSRF + `PUBLISH_AUTHORIZED` + 100% readiness + valid video/thumbnail + explicit `confirm_publish: true`.
   - **Response (`202 Accepted`)**: Transitions job to `QUEUED`, records `final_confirmation_operator` + audit log `upload_queued`, enqueues `studio.publish_preflight`.
7. `GET /api/v1/projects/<project_id>/publish/status/`
   - **Response (`200`)**: Current `PublishingJob` (`status`, `upload_progress`, `bytes_uploaded`, `total_bytes`, `last_error`, `youtube_video_id`, `scheduled_publish_at`, `actual_published_at`) + `publication_evidence`.
8. `POST /api/v1/projects/<project_id>/publish/cancel/` — Cancels `PENDING_CONFIRMATION`, `QUEUED`, or `UPLOAD_PAUSED` job cleanly.
9. `POST /api/v1/projects/<project_id>/publish/reconcile/` — Operator-triggered reconciliation (`studio.publish_reconcile`) for `PUBLICATION_UNKNOWN` or `UPLOAD_PAUSED` jobs.
