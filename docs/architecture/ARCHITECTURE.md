# Architecture — Midnight Echo AI Studio

## High-Level Topology

```
frontend/ (React + TypeScript + Vite + Tailwind CSS)
   │  HTTP /api/v1/* (Vite proxy -> 127.0.0.1:8000)
   ▼
core/ (Django 6.1.3 + DRF)
   ├── studio/          # 19 models, state machine, Celery tasks, REST APIs, security
   ├── ai_providers/    # Provider-independent LLM/Music/Video/Image/YouTube/Lyria/Veo interfaces
   ├── agents/          # 14 independent agent classes (Phases 2–6 active) + AgentExecution tracking
   ├── lyrics/          # Preserved MelodyVerse AI app
   └── config/          # Settings, URLs, Celery app
   │
   ├──► SQLite (default) / PostgreSQL (via DATABASE_URL)
   ├──► Redis (Celery broker & result backend)
   ├──► Local Ollama (http://127.0.0.1:11434, Qwen3)
   └──► Google Gemini API (google-genai)
```

## Central Orchestration State Machine

Ordered pipeline stages in `core/studio/state_machine.py`:
1. `IDEA_RESEARCH`
2. `IDEA_GENERATION`
3. `IDEA_VALIDATION`
4. `LYRICS_GENERATION`
5. `LYRICS_VALIDATION`
6. `MUSIC_GENERATION`
7. `AUDIO_VALIDATION`
8. `VIDEO_STORYBOARD`
9. `VIDEO_GENERATION`
10. `VIDEO_ASSEMBLY`
11. `VIDEO_VALIDATION`
12. `THUMBNAIL_GENERATION`
13. `SEO_GENERATION`
14. `FINAL_APPROVAL`
15. `YOUTUBE_UPLOAD`
16. `YOUTUBE_SCHEDULING`
17. `PUBLISHED`
18. `ANALYTICS_MONITORING`

Control states: `FAILED`, `PAUSED`, `WAITING_FOR_USER`, `RETRYING`, `CANCELLED`.

### Prerequisite Gates
- `LYRICS_GENERATION` requires a selected `SongIdea`.
- `MUSIC_GENERATION` requires an approved `LyricsVersion` with a passing `LyricsValidation`.
- `VIDEO_STORYBOARD` requires an approved `MusicGeneration` with a passing `AudioValidation`.
- `VIDEO_ASSEMBLY` requires an approved `VideoStoryboard`.
- `YOUTUBE_UPLOAD` requires `final_approved=True` (when `manual_final_approval_required=True`) and an approved `VideoGeneration` with a passing `VideoValidation`.

## Security & Secret Handling
- Secrets are loaded from `.env` via `python-dotenv` and never stored in `ProviderConfiguration` or `SystemSetting`.
- `studio.security.SecretRedactingFilter` strips API keys and Bearer tokens from logs and `AgentExecution` error records.
- Frontend never receives or embeds API keys.
