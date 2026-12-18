# YouTube Publication Evidence Audit (Phase E.7.62)

| State | `PublishingJobStatus` | `ReleasePackageStatus` | `verified_externally` |
|---|---|---|---|
| Upload HTTP 200/201 received | `PROCESSING` | Unchanged (`PUBLISH_AUTHORIZED`/`UPLOADING`) | `False` |
| Processing succeeded | `PROCESSING` | Unchanged | `False` |
| Verified `private` / `unlisted` video | `PUBLISHED` (with `YouTubeVideo.visibility`) | **Not** set to `PUBLISHED` | `True` (private/unlisted) |
| Verified `scheduled` video | `PUBLICATION_SCHEDULED` | **Not** set to `PUBLISHED` | `True` (scheduled) |
| Verified `public` video | `PUBLISHED` | `PUBLISHED` | `True` (public) |
| Simulated completion | `SIMULATED_COMPLETE` | Unchanged | `False` |
| Ambiguous outcome | `PUBLICATION_UNKNOWN` | Unchanged | `False` |
