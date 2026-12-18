# G.2 Validation Report

---

## Validation Results

| Domain | Check | Result | Notes |
|---|---|---|---|
| **Backend** | `manage.py check` | **PASS** | `0` issues (`0` silenced) |
| **Backend** | `manage.py makemigrations --check --dry-run` | **PASS** | `No changes detected` |
| **Backend** | `pytest` (E.7.64 + E.7.61/62 provider tests) | **PASS** | `12 passed` |
| **Frontend** | `npm run lint` (`oxlint`) | **PASS** | `0` errors, `29` warnings across `50` files |
| **Frontend** | `npm run build` (`tsc -b && vite build`) | **PASS** | Built in `2.81s` |
| **Frontend** | `npm test -- --run` (`vitest`) | **PASS** | `10` files, `43` tests passed |
| **Security** | `npm audit --audit-level=high` | **WARN** | `3` dev-only vulnerabilities (`@vitest/mocker` moderate, `tinypool` critical via `vitest@3.2.7`); zero runtime prod vulnerabilities; `vitest@5.1.2` upgrade is a breaking change |
| **Security** | `pip-audit` (local `.venv`) | **UNAVAILABLE LOCALLY** | `No module named pip_audit` in local `.venv`; configured in `.github/workflows/ci.yml` for CI execution |
| **Docker** | `docker compose -f docker-compose.yml config -q` | **PASS** | Validated with placeholder `POSTGRES_PASSWORD` |
| **Docker** | `docker compose --env-file .env.staging.example -f docker-compose.staging.yml config -q` | **PASS** | Validated cleanly |
| **Staging** | `/api/v1/healthz/` | **PASS** | `{"status":"ok"}`; all `7` Docker volumes intact |
