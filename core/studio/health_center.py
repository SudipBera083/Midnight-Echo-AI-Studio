from dataclasses import asdict, dataclass, field
import logging
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone
from google import genai
import redis as redis_lib
import requests

from ai_providers.image_provider import GeminiImageProvider
from ai_providers.lyria_provider import LyriaMusicProvider
from ai_providers.ollama_provider import OllamaProvider
from ai_providers.veo_provider import VeoVideoProvider
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from ai_providers.youtube_oauth import YouTubeOAuthManager
from config.celery import app as celery_app
from .models import HealthStatus, ProviderHealthCheck
from .security import redact_sensitive_text

logger = logging.getLogger(__name__)


@dataclass
class HealthCheckResult:
    provider_id: str
    provider_name: str
    category: str
    status: str
    is_configured: bool
    is_reachable: bool | None
    is_authenticated: bool | None
    last_successful_check: str | None
    last_attempted_check: str
    latency_ms: float | None
    error_message: str
    check_type: str
    remediation: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _last_success_iso(provider_id: str) -> str | None:
    row = (
        ProviderHealthCheck.objects.filter(provider_id=provider_id, status=HealthStatus.HEALTHY)
        .order_by("-created_at")
        .first()
    )
    return row.created_at.isoformat() if row else None


def _check_ollama(timeout: int) -> dict[str, Any]:
    provider = OllamaProvider(timeout_seconds=timeout)
    url = f"{provider.base_url}/api/tags"
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        models = [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
        has_model = any(m == provider.model or m.startswith(f"{provider.model}:") for m in models)
        if has_model:
            return {
                "status": HealthStatus.HEALTHY,
                "is_configured": True,
                "is_reachable": True,
                "is_authenticated": None,
                "error_message": "",
                "remediation": "",
                "metadata": {"configured_model": provider.model, "models_count": len(models)},
            }
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": f"Ollama server is reachable, but configured model '{provider.model}' is not installed.",
            "remediation": f"Run: ollama pull {provider.model}",
            "metadata": {"configured_model": provider.model, "available_models": models[:10]},
        }
    except requests.RequestException as exc:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": f"Start local Ollama daemon at {provider.base_url} and pull {provider.model}.",
            "metadata": {"base_url": provider.base_url, "configured_model": provider.model},
        }


def _check_gemini(timeout: int) -> dict[str, Any]:
    api_key = getattr(settings, "GEMINI_API_KEY", "")
    model = getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "GEMINI_API_KEY is not configured.",
            "remediation": "Set GEMINI_API_KEY in core/.env.",
            "metadata": {"configured_model": model},
        }
    client = genai.Client(api_key=api_key)
    try:
        client.models.get(model=model)
        return {
            "status": HealthStatus.HEALTHY,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": True,
            "error_message": "",
            "remediation": "",
            "metadata": {"configured_model": model},
        }
    except Exception as exc:
        code = getattr(exc, "code", None)
        msg = redact_sensitive_text(str(exc))
        if code in (401, 403):
            st, auth, rem = HealthStatus.AUTHENTICATION_ERROR, False, "Verify GEMINI_API_KEY is valid."
        elif code == 429 or "quota" in msg.lower():
            st, auth, rem = HealthStatus.QUOTA_EXHAUSTED, True, "Wait for Gemini free-tier quota reset."
        else:
            st, auth, rem = HealthStatus.UNAVAILABLE, None, "Check network connectivity and GEMINI_MODEL."
        return {
            "status": st,
            "is_configured": True,
            "is_reachable": st != HealthStatus.UNAVAILABLE,
            "is_authenticated": auth,
            "error_message": msg,
            "remediation": rem,
            "metadata": {"configured_model": model},
        }
    finally:
        try:
            client.close()
        except Exception:
            pass


def _check_lyria(_timeout: int) -> dict[str, Any]:
    health = LyriaMusicProvider().check_health()
    if health["status"] in ("disabled", "unconfigured"):
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": None,
            "error_message": health.get("message") or "Lyria credentials not configured.",
            "remediation": "Set LYRIA_ENABLED=true and configure LYRIA_API_KEY or Vertex AI credentials.",
            "metadata": health,
        }
    return {
        "status": HealthStatus.UNKNOWN,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": None,
        "error_message": "Lyria generation capability cannot be verified without an actual Interactions API generation request.",
        "remediation": "No action needed; avoided expensive audio generation during health check.",
        "metadata": health,
    }


def _check_veo(_timeout: int) -> dict[str, Any]:
    health = VeoVideoProvider().check_health()
    if health["status"] in ("disabled", "unconfigured"):
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": None,
            "error_message": health.get("message") or "Veo credentials not configured.",
            "remediation": "Set VEO_ENABLED=true and configure VEO_PROJECT_ID (Vertex AI) or VEO_API_KEY.",
            "metadata": health,
        }
    return {
        "status": HealthStatus.UNKNOWN,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": None,
        "error_message": "Veo generation capability cannot be verified without an actual generate_videos operation.",
        "remediation": "No action needed; avoided expensive video generation during health check.",
        "metadata": health,
    }


def _check_gemini_image(_timeout: int) -> dict[str, Any]:
    health = GeminiImageProvider().check_health()
    if health["status"] in ("disabled", "unconfigured"):
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": None,
            "error_message": health.get("message") or "Image generation not configured.",
            "remediation": "Set IMAGE_GEN_ENABLED=true and GEMINI_API_KEY in core/.env.",
            "metadata": health,
        }
    return {
        "status": HealthStatus.UNKNOWN,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": None,
        "error_message": "Imagen capability cannot be verified without an actual image generation request.",
        "remediation": "No action needed; avoided expensive image generation during health check.",
        "metadata": health,
    }


def _check_youtube_data_api(timeout: int) -> dict[str, Any]:
    api_key = getattr(settings, "YOUTUBE_API_KEY", "")
    if not api_key:
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "YOUTUBE_API_KEY is not configured.",
            "remediation": "Set YOUTUBE_API_KEY in core/.env for live YouTube research.",
            "metadata": {},
        }
    try:
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "id", "id": "dQw4w9WgXcQ", "key": api_key},
            timeout=timeout,
        )
        if resp.status_code == 200:
            return {
                "status": HealthStatus.HEALTHY,
                "is_configured": True,
                "is_reachable": True,
                "is_authenticated": True,
                "error_message": "",
                "remediation": "",
                "metadata": {"quota_cost_units": 1},
            }
        body = resp.json() if resp.content else {}
        reason = body.get("error", {}).get("errors", [{}])[0].get("reason", "")
        if resp.status_code == 429 or reason in ("quotaExceeded", "dailyLimitExceeded"):
            return {
                "status": HealthStatus.QUOTA_EXHAUSTED,
                "is_configured": True,
                "is_reachable": True,
                "is_authenticated": True,
                "error_message": "YouTube Data API daily quota exhausted.",
                "remediation": "Wait for daily YouTube API quota reset.",
                "metadata": {"http_status": resp.status_code},
            }
        return {
            "status": HealthStatus.AUTHENTICATION_ERROR,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": False,
            "error_message": f"YouTube Data API rejected key (HTTP {resp.status_code}).",
            "remediation": "Verify YOUTUBE_API_KEY and ensure YouTube Data API v3 is enabled in Google Cloud.",
            "metadata": {"http_status": resp.status_code},
        }
    except requests.RequestException as exc:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": "Check outbound internet connectivity to googleapis.com.",
            "metadata": {},
        }


def _check_youtube_oauth(_timeout: int) -> dict[str, Any]:
    mgr = YouTubeOAuthManager()
    conn = mgr.get_connection_status()
    if not conn["client_secrets_configured"] and not conn["connected"]:
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is not configured.",
            "remediation": "Configure YOUTUBE_OAUTH_CLIENT_SECRETS_FILE in core/.env and connect a channel.",
            "metadata": conn,
        }
    if not conn["connected"]:
        return {
            "status": HealthStatus.AUTHENTICATION_ERROR,
            "is_configured": True,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "Client secrets configured, but no YouTube channel is connected via OAuth 2.0.",
            "remediation": "Connect a YouTube channel from Publishing Calendar.",
            "metadata": conn,
        }
    if not conn.get("analytics_authorized"):
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": None,
            "is_authenticated": True,
            "error_message": "OAuth connected for upload, but missing yt-analytics.readonly scope.",
            "remediation": "Re-authorize channel permissions in YouTube Analytics.",
            "metadata": conn,
        }
    return {
        "status": HealthStatus.HEALTHY,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": True,
        "error_message": "",
        "remediation": "",
        "metadata": {"channel_title": conn.get("channel_title", ""), "scopes_count": len(conn.get("scopes", []))},
    }


def _check_youtube_analytics(_timeout: int) -> dict[str, Any]:
    health = YouTubeAnalyticsProvider().check_health()
    st = health["integration_status"]
    if st == "unconfigured":
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "YouTube OAuth is not configured.",
            "remediation": "Configure YOUTUBE_OAUTH_CLIENT_SECRETS_FILE and connect a channel.",
            "metadata": health,
        }
    if st == "unauthorized":
        return {
            "status": HealthStatus.AUTHENTICATION_ERROR,
            "is_configured": True,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "YouTube channel not authorized.",
            "remediation": "Connect a YouTube channel via OAuth 2.0.",
            "metadata": health,
        }
    if st == "permission_required":
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": None,
            "is_authenticated": False,
            "error_message": "Missing yt-analytics.readonly OAuth scope.",
            "remediation": "Click 'Authorize Analytics Scope' in YouTube Analytics.",
            "metadata": health,
        }
    return {
        "status": HealthStatus.HEALTHY,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": True,
        "error_message": "",
        "remediation": "",
        "metadata": health,
    }


def _check_database(_timeout: int) -> dict[str, Any]:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return {
            "status": HealthStatus.HEALTHY,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": "",
            "remediation": "",
            "metadata": {"engine": settings.DATABASES["default"]["ENGINE"]},
        }
    except Exception as exc:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": "Verify database service and DATABASE_URL settings.",
            "metadata": {},
        }


def _check_redis(timeout: int) -> dict[str, Any]:
    broker_url = getattr(settings, "CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
    try:
        client = redis_lib.Redis.from_url(broker_url, socket_connect_timeout=min(timeout, 3))
        if client.ping():
            return {
                "status": HealthStatus.HEALTHY,
                "is_configured": True,
                "is_reachable": True,
                "is_authenticated": None,
                "error_message": "",
                "remediation": "",
                "metadata": {"url": broker_url},
            }
    except Exception as exc:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": "Start Redis server (or Docker Redis) on port 6379.",
            "metadata": {"url": broker_url},
        }
    return {
        "status": HealthStatus.UNAVAILABLE,
        "is_configured": True,
        "is_reachable": False,
        "is_authenticated": None,
        "error_message": "Redis PING returned False.",
        "remediation": "Check Redis server health.",
        "metadata": {"url": broker_url},
    }


def _check_celery_workers(timeout: int) -> dict[str, Any]:
    redis_res = _check_redis(timeout)
    if redis_res["status"] != HealthStatus.HEALTHY:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": "Cannot inspect Celery workers because Redis broker is offline.",
            "remediation": "Start Redis and run: celery -A config worker -l info --pool=solo",
            "metadata": {"workers": []},
        }
    try:
        inspector = celery_app.control.inspect(timeout=min(timeout, 2))
        ping = inspector.ping() or {}
        workers = list(ping.keys())
        if workers:
            return {
                "status": HealthStatus.HEALTHY,
                "is_configured": True,
                "is_reachable": True,
                "is_authenticated": None,
                "error_message": "",
                "remediation": "",
                "metadata": {"workers": workers},
            }
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": "Redis broker is online, but no active Celery workers responded.",
            "remediation": "Start a Celery worker: celery -A config worker -l info --pool=solo",
            "metadata": {"workers": []},
        }
    except Exception as exc:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": "Verify Celery worker and Redis connectivity.",
            "metadata": {"workers": []},
        }


def _check_celery_beat(timeout: int) -> dict[str, Any]:
    schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
    if not schedule:
        return {
            "status": HealthStatus.NOT_CONFIGURED,
            "is_configured": False,
            "is_reachable": None,
            "is_authenticated": None,
            "error_message": "CELERY_BEAT_SCHEDULE is empty.",
            "remediation": "Configure periodic tasks in CELERY_BEAT_SCHEDULE.",
            "metadata": {},
        }
    try:
        client = redis_lib.Redis.from_url(
            settings.CELERY_BROKER_URL,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
        )
        client.ping()
        raw_hb = client.get("midnight_echo:celery_beat:heartbeat")
    except Exception:
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": "Celery Beat schedule configured, but Redis broker is offline.",
            "remediation": "Start Redis and run: celery -A config beat -l info",
            "metadata": {"scheduled_tasks": list(schedule.keys())},
        }

    if isinstance(raw_hb, (bytes, str)) and raw_hb:
        last_hb = raw_hb.decode("utf-8", errors="replace") if isinstance(raw_hb, bytes) else raw_hb
        return {
            "status": HealthStatus.HEALTHY,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": "",
            "remediation": "",
            "metadata": {
                "scheduled_tasks": list(schedule.keys()),
                "last_heartbeat": last_hb,
            },
        }

    return {
        "status": HealthStatus.UNKNOWN,
        "is_configured": True,
        "is_reachable": None,
        "is_authenticated": None,
        "error_message": "Beat schedule and Redis broker are ready, but no recent Beat heartbeat was recorded within the TTL window.",
        "remediation": "Verify celery -A config beat is running and dispatching studio.beat_heartbeat.",
        "metadata": {"scheduled_tasks": list(schedule.keys())},
    }


def _check_binary(binary_name: str, remediation: str) -> dict[str, Any]:
    exe = shutil.which(binary_name)
    if not exe:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": False,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": f"{binary_name} executable not found on PATH.",
            "remediation": remediation,
            "metadata": {},
        }
    try:
        proc = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=5)
        first_line = (proc.stdout or proc.stderr or "").splitlines()[0] if (proc.stdout or proc.stderr) else ""
        return {
            "status": HealthStatus.HEALTHY,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": "",
            "remediation": "",
            "metadata": {"path": exe, "version": first_line[:120]},
        }
    except Exception as exc:
        return {
            "status": HealthStatus.DEGRADED,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": redact_sensitive_text(str(exc)),
            "remediation": remediation,
            "metadata": {"path": exe},
        }


def _check_opencv(_timeout: int) -> dict[str, Any]:
    try:
        import cv2  # type: ignore

        return {
            "status": HealthStatus.HEALTHY,
            "is_configured": True,
            "is_reachable": True,
            "is_authenticated": None,
            "error_message": "",
            "remediation": "",
            "metadata": {"version": getattr(cv2, "__version__", "unknown")},
        }
    except ImportError:
        return {
            "status": HealthStatus.UNAVAILABLE,
            "is_configured": False,
            "is_reachable": False,
            "is_authenticated": None,
            "error_message": "opencv-python (cv2) is not installed in this environment.",
            "remediation": "Install opencv-python if frame-level OpenCV checks are required (FFprobe/FFmpeg is primary).",
            "metadata": {},
        }


PROVIDER_DEFINITIONS: dict[str, tuple[str, str, Callable[[int], dict[str, Any]]]] = {
    "ollama": ("Ollama (Local Qwen3)", "ai", _check_ollama),
    "gemini": ("Google Gemini LLM", "ai", _check_gemini),
    "lyria": ("Google Lyria Music", "ai", _check_lyria),
    "veo": ("Google Veo Video", "ai", _check_veo),
    "gemini_image": ("Google Imagen / Reference Images", "ai", _check_gemini_image),
    "youtube_data_api": ("YouTube Data API v3", "youtube", _check_youtube_data_api),
    "youtube_oauth": ("YouTube OAuth 2.0", "youtube", _check_youtube_oauth),
    "youtube_analytics": ("YouTube Analytics API v2", "youtube", _check_youtube_analytics),
    "database": ("Database (SQLite / PostgreSQL)", "infrastructure", _check_database),
    "redis": ("Redis Broker & Cache", "infrastructure", _check_redis),
    "celery_workers": ("Celery Workers", "infrastructure", _check_celery_workers),
    "celery_beat": ("Celery Beat Scheduler", "infrastructure", _check_celery_beat),
    "ffmpeg": ("FFmpeg Media Engine", "infrastructure", lambda _t: _check_binary("ffmpeg", "Install FFmpeg and add it to PATH.")),
    "ffprobe": ("FFprobe Stream Analyzer", "infrastructure", lambda _t: _check_binary("ffprobe", "Install FFprobe (bundled with FFmpeg) and add it to PATH.")),
    "opencv": ("OpenCV (cv2)", "infrastructure", _check_opencv),
}


def list_provider_ids() -> list[str]:
    return list(PROVIDER_DEFINITIONS.keys())


def check_provider_health(
    provider_id: str,
    persist: bool = True,
    check_type: str = "LIVE",
    timeout_seconds: int | None = None,
) -> HealthCheckResult:
    """Execute a safe, non-overlapping health check for a single provider."""
    if provider_id not in PROVIDER_DEFINITIONS:
        raise ValueError(f"Unknown provider_id: {provider_id}")

    name, category, checker = PROVIDER_DEFINITIONS[provider_id]
    timeout = timeout_seconds or getattr(settings, "PROVIDER_HEALTH_TIMEOUT_SECONDS", 5)
    lock_key = f"midnight_echo:health_lock:{provider_id}"

    if not cache.add(lock_key, "1", timeout=30):
        latest = ProviderHealthCheck.objects.filter(provider_id=provider_id).first()
        return HealthCheckResult(
            provider_id=provider_id,
            provider_name=name,
            category=category,
            status=latest.status if latest else HealthStatus.UNKNOWN,
            is_configured=latest.is_configured if latest else False,
            is_reachable=latest.is_reachable if latest else None,
            is_authenticated=latest.is_authenticated if latest else None,
            last_successful_check=_last_success_iso(provider_id),
            last_attempted_check=timezone.now().isoformat(),
            latency_ms=latest.latency_ms if latest else None,
            error_message="Health check already in progress for this provider.",
            check_type=check_type,
            remediation="",
            metadata={"concurrent_skip": True},
        )

    t0 = time.monotonic()
    try:
        raw = checker(timeout)
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        now = timezone.now()
        last_ok = now.isoformat() if raw["status"] == HealthStatus.HEALTHY else _last_success_iso(provider_id)
        safe_err = redact_sensitive_text(raw.get("error_message", ""))

        if persist:
            ProviderHealthCheck.objects.create(
                provider_id=provider_id,
                provider_name=name,
                category=category,
                status=raw["status"],
                is_configured=bool(raw.get("is_configured", False)),
                is_reachable=raw.get("is_reachable"),
                is_authenticated=raw.get("is_authenticated"),
                check_type=check_type,
                latency_ms=latency_ms,
                error_message=safe_err,
                remediation=raw.get("remediation", ""),
                metadata=raw.get("metadata", {}),
                last_successful_at=now if raw["status"] == HealthStatus.HEALTHY else None,
            )
            retention = getattr(settings, "PROVIDER_HEALTH_HISTORY_RETENTION", 100)
            excess_ids = list(
                ProviderHealthCheck.objects.filter(provider_id=provider_id)
                .order_by("-created_at")
                .values_list("id", flat=True)[retention:]
            )
            if excess_ids:
                ProviderHealthCheck.objects.filter(id__in=excess_ids).delete()

        return HealthCheckResult(
            provider_id=provider_id,
            provider_name=name,
            category=category,
            status=raw["status"],
            is_configured=bool(raw.get("is_configured", False)),
            is_reachable=raw.get("is_reachable"),
            is_authenticated=raw.get("is_authenticated"),
            last_successful_check=last_ok,
            last_attempted_check=now.isoformat(),
            latency_ms=latency_ms,
            error_message=safe_err,
            check_type=check_type,
            remediation=raw.get("remediation", ""),
            metadata=raw.get("metadata", {}),
        )
    finally:
        cache.delete(lock_key)


def run_all_health_checks(
    category: str | None = None,
    persist: bool = True,
    check_type: str = "LIVE",
) -> dict[str, Any]:
    """Run health checks across all (or category-filtered) registered providers."""
    results: list[dict[str, Any]] = []
    for pid, (_name, cat, _fn) in PROVIDER_DEFINITIONS.items():
        if category and cat != category:
            continue
        results.append(check_provider_health(pid, persist=persist, check_type=check_type).to_dict())

    counts = {
        "total": len(results),
        "healthy": sum(1 for r in results if r["status"] == HealthStatus.HEALTHY),
        "degraded": sum(1 for r in results if r["status"] == HealthStatus.DEGRADED),
        "unavailable": sum(1 for r in results if r["status"] == HealthStatus.UNAVAILABLE),
        "not_configured": sum(1 for r in results if r["status"] == HealthStatus.NOT_CONFIGURED),
        "authentication_error": sum(1 for r in results if r["status"] == HealthStatus.AUTHENTICATION_ERROR),
        "quota_exhausted": sum(1 for r in results if r["status"] == HealthStatus.QUOTA_EXHAUSTED),
        "unknown": sum(1 for r in results if r["status"] == HealthStatus.UNKNOWN),
    }
    if counts["unavailable"] > 0 or counts["authentication_error"] > 0:
        overall = HealthStatus.DEGRADED if counts["healthy"] > 0 else HealthStatus.UNAVAILABLE
    elif counts["degraded"] > 0 or counts["quota_exhausted"] > 0:
        overall = HealthStatus.DEGRADED
    elif counts["healthy"] == counts["total"] and counts["total"] > 0:
        overall = HealthStatus.HEALTHY
    else:
        overall = HealthStatus.DEGRADED

    return {
        "overall_status": overall,
        "summary": counts,
        "providers": results,
        "checked_at": timezone.now().isoformat(),
    }
