# YouTube Quota Management (Phase E.7.61)

- Default daily quota: `10,000` units/day (`YOUTUBE_DAILY_QUOTA_LIMIT`).
- Estimated cost per release: `videos.insert` (~1,600 units) + `thumbnails.set` (~50 units) + `videos.list` (~1 unit/poll) ≈ `1,655–1,705` units (~5 uploads/day).
- `403 quotaExceeded` / `uploadLimitExceeded` maps to `UploadErrorClassification.QUOTA_EXCEEDED` and pauses the job (`UPLOAD_PAUSED`), preventing retry loops that waste remaining quota.
- Paid quota increases are not enabled.
