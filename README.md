# Midnight Echo AI Studio

Autonomous AI-Powered YouTube Music Production Platform.

## Phase 1 Foundation

Midnight Echo AI Studio automates the end-to-end YouTube music production lifecycle—from YouTube trend research and multilingual songwriting to audio/video validation, thumbnail/SEO generation, scheduled publishing, and analytics feedback.

### What Is Implemented (Phase 1 & Phase 2)

- **Phase 1 Foundation**: Django 6.1.3 + DRF + Celery + Redis, 19-model SQLite/PostgreSQL schema, organized `media/` storage, secret-redacting logging, 18-stage state machine, and 14-page React + TypeScript + Tailwind CSS dashboard.
- **Phase 2 Creative Intelligence Engine**:
  - **YouTube Research Agent (`YouTubeResearchAgent`)**: Quota-aware YouTube Data API v3 search, video/channel/comment analysis, keyword extraction, and `ResearchReport` persistence.
  - **Gemini Creative Director (`CreativeDirectorAgent`)**: Generates, validates, scores, and ranks 10 original `SongIdea` concepts in JSON.
  - **Qwen3 Lyrics Writer (`LyricsWriterAgent`)**: Multilingual (`Hindi`, `Bengali`, `English`, `Sanskrit`) structured songwriting with version history in `LyricsVersion`.
  - **Independent Lyrics Critic (`LyricsCriticAgent`)**: 100-point rubric evaluation (`>= 85` threshold) with up to 3 automatic revision loops persisted in `LyricsValidation`.
- **Phase 3 Music Production & Audio Intelligence**:
  - **Google Lyria Provider (`LyriaMusicProvider`)**: Stateless Interactions API (`store=False`) supporting `lyria-3-pro-preview` and `lyria-3-clip-preview`.
  - **Music Production Agent (`MusicProductionAgent`)**: 23-field music direction, verbatim-lyrics Lyria prompt, idempotency keys, and versioned storage in `media/audio/<project_id>/<generation_id>/`.
  - **Audio Validation & Approval (`AudioValidationAgent`)**: Objective technical validation (peak/RMS dB, clipping %, silence %, duration, corrupt file checks), protected audio streaming, and manual approval gate.
- **Phase 4 Cinematic Video Production Engine**:
  - **Google Veo Provider (`VeoVideoProvider`) & `GeminiImageProvider`**: Async `models.generate_videos` + `operations.get` polling and optional reference-image generation.
  - **Song Analysis, Video Creative Director & Storyboard (`VideoDirectorAgent`)**: 13-field song analysis, 16-field visual direction, and scene-by-scene `VideoStoryboard` covering the full approved audio duration.
  - **Scene Generation, Assembly & Validation (`VideoProductionAgent`, `VideoAssemblyAgent`, `VideoValidationAgent`)**: Independent scene generation/retry, FFmpeg 16:9 & 9:16 assembly preserving approved audio, and FFprobe/FFmpeg validation + manual approval gate.
- **Phase 5 Thumbnail, SEO & YouTube Publishing Engine**:
  - **Thumbnail Studio (`ThumbnailAgent`, `ThumbnailValidationAgent`)**: Multi-concept 16:9 thumbnail generation and Pillow 1280x720 validation.
  - **SEO Studio (`SEOAgent`, `validate_seo_data`)**: 15-field Gemini SEO generation and YouTube limit/language compliance validation.
  - **Publishing (`YouTubeOAuthManager`, `YouTubePublisher`, `PublishingAgent`)**: Fernet-encrypted OAuth 2.0, resumable upload, UTC scheduling, `private` default, and manual approval gate.
- **Phase 6 YouTube Analytics & Autonomous Production Intelligence**:
  - **YouTube Analytics v2 (`YouTubeAnalyticsProvider`)**: Channel daily, video, traffic-source, geography, and audience retention queries with incremental `yt-analytics.readonly` OAuth scope.
  - **Analytics Intelligence (`AnalyticsAgent`)**: Shorts vs Long-form classification, age-normalized 5-axis scoring, daily Celery Beat sync, advisory insights, and `YouTubeAnalyticsPage`.

## Quick Start

See [ENVIRONMENT_SETUP.md](./ENVIRONMENT_SETUP.md) for full setup instructions.
