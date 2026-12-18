# Security Policy & Hardening — Midnight Echo AI Studio

## Reporting a Vulnerability

**Do NOT open a public GitHub Issue for security vulnerabilities, exposed credentials, OAuth tokens, or private infrastructure details.**

- Use **GitHub Private Vulnerability Reporting** on the repository's **Security** tab (`https://github.com/SudipBera083/Midnight-Echo-AI-Studio/security`) if enabled.
- If private vulnerability reporting is not enabled on the repository, contact the repository maintainer directly through a private channel before sharing any reproduction steps or logs.
- Never include OAuth tokens, client secrets, `DJANGO_SECRET_KEY`, encryption keys, `.env` files, or SQL dumps in issues, pull requests, or commit messages.

---

## Secret Management & Credential Handling

- Store runtime secrets exclusively in untracked `.env` files or a production secret manager; use `.env.example` / `.env.staging.example` placeholders in Git.
- Dedicated YouTube token encryption keys (`YOUTUBE_TOKEN_ENCRYPTION_KEYS` with `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`) are mandatory for real OAuth token encryption; fallback to `DJANGO_SECRET_KEY` is disabled.
- Keep `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` outside version control; client secrets are never persisted in database token payloads.
- Never commit `*.sql`, `*.bak`, `*.sqlite3`, `*.pem`, `*.key`, or `desktop_agent/data/` browser profiles.

---

## Implemented Controls

- **Startup Guardrails:** `validate_production_settings()` fails fast when `DJANGO_DEBUG=False` if `DJANGO_SECRET_KEY` is weak/default (<50 characters) or `ALLOWED_HOSTS` is empty/wildcard.
- **HTTPS & Cookies:** `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY`, `SECURE_HSTS_SECONDS`, `X_FRAME_OPTIONS="DENY"`, and `SECURE_PROXY_SSL_HEADER` are enabled when `DJANGO_DEBUG=False` and `DJANGO_USE_HTTPS=True`.
- **Secret Redaction:** `SecretRedactingFilter` and `redact_sensitive_text()` strip API keys, Bearer tokens, and OAuth credentials from logs, `AgentExecution` errors, and `MonitoringIncident` records.
- **Channel-Specific OAuth Isolation:** `YouTubeOAuthManager` binds tokens to individual `YouTubeChannelConnection` rows, encrypts via `MultiFernet`, and validates expiring, single-use, user- and channel-bound `YouTubeOAuthState`.
- **Human Authorization Gates:** Automated publishing cannot start from `APPROVED` or `PUBLISH_AUTHORIZED` alone; Stage 2 confirmation (`final_confirmation_operator`, `final_confirmed_at`, immutable `confirmation_snapshot`) is revalidated inside `publish_initiate_task`.
- **Path Traversal Protection:** Media streaming and assembly validate paths against `MEDIA_ROOT`.
- **Emergency Shutdown:** `YOUTUBE_PUBLISHING_ENABLED=False` blocks new real upload initiations while preserving active job offsets and evidence for reconciliation.
