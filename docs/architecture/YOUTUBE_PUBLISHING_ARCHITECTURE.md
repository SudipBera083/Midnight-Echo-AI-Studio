# YouTube Publishing Architecture — Midnight Echo AI Studio (Phase E.7.53)

> [!IMPORTANT]
> **Design & Readiness Only**: This document defines the target architecture for integrating official YouTube Data API v3 publishing into Midnight Echo AI Studio. No publishing, OAuth, or upload code is executed or enabled in Phase E.7.53.

---

## 1. Verified Existing Components vs. Proposed Extensions

| Component | Current Verified State | Proposed Future Extension |
|---|---|---|
| **Release State Model** | `YouTubeReleasePackage` + `ReleasePackageStatus` (`draft`, `ready_for_review`, `approved`, `publish_authorized`, `uploading`, `published`, `publication_unknown`) in [models.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/models.py#L940-L1010) | Keep `YouTubeReleasePackage` as the single source of truth for creative metadata, AI disclosure, and Stage 1 authorization |
| **Evidence Resolver** | `resolve_publication_evidence` in [release_studio.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/agents/release_studio.py#L186-L254) | Extend to also surface active `PublishingJob` state (`PROCESSING`, `PUBLICATION_SCHEDULED`, `FAILED`, etc.) |
| **OAuth & API Client** | `YouTubeOAuthManager` + `YouTubePublisher` in [youtube_oauth.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_oauth.py) | Upgrade token persistence from single `SystemSetting` row to `YouTubeChannelConnection` model |
| **Publishing Job Model** | Legacy `PublishingJob` in [models.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/models.py#L583-L606) requires `VideoGeneration`, `Thumbnail`, `SEOData` | Add nullable `release_package` + `channel_connection` FKs, dedicated `PublishingJobStatus`, operator confirmation fields, and make legacy `seo_data`/`video_generation` nullable for Release Studio jobs |
| **Celery Tasks** | `publish_youtube_task` in [tasks.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/studio/tasks.py#L668-L694) | Split into preflight, upload initiation, resumable continuation, processing verification, publication verification, and reconciliation tasks |
| **Release Studio UI** | [ReleaseStudioPage.tsx](file:///C:/Users/sudip/Desktop/youtube/codebase/frontend/src/pages/ReleaseStudioPage.tsx) | Add Stage 2 Publishing Console (channel identity check, privacy/schedule, final confirmation modal, live upload/processing status) |

---

## 2. System Architecture Diagram

```mermaid
flowchart LR
    OP["Authorized Operator"] -->|"1. Stage 1 Approval & Auth"| RS["Release Studio UI"]
    OP -->|"2. Stage 2 Final Confirm"| RS
    RS -->|"POST /api/v1/projects/:id/publish/confirm/"| API["Django + DRF Views"]
    API -->|"Validate Release + Channel + Confirm"| DB[("PostgreSQL")]
    API -->|"Enqueue Preflight"| Q[("Redis / Celery")]
    Q --> W1["Preflight Task"]
    W1 --> W2["Upload Initiation Task"]
    W2 -->|"Resumable Session URI"| YT["YouTube Data API v3"]
    W2 --> W3["Chunk Continuation Task"]
    W3 -->|"5-10 MB Chunks"| YT
    W3 --> W4["Processing & Publication Verify"]
    W4 -->|"videos.list + thumbnails.set"| YT
    W4 -->|"Update YouTubeVideo + ReleasePackage"| DB
```

---

## 3. Database Entity Relationships

```mermaid
erDiagram
    ProductionProject ||--o| YouTubeReleasePackage : "has release"
    YouTubeReleasePackage ||--o{ PublishingJob : "publishes via"
    YouTubeChannelConnection ||--o{ PublishingJob : "targets channel"
    YouTubeVideo ||--o{ PublishingJob : "verifies external video"
    ProductionProject ||--o{ YouTubeVideo : "owns"

    YouTubeChannelConnection {
        bigint id PK
        string channel_id UK
        string channel_title
        text encrypted_credentials
        string status
        datetime token_expires_at
        string connected_by
        datetime last_verified_at
    }

    PublishingJob {
        bigint id PK
        bigint release_package_id FK
        bigint channel_connection_id FK
        bigint youtube_video_id FK
        string idempotency_key UK
        string status
        text resumable_upload_uri
        bigint bytes_uploaded
        bigint total_bytes
        int upload_progress
        int retry_count
        string privacy_status
        datetime scheduled_publish_at
        datetime actual_published_at
        string initiating_operator
        string final_confirmation_operator
        text last_error
    }
```

### Recommended Constraints & Indexes on `PublishingJob`
- `idempotency_key`: `unique=True` (e.g. `sha256(f"rel:{release_package_id}:v{version_number}:ch:{channel_id}")`).
- Partial/conditional uniqueness (PostgreSQL `UniqueConstraint`): at most one active (`PENDING_CONFIRMATION`, `QUEUED`, `UPLOADING`, `UPLOAD_PAUSED`, `PROCESSING`, `PUBLICATION_SCHEDULED`) `PublishingJob` per `release_package` to prevent concurrent duplicate uploads.
- Composite index on `(status, updated_at)` for Celery recovery/reconciliation sweeps.
- Composite index on `(release_package, created_at)` for Release Studio history lookups.

---

## 4. Publishing Job Lifecycle & Interaction with `ReleasePackageStatus`

```mermaid
stateDiagram-v2
    [*] --> PENDING_CONFIRMATION : Operator initiates publish
    PENDING_CONFIRMATION --> QUEUED : Stage 2 explicit confirm
    PENDING_CONFIRMATION --> CANCELLED : Operator cancels
    QUEUED --> UPLOADING : Preflight passes + URI created
    QUEUED --> FAILED : Preflight fails (non-retryable)
    UPLOADING --> UPLOAD_PAUSED : Transient network/token pause
    UPLOAD_PAUSED --> UPLOADING : Resume from byte offset
    UPLOADING --> PROCESSING : 100% bytes uploaded (videoId returned)
    UPLOADING --> PUBLICATION_UNKNOWN : Ambiguous response / session lost
    PROCESSING --> PUBLICATION_SCHEDULED : Private + future publishAt verified
    PROCESSING --> PUBLISHED : Public/Unlisted/Private processed & verified
    PROCESSING --> FAILED : YouTube processing rejected/failed
    PUBLICATION_SCHEDULED --> PUBLISHED : Scheduled publishAt reached & verified
    PUBLICATION_UNKNOWN --> PUBLISHED : Reconciliation finds YouTubeVideo
    PUBLICATION_UNKNOWN --> FAILED : Reconciliation confirms no upload
```

### Interaction with `ReleasePackageStatus`
- `PublishingJob` tracks **execution**, while `ReleasePackageStatus` tracks **release governance**:
  - `PUBLISH_AUTHORIZED` → prerequisite to create `PublishingJob` (`PENDING_CONFIRMATION` → `QUEUED`).
  - `UPLOADING` / `PROCESSING` / `PUBLICATION_SCHEDULED` on `PublishingJob` → `ReleasePackageStatus.UPLOADING`.
  - `PublishingJob.PUBLISHED` (with verified `YouTubeVideo.youtube_video_id` + `published_at`) → `ReleasePackageStatus.PUBLISHED`.
  - `PublishingJob.PUBLICATION_UNKNOWN` → `ReleasePackageStatus.PUBLICATION_UNKNOWN`.
  - `PublishingJob.FAILED` / `CANCELLED` → `ReleasePackageStatus` returns to `PUBLISH_AUTHORIZED` so the operator can inspect and re-confirm cleanly.

---

## 5. Upload Service & Celery Task Pipeline

1. **Preflight Validation (`studio.publish_preflight`)**: Verifies `YouTubeReleasePackage.status == PUBLISH_AUTHORIZED`, Stage 2 confirmation operator recorded, `YouTubeChannelConnection` active/refreshable, assembly master file exists and passes `ffprobe` integrity check, thumbnail ≤ 2 MB, metadata within YouTube limits (title ≤ 100 chars, description ≤ 5000 chars, tags ≤ 500 chars total).
2. **Upload Initiation (`studio.publish_initiate`)**: Calls `videos.insert` (`uploadType=resumable`) with `part=snippet,status` (including `selfDeclaredMadeForKids=false` and `containsSyntheticMedia=true` when `ai_disclosure_required` is set) and persists `resumable_upload_uri` + `total_bytes` immediately before sending chunks.
3. **Resumable Chunk Continuation (`studio.publish_upload_chunks`)**: Streams 5–10 MB chunks, updating `bytes_uploaded` and `upload_progress` after each chunk.
4. **Processing & Thumbnail (`studio.publish_verify_processing`)**: Polls `videos.list(part="status,processingDetails")` with exponential backoff; once `processingStatus == "succeeded"`, uploads `selected_thumbnail` via `thumbnails.set` and optionally inserts pinned comment.
5. **Publication Verification (`studio.publish_verify_publication`)**: Creates/updates `YouTubeVideo` with `youtube_video_id`, `youtube_url`, `visibility`, `published_at` / `scheduled_publish_at`, and transitions `ReleasePackageStatus` to `PUBLISHED` only after verification.
6. **Failure Reconciliation (`studio.publish_reconcile`)**: On ambiguous errors or worker crash, queries YouTube (`videos.list` / `search.list(forMine=True)` or `PUT` `Content-Range: bytes */*` to `resumable_upload_uri`) before deciding whether to resume, mark `PUBLISHED`, or mark `FAILED`.

---

## 6. Release Studio Integration Design (Future UI)
The Stage 2 Publishing Panel in [ReleaseStudioPage.tsx](file:///C:/Users/sudip/Desktop/youtube/codebase/frontend/src/pages/ReleaseStudioPage.tsx) will present an 11-point pre-publish checklist:
1. Release package readiness (`100/100`)
2. YouTube account connection status
3. Channel identity confirmation (channel title + ID)
4. Selected video master (`V3 Clean Master` or `V4 Clean Master`)
5. Selected 1280×720 thumbnail
6. Title & description review
7. Tags & YouTube category (`Music`, ID `10`)
8. AI disclosure (`containsSyntheticMedia`)
9. Privacy selection (`private` default, `unlisted`, `public`)
10. Optional scheduling (future UTC timestamp)
11. Final publishing confirmation modal (explicit operator action, never automatic).
