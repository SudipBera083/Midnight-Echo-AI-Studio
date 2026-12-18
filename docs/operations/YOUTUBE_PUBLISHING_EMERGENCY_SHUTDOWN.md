# YouTube Publishing Emergency Shutdown Procedure (Phase E.7.63)

## 1. Immediate Containment (Reversible, Preserves Reconciliation State)
1. **Disable Real Publishing**: Ensure `YOUTUBE_PUBLISHING_ENABLED = False` (and `YOUTUBE_UPLOAD_PROVIDER = "simulation"`). Restart `web`, `worker`, and `beat` (`docker compose up -d --no-deps web worker beat`).
   - All new `publish_initiate` / `get_upload_provider("youtube_v3")` calls immediately fail closed with `NON_RETRYABLE`.
   - Existing `PublishingJob` rows, `last_confirmed_offset`, `external_video_id`, and `PublishingJobEvent` records remain intact for reconciliation.
2. **Drain In-Flight Workers**: `docker compose stop -t 60 worker` sends `SIGTERM` so active tasks exit cleanly without losing DB offsets.
3. **Cancel Non-Started / Paused Jobs**: Use `POST /api/v1/publishing/console/<job_id>/cancel/` for `PENDING_CONFIRMATION`, `QUEUED`, or `UPLOAD_PAUSED` jobs.
4. **Revoke Channel Tokens (if credential compromise suspected)**: Call `POST /api/v1/youtube/channels/<id>/disconnect/` (wipes encrypted tokens) and revoke app access in Google Account Security.
