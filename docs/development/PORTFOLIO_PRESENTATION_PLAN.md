# Portfolio Presentation Plan (Phase G.1)

**Public Showcase Readiness:** **READY AFTER G.2 CLEANUP** (once `phase9_1_pre_migration.sql` is excluded, `docs/` is organized, and `README.md` is updated).

---

## Recommendations

- **GitHub Description:** *"AI-assisted music & video production studio with human-controlled, resumable YouTube publishing architecture (Django, Celery, React, TypeScript)."*
- **Topics / Tags:** `django`, `django-rest-framework`, `celery`, `react`, `typescript`, `vite`, `tailwindcss`, `postgresql`, `redis`, `docker`, `youtube-api`, `ai-music`
- **Social Preview & Screenshot Gallery:**
  - Capture clean, synthetic-data screenshots of Command Center (`OverviewPage`), `ReleaseStudioPage`, `PublishingConsolePage` (showing the `SIMULATION — NO YOUTUBE UPLOAD` badge and Activation Readiness Gate), and `PublishingMonitorPage`.
  - Never include real channel IDs, personal emails, or internal IP/host details.
- **Technical Highlights to Feature:**
  - Channel-specific OAuth 2.0 isolation (`YouTubeOAuthState`, `MultiFernet`, no `SECRET_KEY` fallback).
  - Protocol-compliant YouTube Data API v3 resumable upload engine (`256 KB` chunk alignment, HTTP 308 authoritative offset reconciliation, `BaseHttpTransport` isolation).
  - Two-stage human confirmation with immutable `confirmation_snapshot` and execution-time Celery revalidation.
  - Strict separation of `SIMULATED_COMPLETE`, `PUBLICATION_UNKNOWN`, and externally verified `PUBLISHED`.
- **Transparent Limitations & License:**
  - Clearly state that real YouTube publishing is disabled by default (`YOUTUBE_PUBLISHING_ENABLED=False`) and external Google OAuth verification is not yet connected.
  - Do not publish a `LICENSE` file until the owner selects an explicit license.
