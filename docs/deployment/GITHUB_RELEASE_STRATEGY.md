# GitHub Release Strategy (Phase G.1)

**Target Repository:** `https://github.com/SudipBera083/Midnight-Echo-AI-Studio.git`  
**Active Branch:** `feature/phase-7-integration` -> PR into `main`

---

## Recommended Staged Release Flow (Not Executed in G.1)

1. **Pre-Push Security Gate:**
   - Update `.gitignore` & `.dockerignore` (`*.sql`, `*.bak`).
   - Remove/archive `phase9_1_pre_migration.sql` outside the working tree.
   - Run `gitleaks` / secret scan and full backend + frontend test suites.
2. **Grouped Commits & Feature Branch Push:**
   - Commit changes on `feature/phase-7-integration` following `GIT_COMMIT_GROUPING_PLAN.md`.
   - Push `feature/phase-7-integration` to `origin` (never force-push).
3. **Pull Request to `main`:**
   - Open PR `feature/phase-7-integration` -> `main` summarizing E.7 pipeline, OAuth channel isolation, resumable upload engine, human-controlled Publishing Console, and E.7.64 certification.
4. **CI & Dual Review Gate:**
   - Require all 4 GitHub Actions jobs (`backend`, `frontend`, `security`, `docker`) to pass.
   - Perform code review + security review (confirming `YOUTUBE_PUBLISHING_ENABLED=False` default and zero real credentials).
5. **Merge, Tag & GitHub Release Notes:**
   - Squash or merge PR into `main` after owner approval.
   - Create annotated tag (e.g., `v0.7.0-rc1` or `v0.7.0-sim-certified`) noting that real YouTube publishing is disabled by default pending external OAuth/infra provisioning.
