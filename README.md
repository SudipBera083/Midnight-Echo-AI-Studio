# Midnight Echo AI Studio

AI-assisted music production, video assembly, and human-controlled YouTube publishing automation platform.

> **Publishing Safety Notice:** Real YouTube publishing is **disabled by default** (`YOUTUBE_PUBLISHING_ENABLED = False`, `YOUTUBE_UPLOAD_PROVIDER = "simulation"`). Google OAuth is not externally connected, and production deployment has not yet been performed.

---

## Implemented Capabilities

- **Creative Research & Lyrics Development:** YouTube trend research, Gemini-powered concept scoring, multilingual lyrics generation, and 100-point rubric evaluation with revision history.
- **Music Production & Audio Validation:** Lyria-based music generation, technical audio validation (peak/RMS dB, clipping, silence, duration), protected audio streaming, and explicit human approval gates.
- **Video Production & Assembly:** Storyboard generation, Veo/image scene generation, FFmpeg video assembly, and media integrity verification.
- **Desktop Automation Agent:** Playwright/browser automation for ChatGPT & Gemini workflows with human-feedback pause/resume (`desktop_agent/`).
- **Creative Workspace & Release Studio:** Versioned `YouTubeReleasePackage` management, thumbnail validation, SEO metadata, AI disclosure confirmation, and immutable audit logs.
- **Human-Controlled Publishing Console & Monitor:** Two-stage release preparation (`PENDING_CONFIRMATION`) and explicit operator confirmation (`QUEUED`) with immutable `confirmation_snapshot`, deterministic idempotency keys, and live progress/event monitoring.
- **Resumable Upload Engine & Reconciliation:** `BaseYouTubeUploadProvider` abstraction with `SimulatedYouTubeUploadProvider` (default) and protocol-compliant `RealYouTubeUploadProvider` (gated), 256 KB-aligned chunking, authoritative offset reconciliation, and Celery Beat periodic reconciliation (`studio.publish_reconcile`).

---

## Technology Stack (Verified)

| Layer | Technologies |
|---|---|
| **Backend** | Python `3.12+` (Docker) / `3.13` (local), Django `6.1.3`, Django REST Framework `3.18.3`, Celery `5.7.0`, Redis `8.2.0` (`redis-py`), `cryptography` `50.0.2` (`MultiFernet`), `google-genai` `3.3.0`, `google-api-python-client` `2.204.0` |
| **Database & Cache** | PostgreSQL (staging/production), SQLite (local/CI tests), Redis (broker, cache, distributed locks) |
| **Frontend** | React `19.3.1`, TypeScript `~7.0.2`, Vite `6.4.6`, Tailwind CSS `4.3.5`, Vitest `3.2.7`, `oxlint` `1.94.0` |
| **Automation & Infra** | Docker & Docker Compose (`web`, `worker`, `beat`, `frontend`, `db`, `redis`), Nginx `1.27-alpine`, FFmpeg |

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React SPA\n(Command Center, Release Studio,\nPublishing Console & Monitor)"] --> API["Django / DRF API\n(Auth, RBAC, Preflight,\nTwo-Stage Confirmation)"]
    API --> DB[("PostgreSQL\n(Projects, Releases,\nPublishingJob, Audit Logs)")]
    API --> Redis[("Redis\n(Celery Broker & Cache Locks)")]
    Redis --> Worker["Celery Worker & Beat\n(publish_initiate, upload_chunks,\nverify_processing, publish_reconcile)"]
    Worker --> Provider{"BaseYouTubeUploadProvider\nYOUTUBE_PUBLISHING_ENABLED=False"}
    Provider -->|"Default: simulation"| Sim["SimulatedYouTubeUploadProvider\n(SIMULATED_COMPLETE)"]
    Provider -->|"Gated: youtube_v3\n(Blocked unless enabled)"| Real["RealYouTubeUploadProvider\n(YouTube Data API v3)"]
    DA["Desktop Agent\n(desktop_agent/)"] --> API
```

For full module-level details, see [System Architecture Overview](docs/architecture/SYSTEM_ARCHITECTURE_OVERVIEW.md).

---

## Local Setup

### 1. Environment Configuration (Safe Placeholders)
Copy the example environment templates and populate local/test values only (never commit `.env` files):

```bash
cp core/.env.example core/.env
cp .env.staging.example .env.staging
```

Required safety defaults for local/staging:
- `YOUTUBE_PUBLISHING_ENABLED=False`
- `YOUTUBE_UPLOAD_PROVIDER=simulation`
- `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`

### 2. Backend Setup
```bash
cd core
python -m venv venv
# Activate venv, then:
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

### 3. Frontend Setup
```bash
cd frontend
npm ci
npm run dev
```

### 4. Docker Staging Setup
```bash
docker compose --env-file .env.staging -f docker-compose.staging.yml up -d --build
```

---

## Testing

### Backend
```bash
cd core
python manage.py check
python manage.py makemigrations --check --dry-run
pytest -v
```

### Frontend
```bash
cd frontend
npm run lint
npm run build
npm test -- --run
```

---

## Security & YouTube Publishing Architecture

- **Channel-Specific OAuth Isolation:** Tokens are bound per `YouTubeChannelConnection`, encrypted with `MultiFernet` using dedicated keys (`REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`, no `SECRET_KEY` fallback), and guarded by expiring, single-use, user- and channel-bound `YouTubeOAuthState`.
- **Two-Stage Human Authorization:** Release approval (`APPROVED`) and publish authorization (`PUBLISH_AUTHORIZED`) never start an upload. Operators must prepare (`PENDING_CONFIRMATION`) and explicitly confirm (`QUEUED`) via an authenticated, CSRF-protected endpoint that persists an immutable `confirmation_snapshot`.
- **Simulation vs. Real Boundary:** `SIMULATED_COMPLETE` never creates `YouTubeVideo` records or marks releases `PUBLISHED`. `PUBLICATION_UNKNOWN` is never promoted without verified external evidence.
- **Emergency Shutdown:** Setting `YOUTUBE_PUBLISHING_ENABLED=False` fails closed on new real initiations while preserving active `PublishingJob` offsets and `YouTubeVideo` evidence for safe reconciliation.

See [SECURITY.md](SECURITY.md) and [docs/security/](docs/security/).

---

## Current Limitations & External Blockers

- **Google Cloud OAuth Verification:** Not yet configured or verified externally.
- **Production Infrastructure:** Production host, domain, DNS, TLS certificates, and production secrets are not yet provisioned.
- **Real Publishing Status:** `RealYouTubeUploadProvider` is implemented and mock-tested against `BaseHttpTransport`, but real YouTube uploads remain disabled by default.

---

## Roadmap

1. Repository cleanup, documentation organization, and CI hardening (Phase G.2).
2. Production host, DNS, TLS, and secret provisioning ([Activation Runbook](docs/deployment/YOUTUBE_PRODUCTION_ACTIVATION_RUNBOOK.md)).
3. Google Cloud OAuth consent verification and single-channel connection.
4. Explicit owner sign-off for controlled real-provider enablement.

---

## Screenshots

- Tracked hero asset: `frontend/src/assets/hero.png`.
- Live application screenshots (Command Center, Release Studio, Publishing Console, Publishing Monitor) will be added after capturing sanitized synthetic-data views in staging.

---

## License

All rights reserved. No open-source license has been selected for this repository yet.
