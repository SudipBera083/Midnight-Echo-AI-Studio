from datetime import datetime, timezone as dt_timezone
import logging
from pathlib import Path
from zoneinfo import ZoneInfo
from django.utils import timezone

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.youtube_oauth import YouTubePublisher
from studio.models import ExecutionStatus, PipelineState, PublishingJob, YouTubeVideo
from studio.security import redact_sensitive_text

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)


def convert_schedule_to_utc(scheduled_iso: str, tz_name: str = "UTC") -> datetime:
    """Parse a local ISO datetime string in `tz_name` and convert it to UTC."""
    dt = datetime.fromisoformat(scheduled_iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    utc_dt = dt.astimezone(dt_timezone.utc)
    if utc_dt <= datetime.now(dt_timezone.utc):
        raise ValueError("Scheduled publication time must be in the future.")
    return utc_dt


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

        job.status = ExecutionStatus.RUNNING
        job.upload_attempts += 1
        job.error_message = ""
        job.save(update_fields=["status", "upload_attempts", "error_message", "updated_at"])

        def _on_progress(pct: int) -> None:
            job.upload_progress = pct
            job.save(update_fields=["upload_progress", "updated_at"])

        try:
            upload_res = self.publisher.upload_video(
                video_path=video_path,
                title=job.seo_data.youtube_title,
                description=job.seo_data.description,
                tags=list(job.seo_data.tags or []),
                category_id="10",
                privacy_status=job.visibility or "private",
                publish_at_utc=job.scheduled_for,
                progress_callback=_on_progress,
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

            job.youtube_video = yt_video
            job.status = ExecutionStatus.COMPLETED
            job.upload_progress = 100
            job.provider_metadata = upload_res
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
            job.status = ExecutionStatus.FAILED
            job.error_message = safe_err
            job.save(update_fields=["status", "error_message", "updated_at"])
            return AgentResult(
                success=False,
                output_payload={"publishing_job_id": job.pk},
                error_message=safe_err,
                logs=f"PublishingAgent failed: {safe_err}",
            )
