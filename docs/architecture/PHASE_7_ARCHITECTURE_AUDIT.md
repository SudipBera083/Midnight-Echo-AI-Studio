# Phase 7 Architecture Audit — Midnight Echo AI Studio

**Audit Date:** 2026-12-09  
**Starting Commit:** `de97914e95b1393baf380f8182731dd45dd11086`  
**Branch:** `feature/phase-7-integration`

---

## 1. Existing Agent Inventory

There are **14 registered agent classes** in `core/agents/registry.py` (`AGENT_CLASSES`), plus **3 specialized sub-agents** invoked directly by phase workflows (**17 agent classes total**):

| # | Agent Class | Module | Stage | Provider | Status |
| --- | --- | --- | --- | --- | --- |
| 1 | `YouTubeResearchAgent` | `agents/phase2.py` | `IDEA_RESEARCH` | `youtube_data_api` | Active (Phase 2) |
| 2 | `CreativeDirectorAgent` | `agents/phase2.py` | `IDEA_GENERATION` | `gemini` | Active (Phase 2) |
| 3 | `LyricsWriterAgent` | `agents/phase2.py` | `LYRICS_GENERATION` | `ollama` | Active (Phase 2) |
| 4 | `LyricsCriticAgent` | `agents/phase2.py` | `LYRICS_VALIDATION` | `ollama` | Active (Phase 2) |
| 5 | `MusicProductionAgent` | `agents/phase3.py` | `MUSIC_GENERATION` | `lyria` | Active (Phase 3) |
| 6 | `AudioValidationAgent` | `agents/phase3.py` | `AUDIO_VALIDATION` | `ffprobe` / stdlib `wave` | Active (Phase 3) |
| 7 | `VideoDirectorAgent` | `agents/phase4.py` | `VIDEO_STORYBOARD` | `gemini` | Active (Phase 4) |
| 8 | `VideoProductionAgent` | `agents/phase4.py` | `VIDEO_GENERATION` | `veo` | Active (Phase 4) |
| 9 | `VideoAssemblyAgent` | `agents/video_assembly.py` | `VIDEO_ASSEMBLY` | `ffmpeg` | Active (Phase 4) |
| 10 | `VideoValidationAgent` | `agents/video_assembly.py` | `VIDEO_VALIDATION` | `ffprobe` / `ffmpeg` | Active (Phase 4) |
| 11 | `ThumbnailAgent` | `agents/phase5.py` | `THUMBNAIL_GENERATION` | `gemini_image` | Active (Phase 5) |
| 12 | `SEOAgent` | `agents/phase5.py` | `SEO_GENERATION` | `gemini` | Active (Phase 5) |
| 13 | `PublishingAgent` | `agents/publishing.py` | `YOUTUBE_UPLOAD` | `youtube_data_api` | Active (Phase 5) |
| 14 | `AnalyticsAgent` | `agents/phase6.py` | `ANALYTICS_MONITORING` | `youtube_analytics_v2` | Active (Phase 6) |
| 15 | `SongAnalysisAgent` (sub-agent) | `agents/phase4.py` | `VIDEO_STORYBOARD` | `gemini` | Active (invoked by `VideoDirectorAgent`) |
| 16 | `VideoCreativeDirectorAgent` (sub-agent) | `agents/phase4.py` | `VIDEO_STORYBOARD` | `gemini` | Active (invoked by `VideoDirectorAgent`) |
| 17 | `ThumbnailValidationAgent` (sub-agent) | `agents/phase5.py` | `THUMBNAIL_GENERATION` | `pillow` | Active (invoked via view/task) |

---

## 2. Agent Responsibilities
- **Phase 2 (`phase2.py`)**: Trend research (`YouTubeResearchAgent`), 10-concept ideation/ranking (`CreativeDirectorAgent`), multilingual songwriting (`LyricsWriterAgent`), 100-point critic with 3-revision loop (`LyricsCriticAgent`).
- **Phase 3 (`phase3.py`)**: 23-field music direction + Lyria audio generation (`MusicProductionAgent`), objective WAV/FFprobe validation (`AudioValidationAgent`).
- **Phase 4 (`phase4.py`, `video_assembly.py`)**: Song visual analysis (`SongAnalysisAgent`), 16-field visual direction (`VideoCreativeDirectorAgent`), full-duration storyboard + reference images (`VideoDirectorAgent`), per-scene Veo generation (`VideoProductionAgent`), FFmpeg 16:9/9:16 assembly (`VideoAssemblyAgent`), FFprobe/FFmpeg validation (`VideoValidationAgent`).
- **Phase 5 (`phase5.py`, `publishing.py`)**: 2-concept 16:9 thumbnails (`ThumbnailAgent`), Pillow 1280x720 validation (`ThumbnailValidationAgent`), 15-field SEO + compliance (`SEOAgent`), resumable OAuth 2.0 YouTube upload & scheduling (`PublishingAgent`).
- **Phase 6 (`phase6.py`)**: YouTube Analytics v2 sync, Shorts/Long-form classification, 5-axis age-normalized scoring, advisory insights & feedback (`AnalyticsAgent`).

---

## 3. Existing Pipeline Stages (`PipelineState` & `ORDERED_PIPELINE_STAGES`)
18 ordered stages in `core/studio/state_machine.py`:
`IDEA_RESEARCH` → `IDEA_GENERATION` → `IDEA_VALIDATION` → `LYRICS_GENERATION` → `LYRICS_VALIDATION` → `MUSIC_GENERATION` → `AUDIO_VALIDATION` → `VIDEO_STORYBOARD` → `VIDEO_GENERATION` → `VIDEO_ASSEMBLY` → `VIDEO_VALIDATION` → `THUMBNAIL_GENERATION` → `SEO_GENERATION` → `FINAL_APPROVAL` → `YOUTUBE_UPLOAD` → `YOUTUBE_SCHEDULING` → `PUBLISHED` → `ANALYTICS_MONITORING`.  
5 control states: `FAILED`, `PAUSED`, `WAITING_FOR_USER`, `RETRYING`, `CANCELLED`.

---

## 4. Existing State Transitions
- `transition_project(project, target_state, error_message)` uses `select_for_update()` atomic locking and `can_transition()` + `check_prerequisite_gate()`.
- Supports pause (`PAUSED`), resume (to `previous_state`), retry (`RETRYING` → `previous_state`), cancel (`CANCELLED`, terminal), waiting (`WAITING_FOR_USER`), and failure (`FAILED`).

---

## 5. Missing Integrations & Orchestration Gaps
1. **No Unified Central `ProductionOrchestrator`**: Stage execution is currently scattered across individual DRF ViewSet actions (`start_research`, `generate_ideas`, `generate_lyrics`, `generate_music`, etc.) and standalone Celery tasks rather than one unified `ProductionOrchestrator` coordinating the entire 18-stage lifecycle.
2. **Inconsistent Gate Checks in `state_machine.py`**:
   - `VIDEO_ASSEMBLY` requires `storyboard.is_approved=True`, though `VideoDirectorAgent` leaves `is_approved=False` and `VideoProductionAgent` only checks storyboard existence.
   - `THUMBNAIL_GENERATION` and `SEO_GENERATION` lack explicit `VideoGeneration(is_approved=True)` gates in `check_prerequisite_gate()`.
   - `YOUTUBE_UPLOAD` does not yet verify `Thumbnail(is_selected=True, validation_passed=True)`, `SEOData(is_approved=True, validation_passed=True)`, and `PublishingJob(is_approved=True)` inside `check_prerequisite_gate()`.
3. **Standardized Stage Result Contract**: Individual agents return `AgentResult`, but there is no unified orchestrator result contract (`status`, `production_project_id`, `stage`, `execution_id`, `output_artifact`, `error`, `started_at`, `completed_at`).
4. **External Environment Dependencies (Local Host)**: `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false`, `YOUTUBE_API_KEY` empty, `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` empty, Ollama/Redis/FFmpeg not running locally.

---

## 6. Duplicate Functionality
- `core/lyrics/services/gemini_service.py` (legacy Phase 0 MelodyVerse AI) coexists alongside `core/ai_providers/gemini_provider.py` (studio provider). Both are intentionally preserved so legacy `lyrics` views remain intact.
- `studio.tasks` triggers `DuplicateTaskNameWarning` in pytest when imported via both `studio.tasks` and Celery autodiscovery; task names are functional, and orchestrator tasks should use unique explicit names.

---

## 7. Failure-Handling Gaps
1. **Error Classification**: `ProviderQuotaError`, `ProviderUnavailableError`, `TimeoutError`, and `PermissionError` are not uniformly classified by a central orchestrator into **retryable** (`RETRYING` / Celery backoff) vs **user-action-required** (`WAITING_FOR_USER`, e.g., missing OAuth scope, expired token, missing approval) vs **terminal failure** (`FAILED`).
2. **Artifact Preservation**: While individual models preserve versions, there was no central orchestrator guarantee that `advance()` / `retry()` reuses existing validated artifacts without re-invoking expensive upstream providers.

---

## 8. Existing API Endpoints
- Projects & Pipeline: `/api/v1/projects/` (+ `pause`, `resume`, `retry`, `cancel`, `advance`, `approve`, `start-research`, `generate-ideas`, `rank-ideas`, `generate-lyrics`, `generate-music`, `music-generations`, `music-direction`, `audio-comparison`, `generate-storyboard`, `generate-scenes`, `assemble-video`, `generate-thumbnails`, `thumbnails`, `generate-seo`, `seo`, `publishing-preview`, `approve-publishing`, `publish`)
- Stage Resources: `/research-reports/`, `/song-ideas/` (+ `select`), `/lyrics-versions/` (+ `validate`, `approve`), `/lyrics-validations/`, `/music-generations/` (+ `regenerate`, `validate`, `validation`, `select`, `approve`, `reject`, `audio`), `/audio-validations/`, `/video-storyboards/`, `/video-scenes/` (+ `regenerate`), `/video-generations/` (+ `validate`, `validation`, `approve`, `reject`, `stream`), `/video-validations/`, `/thumbnails/` (+ `validate`, `select`, `image`), `/seo-data/` (+ `validate`, `approve`), `/publishing-jobs/` (+ `retry`), `/youtube-videos/`, `/analytics-snapshots/`, `/agent-executions/`, `/provider-configs/`, `/system-settings/`
- YouTube & Health: `/youtube/connection-status/`, `/youtube/connect/`, `/youtube/oauth-callback/`, `/youtube/disconnect/`, `/overview/`, `/agents/`, `/health/`
- Analytics: `/analytics/overview/`, `/channel/`, `/videos/`, `/trends/`, `/content-comparison/`, `/insights/`, `/recommendations/`, `/sync-status/`, `/sync-history/`, `/sync/`, `/generate-insights/`, `/generate-recommendations/`

---

## 9. Provider Dependencies
- `YouTubeDataProvider` (`YOUTUBE_API_KEY`)
- `GeminiProvider` (`GEMINI_API_KEY`)
- `OllamaProvider` (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`)
- `LyriaMusicProvider` (`LYRIA_ENABLED`, `LYRIA_API_KEY` / Vertex AI)
- `VeoVideoProvider` (`VEO_ENABLED`, `VEO_PROJECT_ID` / `VEO_API_KEY`)
- `GeminiImageProvider` (`IMAGE_GEN_ENABLED`, `GEMINI_API_KEY`)
- `YouTubeOAuthManager` & `YouTubePublisher` (`YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`, Fernet encrypted tokens)
- `YouTubeAnalyticsProvider` (`yt-analytics.readonly` scope)
- Host binaries: `ffmpeg`, `ffprobe`

---

## 10. Recommended Integration Architecture
Implement **`ProductionOrchestrator`** (`core/studio/orchestrator.py`) as the single coordination engine over the existing `ORDERED_PIPELINE_STAGES`:
1. **Stage Dispatch**: Maps each `PipelineState` to its existing agent/workflow (`YouTubeResearchAgent`, `CreativeDirectorAgent`, `run_lyrics_with_critic_loop`, `MusicProductionAgent`, `AudioValidationAgent`, `VideoDirectorAgent`, `VideoProductionAgent`, `VideoAssemblyAgent`, `VideoValidationAgent`, `ThumbnailAgent` + `ThumbnailValidationAgent`, `SEOAgent`, `PublishingAgent`, `AnalyticsAgent`).
2. **Approval & Validation Gates**: Enforce strict gates at `IDEA_VALIDATION`, `LYRICS_VALIDATION`, `AUDIO_VALIDATION`, `VIDEO_VALIDATION`, `THUMBNAIL_GENERATION`, `SEO_GENERATION`, and `FINAL_APPROVAL`—transitioning to `WAITING_FOR_USER` when human approval or OAuth authorization is required, never bypassing gates or auto-publishing.
3. **Failure Classification & Recovery**:
   - **Retryable** (`TimeoutError`, `ConnectionError`, transient 5xx) → preserve artifacts, record `AgentExecution`, allow safe retry without regenerating upstream approved outputs.
   - **User-Action Required** (`ProviderQuotaError`, `ProviderUnavailableError` when unconfigured, OAuth expired/revoked, `permission_required`, validation failed) → transition to `WAITING_FOR_USER` or `FAILED` with clear actionable message; preserve all prior artifacts.
   - **Duplicate Prevention**: Cache stage lock + `idempotency_key` + check for already-completed/approved artifacts before executing.
4. **Standardized `StageResult` Contract**: Every orchestrator stage returns `status`, `production_project_id`, `stage`, `execution_id`, `output_artifact`, `error`, `started_at`, `completed_at`.
