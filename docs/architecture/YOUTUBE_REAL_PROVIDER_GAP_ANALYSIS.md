# YouTube Real Provider Gap Analysis (Phase E.7.59)

> [!IMPORTANT]
> **Audit-Only Deliverable**: Compares the Phase E.7.55–E.7.58 `BaseYouTubeUploadProvider` architecture against `YouTubePublisher` and official YouTube Data API v3 requirements.

---

## 1. Capability Matrix

| Capability | Current Status | Evidence / Location | Gap / Required Work |
|---|---|---|---|
| **Provider Abstraction** | **Verified** | `BaseYouTubeUploadProvider` in [youtube_upload_provider.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_upload_provider.py) | Interface is ready for a real implementation. |
| **Safety Kill-Switch** | **Verified** | `YOUTUBE_PUBLISHING_ENABLED = False` + `get_upload_provider()` | Blocks non-simulation providers with zero fallback. |
| **Real Provider Class** | **Missing** | `RealYouTubeUploadProvider(BaseYouTubeUploadProvider)` | Must wrap YouTube Data API v3 resumable HTTP protocol. |
| **OAuth Credential Isolation** | **Partial** | `load_channel_tokens(channel_conn)` exists in `youtube_oauth.py` | `YouTubePublisher._service()` still uses global `SystemSetting` tokens instead of `PublishingJob.channel_connection`. |
| **Resumable Session Initiation** | **Partial** | `YouTubePublisher.upload_video()` uses `MediaFileUpload(resumable=True)` | Runs in a single blocking loop; must be split into `initiate_session()` (`videos.insert?uploadType=resumable`) returning `session_uri`. |
| **Chunked Byte-Range Upload** | **Partial** | `publish_upload_chunks_task` streams bounded chunks for simulation | Real provider must send `PUT <session_uri>` with `Content-Range: bytes <start>-<end>/<total>` and handle `308 Resume Incomplete`. |
| **Offset Reconciliation** | **Missing (Real)** | `query_offset()` implemented only in `SimulatedYouTubeUploadProvider` | Real provider must send `PUT <session_uri>` with `Content-Range: bytes */<total>` and parse `Range: bytes=0-<last>` from HTTP `308`. |
| **Processing Status Polling** | **Partial** | `YouTubePublisher.get_video_status()` calls `videos.list(part="status,processingDetails")` | Must be wrapped in `RealYouTubeUploadProvider.get_processing_status()` and handle `processing` / `succeeded` / `failed` / `terminated`. |
| **Thumbnail Upload** | **Partial** | `YouTubePublisher.upload_thumbnail()` calls `thumbnails.set` | Must be wired into post-processing verification stage after `processingStatus == "succeeded"`. |
| **Metadata & AI Disclosure** | **Partial** | `YouTubePublisher.upload_video()` sets `snippet` + `selfDeclaredMadeForKids=False` | Must also set `status.containsSyntheticMedia = True` when `ai_disclosure_required` is confirmed. |
| **Privacy & Scheduling** | **Verified (Payload)** | `YouTubePublisher.upload_video()` sets `privacyStatus="private"` + `publishAt` when scheduled | Verified in `youtube_oauth.py:500-508`; must be wired through `RealYouTubeUploadProvider` from `confirmation_snapshot`. |
| **Publication Verification** | **Missing (Real)** | `publish_verify_publication_task` currently blocks real mode | Must query `videos.list`, create/update `YouTubeVideo` (`youtube_video_id`, `youtube_url`, `published_at`), and transition `ReleasePackageStatus` to `PUBLISHED` only after verification. |

---

## 2. Prioritized Implementation Roadmap (Future Phase)

1. **P0 — Fix OAuth Storage & Scopes**: Migrate `youtube_connect` / `youtube_oauth_callback` / `youtube_disconnect` to `YouTubeChannelConnection`, bind state to user session, and remove broad `youtube` scope.
2. **P0 — Implement `RealYouTubeUploadProvider`**: Implement `initiate_session`, `upload_chunk` (`Content-Range`), `query_offset` (`308` probe), `finalize_upload`, and `get_processing_status` using `channel_connection` isolated credentials.
3. **P1 — Wire `thumbnails.set` & `YouTubeVideo` Persistence**: Complete `publish_verify_publication_task` for verified real uploads only when `YOUTUBE_PUBLISHING_ENABLED = True`.
4. **P1 — Schedule Beat Reconciliation**: Add `studio.publish_reconcile` to `CELERY_BEAT_SCHEDULE`.
