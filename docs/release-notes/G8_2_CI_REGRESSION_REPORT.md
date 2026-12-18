# G.8.2 CI Regression Report

---

## Validation Results

| Check | Result | Notes |
|---|---|---|
| **GitHub Actions SHAs** | **VERIFIED** | `actions/checkout@b4ffde65...`, `actions/setup-python@82c7e631...`, `actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020` (`v4.4.0`) verified against official GitHub API. |
| **Clean-Checkout Docker Compose** | **PASS** | `docker compose -f docker-compose.yml config -q` (`rc=0`) and `docker-compose.staging.yml config -q` (`rc=0`) using `core/.env.example -> core/.env` and `.env.staging.example -> .env.staging`. |
| **Frontend `npm audit`** | **PASS** | `found 0 vulnerabilities`. |
| **Frontend `npm run lint`** | **PASS** | `0` errors (`29` warnings). |
| **Frontend `npm test -- --run`** | **PASS** | `10` files, `43` tests passed (`vitest v5.1.2`). |
| **Frontend `npm run build`** | **PASS** | `tsc -b && vite build` succeeded (`3.62s`). |
| **Django Checks** | **PASS** | `manage.py check` (`0` issues), `makemigrations --check --dry-run` (`No changes detected`). |
| **Full Backend `pytest` (`core/`)** | **PASS** | `233 passed, 0 failed, 0 skipped` in `232.83s` (`DJANGO_DEBUG=True`, `YOUTUBE_PUBLISHING_ENABLED=False`, `YOUTUBE_UPLOAD_PROVIDER=simulation`). |
| **Remaining CI Limitation** | **NOTE** | `pip-audit` is configured in `.github/workflows/ci.yml` but has not yet executed remotely on GitHub Actions because no commit/push of G.8.2 fixes has occurred yet. |
