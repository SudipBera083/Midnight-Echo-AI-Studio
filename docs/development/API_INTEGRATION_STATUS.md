# API & Integration Status

| Integration / Service | Phase | Phase 1 Status | Notes |
| --- | --- | --- | --- |
| Django REST API (`/api/v1/*`) | Phase 1 | Active | All 19 models, overview, agents, health endpoints |
| SQLite / PostgreSQL (`dj-database-url`) | Phase 1 | Active | SQLite migrated (`core/db.sqlite3`) |
| Celery + Redis | Phase 1 | Configured | `config/celery.py` + `studio.tasks`; requires running Redis server for async worker |
| Ollama (`Qwen3`) | Phase 1 | Client Active | `OllamaProvider` queries `/api/tags` and `/api/generate`; requires local Ollama daemon |
| Google Gemini (`google-genai`) | Phase 1 | Adapter Active | `GeminiProvider` + existing `lyrics/services/gemini_service.py` |
| YouTube Data API v3 (Research) | Phase 2 | Active (`YouTubeDataProvider`) | Searches music videos, fetches metadata/channels/comments, tracks quota; requires `YOUTUBE_API_KEY` |
| Gemini Creative Director | Phase 2 | Active (`GeminiProvider.generate_json`) | Generates & ranks 10 `SongIdea` concepts; requires `GEMINI_API_KEY` |
| Qwen3 Lyrics Writer & Critic | Phase 2 | Active (`OllamaProvider`) | Multilingual lyrics + 100-pt critic with max 3 revisions; requires local Ollama daemon |
| YouTube Data API v3 (Upload/OAuth) | Phase 5 | Mock-Tested / Unconfigured (`YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` unset) | Least-privilege OAuth 2.0 (`youtube.upload`, `youtube`), Fernet-encrypted token storage, resumable upload; requires client secrets JSON for live channel publishing |
| Thumbnail Generation & Validation | Phase 5 | Mock-Tested (`IMAGE_GEN_ENABLED=false`) / Pillow Unit-Tested | `ThumbnailAgent` generates 2 concepts; `ThumbnailValidationAgent` validates 1280x720 16:9 via Pillow |
| SEO Generation & Validation | Phase 5 | Mock-Tested (`SEOAgent`) / Unit-Tested (`validate_seo_data`) | Uses `GeminiProvider.generate_json()` and compliance checks |
| YouTube Analytics API v2 | Phase 6 | Mock-Tested / Unconfigured (`yt-analytics.readonly` requires connected OAuth channel) | `YouTubeAnalyticsProvider` (`ids=channel==MINE`); handles quota, missing scope (`permission_required`), empty reports, and NULL metrics |
| Google Lyria (`lyria-3-pro-preview`) | Phase 3 | Mock-Tested / Unconfigured (`LYRIA_ENABLED=false`) | Uses Gemini Platform Interactions API (`store=False`); unit/mock-tested in `test_phase3.py`; requires `LYRIA_ENABLED=true` and `LYRIA_API_KEY` or Vertex AI credentials for live calls |
| Audio Validation (`AudioValidationAgent`) | Phase 3 | Unit-Tested (WAV/PCM) / `ffprobe` optional | Pure-Python WAV/PCM analyzer verified on synthetic fixtures; `ffprobe` not installed on local Windows host for non-WAV decoding; lyric transcription `unavailable` |
| Google Veo (`veo-3.1-fast-generate-001`) | Phase 4 | Mock-Tested / Unconfigured (`VEO_ENABLED=false`) | Async `models.generate_videos` + `operations.get` polling; requires `VEO_ENABLED=true` and Vertex AI or API key credentials |
| Reference Image Gen (`imagen-3.0-generate-002`) | Phase 4 | Unconfigured (`IMAGE_GEN_ENABLED=false`) | Explicitly reports unconfigured status when disabled; never generates fake images |
| FFmpeg / FFprobe Video Assembly & Validation | Phase 4 | Mock-Tested / Host Binary Missing | `VideoAssemblyAgent` & `VideoValidationAgent` require `ffmpeg` & `ffprobe` on host PATH for live execution |
