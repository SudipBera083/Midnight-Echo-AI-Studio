# G.3 Commit Execution Plan (Read-Only Blueprint)

**Important:** Do **not** execute these commits in G.3. All commands below are for owner-authorized G.4 execution.

---

## Commit 1 — Repository Security Exclusions
- **Files:** `.gitignore`, `.dockerignore`
- **Dependencies:** None (must be committed first so `phase9_1_pre_migration.sql` and local runtime dirs stay excluded).
- **Security Risk:** Low (hardens exclusions).
- **Validation:** `git check-ignore -v phase9_1_pre_migration.sql`
- **Message:** `chore(security): exclude sql dumps, backups, and runtime artifacts from git and docker`

## Commit 2 — Core Models, Migrations & State Machine
- **Files:** `core/studio/models.py`, `core/studio/state_machine.py`, `core/studio/migrations/0012_*.py` through `0019_youtubeoauthstate.py`
- **Dependencies:** Commit 1.
- **Security Risk:** Low (adds `YouTubeOAuthState` and `PublishingJob` constraints).
- **Validation:** `python core/manage.py check && python core/manage.py makemigrations --check --dry-run`
- **Message:** `feat(studio): add release package, publishing job, and oauth state migrations`

## Commit 3 — Desktop Agent & Creative Production Pipeline
- **Files:** `desktop_agent/app/*`, `desktop_agent/tests/*`, `core/agents/timeline_planner.py`, `core/agents/video_assembly.py`, `core/studio/desktop_jobs.py`, `core/studio/command_center_views.py`, `core/studio/media_views.py`, `core/studio/tasks.py`, `core/studio/test_phase_e7_7b_recovery.py`, `22`, `29`, `33`, `48`, `49`, `50`
- **Dependencies:** Commit 2.
- **Security Risk:** Low.
- **Validation:** `pytest core/studio/test_phase_e7_22_* ... test_phase_e7_50_* test_phase_e7_7b_*`
- **Message:** `feat(pipeline): add desktop agent recovery, media workspace, and creative studio APIs`

## Commit 4 — Release Studio & Channel Endpoints
- **Files:** `core/agents/release_studio.py`, `core/studio/release_views.py`, `core/studio/channel_views.py`, `core/studio/serializers.py`, `core/studio/views.py`, `core/studio/urls.py`, `core/studio/test_phase_e7_43_release_studio.py`, `core/studio/test_phase_e7_52_release_state_model.py`
- **Dependencies:** Commit 2.
- **Security Risk:** Low.
- **Validation:** `pytest core/studio/test_phase_e7_43_* core/studio/test_phase_e7_52_*`
- **Message:** `feat(release-studio): add versioned release packaging and channel connection APIs`

## Commit 5 — YouTube OAuth Channel Isolation & Resumable Upload Engine
- **Files:** `core/ai_providers/youtube_oauth.py`, `core/ai_providers/youtube_upload_provider.py`, `core/ai_providers/test_*`, `core/studio/publishing_*.py`, `core/config/settings.py`, `core/studio/test_phase_e7_54_*`, `55`, `56`, `58`, `60`, `64`
- **Dependencies:** Commits 2 & 4.
- **Security Risk:** Medium (touches OAuth & upload provider; keep `YOUTUBE_PUBLISHING_ENABLED=False`).
- **Validation:** `pytest core/ai_providers/ core/studio/test_phase_e7_54_* ... test_phase_e7_64_*`
- **Message:** `feat(publishing): implement channel-isolated oauth, resumable upload engine, and activation gate`

## Commit 6 — Frontend Workspace, Release Studio & Publishing UI
- **Files:** `frontend/nginx.staging.conf`, `frontend/src/App.tsx`, `frontend/src/api/client.ts`, `frontend/src/types/studio.ts`, `frontend/src/utils/*`, `frontend/src/components/*`, `frontend/src/pages/*`
- **Dependencies:** Commits 3, 4 & 5.
- **Security Risk:** Low (no secrets in bundle; simulation-only badges enforced).
- **Validation:** `cd frontend && npm run lint && npm run build && npm test -- --run`
- **Message:** `feat(frontend): add creative workspace, release studio, publishing console, and monitor`

## Commit 7 — Documentation Migration, README, SECURITY.md & CI/CD
- **Files:** `22` staged `docs/` renames + remaining `docs/**/*`, `README.md`, `SECURITY.md`, `.github/workflows/ci.yml`
- **Dependencies:** Commits 1–6.
- **Security Risk:** Low.
- **Validation:** `docker compose -f docker-compose.yml config -q && docker compose --env-file .env.staging.example -f docker-compose.staging.yml config -q`
- **Message:** `docs(repo): organize documentation, update README/SECURITY, and harden CI`
