# G.2 CI Hardening Report

**Workflow File:** `.github/workflows/ci.yml`

---

## Implemented Improvements
1. **Least-Privilege Permissions:** Added top-level `permissions: contents: read`.
2. **SHA-Pinned Actions:** Pinned `actions/checkout`, `actions/setup-python`, and `actions/setup-node` to immutable commit SHAs.
3. **Explicit Safety Env Vars:** Set `YOUTUBE_PUBLISHING_ENABLED: "False"` and `YOUTUBE_UPLOAD_PROVIDER: "simulation"` on Django check and pytest steps.
4. **Frontend Linting:** Added `npm run lint` (`oxlint`) before `npm run build` and `npm test -- --run`.
5. **Security Job:** Added tracked SQL/env artifact check, `pip-audit -r core/requirements.txt`, and `npm audit --audit-level=high`.
6. **Docker Validation Job:** Added `docker compose -f docker-compose.yml config -q` (with placeholder `POSTGRES_PASSWORD`) and `docker compose --env-file .env.staging.example -f docker-compose.staging.yml config -q`.
