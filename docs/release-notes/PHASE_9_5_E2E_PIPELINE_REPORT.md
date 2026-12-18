# Phase 9.5 — End-to-End Music Production Pipeline Report

**Project:** Midnight Echo AI Studio  
**Phase:** 9.5 — End-to-End Music Production Pipeline  
**Branch:** `feature/phase-7-integration`  
**Date:** 2026-12-09  

---

## 1. Architecture

Phase 9.5 integrates Midnight Echo's 18 pipeline stages, existing agents, Phase 9.3 provider registry, Celery background tasks, FFmpeg/FFprobe media pipeline, Phase 9.4 YouTube readiness, and a **Gemini Creative Workspace (Google AI Pro manual workflow)** into one unified production workflow:

- **Unified Orchestrator (`core/studio/orchestrator.py`)**:
  - `ProductionOrchestrator` coordinates all 18 `ORDERED_PIPELINE_STAGES` (`IDEA_RESEARCH` through `ANALYTICS_MONITORING`).
  - Persists per-stage tracking in `ProductionProject.metadata["pipeline_stages"]` and synthesizes `get_pipeline_status(project)` with `status`, `started_at`, `completed_at`, `progress`, `attempt_count`, `error_details`, `failure_category`, `retryable`, `output_references`, and `audit_history`.
  - `run_until_gate()` advances automated stages in sequence and stops cleanly at human approval gates (`WAITING_FOR_USER`), failures (`FAILED`), `PAUSED`, `CANCELLED`, or `PUBLISHED`.
  - Supports `pause`, `resume`, `retry` (with `max_retries` enforcement), and `cancel`.
- **Gemini Creative Workspace (`core/studio/gemini_workspace.py`)**:
  - Designed for the owner's **Google AI Pro** subscription without requiring a Gemini API key, browser automation, scraping, or Google account credentials/cookies.
  - Generates self-contained, placeholder-free prompts for 7 domains: `song_concept`, `lyrics` (Hindi/Bengali/Sanskrit/English), `music_composition`, `audio_generation`, `artwork`, `video_scenes`, and `youtube_seo`.
  - Tracks prompt history and copy counts per project, and supports manual import of generated audio, artwork/thumbnails, video, lyrics, song concepts, and SEO metadata tagged with `source="gemini_manual_import"` and `is_approved=False`.
- **Celery Execution (`core/studio/tasks.py`)**:
  - `run_project_pipeline_task` (`studio.run_project_pipeline`) executes `run_until_gate` with Redis locking (`midnight_echo:lock:pipeline:project:{id}`) and exponential backoff retries.
  - `recover_interrupted_executions()` marks orphaned `RUNNING` `AgentExecution` records (e.g., after a worker restart) as `FAILED` with a retryable message so projects can safely resume from their last completed stage without auto-approving or auto-publishing.
- **Media Pipeline (`core/agents/phase3.py`, `core/agents/video_assembly.py`)**:
  - Uses installed `ffmpeg` and `ffprobe` for EBU R128 audio loudness normalization (`build_ffmpeg_audio_normalize_cmd`), WAV/FFprobe technical validation (`AudioValidationAgent`), scene normalization (`build_ffmpeg_normalize_cmd`), audio/video muxing (`build_ffmpeg_mux_cmd`), and video integrity/blackdetect/freezedetect probing (`VideoValidationAgent`).
- **Provider Registry (`core/ai_providers/registry.py`)**:
  - Priority order: (1) local providers (Ollama), (2) manually generated Gemini content imported by the operator (Google AI Pro workspace), (3) configured free-tier API providers. Paid providers (`lyria`, `veo`, `gemini_image`) remain disabled by default.

---

## 2. Gemini-Assisted Manual Workflow

1. Operator opens the **Gemini Creative Workspace (Google AI Pro)** panel on the Command Center (`OverviewPage.tsx`) and selects a `ProductionProject`.
2. Operator selects a prompt type (e.g., `lyrics`, `music_composition`, `artwork`, `video_scenes`, `youtube_seo`) and clicks **Generate Prompt**.
3. Backend builds a complete, self-contained prompt using real project metadata (title, language, genre, brief, selected song idea, approved lyrics) with zero placeholders, and saves it to project prompt history.
4. Operator clicks **Copy** (tracked via `mark-copied/`), runs the prompt in their supported Gemini (Google AI Pro) interface, and saves/copies the generated output.
5. Operator imports the generated file or text via **Import Gemini Output** (`import-asset/`), which associates the artifact with the project, tags it `gemini_manual_import`, runs technical validation (e.g. `AudioValidationAgent` / Pillow dimensions), and keeps `is_approved=False` until explicitly approved.

---

## 3. API Endpoints

| Method & Path | Permission | Purpose |
|---|---|---|
| `GET /api/v1/command-center/summary/` | `IsAuthenticated`, `IsStudioOperator` | Executive metrics, provider health/readiness, Google AI Pro workspace status, AI usage/cost, YouTube readiness |
| `GET /api/v1/command-center/projects/<project_id>/pipeline-status/` | `IsAuthenticated`, `IsStudioOperator` | 18-stage pipeline status, progress, attempts, errors, and audit history |
| `GET /api/v1/projects/<project_id>/gemini-workspace/` | `IsAuthenticated`, `IsStudioOperator` | Prompt history, prompt types, and imported Gemini assets |
| `POST /api/v1/projects/<project_id>/gemini-workspace/generate-prompt/` | `IsAuthenticated`, `IsStudioOperator` | Generate self-contained Gemini prompt |
| `POST /api/v1/projects/<project_id>/gemini-workspace/mark-copied/` | `IsAuthenticated`, `IsStudioOperator` | Increment prompt copy count in history |
| `POST /api/v1/projects/<project_id>/gemini-workspace/import-asset/` | `IsAuthenticated`, `IsStudioOperator` | Import file/text output from Gemini (`gemini_manual_import`, unapproved) |

---

## 4. Automated Test Results

Executed `core\venv\Scripts\python.exe -m pytest core\studio\test_phase9_5_e2e_pipeline.py core\studio\test_phase9_4_youtube.py core\studio\test_e2e_publishing.py core\studio\test_phase9_1_security.py core\studio\test_phase9_2_tls.py core\studio\test_phase9_3_providers.py -v` (with mocked AI providers and mocked YouTube APIs):

- **Result:** `40 passed in 52.23s`
  - `core/studio/test_phase9_5_e2e_pipeline.py`: 5 passed (E2E orchestration with approval gates & no auto-publish; stage failure/retry/idempotency/worker-restart recovery & Celery lock; provider selection & paid-provider blocking; FFmpeg command builders & Command Center RBAC; Gemini Creative Workspace prompts, copy history, manual import, & RBAC)
  - `core/studio/test_phase9_4_youtube.py`: 9 passed
  - `core/studio/test_e2e_publishing.py`: 2 passed
  - `core/studio/test_phase9_1_security.py`: 12 passed
  - `core/studio/test_phase9_2_tls.py`: 5 passed
  - `core/studio/test_phase9_3_providers.py`: 7 passed
- Frontend build: `npm run build` in `frontend/` (`tsc -b && vite build`) succeeded with exit code 0.

---

## 5. Live Staging Verification (`midnight-echo-staging`)

- **Containers & Volumes:** All 6 staging services (`db`, `redis`, `web`, `worker`, `beat`, `frontend`) running (`db`, `redis`, `web` healthy). All 7 existing Docker volumes preserved intact.
- **Celery + Redis:** `health_ping_task.delay('p95_staging').get(timeout=10)` returned `{'status': 'ok', 'echo': 'p95_staging', ...}` from `worker`.
- **FFmpeg / FFprobe:** `/usr/bin/ffmpeg` and `/usr/bin/ffprobe` verified inside `web`; real synthetic stereo WAV normalized via `ffmpeg -af loudnorm=I=-14.0:TP=-1.5:LRA=11.0` (176,478 bytes).
- **Gemini Creative Workspace & RBAC:**
  - Non-operator `GET /api/v1/projects/{id}/gemini-workspace/` -> `403 Forbidden`.
  - Operator `POST .../generate-prompt/` -> `201 Created`.
  - Operator `POST .../mark-copied/` -> `200 OK` (`copied_count: 1`).
  - Operator `POST .../import-asset/` (FFmpeg-normalized WAV) -> `201 Created` (`source: "gemini_manual_import"`, `validation_passed: True`).
  - `GET /api/v1/command-center/summary/` -> `200 OK` (`google_ai_pro_manual_workspace.enabled: True`, `requires_gemini_api_key: False`).
  - `GET /api/v1/command-center/projects/{id}/pipeline-status/` -> `200 OK` (18 stages returned).
- **Safety:** Temporary staging test records cleaned up immediately; no paid AI API calls, no YouTube OAuth connection, and no video publishing executed.

---

## 6. Remaining Limitations

- Live paid AI media generation (Lyria, Veo, Imagen) and live YouTube OAuth upload were not executed (paid providers remain disabled by default; automated E2E tests use mocked agents/providers).
- When importing audio before lyrics exist on a project, `import_gemini_asset()` creates an unapproved placeholder `LyricsVersion` (`is_approved=False`) to satisfy `MusicGeneration.lyrics_version` non-null constraint; operators still must explicitly approve lyrics and audio before downstream stages.
