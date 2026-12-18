# Phase 9.3 — AI Provider Integration Readiness Report

**Repository**: `Midnight-Echo-AI-Studio`
**Branch**: `feature/phase-7-integration`
**Status**: **PROVIDER ARCHITECTURE HARDENED & UNIT/INTEGRATION TESTED — LIVE CLOUD/LOCAL MODEL CALLS NOT EXECUTED (UNCONFIGURED / OFFLINE)**

---

## 1. Provider Capability Matrix & Audit

| Provider | Category | Mode | Paid Billing Required | Free Tier / Local | Model Config | Required Env Vars | Timeout & Retry | Auth & Quota Status (Current Env) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Ollama** (`ollama_provider.py`) | `llm` | Local | No | Yes (Local) | `OLLAMA_MODEL` (`qwen3:8b`) | `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT_SECONDS` | `OLLAMA_TIMEOUT_SECONDS`, exponential backoff (`OLLAMA_MAX_RETRIES`, default `1`) | **Not installed / offline** (`http://127.0.0.1:11434` refused; `ollama` binary absent on host & container) |
| **Google Gemini** (`gemini_provider.py`) | `llm` | Free Tier Cloud | Optional (Free tier available) | Yes (Free tier) | `GEMINI_MODEL` (`gemini-2.5-flash`) | `GEMINI_API_KEY`, `GEMINI_MODEL` | `GEMINI_TIMEOUT_SECONDS` (30s), exponential backoff (`GEMINI_MAX_RETRIES=2`), `429` → `ProviderQuotaError` | **Unconfigured** (`GEMINI_API_KEY` unset on host and empty in `.env.staging`) |
| **Google Lyria** (`lyria_provider.py`) | `music` | Paid Cloud | Yes | No | `LYRIA_MODEL` (`lyria-3-pro-preview`, `lyria-3-clip-preview`) | `LYRIA_ENABLED`, `LYRIA_API_KEY` / `LYRIA_PROJECT_ID` | `LYRIA_TIMEOUT` (120s), exponential backoff (`LYRIA_MAX_RETRIES=2`), `429` → `ProviderQuotaError` | **Disabled by default** (`LYRIA_ENABLED=false`) |
| **Google Veo** (`veo_provider.py`) | `video` | Paid Cloud | Yes | No | `VEO_MODEL` (`veo-3.1-fast-generate-001`, etc.) | `VEO_ENABLED`, `VEO_API_KEY` / `VEO_PROJECT_ID` | `VEO_TIMEOUT` (300s), poll interval 5s, exponential backoff (`VEO_MAX_RETRIES=2`) | **Disabled by default** (`VEO_ENABLED=false`) |
| **Google Imagen** (`image_provider.py`) | `image` | Paid Cloud | Yes | No | `IMAGE_GEN_MODEL` (`imagen-3.0-generate-002`) | `IMAGE_GEN_ENABLED`, `GEMINI_API_KEY` | SDK client close in `finally`, `429` → `ProviderQuotaError` | **Disabled by default** (`IMAGE_GEN_ENABLED=false`) |

---

## 2. Media Pipeline Compatibility Audit

- **FFmpeg & FFprobe**:
  - **Staging `web` container**: `/usr/bin/ffmpeg` and `/usr/bin/ffprobe` are **installed and available**.
  - **Windows host**: `ffmpeg` and `ffprobe` are **not** on the host `PATH` (unit tests mock `shutil.which` / `subprocess.run`).
  - `core/agents/video_assembly.py` uses `ffmpeg` for scene normalization/concatenation/muxing and `ffprobe` + `blackdetect`/`freezedetect` for video validation.
  - `core/agents/phase3.py` uses `ffprobe` for non-WAV audio probing; WAV files are also analyzed directly.
- **Image / Thumbnail Generation**: `core/agents/phase5.py` uses `Pillow` (`PIL.Image`, `PIL.ImageStat`) for validation and image handling; AI generation requires `IMAGE_GEN_ENABLED=true` (`GeminiImageProvider`).
- **Audio Normalization & Subtitles**: Video stream normalization (`build_ffmpeg_normalize_cmd`) is implemented; dedicated standalone audio loudness normalization (`loudnorm`) and subtitle/SRT generation agents are not yet implemented.

---

## 3. Architecture & Zero-Cost-First Implementation

- **Structured Provider Interface (`core/ai_providers/base.py`)**:
  - Added `ProviderCapability` dataclass and structured fields (`code`, `provider`, `retryable`, `http_status`, `to_dict()`) to `ProviderError`, `ProviderQuotaError`, `ProviderUnavailableError`, and `ProviderTimeoutError`.
- **Capability Registry & Zero-Cost-First Selection (`core/ai_providers/registry.py`)**:
  - Added `PROVIDER_CAPABILITIES`, `get_provider_capabilities()`, `get_provider_instance()`, `select_provider(category, allow_paid=False)`, `record_provider_usage()`, and `get_provider_readiness_summary()`.
  - `select_provider(..., allow_paid=False)` ranks `local` → `free_tier` and **never selects or silently falls back to paid providers (`lyria`, `veo`, `gemini_image`)**.
- **Gemini & Ollama Hardening (`core/ai_providers/gemini_provider.py`, `core/ai_providers/ollama_provider.py`)**:
  - Added request timeout enforcement (`http_options=HttpOptions(timeout=...)` on Gemini), exponential backoff retries on transient `5xx`/`TimeoutError`/`ConnectionError`, secret redaction via `redact_sensitive_text()`, token extraction, and non-secret usage tracking in `ProviderConfiguration`.
- **Readiness Dashboard API (`core/studio/health_views.py`, `core/studio/urls.py`)**:
  - Added `GET /api/v1/providers/readiness/` protected by `[IsAuthenticated, IsStudioOperator]` returning capability metadata, zero-cost-first selection status, and secret-free readiness.

---

## 4. Actual Verification Results (Mock vs. Live Status)

- **Automated Tests (Mocked / Offline Simulation)**:
  - `core\venv\Scripts\python.exe core\manage.py check` → `System check identified no issues (0 silenced).`
  - `core\venv\Scripts\python.exe core\manage.py test studio lyrics --verbosity=1` → **`Ran 129 tests in 55.724s — OK`** (includes 12 new tests in `core/studio/test_phase9_3_providers.py` covering registry, capability discovery, zero-cost-first selection, paid-disabled defaults, missing credentials, unreachable Ollama, `429` rate limit, `503`/connection retries, timeouts, structured error redaction, usage tracking, and RBAC on `/api/v1/providers/readiness/`).
  - `git diff --check` → exited `0`.
- **Live Provider Verification Status**:
  - **Gemini**: **Not live-tested** (`GEMINI_API_KEY` is not configured in the local or staging environment).
  - **Ollama**: **Verified offline** (`ollama` is not installed on host or staging `web` container; `127.0.0.1:11434` refuses connections).
  - **Lyria / Veo / Imagen**: **Intentionally disabled** (`*_ENABLED=false`) to prevent paid billing.

---

## 5. Cost, Quota Risks & Outstanding Blockers

- **Risks**: Enabling `LYRIA_ENABLED`, `VEO_ENABLED`, or `IMAGE_GEN_ENABLED` without daily quota caps or budget alerts can incur Google Cloud / Gemini API billing. `ProviderConfiguration.daily_quota_limit` exists in the schema and should be enforced at dispatch time before enabling paid runs.
- **Blockers**:
  1. No `GEMINI_API_KEY` configured for live free-tier LLM verification.
  2. No local Ollama daemon/model (`qwen3:8b`) installed for zero-cost local LLM execution.
  3. Paid media generation (`lyria`, `veo`, `gemini_image`) has no free-tier alternative wired yet.
- **Recommended Next Steps**:
  1. Provision a local Ollama instance (or configure a free-tier `GEMINI_API_KEY` in `.env.staging` locally) to run a live zero-cost LLM smoke test.
  2. Enforce `ProviderConfiguration.daily_quota_limit` checks before any paid provider invocation when Phase 10+ enables controlled production runs.
  3. Add FFmpeg `loudnorm` audio mastering and SRT/lyric-sync subtitle generation if required for final video assembly.
