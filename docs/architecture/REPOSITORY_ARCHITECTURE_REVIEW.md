# Repository Architecture Review (Phase G.1)

**Purpose:** Evaluate codebase structure and propose a clean, maintainable layout without moving or deleting any files during Phase G.1.

---

## 1. Directory Assessment

| Component | Path | Assessment | Notes |
|---|---|---|---|
| **Django Backend** | `core/` | **Well-structured** | Clean split between `config/` (settings, Celery, URLs), `studio/` (models, views, lifecycle, tasks, migrations `0001`–`0019`), `ai_providers/` (Lyria, Veo, Gemini, YouTube OAuth, `youtube_upload_provider.py`), `agents/` (creative, video assembly, timeline, `release_studio.py`), and `lyrics/`. |
| **React Frontend** | `frontend/src/` | **Well-structured** | TypeScript + Vite + Tailwind CSS v4. Clear separation of `api/`, `components/`, `pages/`, `types/`, `utils/`. |
| **Desktop Automation** | `desktop_agent/` | **Well-structured** | Isolated Playwright/browser automation (`app/`, `tests/`) with its own `.env.example` and ignored `data/`, `downloads/`, `logs/`. |
| **CI/CD** | `.github/workflows/` | **Minimal** | Single `ci.yml`; needs security, lint, and compose checks. |
| **Root Documentation** | `./*.md` | **Cluttered** | `70+` markdown files in the root directory (Phase 7, 8.x, 9.x, E.7.53–E.7.64 reports, architecture/security/runbook docs). |
| **Root Artifacts** | `phase9_1_pre_migration.sql` | **Misplaced** | SQL dump in repo root; must be excluded from Git. |

## 2. Proposed Documentation Organization (`docs/`)
*(Deferred to G.2 implementation — do not move files in G.1)*

```text
docs/
├── architecture/      # ARCHITECTURE.md, YOUTUBE_PUBLISHING_ARCHITECTURE.md, YOUTUBE_UPLOAD_RELIABILITY_DESIGN.md, YOUTUBE_REAL_UPLOAD_PROVIDER_DESIGN.md, YOUTUBE_PUBLISHING_API_CONTRACT.md
├── development/       # ENVIRONMENT_SETUP.md, DEVELOPMENT_ROADMAP.md, API_INTEGRATION_STATUS.md
├── deployment/        # DEPLOYMENT.md, PRODUCTION_DEPLOYMENT_RUNBOOK.md, PRODUCTION_ENVIRONMENT_CHECKLIST.md, YOUTUBE_PRODUCTION_ACTIVATION_RUNBOOK.md
├── security/          # SECURITY.md, YOUTUBE_OAUTH_SECURITY_DESIGN.md, YOUTUBE_PRODUCTION_SECURITY_AUDIT.md, YOUTUBE_PRODUCTION_THREAT_MODEL.md, YOUTUBE_TOKEN_ENCRYPTION_POLICY.md, YOUTUBE_OAUTH_PRODUCTION_CHECKLIST.md
├── publishing/        # YOUTUBE_RESUMABLE_UPLOAD_PROTOCOL.md, YOUTUBE_PROTOCOL_COMPLIANCE_MATRIX.md, YOUTUBE_PUBLICATION_VERIFICATION_POLICY.md, YOUTUBE_API_ERROR_HANDLING.md, YOUTUBE_QUOTA_MANAGEMENT.md
├── operations/        # BACKUP_AND_RECOVERY.md, DATABASE_BACKUP_RESTORE_RUNBOOK.md, DISASTER_RECOVERY_PLAN.md, PRODUCTION_RUNBOOK.md, PRODUCTION_MONITORING_ALERTING_PLAN.md, YOUTUBE_PUBLISHING_EMERGENCY_SHUTDOWN.md
├── release-notes/     # PHASE_7_RELEASE_NOTES.md, PHASE_8_*, PHASE_9_*, PHASE_E7_* historical reports
└── decisions/         # PRODUCTION_ACTIVATION_GATE_MATRIX.md, HUMAN_AUTHORIZATION_MATRIX.md, FINAL_PRODUCTION_GO_NO_GO_ASSESSMENT.md
```

Keep only `README.md`, `SECURITY.md`, and (once owner-approved) `LICENSE` in the repository root.
