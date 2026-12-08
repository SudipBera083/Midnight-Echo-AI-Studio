# Phase 8.9 — Controlled Staging Preparation Report

**Repository**: `https://github.com/SudipBera083/Midnight-Echo-AI-Studio.git`  
**Branch**: `feature/phase-7-integration`  
**Phase 7 Baseline**: `418f6e101725413881e872798dd5961c828b4844`  
**Phase 8 Infrastructure Verification**: `405362a4809782963c835f326f32df256fc6fceb`  
**Phase 8 Consolidation Commit**: `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4`  
**Status**: **PREPARED — AWAITING APPROVAL FOR STAGING DEPLOYMENT**

---

## 1. Git Audit
- **Current Branch**: `feature/phase-7-integration`
- **Local HEAD**: `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4` (`docs: consolidate phase 8 readiness audit and security remediation`)
- **`origin/feature/phase-7-integration`**: `7d2d5d7da9c8dc551c0eff7bfa22ed7058a01fc4` (in sync)
- **`main` Branch**: `de97914e95b1393baf380f8182731dd45dd11086` (unchanged)
- **Working Tree Before Phase 8.9 Docs**: Clean (`0` uncommitted changes).
- **Phase 8.9 Documentation Artifacts**:
  - `PHASE_8_9_STAGING_ACCEPTANCE_PLAN.md`
  - `PHASE_8_9_PREPARATION_REPORT.md`

---

## 2. Deployment Configuration Audit
Reviewed `docker-compose.yml`, `core/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `core/config/settings.py`, `core/.env.example`, `DEPLOYMENT.md`, `SECURITY.md`, and `ENVIRONMENT_SETUP.md`.

Key findings for staging:
1. **Production Guardrails (`core/config/settings.py`)**: `validate_production_settings()` enforces `DJANGO_SECRET_KEY >= 50` chars and explicit `DJANGO_ALLOWED_HOSTS` (no `*`) when `DJANGO_DEBUG=False`.
2. **Compose Service Topology (`docker-compose.yml`)**:
   - `db` (`postgres:16-alpine`) and `redis` (`redis:7-alpine` with `--appendonly yes`) have healthchecks and are isolated on the internal Compose network (no host ports).
   - `web` (Gunicorn, 3 workers, `appuser`) binds `127.0.0.1:8000:8000` and checks `/api/v1/monitoring/summary/`.
   - `worker` (`celery -A config worker -l INFO --concurrency=2`) and `beat` (`celery -A config beat -l INFO`) run as `appuser` sharing `media_data`.
   - `frontend` (`nginx:1.27-alpine`) mounts `media_data:/app/media:ro` and currently binds `80:80`.
3. **Staging Adjustments Needed**:
   - **Controlled `X-Forwarded-Proto` & Loopback Binding**: Bind `frontend` to `127.0.0.1:8080:80` so public clients cannot bypass the host TLS proxy to spoof `X-Forwarded-Proto`. Configure the host proxy (Caddy/Nginx) to strip/overwrite client-supplied `X-Forwarded-Proto` with `https`, and update `frontend/nginx.conf` to forward that controlled `$forwarded_proto` (via `map $http_x_forwarded_proto $forwarded_proto`) instead of `$scheme`.
   - **Origins**: Set `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` to `https://<staging-host>` (they default to `localhost:5173`).
   - **Safe Database Rollback**: Rollbacks must restore into a separate disposable database (`midnight_echo_rollback_verify`), verify schema/migrations/data first, and require explicit operator approval before any destructive database cutover.

---

## 3. Secret Management Checklist
See Section 3 of `PHASE_8_9_STAGING_ACCEPTANCE_PLAN.md` for the full checklist covering:
- `DJANGO_SECRET_KEY` (`>= 50` random chars)
- `DJANGO_DEBUG=False`
- `DJANGO_ALLOWED_HOSTS` (explicit staging domain, no `*`)
- `DJANGO_USE_HTTPS=True` (+ `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS`)
- `DATABASE_URL` & `POSTGRES_PASSWORD`
- Redis / Celery (`CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER=False`)
- YouTube OAuth (`YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`, `YOUTUBE_OAUTH_REDIRECT_URI`, `YOUTUBE_API_KEY`)
- `YOUTUBE_TOKEN_ENCRYPTION_KEY`
- AI providers (`GEMINI_API_KEY`, `OLLAMA_BASE_URL`, `LYRIA_ENABLED=false`, `VEO_ENABLED=false`, `IMAGE_GEN_ENABLED=false`)
- SMTP (`EMAIL_BACKEND` / `MAILERS` — **only** if production email alerts are enabled)

No actual secret values were printed, requested, or committed.

---

## 4. Network & Security Readiness
- **HTTPS, Cookies & HSTS**: When `DJANGO_DEBUG=False` and `DJANGO_USE_HTTPS=True`, `settings.py` enables `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SESSION_COOKIE_HTTPONLY`, `SECURE_HSTS_SECONDS=31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD`, `X_FRAME_OPTIONS='DENY'`, and `SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https')`.
- **Dashboard Authentication Boundary**: State-changing monitoring endpoints enforce `[IsAuthenticated, IsMonitoringOperator]`; read-only dashboard endpoints use `AllowAny` for internal studio use and must be placed behind VPN, IP allowlist, or reverse-proxy auth in staging.
- **Private Media Authorization**: Nginx `/media/` disables directory listing (`autoindex off`), adds `X-Content-Type-Options: nosniff`, and blocks `.php|py|sh|pl|cgi|exe|bat|cmd` (`403`). Multi-user deployments with private media must add Nginx `internal;` + Django `X-Accel-Redirect`.
- **Network Exposure**: PostgreSQL (`5432`) and Redis (`6379`) are internal-only; `web` binds `127.0.0.1:8000`.
- **Health Checks & Logging**: `/api/v1/health/`, `/api/v1/system/health/`, and `/api/v1/monitoring/summary/` are active; `SecretRedactingFilter` is attached to root `console` logging.

---

## 5. Low-Cost Staging Deployment Options Evaluation
The current stack requires **6 always-on containers** (`postgres:16`, `redis:7`, `gunicorn`, `celery worker`, `celery beat`, `nginx`) plus persistent volumes (`postgres_data`, `redis_data`, `media_data`). Free PaaS tiers do **not** support persistent multi-container PostgreSQL + Redis + Celery Worker + single-instance Beat + shared media volumes.

| Option | Operational Complexity | Persistence (`db`, `redis`, `media`) | Resource Fit | HTTPS Support | Estimated Cost |
| --- | --- | --- | --- | --- | --- |
| **1. Single Linux VPS + Docker Compose + Caddy** *(Recommended)* | **Low** — runs existing `docker-compose.yml` unchanged + ~10-line `Caddyfile` | **Full** — local SSD Docker volumes + local `backups/*.dump` | 2 vCPU / 4 GB RAM / 40 GB SSD fits all 6 containers + FFmpeg | **Automatic** (Let's Encrypt TLS + IP/BasicAuth gate) | **~$4–$6/mo** (Hetzner/DigitalOcean/Linode) |
| **2. Self-Hosted / Local Linux VM + Tailscale Funnel/VPN** | **Low–Medium** — requires local always-on hardware | **Full** — local disk volumes | Depends on local host | **Automatic** via Tailscale / Caddy | **$0/mo** (existing hardware + electricity) |
| **3. PaaS Multi-Service (Render / Railway / Fly.io)** | **High** — must split Compose into 6 managed services + shared NFS/S3 for `media_data` | **Partial / Extra Cost** — ephemeral local disks break `/app/media` without S3/volume add-ons | Per-service RAM billing | **Built-in** | **~$25–$50+/mo** (free tiers cannot run Beat + Worker + Postgres + Redis) |
| **4. Managed Kubernetes (EKS / GKE / AKS)** | **Very High** — overkill for single-studio staging | **Complex** (PVCs / ReadWriteMany for `media_data`) | High control-plane overhead | Ingress + cert-manager | **$70+/mo** |

**Recommendation**: **Option 1 (Single Linux VPS, 2 vCPU / 4 GB RAM, Docker Compose + Caddy)** or **Option 2 (Private VM + Tailscale)** if zero-dollar hardware is available.

---

## 6. Staging Acceptance Plan
Created: [PHASE_8_9_STAGING_ACCEPTANCE_PLAN.md](PHASE_8_9_STAGING_ACCEPTANCE_PLAN.md)

---

## 7. Recommended Next Action
1. Review `PHASE_8_9_STAGING_ACCEPTANCE_PLAN.md` and `PHASE_8_9_PREPARATION_REPORT.md`.
2. Approve whether to commit these two Phase 8.9 planning documents to `feature/phase-7-integration` and which staging host option (VPS + Caddy vs. private VM + VPN) to target.
3. **Do not deploy** until `frontend/nginx.conf` `X-Forwarded-Proto` preservation and `core/.env` staging secrets are confirmed on the target host.
