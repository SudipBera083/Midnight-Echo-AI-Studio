# Midnight Echo AI Studio — Deployment Guide

This guide covers zero-cost self-hosted deployment (both native Linux/Windows and Docker Compose).

## 1. System Requirements
- Python 3.12+ (with `venv`)
- Node.js 20+ & npm
- PostgreSQL 16+ (recommended for production; SQLite supported for local dev)
- Redis 7+ (Celery broker, result backend, distributed locks)
- FFmpeg & FFprobe on `PATH` (required for audio/video assembly)
- Optional: Ollama (`qwen3:8b`) for zero-cost local LLM inference

## 2. Environment Configuration
Copy `core/.env.example` to `core/.env` and set strong production values:
- `DJANGO_DEBUG=False`
- `DJANGO_SECRET_KEY=<32+ character random secret>`
- `DJANGO_ALLOWED_HOSTS=studio.example.com`
- `DJANGO_USE_HTTPS=True` (behind TLS-terminating reverse proxy such as Nginx/Caddy)
- `DATABASE_URL=postgres://user:password@127.0.0.1:5432/midnight_echo`
- `CELERY_BROKER_URL=redis://127.0.0.1:6379/0`
- `CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/1`
- `MEDIA_ROOT=/var/lib/midnight-echo/media` (persistent directory)

When `DJANGO_DEBUG=False`, startup validation (`validate_production_settings`) rejects default/short `DJANGO_SECRET_KEY` values and wildcard `ALLOWED_HOSTS`.

## 3. Native Self-Hosted Setup
### Backend & Database
```bash
cd core
python -m venv venv
source venv/bin/activate  # Windows: .\venv\Scripts\Activate.ps1
pip install -r requirements-prod.txt
python manage.py check
python manage.py migrate
python manage.py collectstatic --noinput
```

### Start Separate Production Processes
1. **Django Web (Gunicorn)**:
   ```bash
   gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120
   ```
2. **Celery Worker**:
   ```bash
   celery -A config worker -l INFO --concurrency=2
   ```
3. **Celery Beat (Run ONLY ONE instance)**:
   ```bash
   celery -A config beat -l INFO
   ```

### Frontend Production Build
```bash
cd frontend
npm ci
npm run build
```
Serve `frontend/dist` with Nginx (`frontend/nginx.conf` provides SPA `try_files $uri /index.html` fallback and `/api/` + `/media/` proxying).

## 4. Docker Compose Setup
```bash
docker compose build
docker compose up -d db redis
docker compose run --rm web python manage.py migrate
docker compose run --rm web python manage.py collectstatic --noinput
docker compose up -d
```
Persistent named volumes (`postgres_data`, `redis_data`, `media_data`) ensure database and generated media survive container restarts.
