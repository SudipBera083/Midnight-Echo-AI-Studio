# GitHub Actions CI/CD Design (Phase G.1)

**Current Workflow:** `.github/workflows/ci.yml` (`backend` + `frontend` jobs)  
**Design Constraints:** Free-tier GitHub Actions (`ubuntu-latest`), zero production secrets, zero Google OAuth or YouTube API calls, `YOUTUBE_PUBLISHING_ENABLED=False`.

---

## 1. Security & Permissions Hardening
- Add top-level `permissions: contents: read` (least-privilege `GITHUB_TOKEN`).
- Pin third-party actions (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`) or SHA-pin them.
- Explicitly set `YOUTUBE_PUBLISHING_ENABLED: "False"` and `YOUTUBE_UPLOAD_PROVIDER: "simulation"` in backend job `env`.

## 2. Proposed Jobs

### Job 1: `backend`
- `actions/setup-python@v5` (`3.12`, `pip` cache on `core/requirements.txt`).
- `pip install -r core/requirements.txt`.
- `python manage.py check` and `python manage.py makemigrations --check --dry-run`.
- `pytest -v` (all unit & integration tests using SQLite + `SimulatedYouTubeUploadProvider` / mocked `BaseHttpTransport`).

### Job 2: `frontend`
- `actions/setup-node@v4` (`20`, `npm` cache on `frontend/package-lock.json`).
- `npm ci` in `frontend/`.
- `npm run lint` (`oxlint`).
- `npm run build` (`tsc -b && vite build`).
- `npm test -- --run` (`vitest`).

### Job 3: `security`
- **Secret scanning:** `gitleaks/gitleaks-action` (or lightweight regex/entropy check on diff) with allowlist only for synthetic test fixtures.
- **Dependency scanning:** `pip-audit -r core/requirements.txt` and `npm audit --prefix frontend --audit-level=high` (free-tier, zero secrets required).

### Job 4: `docker`
- Validate Compose syntax: `docker compose -f docker-compose.yml config -q` and `docker compose --env-file .env.staging.example -f docker-compose.staging.yml config -q`.
- Optional image build smoke check (`docker compose build web frontend`) on `main` / PRs.
