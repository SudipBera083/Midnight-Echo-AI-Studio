# Environment Setup

## Prerequisites
- Python 3.12+ (tested on Python 3.15.2 in `core/venv`)
- Node.js 20+ & npm (tested on Node v24.13.0, npm 11.6.2)
- Redis (native, Docker, or WSL) for Celery broker/backend
- Ollama (local) with a Qwen3 model (e.g. `ollama pull qwen3:8b`)

## Backend Setup (`core/`)
```powershell
cd core
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with your GEMINI_API_KEY and local settings
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

## Celery Worker (`core/`)
```powershell
cd core
.\venv\Scripts\celery.exe -A config worker -l info --pool=solo
```

## Frontend Setup (`frontend/`)
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

## Environment Variables (`core/.env`)
- `DJANGO_SECRET_KEY`: Django secret key
- `DJANGO_DEBUG`: `True` or `False`
- `DJANGO_ALLOWED_HOSTS`: Comma-separated hosts
- `DATABASE_URL`: Optional PostgreSQL URL (defaults to SQLite `core/db.sqlite3`)
- `CORS_ALLOWED_ORIGINS`: Allowed frontend origins
- `CSRF_TRUSTED_ORIGINS`: Trusted origins for CSRF
- `CELERY_BROKER_URL`: Redis URL (default `redis://127.0.0.1:6379/0`)
- `CELERY_RESULT_BACKEND`: Redis URL (default `redis://127.0.0.1:6379/1`)
- `CELERY_TASK_ALWAYS_EAGER`: `False` in normal async mode
- `OLLAMA_BASE_URL`: Local Ollama URL (default `http://127.0.0.1:11434`)
- `OLLAMA_MODEL`: Qwen3 model name (default `qwen3:8b`)
- `OLLAMA_TIMEOUT_SECONDS`: HTTP timeout in seconds (default `120`)
- `GEMINI_API_KEY`: Google Gemini API key
- `GEMINI_MODEL`: Default Gemini model (default `gemini-2.5-flash`)
- `GEMINI_FALLBACK_MODELS`: Comma-separated fallback models
- `GEMINI_DAILY_REQUEST_LIMIT`: Daily quota cap (default `100`)
- `YOUTUBE_API_KEY`: YouTube Data API v3 key (required for live Phase 2 `YouTubeResearchAgent`; if unset, agent returns `integration_status: unconfigured`)
- `YOUTUBE_DAILY_QUOTA_LIMIT`: Daily quota cap (default `10000`)
- `YOUTUBE_OAUTH_CLIENT_SECRETS_FILE`: Path to Google OAuth 2.0 client secrets JSON (Phase 5 channel publishing)
- `YOUTUBE_OAUTH_REDIRECT_URI`: OAuth callback URL (default `http://127.0.0.1:8000/api/v1/youtube/oauth-callback/`)
- `YOUTUBE_TOKEN_ENCRYPTION_KEY`: Optional Fernet key for OAuth token encryption (defaults to SHA-256 derived key from `DJANGO_SECRET_KEY`)
- **YouTube Analytics API v2 (Phase 6)**: Enable `YouTube Analytics API` in Google Cloud Console alongside `YouTube Data API v3`. Connected channels require the `https://www.googleapis.com/auth/yt-analytics.readonly` scope (re-consent preserves existing refresh tokens). Daily sync runs via Celery Beat (`studio.sync_channel_analytics`).
- `LYRIA_ENABLED`: `false` by default; set `true` to enable live Google Lyria calls
- `LYRIA_MODEL`: `lyria-3-pro-preview` (or `lyria-3-clip-preview`)
- `LYRIA_AUTH_MODE`: `api_key` or `vertex_ai`
- `LYRIA_API_KEY`: API key when `LYRIA_AUTH_MODE=api_key`
- `LYRIA_PROJECT_ID` / `LYRIA_LOCATION`: Google Cloud project & location when `LYRIA_AUTH_MODE=vertex_ai`
- `LYRIA_TIMEOUT` / `LYRIA_MAX_RETRIES`: Request timeout (120s) and transient retry count (2)
- `VEO_ENABLED`: `false` by default; set `true` to enable Google Veo video generation
- `VEO_MODEL`: `veo-3.1-fast-generate-001` (or `veo-3.1-generate-001`)
- `VEO_AUTH_MODE`: `vertex_ai` or `api_key`
- `VEO_PROJECT_ID` / `VEO_LOCATION` / `VEO_OUTPUT_BUCKET`: Vertex AI project, location, and optional GCS bucket
- `VEO_API_KEY`: API key when `VEO_AUTH_MODE=api_key`
- `IMAGE_GEN_ENABLED` / `IMAGE_GEN_MODEL`: Optional reference image generation (`imagen-3.0-generate-002`)
