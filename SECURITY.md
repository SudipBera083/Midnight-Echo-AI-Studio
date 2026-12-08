# Security Policy & Hardening — Midnight Echo AI Studio

## Implemented Controls
- **Startup Guardrails**: `validate_production_settings()` fails fast when `DJANGO_DEBUG=False` if `DJANGO_SECRET_KEY` is weak/default (<50 characters) or `ALLOWED_HOSTS` is empty/wildcard.
- **HTTPS & Cookies**: `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY`, `SECURE_HSTS_SECONDS`, `X_FRAME_OPTIONS="DENY"`, and `SECURE_PROXY_SSL_HEADER` are enabled when `DJANGO_DEBUG=False` and `DJANGO_USE_HTTPS=True`.
- **Secret Redaction**: `SecretRedactingFilter` and `redact_sensitive_text()` strip API keys, Bearer tokens, and OAuth credentials from logs, `AgentExecution` errors, and `MonitoringIncident` records.
- **OAuth Encryption**: YouTube OAuth tokens are encrypted at rest via Fernet (`save_encrypted_tokens` / `load_encrypted_tokens`).
- **Operational RBAC**: State-changing monitoring & recovery endpoints (`/api/v1/monitoring/run/`, `acknowledge/`, `resolve/`, `retry/`, `resume/`) require `IsAuthenticated` + `IsMonitoringOperator` (`is_staff`, `is_superuser`, or `studio.change_monitoringincident`).
- **Human Approval Gates**: Automated publishing is blocked unless `final_approved=True` and `PublishingJob.is_approved=True`.
- **Path Traversal Protection**: Media streaming and assembly validate paths against `MEDIA_ROOT`.

## Remaining Risks & Operator Responsibilities
- Keep `core/.env`, TLS certificates, and `YOUTUBE_TOKEN_ENCRYPTION_KEY` out of version control.
- Restrict Redis (`6379`) and PostgreSQL (`5432`) to private internal networks only; do not expose them publicly.
- Read-only studio dashboard endpoints follow the local/internal studio deployment model; place the deployment behind an authenticating reverse proxy or VPN if exposed on a public network.
- **SMTP Email Alerts**: `EMAIL_BACKEND` retains Django's default `console.EmailBackend`; SMTP configuration is required only when production email alerts are enabled (DB-backed monitoring alerts work without SMTP).
- **Private Media Authorization**: Nginx `/media/` serves shared media directly. Multi-user deployments storing unreleased private assets in `MEDIA_ROOT` should configure Nginx `internal;` with Django `X-Accel-Redirect` authorization.
- **Unprivileged Nginx**: `frontend/Dockerfile` uses `nginx:1.27-alpine`; migrating to an unprivileged Nginx image (listening on a non-privileged port such as `8080` with updated Compose/proxy port mappings) is a recommended future hardening option if required by container security policies.
- **Database Outage Handling**: When PostgreSQL is unreachable with `DJANGO_DEBUG=False`, Django returns HTTP `500` without tracebacks or secrets. Adding a lightweight middleware or DRF exception handler that catches `OperationalError` and returns `503 Service Unavailable` with a generic JSON payload (no internal details) is recommended for future hardening.
