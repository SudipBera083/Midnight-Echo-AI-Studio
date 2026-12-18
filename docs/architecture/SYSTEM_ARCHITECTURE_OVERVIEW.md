# System Architecture Overview

**Midnight Echo AI Studio** is a modular, human-governed production and publishing platform built on Django/DRF, Celery/Redis, PostgreSQL, React/TypeScript, and a local Playwright Desktop Agent.

---

## 1. High-Level Component Architecture

```mermaid
flowchart TB
    subgraph Client["Frontend (React 19 + TypeScript + Vite)"]
        CC["Overview / Command Center"]
        CW["Creative Workspace"]
        RS["Release Studio"]
        PC["Publishing Console"]
        PM["Publishing Monitor"]
    end

    subgraph Backend["Django 6.1.3 + DRF 3.18.3 (core/)"]
        API["REST APIs\n(studio/, release_views,\npublishing_views, channel_views)"]
        SM["State Machine & Lifecycle\n(state_machine.py,\npublishing_lifecycle.py)"]
        OAuth["YouTubeOAuthManager\n(MultiFernet + YouTubeOAuthState)"]
        Providers["AI & Upload Providers\n(ai_providers/)"]
    end

    subgraph Async["Async Execution"]
        Redis[("Redis\nBroker + Cache Locks")]
        Worker["Celery Worker\n(Publishing & Pipeline Tasks)"]
        Beat["Celery Beat\n(Heartbeat, Monitoring,\npublish_reconcile every 300s)"]
    end

    subgraph Storage["Persistence & Media"]
        PG[("PostgreSQL / SQLite")]
        Media[("MEDIA_ROOT\nAudio, Video Masters, Thumbnails")]
    end

    DA["Desktop Agent (desktop_agent/)\nPlaywright Browser Automation"]

    Client --> API
    DA --> API
    API --> SM --> PG
    API --> OAuth --> PG
    API --> Redis --> Worker
    Beat --> Redis
    Worker --> Providers
    Worker --> PG
    Worker --> Media
```

---

## 2. Core Subsystems

### Django Backend (`core/`)
- **`config/`:** Settings (`CELERY_BEAT_SCHEDULE`, `YOUTUBE_PUBLISHING_ENABLED`, `YOUTUBE_UPLOAD_PROVIDER`, `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY`), Celery app, root URL routing, health endpoints.
- **`studio/`:** Domain models (`ProductionProject`, `LyricsVersion`, `MusicGeneration`, `VideoStoryboard`, `VideoGeneration`, `Thumbnail`, `YouTubeReleasePackage`, `YouTubeChannelConnection`, `YouTubeOAuthState`, `PublishingJob`, `PublishingJobEvent`, `YouTubeVideo`, `DesktopAutomationJob`), lifecycle validators, DRF views, and Celery tasks.
- **`agents/`:** Creative research, timeline planning, video assembly (`FFmpeg`), and Release Studio packaging (`release_studio.py`).
- **`ai_providers/`:** Provider abstractions for Gemini, Lyria, Veo, YouTube OAuth (`youtube_oauth.py`), and resumable YouTube upload (`youtube_upload_provider.py`).

### React Frontend (`frontend/src/`)
- Single-page TypeScript application served by Nginx in staging/production.
- **Command Center & Creative Workspace:** Pipeline status, audio waveform/playback, video timeline, and human-feedback controls.
- **Release Studio (`/release-studio`):** Package readiness scoring, asset selection, AI disclosure confirmation, explicit approval, and publish authorization.
- **Publishing Console (`/publishing-console`):** Two-stage human-controlled preparation (`PENDING_CONFIRMATION`) and final confirmation (`QUEUED`) with Activation Readiness Gate status badges.
- **Publishing Monitor (`/publishing-monitor`):** Live job progress, chunk offsets, event audit trail, and clear simulation vs. external publication badges.

### Desktop Agent (`desktop_agent/`)
- Independent Playwright-based browser automation service that polls/updates `DesktopAutomationJob` records for ChatGPT and Gemini interactions, pausing on `WAITING_FOR_HUMAN_FEEDBACK` for operator review.

### Publishing Simulation & Real-Provider Boundary
- **`BaseYouTubeUploadProvider`:** Shared interface (`initiate_session`, `upload_chunk`, `query_offset`, `finalize_upload`, `get_processing_status`, `verify_publication`).
- **`SimulatedYouTubeUploadProvider`:** Default mode (`YOUTUBE_UPLOAD_PROVIDER = "simulation"`). Streams local chunks, persists offsets, and ends in `SIMULATED_COMPLETE` without external API calls or `YouTubeVideo` creation.
- **`RealYouTubeUploadProvider`:** Implements YouTube Data API v3 resumable upload protocol (`256 KB` chunk alignment, HTTP 308 `Range` reconciliation, `BaseHttpTransport` injection, `videos.list` verification). Blocked fail-closed whenever `YOUTUBE_PUBLISHING_ENABLED = False`.
