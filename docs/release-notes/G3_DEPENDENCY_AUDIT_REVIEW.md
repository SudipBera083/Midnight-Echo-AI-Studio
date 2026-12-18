# G.3 Dependency Audit Review

---

## 1. Frontend `npm audit` Findings (`3` Advisories)

Observed `npm ls vitest @vitest/mocker tinypool` tree:
```text
frontend@0.0.0
`-- vitest@3.2.7
  +-- @vitest/mocker@3.2.7
  `-- tinypool@1.1.1
```

| Package | Installed | Severity | Exposure & Exploitability | Fix & Compatibility Impact |
|---|---|---|---|---|
| `@vitest/mocker` | `3.2.7` | Moderate | **Dev/test-runner only** (`GHSA-82fw-gwwq-j7x9`, `GHSA-qxg6-89mg-rqv8`). Not bundled in `frontend/dist/` or runtime Nginx container. | `npm audit fix --force` installs `vitest@5.1.2` (2-major-version breaking change). |
| `tinypool` | `1.1.1` | Critical (`2`) | **Dev/test-runner only** (`GHSA-5gmw-xhrv-c9v3`, `GHSA-85c8-ppgw-ccpr`). Prototype pollution in worker options; only reachable when running Vitest locally/CI, never in production runtime. | Requires `vitest@5.1.2`; upgrading may require `vite`/`jsdom`/`@testing-library/react` and Vitest config adjustments. |

**Recommendation:** Keep `vitest@3.2.7` unchanged in G.3; evaluate a dedicated `vitest@5.x` upgrade or switch CI `npm audit` to `--omit=dev` in a separate owner-approved commit.

## 2. Python `pip-audit` Status
- `pip-audit` is not installed in the local `.venv` (`No module named pip_audit`).
- Configured in `.github/workflows/ci.yml` (`security` job), but **remains unverified** until the first GitHub Actions CI run executes.
