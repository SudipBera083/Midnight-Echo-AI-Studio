# GitHub Security Audit (Phase G.1)

**Scope:** All tracked, untracked, and ignored files, `.gitignore`, `.dockerignore`, `.env*`, Docker contexts, and `.github/workflows/ci.yml`.  
**Constraint:** Zero actual secret values printed. Zero files deleted or modified.

---

## 1. Secret Pattern Scan Results
A repository-wide regex scan for `AIza...`, `GOCSPX-...`, `ya29....`, and `-----BEGIN ... PRIVATE KEY-----` (excluding `.git/`, `node_modules/`, and Python virtual environments) found matches **only** in 6 automated test files (`test_desktop_agent.py`, `test_phase9_4_youtube.py`, `test_phase5.py`, `test_e2e_publishing.py`, `test_phase_e7_54_publishing_foundation.py`, `test_production_readiness.py`), all using synthetic test fixtures. No real API keys, OAuth tokens, or private keys were found in tracked source or documentation.

## 2. File Classification Matrix

| File / Pattern | Status in Git | Classification | Finding & Action Required |
|---|---|---|---|
| `phase9_1_pre_migration.sql` (`341,282` bytes) | Untracked (`??`) | **MUST BE EXCLUDED** | Pre-migration PostgreSQL dump in root; **not** in `.gitignore`. Add `*.sql`, `*.sql.gz`, `*.bak` to `.gitignore` and remove/archive before staging. |
| `.env.staging`, `core/.env`, `desktop_agent/.env` | Ignored (`!!`) | **MUST BE EXCLUDED** | Properly ignored by `.gitignore` (`.env`, `.env.*`); keep excluded. |
| `.env.staging.example`, `core/.env.example`, `desktop_agent/.env.example` | Tracked | **SAFE TO PUBLISH** | Template files without real credentials. |
| `backups/` | Ignored (`!!`) | **MUST BE EXCLUDED** | Ignored by `.gitignore`. |
| `core/db.sqlite3`, `media/`, `core/media/` | Ignored (`!!`) | **MUST BE EXCLUDED** | Ignored by `.gitignore`. |
| `desktop_agent/data/`, `desktop_agent/downloads/`, `desktop_agent/logs/` | Ignored (`!!`) | **MUST BE EXCLUDED** | Chrome profile/session data, downloaded media, and logs; keep excluded. |
| `core/venv/`, `desktop_agent/venv/`, `.venv/`, `frontend/node_modules/`, `frontend/dist/` | Ignored (`!!`) | **MUST BE EXCLUDED** | Local environments and build outputs; keep excluded. |
| `docker-compose.yml`, `docker-compose.staging.yml` | Tracked | **SAFE TO PUBLISH** | Uses env var interpolation; verify no hardcoded staging secrets are ever added. |
| `.github/workflows/ci.yml` | Tracked | **REQUIRES SANITIZATION / HARDENING** | Uses only dummy `DJANGO_SECRET_KEY` (`ci-test-secret-key...`); add `permissions: contents: read`, explicit `YOUTUBE_PUBLISHING_ENABLED=False`, and secret scanning. |
| Root `*.md` audit & certification reports | Untracked (`??`) | **REQUIRES OWNER REVIEW** | Checked for secrets (none found), but contain internal project/container IDs (`Project #18`, `Project #10`, staging paths). Review before public showcase. |

## 3. `.gitignore` and `.dockerignore` Gaps
- **`.gitignore` gaps:** Missing `*.sql`, `*.sql.gz`, `*.bak`, `*.tar.gz`, `core/media/`, `desktop_agent/data/`, `desktop_agent/downloads/`, `desktop_agent/logs/` at root level (currently relying on subdirectory ignores for `desktop_agent/`).
- **`.dockerignore` gaps:** Missing `.env*` (e.g. `.env.staging`), `*.sql`, `backups/`, `*.sqlite3`, `desktop_agent/data/`, `.venv/`, `desktop_agent/venv/`. Adding these prevents accidental build-context leakage into Docker images.
