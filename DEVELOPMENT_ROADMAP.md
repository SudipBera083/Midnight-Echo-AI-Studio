# Development Roadmap

## Phase 1: Foundation (Completed)
- Django + DRF backend, Celery + Redis task queue, SQLite/PostgreSQL-compatible schema (19 models).
- React + TypeScript + Vite + Tailwind CSS dark dashboard (14 pages).
- Provider-independent AI layer (`OllamaProvider`, `GeminiProvider`).
- 13-agent registry and central state machine with prerequisite gates.
- Media storage structure and secret-redacting logging.

## Phase 2: Research, Brainstorming & Lyrics (Completed)
- `YouTubeResearchAgent` using YouTube Data API v3 (`YouTubeDataProvider`) with quota tracking and explicit unconfigured status handling.
- `CreativeDirectorAgent` generating & ranking 10 song concepts via Gemini (`GeminiProvider.generate_json()`).
- `LyricsWriterAgent` & `LyricsCriticAgent` using local Ollama Qwen3 (`OllamaProvider`) with 100-point rubric (min 85/100) and up to 3 automatic revision loops.
- Connected REST endpoints and React dashboard pages (`Research`, `Song Ideas`, `Lyrics Studio`).

## Phase 3: Music Production & Audio Validation (Completed)
- `LyriaMusicProvider` (`core/ai_providers/lyria_provider.py`) using Google's Interactions API (`store=False`, `lyria-3-pro-preview` / `lyria-3-clip-preview`).
- `MusicProductionAgent` generating 23-field structured music direction and verbatim-lyrics Lyria prompts, with versioned storage in `media/audio/<project_id>/<generation_id>/`.
- `AudioValidationAgent` performing technical WAV/PCM + FFprobe integrity, clipping, silence, peak/RMS, and duration validation.
- Manual audio approval gate (`approve`, `reject`, `force` with staff user + reason) and connected `MusicProductionPage` & `AudioValidationPage`.

## Phase 4: Video Storyboard, Assembly & Validation (Completed)
- `VeoVideoProvider` (`core/ai_providers/veo_provider.py`) using `google-genai` `models.generate_videos` + `operations.get` polling (`veo-3.1-fast-generate-001` / `veo-3.1-generate-001` / `veo-3.1-lite-generate-001`).
- `GeminiImageProvider` (`core/ai_providers/image_provider.py`) for visual reference images (`IMAGE_GEN_ENABLED`).
- `SongAnalysisAgent`, `VideoCreativeDirectorAgent`, `VideoDirectorAgent` (storyboard covering full audio duration), `VideoProductionAgent` (independent scene generation & scene-level retry), `VideoAssemblyAgent` (FFmpeg 16:9 & 9:16 normalization + audio sync), and `VideoValidationAgent`.
- Connected `VideoProductionPage` and `VideoValidationPage` with manual video approval gate.

## Phase 5: Thumbnails, SEO & Publishing (Completed)
- `ThumbnailAgent` (`GeminiImageProvider`) & `ThumbnailValidationAgent` (Pillow 1280x720, 16:9, <= 2MB, contrast checks).
- `SEOAgent` (`GeminiProvider.generate_json()`) & `validate_seo_data()` (title/description/tags/hashtags/language compliance).
- `YouTubeOAuthManager` (Fernet-encrypted OAuth 2.0 tokens in `SystemSetting`, CSRF state validation, token refresh/revocation) & `YouTubePublisher` (resumable upload, thumbnail upload, playlist assignment, UTC scheduling).
- `PublishingAgent` with manual approval gate (`private` default), duplicate-upload prevention, Celery tasks, and `ThumbnailStudioPage`, `SEOStudioPage`, `PublishingCalendarPage`.

## Phase 6: Analytics & Feedback Loop (Completed)
- `YouTubeAnalyticsProvider` (`core/ai_providers/youtube_analytics.py`) using YouTube Analytics API v2 (`ids=channel==MINE`) with incremental `yt-analytics.readonly` OAuth scope upgrade preserving refresh tokens.
- Models: `VideoAnalyticsSnapshot`, `DailyAnalyticsRecord`, `AnalyticsSyncJob`, `AnalyticsInsight`, `ContentPerformanceProfile` (nullable unavailable metrics, unique constraints).
- Shorts vs Long-form classification, 5-axis age-normalized performance scoring, `AnalyticsAgent` advisory feedback loop, daily Celery Beat sync, and `YouTubeAnalyticsPage`.
