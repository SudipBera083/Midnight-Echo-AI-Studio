# YouTube Production Activation Runbook (Phase E.7.64)

**Purpose:** Staged, human-authorized activation sequence for Midnight Echo AI Studio.  
**Safety Invariant:** Real publishing remains disabled (`YOUTUBE_PUBLISHING_ENABLED=False`, `YOUTUBE_UPLOAD_PROVIDER=simulation`) until Stages 0–4 are explicitly completed and signed off.

---

## Stage 0 — Engineering Certification
- **Owner:** Lead Engineer / Architect
- **Preconditions:** All E.7.52–E.7.64 automated backend/frontend tests pass; `manage.py check` and `makemigrations --check --dry-run` pass; emergency shutdown and Beat reconciliation verified.
- **Status:** **COMPLETE** (Phase E.7.64).

## Stage 1 — Production Infrastructure
- **Owner:** Infrastructure / DevOps Operator
- **Actions:**
  1. Provision production host, domain, DNS, and TLS certificates (HTTPS only).
  2. Provision production `.env` with `DJANGO_DEBUG=False`, strong `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DATABASE_URL`, `REDIS_URL`, `YOUTUBE_TOKEN_ENCRYPTION_KEYS`, `REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True`.
  3. Keep `YOUTUBE_PUBLISHING_ENABLED=False` and `YOUTUBE_UPLOAD_PROVIDER=simulation` during initial boot.
  4. Run PostgreSQL migrations, collectstatic, and verify `/api/v1/healthz/`.
  5. Verify automated PostgreSQL and media backups + disposable restore drill.
- **Status:** **BLOCKED** (pending production host, DNS, TLS, and secret provisioning).

## Stage 2 — Google OAuth Configuration
- **Owner:** Project Owner / Google Cloud Admin
- **Actions:**
  1. Configure Google Cloud project and enable **YouTube Data API v3**.
  2. Configure OAuth consent screen with least-privilege scopes (`youtube.upload`, `youtube.readonly`).
  3. Register authorized HTTPS redirect URI (`https://<domain>/api/v1/youtube/oauth/callback/`).
  4. Provision `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE` securely on the production host (never committed to Git).
  5. Complete Google OAuth app verification for production use.
- **Status:** **BLOCKED** (external dependency).

## Stage 3 — OAuth Connection (Single Authorized Channel)
- **Owner:** Project Owner
- **Actions:**
  1. Authenticate in Midnight Echo AI Studio as the authorized operator.
  2. Initiate channel-specific OAuth for one explicitly authorized `YouTubeChannelConnection`.
  3. Verify `channel_id`, `channel_title`, `status=connected`, and encrypted token storage (no plaintext fallback, no client secret in DB).
- **Status:** **BLOCKED** (depends on Stage 2).

## Stage 4 — Real Provider Enablement
- **Owner:** Project Owner (explicit written sign-off required)
- **Actions:**
  1. Set `YOUTUBE_PUBLISHING_ENABLED=True` and `YOUTUBE_UPLOAD_PROVIDER=youtube_v3` in production environment.
  2. Restart `web`, `worker`, and `beat` services cleanly.
  3. Verify `studio.publish_reconcile` Beat schedule and monitoring endpoints.
- **Status:** **REAL PUBLISHING DISABLED / OWNER APPROVAL REQUIRED**.

## Stage 5 — First Upload Preparation & Execution
- **Owner:** Authorized Studio Operator
- **Actions:**
  1. Open `/publishing-console`, select an `PUBLISH_AUTHORIZED` release (e.g., Project #18 only after explicit owner review), validated video master, thumbnail, and connected channel.
  2. Run backend preflight (`POST /api/v1/publishing/console/preflight/`).
  3. Prepare `PublishingJob` (`PENDING_CONFIRMATION`) — verify no upload starts yet.
  4. Review immutable confirmation snapshot and submit explicit Stage 2 confirmation (`POST /api/v1/publishing/console/<job_id>/confirm/`).
  5. Monitor progress in `/publishing-monitor` through `UPLOADING` -> `PROCESSING` -> `PUBLICATION_SCHEDULED` or `PUBLISHED`.

## Rollback / Emergency Shutdown
- Set `YOUTUBE_PUBLISHING_ENABLED=False` and restart `web`, `worker`, `beat`.
- Follow `YOUTUBE_PUBLISHING_EMERGENCY_SHUTDOWN.md` and `EMERGENCY_SHUTDOWN_VERIFICATION_REPORT.md`.
