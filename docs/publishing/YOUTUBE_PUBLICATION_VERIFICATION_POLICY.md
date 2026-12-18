# YouTube Publication Verification Policy (Phase E.7.61)

- HTTP `200`/`201` on upload completion only transitions `PublishingJob` to `PROCESSING` and persists `external_video_id`.
- `verify_publication()` queries `videos.list(part="snippet,status,processingDetails")` using channel-specific credentials and verifies:
  1. Valid `youtube_video_id`.
  2. `snippet.channelId == channel_conn.channel_id`.
  3. `status.uploadStatus == "processed"`.
  4. `status.privacyStatus` matches expected privacy/schedule.
  5. Authoritative `publishedAt` / `publishAt` timestamp.
- Scheduled videos transition to `PUBLICATION_SCHEDULED` (not `PUBLISHED`).
- Unverified or mismatched responses transition to `PUBLICATION_UNKNOWN`.
- `SIMULATED_COMPLETE` remains strictly isolated from `PUBLISHED`.
