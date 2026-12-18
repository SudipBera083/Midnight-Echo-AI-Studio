from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from ai_providers.youtube_upload_provider import (
    UploadErrorClassification,
    UploadProviderError,
    get_upload_provider,
)
from studio.models import (
    PublishingJob,
    PublishingJobStatus,
    YouTubeChannelConnection,
    YouTubeReleasePackage,
)
from studio.publishing_lifecycle import (
    record_job_event,
    run_publish_preflight,
    transition_publishing_job,
)
from studio.security import redact_sensitive_text

logger = logging.getLogger(__name__)

NON_RETRYABLE_CLASSIFICATIONS = {
    UploadErrorClassification.NON_RETRYABLE.value,
    UploadErrorClassification.MEDIA_INVALID.value,
    UploadErrorClassification.AUTHENTICATION_REQUIRED.value,
    UploadErrorClassification.PERMISSION_DENIED.value,
}


def _compute_backoff_seconds(retry_count: int) -> int:
    return min(300, 15 * (2 ** max(0, retry_count - 1)))


def _acquire_job_lock(job_id: int, owner_token: str, timeout: int = 300) -> bool:
    return bool(cache.add(f"midnight_echo:lock:publish:job:{job_id}", owner_token or "local", timeout=timeout))


def _release_job_lock(job_id: int) -> None:
    cache.delete(f"midnight_echo:lock:publish:job:{job_id}")


@shared_task(bind=True, name="studio.publish_preflight")
def publish_preflight_task(
    self,
    *,
    release_package_id: int,
    channel_connection_id: int | None = None,
    idempotency_key: str = "",
    job_id: int | None = None,
) -> dict[str, Any]:
    """Validate release package, media, metadata, and channel readiness without mutating state."""
    pkg = YouTubeReleasePackage.objects.select_related(
        "project", "selected_thumbnail", "video_generation"
    ).filter(pk=release_package_id).first()
    conn = (
        YouTubeChannelConnection.objects.filter(pk=channel_connection_id).first()
        if channel_connection_id is not None
        else None
    )
    result = run_publish_preflight(
        release_pkg=pkg,
        channel_conn=conn,
        idempotency_key=idempotency_key,
        current_job_id=job_id,
    )
    if job_id is not None:
        job = PublishingJob.objects.filter(pk=job_id).first()
        if job is not None:
            record_job_event(
                job,
                event_type="preflight_checked",
                previous_status=job.publishing_status,
                new_status=job.publishing_status,
                actor="system",
                details={"passed": result["passed"], "errors": result["errors"]},
            )
    return result


@shared_task(bind=True, name="studio.publish_initiate")
def publish_initiate_task(self, job_id: int, actor: str = "system") -> dict[str, Any]:
    """Initiate a resumable upload session for a QUEUED PublishingJob."""
    lock_owner = str(getattr(self.request, "id", None) or "local")
    if not _acquire_job_lock(job_id, lock_owner):
        return {"status": "skipped", "reason": "Job is currently locked by another worker."}

    try:
        with transaction.atomic():
            job = (
                PublishingJob.objects.select_for_update(of=("self",))
                .select_related("release_package", "channel_connection", "release_package__selected_thumbnail", "release_package__video_generation")
                .get(pk=job_id)
            )
            if job.publishing_status in (
                PublishingJobStatus.UPLOADING,
                PublishingJobStatus.PROCESSING,
                PublishingJobStatus.PUBLICATION_SCHEDULED,
                PublishingJobStatus.SIMULATED_COMPLETE,
                PublishingJobStatus.PUBLISHED,
                PublishingJobStatus.CANCELLED,
            ) and (job.upload_session_id or job.publishing_status != PublishingJobStatus.UPLOADING):
                return {"status": "noop", "publishing_status": job.publishing_status, "job_id": job.pk}

            if job.publishing_status != PublishingJobStatus.QUEUED:
                return {
                    "status": "skipped",
                    "reason": f"Job must be QUEUED to initiate (current: {job.publishing_status}).",
                }

            # Revalidate explicit Stage 2 human confirmation & immutable snapshot before provider initiation
            auth_errors: list[str] = []
            if not (job.final_confirmation_operator or "").strip():
                auth_errors.append("Missing final_confirmation_operator.")
            if job.final_confirmed_at is None:
                auth_errors.append("Missing final_confirmed_at timestamp.")
            snap = job.confirmation_snapshot if isinstance(job.confirmation_snapshot, dict) else {}
            if not snap:
                auth_errors.append("Missing confirmation_snapshot.")
            else:
                if snap.get("release_package_id") != job.release_package_id:
                    auth_errors.append("Confirmation snapshot release_package_id mismatch.")
                if snap.get("channel_connection_id") != job.channel_connection_id:
                    auth_errors.append("Confirmation snapshot channel_connection_id mismatch.")
                if snap.get("idempotency_key") != job.idempotency_key:
                    auth_errors.append("Confirmation snapshot idempotency_key mismatch.")
            if auth_errors:
                transition_publishing_job(
                    job.pk,
                    PublishingJobStatus.FAILED,
                    actor=actor,
                    event_type="authorization_revalidation_failed",
                    current_stage="authorization_revalidation_failed",
                    error_message="; ".join(auth_errors),
                    error_classification=UploadErrorClassification.PERMISSION_DENIED.value,
                    details={"errors": auth_errors},
                )
                return {"status": "failed", "errors": auth_errors, "job_id": job.pk}

        preflight = run_publish_preflight(
            release_pkg=job.release_package,
            channel_conn=job.channel_connection,
            idempotency_key=job.idempotency_key,
            current_job_id=job.pk,
        )
        if not preflight["passed"]:
            transition_publishing_job(
                job.pk,
                PublishingJobStatus.FAILED,
                actor=actor,
                event_type="preflight_failed",
                current_stage="preflight_failed",
                error_message="; ".join(preflight["errors"]),
                error_classification=UploadErrorClassification.NON_RETRYABLE.value,
                details={"errors": preflight["errors"]},
            )
            return {"status": "failed", "errors": preflight["errors"], "job_id": job.pk}

        try:
            provider = get_upload_provider(job.provider_mode, channel_conn=job.channel_connection)
        except UploadProviderError as exc:
            transition_publishing_job(
                job.pk,
                PublishingJobStatus.FAILED,
                actor=actor,
                event_type="provider_blocked",
                current_stage="provider_blocked",
                error_message=exc.message,
                error_classification=exc.classification.value,
            )
            return {"status": "failed", "error": exc.message, "job_id": job.pk}

        master_path = Path(job.release_package.video_master_path)
        total_bytes = master_path.stat().st_size
        chunk_size = int(
            job.chunk_size_bytes
            or getattr(settings, "YOUTUBE_UPLOAD_CHUNK_SIZE_BYTES", 5 * 1024 * 1024)
        )
        init_meta = {**(job.provider_metadata or {}), **(job.confirmation_snapshot or {})}
        try:
            session = provider.initiate_session(
                job_id=job.pk,
                total_bytes=total_bytes,
                chunk_size_bytes=chunk_size,
                metadata=init_meta,
            )
        except UploadProviderError as exc:
            return _handle_upload_error(job, exc, actor=actor)

        with transaction.atomic():
            locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
            locked.upload_session_id = session.session_id
            locked.resumable_upload_uri = session.upload_uri
            locked.total_bytes = session.total_bytes
            locked.chunk_size_bytes = session.chunk_size_bytes
            locked.session_expires_at = session.expires_at
            locked.bytes_uploaded = session.offset
            locked.last_confirmed_offset = session.offset
            locked.upload_progress = 0
            locked.provider_mode = session.provider_mode
            locked.is_simulated = session.is_simulated
            locked.upload_attempts += 1
            locked.save(
                update_fields=[
                    "upload_session_id",
                    "resumable_upload_uri",
                    "total_bytes",
                    "chunk_size_bytes",
                    "session_expires_at",
                    "bytes_uploaded",
                    "last_confirmed_offset",
                    "upload_progress",
                    "provider_mode",
                    "is_simulated",
                    "upload_attempts",
                    "updated_at",
                ]
            )

        transition_publishing_job(
            job.pk,
            PublishingJobStatus.UPLOADING,
            actor=actor,
            event_type="upload_initiated",
            current_stage="uploading_chunks",
            details={
                "session_id": session.session_id,
                "total_bytes": session.total_bytes,
                "chunk_size_bytes": session.chunk_size_bytes,
                "is_simulated": session.is_simulated,
            },
        )
        return {
            "status": "initiated",
            "job_id": job.pk,
            "session_id": session.session_id,
            "total_bytes": session.total_bytes,
            "is_simulated": session.is_simulated,
        }
    finally:
        _release_job_lock(job_id)


@shared_task(bind=True, name="studio.publish_upload_chunks")
def publish_upload_chunks_task(
    self,
    job_id: int,
    actor: str = "system",
    max_chunks_per_run: int | None = None,
) -> dict[str, Any]:
    """Stream the master video in bounded chunks and persist byte offsets after each chunk."""
    lock_owner = str(getattr(self.request, "id", None) or "local")
    if not _acquire_job_lock(job_id, lock_owner, timeout=600):
        return {"status": "skipped", "reason": "Job is currently locked by another worker."}

    try:
        job = PublishingJob.objects.select_related("release_package").get(pk=job_id)
        if job.publishing_status in (
            PublishingJobStatus.PROCESSING,
            PublishingJobStatus.PUBLICATION_SCHEDULED,
            PublishingJobStatus.PUBLISHED,
            PublishingJobStatus.CANCELLED,
            PublishingJobStatus.FAILED,
            PublishingJobStatus.PUBLICATION_UNKNOWN,
        ):
            return {"status": "noop", "publishing_status": job.publishing_status, "job_id": job.pk}

        if job.publishing_status == PublishingJobStatus.UPLOAD_PAUSED:
            job = transition_publishing_job(
                job.pk,
                PublishingJobStatus.UPLOADING,
                actor=actor,
                event_type="upload_resumed",
                current_stage="uploading_chunks",
                details={"resumed_from_offset": job.last_confirmed_offset},
            )

        if job.publishing_status != PublishingJobStatus.UPLOADING:
            return {
                "status": "skipped",
                "reason": f"Job status '{job.publishing_status}' is not uploadable.",
            }

        provider = get_upload_provider(job.provider_mode, channel_conn=job.channel_connection)

        # Reconcile provider's authoritative offset before sending the next chunk
        try:
            auth_offset = provider.query_offset(job.upload_session_id)
        except UploadProviderError as exc:
            return _handle_upload_error(job, exc, actor=actor)

        if auth_offset != job.last_confirmed_offset:
            with transaction.atomic():
                locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
                locked.last_confirmed_offset = auth_offset
                locked.bytes_uploaded = auth_offset
                locked.upload_progress = (
                    int((auth_offset * 100) / locked.total_bytes) if locked.total_bytes > 0 else 0
                )
                locked.save(
                    update_fields=[
                        "last_confirmed_offset",
                        "bytes_uploaded",
                        "upload_progress",
                        "updated_at",
                    ]
                )
                job = locked
            record_job_event(
                job,
                event_type="offset_reconciled_before_chunk",
                previous_status=job.publishing_status,
                new_status=job.publishing_status,
                actor=actor,
                details={"authoritative_offset": auth_offset},
            )

        master_path = Path(job.release_package.video_master_path)
        if not master_path.is_file():
            transition_publishing_job(
                job.pk,
                PublishingJobStatus.FAILED,
                actor=actor,
                event_type="media_missing",
                current_stage="media_missing",
                error_message="Video master file missing during chunk upload.",
                error_classification=UploadErrorClassification.MEDIA_INVALID.value,
            )
            return {"status": "failed", "reason": "Video master missing."}

        total_bytes = master_path.stat().st_size
        chunk_size = max(1, int(job.chunk_size_bytes or 5 * 1024 * 1024))
        offset = int(job.last_confirmed_offset)
        chunks_sent = 0

        try:
            with master_path.open("rb") as fh:
                fh.seek(offset)
                while offset < total_bytes:
                    if max_chunks_per_run is not None and chunks_sent >= max_chunks_per_run:
                        return {
                            "status": "partial",
                            "job_id": job.pk,
                            "bytes_uploaded": offset,
                            "total_bytes": total_bytes,
                            "chunks_sent": chunks_sent,
                        }
                    chunk_data = fh.read(chunk_size)
                    if not chunk_data:
                        break
                    progress = provider.upload_chunk(
                        session_id=job.upload_session_id,
                        chunk_data=chunk_data,
                        offset=offset,
                        total_bytes=total_bytes,
                    )
                    offset = progress.offset
                    chunks_sent += 1
                    pct = int((offset * 100) / total_bytes) if total_bytes > 0 else 100
                    with transaction.atomic():
                        locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
                        locked.bytes_uploaded = progress.bytes_uploaded
                        locked.last_confirmed_offset = offset
                        locked.total_bytes = total_bytes
                        locked.upload_progress = min(100, pct)
                        locked.save(
                            update_fields=[
                                "bytes_uploaded",
                                "last_confirmed_offset",
                                "total_bytes",
                                "upload_progress",
                                "updated_at",
                            ]
                        )
                        job = locked

            result = provider.finalize_upload(job.upload_session_id)
            if result.external_video_id:
                with transaction.atomic():
                    locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
                    locked.external_video_id = result.external_video_id
                    locked.save(update_fields=["external_video_id", "updated_at"])
                    job = locked
        except UploadProviderError as exc:
            return _handle_upload_error(job, exc, actor=actor)

        transition_publishing_job(
            job.pk,
            PublishingJobStatus.PROCESSING,
            actor=actor,
            event_type="upload_chunks_completed",
            current_stage="verifying_processing",
            details={
                "bytes_uploaded": job.bytes_uploaded,
                "total_bytes": job.total_bytes,
                "verified_externally": result.verified_externally,
                "is_simulated": result.is_simulated,
            },
        )
        return {
            "status": "uploaded",
            "job_id": job.pk,
            "bytes_uploaded": job.bytes_uploaded,
            "total_bytes": job.total_bytes,
            "verified_externally": result.verified_externally,
            "is_simulated": result.is_simulated,
        }
    finally:
        _release_job_lock(job_id)


def _handle_upload_error(job: PublishingJob, exc: UploadProviderError, *, actor: str) -> dict[str, Any]:
    classification = exc.classification.value
    max_retries = int(getattr(settings, "YOUTUBE_UPLOAD_MAX_RETRIES", 3))
    redacted = redact_sensitive_text(exc.message)

    if exc.provider_offset is not None and exc.provider_offset > job.last_confirmed_offset:
        with transaction.atomic():
            locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
            locked.last_confirmed_offset = exc.provider_offset
            locked.bytes_uploaded = exc.provider_offset
            locked.upload_progress = (
                int((exc.provider_offset * 100) / locked.total_bytes) if locked.total_bytes > 0 else 0
            )
            locked.save(
                update_fields=["last_confirmed_offset", "bytes_uploaded", "upload_progress", "updated_at"]
            )
            job = locked

    if exc.classification == UploadErrorClassification.AMBIGUOUS:
        transition_publishing_job(
            job.pk,
            PublishingJobStatus.PUBLICATION_UNKNOWN,
            actor=actor,
            event_type="ambiguous_upload_outcome",
            current_stage="reconciliation_required",
            error_message=redacted,
            error_classification=classification,
            details={"provider_offset": exc.provider_offset},
        )
        return {"status": "ambiguous", "job_id": job.pk, "error": redacted}

    if exc.classification == UploadErrorClassification.QUOTA_EXCEEDED:
        transition_publishing_job(
            job.pk,
            PublishingJobStatus.UPLOAD_PAUSED,
            actor=actor,
            event_type="quota_paused",
            current_stage="paused_quota_exceeded",
            error_message=redacted,
            error_classification=classification,
        )
        return {"status": "paused", "job_id": job.pk, "error": redacted}

    if exc.classification == UploadErrorClassification.RETRYABLE and job.retry_count < max_retries:
        new_retry = job.retry_count + 1
        backoff = _compute_backoff_seconds(new_retry)
        retry_after_raw = (exc.details or {}).get("retry_after")
        if retry_after_raw is not None and str(retry_after_raw).isdigit():
            backoff = max(backoff, min(3600, int(retry_after_raw)))
        with transaction.atomic():
            locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
            locked.retry_count = new_retry
            locked.next_retry_at = timezone.now() + timedelta(seconds=backoff)
            locked.save(update_fields=["retry_count", "next_retry_at", "updated_at"])

        transition_publishing_job(
            job.pk,
            PublishingJobStatus.UPLOAD_PAUSED,
            actor=actor,
            event_type="upload_paused_retryable",
            current_stage="paused_for_retry",
            error_message=redacted,
            error_classification=classification,
            details={
                "retry_count": new_retry,
                "backoff_seconds": backoff,
                "session_expired": exc.session_expired,
                "provider_offset": exc.provider_offset,
            },
        )
        return {
            "status": "paused",
            "job_id": job.pk,
            "retry_count": new_retry,
            "backoff_seconds": backoff,
            "error": redacted,
        }

    transition_publishing_job(
        job.pk,
        PublishingJobStatus.FAILED,
        actor=actor,
        event_type="upload_failed",
        current_stage="failed",
        error_message=redacted,
        error_classification=classification,
    )
    return {"status": "failed", "job_id": job.pk, "error": redacted, "classification": classification}


@shared_task(bind=True, name="studio.publish_verify_processing")
def publish_verify_processing_task(self, job_id: int, actor: str = "system") -> dict[str, Any]:
    """Verify simulated or provider video processing state."""
    job = PublishingJob.objects.get(pk=job_id)
    if job.publishing_status != PublishingJobStatus.PROCESSING:
        return {"status": "noop", "publishing_status": job.publishing_status, "job_id": job.pk}

    provider = get_upload_provider(job.provider_mode)
    proc = provider.get_processing_status(job.upload_session_id, job.external_video_id)

    if proc.state == "PROCESSING_FAILED":
        transition_publishing_job(
            job.pk,
            PublishingJobStatus.FAILED,
            actor=actor,
            event_type="processing_failed",
            current_stage="processing_failed",
            error_message=proc.failure_reason or "Video processing failed.",
            error_classification=UploadErrorClassification.MEDIA_INVALID.value,
        )
        return {"status": "failed", "state": proc.state, "job_id": job.pk}

    if proc.state == "PROCESSING":
        with transaction.atomic():
            locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
            locked.current_stage = "processing_in_progress"
            locked.save(update_fields=["current_stage", "updated_at"])
        record_job_event(
            job,
            event_type="processing_polled",
            previous_status=job.publishing_status,
            new_status=job.publishing_status,
            actor=actor,
            details={"state": proc.state, "progress_percent": proc.progress_percent, "is_simulated": proc.is_simulated},
        )
        return {"status": "processing", "state": proc.state, "job_id": job.pk}

    with transaction.atomic():
        locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
        locked.current_stage = "processing_complete"
        locked.save(update_fields=["current_stage", "updated_at"])
    record_job_event(
        job,
        event_type="processing_complete",
        previous_status=job.publishing_status,
        new_status=job.publishing_status,
        actor=actor,
        details={"state": proc.state, "is_simulated": proc.is_simulated},
    )
    return {"status": "complete", "state": proc.state, "job_id": job.pk}


@shared_task(bind=True, name="studio.publish_verify_publication")
def publish_verify_publication_task(self, job_id: int, actor: str = "system") -> dict[str, Any]:
    """
    Verify external publication status.
    In simulation mode:
    - Never creates YouTubeVideo records.
    - Never generates YouTube video IDs.
    - Never populates actual_published_at.
    - Never transitions ReleasePackageStatus to PUBLISHED.
    """
    job = PublishingJob.objects.select_related("release_package").get(pk=job_id)
    if job.publishing_status not in (
        PublishingJobStatus.PROCESSING,
        PublishingJobStatus.PUBLICATION_UNKNOWN,
    ):
        return {
            "status": "noop",
            "publishing_status": job.publishing_status,
            "verified_externally": False,
            "job_id": job.pk,
        }

    if job.is_simulated or job.provider_mode == "simulation":
        if job.publishing_status == PublishingJobStatus.SIMULATED_COMPLETE:
            return {
                "status": "simulated_complete",
                "job_id": job.pk,
                "publishing_status": PublishingJobStatus.SIMULATED_COMPLETE,
                "verified_externally": False,
                "is_simulated": True,
                "simulation_completed_at": job.simulation_completed_at.isoformat() if job.simulation_completed_at else None,
                "youtube_video_id": "",
                "actual_published_at": None,
            }
        if job.publishing_status == PublishingJobStatus.PROCESSING:
            job = transition_publishing_job(
                job.pk,
                PublishingJobStatus.SIMULATED_COMPLETE,
                actor=actor,
                event_type="simulated_completion",
                current_stage="simulation_complete",
                details={
                    "verified_externally": False,
                    "is_simulated": True,
                    "label": "Simulation Complete — Not Published to YouTube",
                },
            )
            return {
                "status": "simulated_complete",
                "job_id": job.pk,
                "publishing_status": PublishingJobStatus.SIMULATED_COMPLETE,
                "verified_externally": False,
                "is_simulated": True,
                "simulation_completed_at": job.simulation_completed_at.isoformat() if job.simulation_completed_at else None,
                "youtube_video_id": "",
                "actual_published_at": None,
            }
        return {
            "status": "unknown_preserved",
            "job_id": job.pk,
            "publishing_status": job.publishing_status,
            "verified_externally": False,
            "is_simulated": True,
            "youtube_video_id": "",
            "actual_published_at": None,
        }

    # Real provider verification (only reachable when YOUTUBE_PUBLISHING_ENABLED=True)
    try:
        provider = get_upload_provider(job.provider_mode, channel_conn=job.channel_connection)
        if job.thumbnail and job.thumbnail.file_path and hasattr(provider, "upload_thumbnail"):
            provider.upload_thumbnail(
                video_id=job.external_video_id,
                thumbnail_path=job.thumbnail.file_path,
            )
        ver = provider.verify_publication(
            video_id=job.external_video_id,
            expected_privacy=job.visibility,
            scheduled_for=job.scheduled_for.isoformat() if job.scheduled_for else None,
        )
    except UploadProviderError as exc:
        return _handle_upload_error(job, exc, actor=actor)

    if not ver.get("verified_externally"):
        transition_publishing_job(
            job.pk,
            PublishingJobStatus.PUBLICATION_UNKNOWN,
            actor=actor,
            event_type="publication_verification_incomplete",
            current_stage="publication_unknown",
            error_message=str(ver.get("reason", "External publication could not be verified.")),
            error_classification=UploadErrorClassification.AMBIGUOUS.value,
            allow_same=True,
        )
        return {"status": "unknown", "job_id": job.pk, "verified_externally": False, "reason": ver.get("reason")}

    from datetime import datetime
    from studio.models import ReleasePackageStatus, YouTubeVideo

    pub_dt = datetime.fromisoformat(str(ver["published_at"]).replace("Z", "+00:00"))
    yt_video, _ = YouTubeVideo.objects.update_or_create(
        youtube_video_id=ver["youtube_video_id"],
        defaults={
            "project": job.project,
            "youtube_url": ver["youtube_url"],
            "title": (job.release_package.youtube_title if job.release_package else job.project.title)[:255],
            "visibility": ver["privacy_status"],
            "published_at": pub_dt,
            "scheduled_publish_at": job.scheduled_for,
            "processing_status": "succeeded",
        },
    )
    with transaction.atomic():
        locked = PublishingJob.objects.select_for_update().get(pk=job.pk)
        locked.youtube_video = yt_video
        locked.actual_published_at = pub_dt
        locked.save(update_fields=["youtube_video", "actual_published_at", "updated_at"])

    target_status = (
        PublishingJobStatus.PUBLICATION_SCHEDULED
        if ver.get("is_scheduled")
        else PublishingJobStatus.PUBLISHED
    )
    transition_publishing_job(
        job.pk,
        target_status,
        actor=actor,
        event_type="publication_verified",
        current_stage="verified",
        details={
            "youtube_video_id": ver["youtube_video_id"],
            "verified_externally": True,
            "privacy_status": ver["privacy_status"],
            "is_public": bool(ver.get("is_public")),
        },
    )
    if (
        target_status == PublishingJobStatus.PUBLISHED
        and job.release_package
        and bool(ver.get("is_public"))
    ):
        job.release_package.status = ReleasePackageStatus.PUBLISHED
        job.release_package.save(update_fields=["status", "updated_at"])

    return {
        "status": "verified",
        "job_id": job.pk,
        "publishing_status": target_status,
        "verified_externally": True,
        "youtube_video_id": ver["youtube_video_id"],
    }


@shared_task(bind=True, name="studio.publish_reconcile")
def publish_reconcile_task(self, job_id: int | None = None, actor: str = "reconciler") -> dict[str, Any]:
    """
    Reconcile stale, paused, or ambiguous PublishingJobs against provider session state.
    Never blindly retries ambiguous operations or non-retryable failures.
    Uses a distributed cache lock for scheduled sweeps to prevent overlapping Beat runs.
    """
    lock_key = "midnight_echo:lock:publish:reconcile_sweep"
    lock_acquired = False
    if job_id is None:
        lock_timeout = int(getattr(settings, "PUBLISHING_RECONCILE_LOCK_SECONDS", 240))
        lock_acquired = bool(cache.add(lock_key, "1", timeout=lock_timeout))
        if not lock_acquired:
            return {"reconciled_count": 0, "results": [], "skipped": "lock_held"}

    try:
        return _run_publish_reconcile(job_id=job_id, actor=actor)
    finally:
        if lock_acquired:
            cache.delete(lock_key)


def _run_publish_reconcile(job_id: int | None = None, actor: str = "reconciler") -> dict[str, Any]:
    stale_seconds = int(getattr(settings, "YOUTUBE_UPLOAD_STALE_SECONDS", 300))
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)

    if job_id is not None:
        jobs = list(PublishingJob.objects.filter(pk=job_id))
    else:
        jobs = list(
            PublishingJob.objects.filter(
                publishing_status__in=[
                    PublishingJobStatus.UPLOADING,
                    PublishingJobStatus.UPLOAD_PAUSED,
                    PublishingJobStatus.PUBLICATION_UNKNOWN,
                ],
                updated_at__lte=cutoff,
            ).order_by("updated_at")[:50]
        )

    results: list[dict[str, Any]] = []
    max_retries = int(getattr(settings, "YOUTUBE_UPLOAD_MAX_RETRIES", 3))

    for j in jobs:
        with transaction.atomic():
            job = PublishingJob.objects.select_for_update().get(pk=j.pk)
            if job.publishing_status in (
                PublishingJobStatus.PUBLISHED,
                PublishingJobStatus.SIMULATED_COMPLETE,
                PublishingJobStatus.CANCELLED,
                PublishingJobStatus.FAILED,
            ):
                results.append({"job_id": job.pk, "action": "skipped_terminal"})
                continue

            if job.error_classification in NON_RETRYABLE_CLASSIFICATIONS:
                job.reconciled_at = timezone.now()
                job.save(update_fields=["reconciled_at", "updated_at"])
                record_job_event(
                    job,
                    event_type="reconcile_skipped_non_retryable",
                    previous_status=job.publishing_status,
                    new_status=job.publishing_status,
                    actor=actor,
                    details={"error_classification": job.error_classification},
                )
                results.append({"job_id": job.pk, "action": "skipped_non_retryable"})
                continue

            is_sim_job = bool(job.is_simulated or (job.provider_mode or "").strip().lower() == "simulation")
            if not is_sim_job and not bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False)):
                job.reconciled_at = timezone.now()
                job.save(update_fields=["reconciled_at", "updated_at"])
                record_job_event(
                    job,
                    event_type="reconcile_skipped_publishing_disabled",
                    previous_status=job.publishing_status,
                    new_status=job.publishing_status,
                    actor=actor,
                    details={"provider_mode": job.provider_mode, "youtube_publishing_enabled": False},
                )
                results.append({"job_id": job.pk, "action": "skipped_publishing_disabled"})
                continue

            provider = get_upload_provider(job.provider_mode, channel_conn=job.channel_connection)
            auth_failed = False
            try:
                provider_offset = provider.query_offset(job.upload_session_id)
                session_expired = False
            except UploadProviderError as exc:
                provider_offset = exc.provider_offset
                session_expired = exc.session_expired
                auth_failed = exc.classification == UploadErrorClassification.AUTHENTICATION_REQUIRED

            job.reconciled_at = timezone.now()
            if provider_offset is not None and provider_offset != job.last_confirmed_offset:
                # Authoritative remote offset wins (handles both DB behind and DB ahead)
                job.last_confirmed_offset = provider_offset
                job.bytes_uploaded = provider_offset
                job.upload_progress = (
                    int((provider_offset * 100) / job.total_bytes) if job.total_bytes > 0 else 0
                )
            job.save(
                update_fields=[
                    "reconciled_at",
                    "last_confirmed_offset",
                    "bytes_uploaded",
                    "upload_progress",
                    "updated_at",
                ]
            )

        if auth_failed:
            transition_publishing_job(
                job.pk,
                PublishingJobStatus.FAILED,
                actor=actor,
                event_type="reconcile_auth_revoked",
                current_stage="authentication_required",
                error_message="Channel authentication revoked or invalid during upload.",
                error_classification=UploadErrorClassification.AUTHENTICATION_REQUIRED.value,
            )
            results.append({"job_id": job.pk, "action": "failed_auth_revoked"})
            continue

        # Outside inner lock, apply state transition via centralized validator
        if session_expired:
            if job.retry_count >= max_retries:
                transition_publishing_job(
                    job.pk,
                    PublishingJobStatus.FAILED,
                    actor=actor,
                    event_type="reconcile_session_expired_failed",
                    current_stage="session_expired",
                    error_message="Upload session expired and retry limit reached.",
                    error_classification=UploadErrorClassification.NON_RETRYABLE.value,
                )
                results.append({"job_id": job.pk, "action": "failed_session_expired"})
            else:
                if job.publishing_status != PublishingJobStatus.UPLOAD_PAUSED:
                    transition_publishing_job(
                        job.pk,
                        PublishingJobStatus.UPLOAD_PAUSED,
                        actor=actor,
                        event_type="reconcile_session_expired_paused",
                        current_stage="session_expired_needs_reinit",
                        error_message="Upload session expired; paused for safe re-initiation.",
                        error_classification=UploadErrorClassification.RETRYABLE.value,
                    )
                results.append({"job_id": job.pk, "action": "paused_session_expired"})
            continue

        if provider_offset is not None and job.total_bytes > 0 and provider_offset >= job.total_bytes:
            if job.publishing_status == PublishingJobStatus.PUBLICATION_UNKNOWN:
                record_job_event(
                    job,
                    event_type="reconcile_unknown_requires_evidence",
                    previous_status=job.publishing_status,
                    new_status=job.publishing_status,
                    actor=actor,
                    details={"provider_offset": provider_offset, "verified_externally": False},
                )
                results.append({"job_id": job.pk, "action": "unknown_requires_evidence"})
                continue
            if job.is_simulated or job.provider_mode == "simulation":
                if job.publishing_status in (
                    PublishingJobStatus.UPLOADING,
                    PublishingJobStatus.UPLOAD_PAUSED,
                ):
                    transition_publishing_job(
                        job.pk,
                        PublishingJobStatus.SIMULATED_COMPLETE,
                        actor=actor,
                        event_type="reconcile_simulated_complete",
                        current_stage="simulation_complete",
                        details={"provider_offset": provider_offset, "verified_externally": False},
                    )
                results.append({"job_id": job.pk, "action": "reconciled_simulated_complete"})
            continue

        # Incomplete upload: eligible for recovery if retries remain
        if job.retry_count < max_retries:
            if job.publishing_status == PublishingJobStatus.UPLOADING:
                transition_publishing_job(
                    job.pk,
                    PublishingJobStatus.UPLOAD_PAUSED,
                    actor=actor,
                    event_type="reconcile_paused_for_resume",
                    current_stage="paused_for_resume",
                    details={"provider_offset": provider_offset},
                )
            elif job.publishing_status == PublishingJobStatus.PUBLICATION_UNKNOWN:
                transition_publishing_job(
                    job.pk,
                    PublishingJobStatus.UPLOAD_PAUSED,
                    actor=actor,
                    event_type="reconcile_recovered_from_unknown",
                    current_stage="paused_for_resume",
                    details={"provider_offset": provider_offset},
                )
            else:
                record_job_event(
                    job,
                    event_type="reconcile_checked",
                    previous_status=job.publishing_status,
                    new_status=job.publishing_status,
                    actor=actor,
                    details={"provider_offset": provider_offset},
                )
            results.append({"job_id": job.pk, "action": "ready_to_resume", "offset": provider_offset})
        else:
            transition_publishing_job(
                job.pk,
                PublishingJobStatus.FAILED,
                actor=actor,
                event_type="reconcile_max_retries_exceeded",
                current_stage="failed",
                error_message="Maximum retry attempts exceeded during reconciliation.",
                error_classification=UploadErrorClassification.NON_RETRYABLE.value,
            )
            results.append({"job_id": job.pk, "action": "failed_max_retries"})

    return {"reconciled_count": len(results), "results": results}
