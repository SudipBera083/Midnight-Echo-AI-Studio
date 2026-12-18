# G.3.1 CI Validation Report

**Workflow File:** `.github/workflows/ci.yml`

---

## 1. CI Workflow Corrections
- **Node Dependency Auditing:** Split Node auditing in the `security` job into two explicit steps:
  1. `npm audit --omit=dev --audit-level=high` (production runtime dependencies)
  2. `npm audit --audit-level=high` (full dependency tree including `devDependencies`)
- **Python Dependency Auditing:** `pip install pip-audit && pip-audit -r core/requirements.txt` remains configured in the `security` job. (Not yet executed on GitHub Actions because no CI run has been triggered; `pip_audit` is not installed in the local `.venv`.)
- **Permissions & Safety:** `permissions: contents: read`, SHA-pinned actions, `YOUTUBE_PUBLISHING_ENABLED="False"`, `YOUTUBE_UPLOAD_PROVIDER="simulation"`, zero production secrets, and zero external API calls.

## 2. Local Validation Summary
- `npm audit` (full, post-upgrade): **`found 0 vulnerabilities`**.
- `npm run lint`: `0` errors (`29` warnings).
- `npm test -- --run`: `10` files, `43` tests passed (`vitest v5.1.2`).
- `npm run build`: `tsc -b && vite build` succeeded (`2.80s`).
- `python core/manage.py check`: `0` issues.
- `python core/manage.py makemigrations --check --dry-run`: `No changes detected`.
