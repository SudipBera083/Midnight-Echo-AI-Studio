from datetime import datetime, timezone as dt_timezone
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.youtube_oauth import YouTubePublisher
from studio.models import ExecutionStatus, PipelineState, PublishingJob, YouTubeVideo
from studio.security import redact_sensitive_text

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)

SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
SUPPORTED_THUMBNAIL_EXTENSIONS = {".png", ".jpg", ".jpeg"}
MAX_VIDEO_FILE_BYTES = 256 * 1024 * 1024 * 1024  # 256 GB YouTube limit
MAX_VIDEO_DURATION_SECONDS = 12 * 3600  # 12 hours
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024  # 2 MB YouTube limit
MIN_THUMBNAIL_WIDTH = 640
MIN_THUMBNAIL_HEIGHT = 360
RESUMABLE_CHUNK_SIZE_BYTES = 5 * 1024 * 1024

YOUTUBE_CATEGORY_MAP = {
    "film & animation": "1",
    "autos & vehicles": "2",
    "music": "10",
    "pets & animals": "15",
    "sports": "17",
    "gaming": "20",
    "people & blogs": "22",
    "comedy": "23",
    "entertainment": "24",
    "news & politics": "25",
    "howto & style": "26",
    "education": "27",
    "science & technology": "28",
}


def resolve_youtube_category_id(category: str | None) -> str | None:
    """Resolve a YouTube category name or numeric ID to a valid YouTube category ID."""
    raw = (category or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return raw
    return YOUTUBE_CATEGORY_MAP.get(raw.lower())


def convert_schedule_to_utc(scheduled_iso: str, tz_name: str = "UTC") -> datetime:
    """Parse a local ISO datetime string in `tz_name` and convert it to UTC."""
    dt = datetime.fromisoformat(scheduled_iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    utc_dt = dt.astimezone(dt_timezone.utc)
    if utc_dt <= datetime.now(dt_timezone.utc):
        raise ValueError("Scheduled publication time must be in the future.")
    return utc_dt


def validate_publishing_readiness(job: PublishingJob) -> dict[str, Any]:
    """
    Validate video, thumbnail, and SEO metadata for YouTube publishing readiness
    without initiating any network upload or changing approval state.
    """
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    # 1. Video file & duration checks
    vg = job.video_generation
    video_path_str = getattr(vg, "output_file_path", "") or ""
    video_path = Path(video_path_str) if video_path_str else None
    if not vg.is_approved:
        errors.append("VideoGeneration must be approved.")
    if not video_path or not video_path.exists() or not video_path.is_file():
        errors.append("Approved video file is missing on disk.")
        checks["video"] = {"exists": False}
    else:
        ext = video_path.suffix.lower()
        size_bytes = video_path.stat().st_size
        if ext not in SUPPORTED_VIDEO_EXTENSIONS:
            errors.append(f"Unsupported video format '{ext}'. Supported: {', '.join(sorted(SUPPORTED_VIDEO_EXTENSIONS))}.")
        if size_bytes <= 0:
            errors.append("Video file is empty (0 bytes).")
        elif size_bytes > MAX_VIDEO_FILE_BYTES:
            errors.append("Video file exceeds YouTube 256 GB limit.")
        dur = getattr(vg, "duration_seconds", None)
        if dur is not None and (dur <= 0 or dur > MAX_VIDEO_DURATION_SECONDS):
            errors.append(f"Video duration ({dur}s) must be between 1s and {MAX_VIDEO_DURATION_SECONDS}s.")
        checks["video"] = {
            "exists": True,
            "extension": ext,
            "size_bytes": size_bytes,
            "duration_seconds": dur,
        }

    # 2. Thumbnail format, size, and dimension checks
    thumb = job.thumbnail
    if not thumb.validation_passed:
        errors.append("Thumbnail must pass validation.")
    thumb_path_str = getattr(thumb, "file_path", "") or ""
    thumb_path = Path(thumb_path_str) if thumb_path_str else None
    if not thumb_path or not thumb_path.exists() or not thumb_path.is_file():
        errors.append("Thumbnail image file is missing on disk.")
        checks["thumbnail"] = {"exists": False}
    else:
        t_ext = thumb_path.suffix.lower()
        t_size = thumb_path.stat().st_size
        if t_ext not in SUPPORTED_THUMBNAIL_EXTENSIONS:
            errors.append(f"Unsupported thumbnail format '{t_ext}'. Supported: .png, .jpg, .jpeg.")
        if t_size <= 0 or t_size > MAX_THUMBNAIL_BYTES:
            errors.append("Thumbnail file size must be between 1 byte and 2 MB.")
        width = height = None
        try:
            with Image.open(thumb_path) as img:
                width, height = img.size
            if width < MIN_THUMBNAIL_WIDTH or height < MIN_THUMBNAIL_HEIGHT:
                errors.append(
                    f"Thumbnail dimensions ({width}x{height}) are below YouTube minimum ({MIN_THUMBNAIL_WIDTH}x{MIN_THUMBNAIL_HEIGHT})."
                )
        except (UnidentifiedImageError, OSError) as exc:
            errors.append(f"Thumbnail file is not a valid image: {exc}")
        checks["thumbnail"] = {
            "exists": True,
            "extension": t_ext,
            "size_bytes": t_size,
            "width": width,
            "height": height,
        }

    # 3. SEO metadata, lyrics placeholder guard & schedule checks
    from agents.phase3 import is_placeholder_lyrics

    mg = getattr(vg, "music_generation", None)
    if mg and getattr(mg, "lyrics_version", None) and is_placeholder_lyrics(mg.lyrics_version):
        errors.append("Placeholder lyrics cannot be treated as valid lyrics for publishing.")

    seo = job.seo_data
    if not seo.is_approved or not seo.validation_passed:
        errors.append("SEOData must be validated and approved.")
    title = (seo.youtube_title or "").strip()
    description = (seo.description or "").strip()
    tags = list(seo.tags or [])
    if not title or len(title) > 100:
        errors.append("YouTube title must be between 1 and 100 characters.")
    if not description or len(description) > 5000:
        errors.append("YouTube description must be between 1 and 5000 characters.")
    if len(tags) > 30 or sum(len(str(t)) for t in tags) > 500:
        errors.append("YouTube tags exceed limit (max 30 tags, 500 total characters).")
    if job.visibility not in ("private", "unlisted", "public"):
        errors.append(f"Invalid visibility '{job.visibility}'.")
    category_id = resolve_youtube_category_id(getattr(seo, "category", "Music"))
    if not category_id:
        errors.append(f"Unsupported YouTube category '{getattr(seo, 'category', '')}'.")
    if job.scheduled_for and job.scheduled_for <= timezone.now():
        errors.append("Scheduled publication time must be in the future.")

    checks["metadata"] = {
        "title_length": len(title),
        "description_length": len(description),
        "tag_count": len(tags),
        "category": getattr(seo, "category", "Music"),
        "category_id": category_id or "",
        "visibility": job.visibility,
        "scheduled_for": job.scheduled_for.isoformat() if job.scheduled_for else None,
    }

    return {
        "ready": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }


def prepare_publishing_upload(job: PublishingJob, *, actor: str = "") -> dict[str, Any]:
    """
    Prepare resumable upload metadata and idempotency record without executing any YouTube upload.
    Never modifies job.is_approved or triggers automatic publishing.
    """
    readiness = validate_publishing_readiness(job)
    if not readiness["ready"]:
        return {
            "prepared": False,
            "publishing_job_id": job.pk,
            "readiness": readiness,
        }

    if not job.idempotency_key:
        job.idempotency_key = f"pub-{job.project.production_id}-{job.pk}"

    prep_meta = {
        "status": "prepared",
        "prepared_at": timezone.now().isoformat(),
        "prepared_by": actor or "studio_operator",
        "idempotency_key": job.idempotency_key,
        "video_size_bytes": readiness["checks"]["video"]["size_bytes"],
        "resumable_chunk_size_bytes": RESUMABLE_CHUNK_SIZE_BYTES,
    }
    meta = dict(job.provider_metadata or {})
    meta["upload_preparation"] = prep_meta
    audit = list(meta.get("upload_audit") or [])
    audit.append(
        {
            "event": "upload_prepared",
            "timestamp": prep_meta["prepared_at"],
            "actor": prep_meta["prepared_by"],
            "idempotency_key": job.idempotency_key,
        }
    )
    meta["upload_audit"] = audit
    job.provider_metadata = meta
    job.save(update_fields=["idempotency_key", "provider_metadata", "updated_at"])

    return {
        "prepared": True,
        "publishing_job_id": job.pk,
        "is_approved": job.is_approved,
        "upload_preparation": prep_meta,
        "readiness": readiness,
    }


class PublishingAgent(BaseAgent):
    name = "PublishingAgent"
    stage = PipelineState.YOUTUBE_UPLOAD
    provider_name = "youtube_data_api"
    target_phase = 5
    description = "Handles OAuth 2.0 resumable YouTube upload, thumbnail attachment, and scheduled publishing."

    def __init__(self, publisher: YouTubePublisher | None = None) -> None:
        self.publisher = publisher or YouTubePublisher()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        job_id = (context.input_payload or {}).get("publishing_job_id")
        job = (
            PublishingJob.objects.select_related("video_generation", "thumbnail", "seo_data", "youtube_video")
            .filter(pk=job_id, project=project)
            .first()
            if job_id
            else project.publishing_jobs.select_related("video_generation", "thumbnail", "seo_data", "youtube_video").first()
        )
        if not job:
            return AgentResult(success=False, error_message="No PublishingJob found for this project.")

        # Duplicate upload prevention
        if job.youtube_video and job.status == ExecutionStatus.COMPLETED:
            return AgentResult(
                success=True,
                output_payload={
                    "publishing_job_id": job.pk,
                    "youtube_video_id": job.youtube_video.youtube_video_id,
                    "youtube_url": job.youtube_video.youtube_url,
                    "idempotent_replay": True,
                },
                logs=f"PublishingJob #{job.pk} already confirmed on YouTube ({job.youtube_video.youtube_video_id}).",
            )

        # Strict approval & validation gates
        if not job.is_approved:
            return AgentResult(
                success=False,
                error_message="PublishingJob must be explicitly approved by the user before YouTube upload.",
            )
        if not job.video_generation.is_approved:
            return AgentResult(success=False, error_message="VideoGeneration must be approved.")
        if not job.thumbnail.validation_passed:
            return AgentResult(success=False, error_message="Thumbnail must pass validation.")
        if not job.seo_data.is_approved or not job.seo_data.validation_passed:
            return AgentResult(success=False, error_message="SEOData must be validated and approved.")

        video_path = job.video_generation.output_file_path
        if not video_path or not Path(video_path).exists():
            return AgentResult(success=False, error_message="Approved video file is missing on disk.")

        if job.scheduled_for and job.scheduled_for <= timezone.now():
            return AgentResult(success=False, error_message="Scheduled publication time must be in the future.")

        resumed_from_uri = bool(job.resumable_upload_uri)
        attempt_started_at = timezone.now().isoformat()
        job.status = ExecutionStatus.RUNNING
        job.upload_attempts += 1
        job.error_message = ""
        job.save(update_fields=["status", "upload_attempts", "error_message", "updated_at"])

        def _on_progress(pct: int) -> None:
            job.upload_progress = pct
            job.save(update_fields=["upload_progress", "updated_at"])

        def _on_resumable_uri(uri: str) -> None:
            if uri:
                job.resumable_upload_uri = uri
                job.save(update_fields=["resumable_upload_uri", "updated_at"])

        category_id = resolve_youtube_category_id(getattr(job.seo_data, "category", "Music")) or "10"

        try:
            upload_res = self.publisher.upload_video(
                video_path=video_path,
                title=job.seo_data.youtube_title,
                description=job.seo_data.description,
                tags=list(job.seo_data.tags or []),
                category_id=category_id,
                privacy_status=job.visibility or "private",
                publish_at_utc=job.scheduled_for,
                progress_callback=_on_progress,
                resumable_uri_callback=_on_resumable_uri,
            )
            yt_id = upload_res["youtube_video_id"]
            yt_url = upload_res["youtube_url"]

            if job.thumbnail.file_path and Path(job.thumbnail.file_path).exists():
                self.publisher.upload_thumbnail(yt_id, job.thumbnail.file_path)

            if job.seo_data.suggested_playlist:
                self.publisher.ensure_playlist_and_assign(yt_id, job.seo_data.suggested_playlist)

            yt_video = YouTubeVideo.objects.create(
                project=project,
                youtube_video_id=yt_id,
                youtube_url=yt_url,
                title=job.seo_data.youtube_title,
                visibility="private" if job.scheduled_for else (job.visibility or "private"),
                scheduled_publish_at=job.scheduled_for,
                published_at=None if job.scheduled_for else timezone.now(),
                processing_status=str(upload_res.get("status", {}).get("uploadStatus", "uploaded")),
            )

            meta = dict(job.provider_metadata or {})
            meta.update(upload_res)
            meta.pop("last_error", None)
            audit = list(meta.get("upload_audit") or [])
            audit.append(
                {
                    "event": "upload_completed",
                    "attempt": job.upload_attempts,
                    "started_at": attempt_started_at,
                    "finished_at": timezone.now().isoformat(),
                    "resumed_from_uri": resumed_from_uri,
                    "youtube_video_id": yt_id,
                }
            )
            meta["upload_audit"] = audit

            job.youtube_video = yt_video
            job.status = ExecutionStatus.COMPLETED
            job.upload_progress = 100
            job.resumable_upload_uri = ""
            job.provider_metadata = meta
            job.save()

            return AgentResult(
                success=True,
                output_payload={
                    "publishing_job_id": job.pk,
                    "youtube_video_id": yt_id,
                    "youtube_url": yt_url,
                },
                logs=f"Confirmed YouTube upload: {yt_url}",
            )
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            safe_err = redact_sensitive_text(str(exc))
            if isinstance(exc, ProviderQuotaError):
                error_code = "YOUTUBE_QUOTA_EXCEEDED"
                retryable = True
            elif isinstance(exc, ProviderUnavailableError):
                error_code = "YOUTUBE_UNAVAILABLE"
                retryable = True
            else:
                error_code = "YOUTUBE_UPLOAD_ERROR"
                retryable = False
            finished_at = timezone.now().isoformat()
            structured_err = {
                "error_code": error_code,
                "retryable": retryable,
                "message": safe_err,
                "attempt": job.upload_attempts,
                "failed_at": finished_at,
            }
            meta = dict(job.provider_metadata or {})
            meta["last_error"] = structured_err
            audit = list(meta.get("upload_audit") or [])
            audit.append(
                {
                    "event": "upload_failed",
                    "attempt": job.upload_attempts,
                    "started_at": attempt_started_at,
                    "finished_at": finished_at,
                    "resumed_from_uri": resumed_from_uri,
                    "error_code": error_code,
                    "retryable": retryable,
                    "error_message": safe_err,
                }
            )
            meta["upload_audit"] = audit
            job.status = ExecutionStatus.FAILED
            job.error_message = safe_err
            job.provider_metadata = meta
            job.save(update_fields=["status", "error_message", "provider_metadata", "updated_at"])
            return AgentResult(
                success=False,
                output_payload={"publishing_job_id": job.pk, "structured_error": structured_err},
                error_message=safe_err,
                logs=f"PublishingAgent failed: {safe_err}",
            )
