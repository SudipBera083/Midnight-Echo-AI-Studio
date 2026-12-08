# Security Policy & Hardening — Midnight Echo AI Studio

## Implemented Controls
- **Startup Guardrails**: `validate_production_settings()` fails fast when `DJANGO_DEBUG=False` if `DJANGO_SECRET_KEY` is weak/default or `ALLOWED_HOSTS` is empty/wildcard.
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
