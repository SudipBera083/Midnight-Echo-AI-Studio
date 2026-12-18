# Git Commit Grouping Plan (Phase G.1)

**Baseline:** `137` `git status --porcelain` entries (`24` modified, `113` untracked) on `feature/phase-7-integration`.  
**Pre-Commit Prerequisite:** Exclude `phase9_1_pre_migration.sql` via `.gitignore` and remove it from the working tree/index before any `git add`.

---

## Logical Commit Groups (Dependency-Ordered)

| # | Commit Scope | Files Included |
|---|---|---|
| **1** | **Security & Ignore Hardening** | `.gitignore`, `.dockerignore` (exclude `*.sql`, `*.bak`, `.env*`, `desktop_agent/data/`). |
| **2** | **Core Models & Migrations (`0012`–`0019`)** | `core/studio/models.py`, `core/studio/migrations/0012_*.py` through `0019_youtubeoauthstate.py`, `core/studio/state_machine.py`. |
| **3** | **Desktop Agent & Creative Pipeline** | `desktop_agent/app/*`, `desktop_agent/tests/*`, `core/agents/timeline_planner.py`, `core/agents/video_assembly.py`, `core/studio/desktop_jobs.py`, `core/studio/command_center_views.py`, `core/studio/media_views.py`, `core/studio/tasks.py`, `core/studio/test_phase_e7_7b_recovery.py`, `22`, `29`, `33`, `48`, `49`, `50`. |
| **4** | **Release Studio & Backend APIs** | `core/agents/release_studio.py`, `core/studio/release_views.py`, `core/studio/channel_views.py`, `core/studio/serializers.py`, `core/studio/views.py`, `core/studio/urls.py`, `core/studio/test_phase_e7_43_release_studio.py`, `52`. |
| **5** | **YouTube OAuth Channel Isolation (E.7.60)** | `core/ai_providers/youtube_oauth.py`, `core/studio/test_phase_e7_60_oauth_security.py`. |
| **6** | **Resumable Upload Provider & Reliability (E.7.54–E.7.64)** | `core/ai_providers/youtube_upload_provider.py`, `core/ai_providers/test_youtube_real_upload_provider.py`, `core/ai_providers/test_phase_e7_62_protocol_audit.py`, `core/studio/publishing_boundary.py`, `core/studio/publishing_lifecycle.py`, `core/studio/publishing_tasks.py`, `core/studio/publishing_views.py`, `core/studio/publishing_console_views.py`, `core/config/settings.py`, `core/studio/test_phase_e7_54_*`, `55`, `56`, `58`, `64`. |
| **7** | **Frontend Workspace, Release Studio & Publishing UI** | `frontend/nginx.staging.conf`, `frontend/src/App.tsx`, `frontend/src/api/client.ts`, `frontend/src/types/studio.ts`, `frontend/src/utils/*`, `frontend/src/components/*`, `frontend/src/pages/*` (including `.test.tsx` files). |
| **8** | **Documentation, Architecture & CI/CD** | `README.md`, `docs/**/*` (reorganized root `.md` reports), `.github/workflows/ci.yml`. |

*Note:* Shared files like `core/studio/models.py`, `core/studio/urls.py`, and `core/studio/serializers.py` should stay together with the migrations/views they introduce or be split cleanly only if staged hunk-by-hunk; keeping migrations + `models.py` in Commit 2 and views/serializers/urls in Commits 4 & 6 avoids broken intermediate commits.
