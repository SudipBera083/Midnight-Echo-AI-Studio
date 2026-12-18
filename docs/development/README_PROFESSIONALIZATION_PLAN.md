# README Professionalization Plan (Phase G.1)

**Current State:** `README.md` (`3,751` bytes) covers Phases 1–6 only and omits Phase E.7 (Desktop Automation, Creative Workspace, Release Studio, OAuth Channel Isolation, Resumable Simulation Engine, `RealYouTubeUploadProvider`, and E.7.64 Certification).

---

## 1. Proposed `README.md` Structure

1. **Hero Section:** Project name (`Midnight Echo AI Studio`), one-line summary (*"AI-assisted music production and human-controlled YouTube publishing automation platform"*), and clear status badges (`Real Publishing: Disabled by Default`, `CI`, `Python 3.12+ / Django 6.1.3`, `React 19 / TypeScript`).
2. **Product Capabilities:**
   - Creative research & trend analysis
   - Multilingual lyrics development & rubric critic
   - AI-assisted music production & audio validation
   - Storyboard, scene generation & FFmpeg video assembly
   - Thumbnail generation & SEO studio
   - Creative Workspace & Release Studio
   - Two-stage human-controlled YouTube Publishing Console & Monitor
   - Celery Beat operational monitoring & reconciliation
3. **Verified Technology Stack:**
   - **Backend:** Python `3.12+` (Docker) / `3.13` (local), Django `6.1.3`, Django REST Framework `3.18.3`, Celery `5.7.0`, Redis `8.2.0` (`redis-py`), `cryptography` `50.0.2` (`MultiFernet`), `google-genai` `3.3.0`, `google-api-python-client` `2.204.0`, PostgreSQL.
   - **Frontend:** React `19.3.1`, TypeScript `~7.0.2`, Vite `6.4.6`, Tailwind CSS `4.3.5`, Vitest `3.2.7`, `oxlint` `1.94.0`.
   - **Infrastructure:** Docker & Docker Compose (`web`, `worker`, `beat`, `frontend`, `db`, `redis`).
4. **Architecture Overview (Mermaid Diagram):**
   - React SPA (`/publishing-console`, `/publishing-monitor`, `/release-studio`) -> Django/DRF API -> PostgreSQL & Redis -> Celery Worker/Beat + `BaseYouTubeUploadProvider` (`SimulatedYouTubeUploadProvider` default / `RealYouTubeUploadProvider` gated).
5. **Screenshots:** Use clean UI captures from staging (`OverviewPage`, `ReleaseStudioPage`, `PublishingConsolePage`, `PublishingMonitorPage`) with synthetic/redacted data only — never fabricate screenshots.
6. **Local & Docker Setup:** Accurate `.env.example` / `.env.staging.example` instructions, `python manage.py migrate`, `npm ci && npm run dev`, and `docker compose --env-file .env.staging -f docker-compose.staging.yml up -d`.
7. **Testing:** Document `pytest` in `core/` and `npm test -- --run` / `npm run build` / `npm run lint` in `frontend/`.
8. **Security & YouTube Integration Status:**
   - Real `RealYouTubeUploadProvider` implemented and protocol/reliability mock-tested.
   - Channel-specific OAuth (`YouTubeChannelConnection`, one-time `YouTubeOAuthState`, `MultiFernet`, `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`).
   - **External Google OAuth is NOT connected.**
   - **Real YouTube publishing is DISABLED by default (`YOUTUBE_PUBLISHING_ENABLED=False`, `YOUTUBE_UPLOAD_PROVIDER=simulation`).**
   - **Production deployment has not yet been performed.**
9. **Roadmap & License:**
   - Roadmap: Phase G.2 (Repo cleanup & CI hardening), Production infra/TLS/DNS provisioning, Google Cloud OAuth verification, Owner-authorized single-channel activation.
   - **License:** Explicitly note *"All rights reserved — no open-source license selected yet"* until owner approves a `LICENSE` file.
