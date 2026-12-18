from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from agents.publishing import (
    MAX_THUMBNAIL_BYTES,
    MAX_VIDEO_DURATION_SECONDS,
    MAX_VIDEO_FILE_BYTES,
    MIN_THUMBNAIL_HEIGHT,
    MIN_THUMBNAIL_WIDTH,
    SUPPORTED_THUMBNAIL_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
)
from agents.release_studio import resolve_publication_evidence
from studio.models import (
    ACTIVE_PUBLISHING_JOB_STATUSES,
    ExecutionStatus,
    PublishingJob,
    PublishingJobEvent,
    PublishingJobStatus,
    ReleasePackageStatus,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeReleasePackage,
)
from studio.permissions import is_operator_user
from studio.security import redact_sensitive_text

logger = logging.getLogger(__name__)


class InvalidPublishingTransitionError(Exception):
    """Raised when an illegal PublishingJob state transition is attempted."""


ALLOWED_JOB_TRANSITIONS: dict[str, set[str]] = {
    PublishingJobStatus.PENDING_CONFIRMATION: {
        PublishingJobStatus.QUEUED,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.QUEUED: {
        PublishingJobStatus.UPLOADING,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.UPLOADING: {
        PublishingJobStatus.UPLOAD_PAUSED,
        PublishingJobStatus.PROCESSING,
        PublishingJobStatus.PUBLICATION_UNKNOWN,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.UPLOAD_PAUSED: {
        PublishingJobStatus.UPLOADING,
        PublishingJobStatus.PUBLICATION_UNKNOWN,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.PROCESSING: {
        PublishingJobStatus.PUBLICATION_SCHEDULED,
        PublishingJobStatus.PUBLISHED,
        PublishingJobStatus.SIMULATED_COMPLETE,
        PublishingJobStatus.PUBLICATION_UNKNOWN,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.PUBLICATION_SCHEDULED: {
        PublishingJobStatus.PUBLISHED,
        PublishingJobStatus.PUBLICATION_UNKNOWN,
        PublishingJobStatus.FAILED,
        PublishingJobStatus.CANCELLED,
    },
    PublishingJobStatus.PUBLICATION_UNKNOWN: {
        PublishingJobStatus.UPLOADING,
        PublishingJobStatus.UPLOAD_PAUSED,
        PublishingJobStatus.PUBLICATION_SCHEDULED,
        PublishingJobStatus.PUBLISHED,
        PublishingJobStatus.FAILED,
    },
    PublishingJobStatus.SIMULATED_COMPLETE: set(),
    PublishingJobStatus.PUBLISHED: set(),
    PublishingJobStatus.FAILED: set(),
    PublishingJobStatus.CANCELLED: set(),
}


def _sync_legacy_execution_status(publishing_status: str) -> str:
    if publishing_status in (
        PublishingJobStatus.QUEUED,
        PublishingJobStatus.UPLOADING,
        PublishingJobStatus.PROCESSING,
        PublishingJobStatus.PUBLICATION_SCHEDULED,
    ):
        return ExecutionStatus.RUNNING
    if publishing_status in (PublishingJobStatus.PUBLISHED, PublishingJobStatus.SIMULATED_COMPLETE):
        return ExecutionStatus.COMPLETED
    if publishing_status in (PublishingJobStatus.FAILED, PublishingJobStatus.CANCELLED):
        return ExecutionStatus.FAILED
    return ExecutionStatus.PENDING


def build_publishing_idempotency_key(
    *,
    release_package_id: int,
    version_number: int,
    video_master_identity: str,
    channel_connection_id: int,
) -> str:
    """Build a deterministic SHA-256 idempotency key for a release upload target."""
    master_norm = (video_master_identity or "").strip()
    raw = f"rel:{release_package_id}:v{version_number}:master:{master_norm}:ch:{channel_connection_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def record_job_event(
    job: PublishingJob,
    *,
    event_type: str,
    previous_status: str = "",
    new_status: str = "",
    actor: str = "system",
    details: dict[str, Any] | None = None,
) -> PublishingJobEvent:
    return PublishingJobEvent.objects.create(
        job=job,
        event_type=event_type,
        previous_status=previous_status,
        new_status=new_status,
        actor=(actor or "system")[:150],
        details=details or {},
    )


def transition_publishing_job(
    job_id: int,
    new_status: str,
    *,
    actor: str = "system",
    event_type: str = "status_transition",
    current_stage: str | None = None,
    error_message: str | None = None,
    error_classification: str | None = None,
    details: dict[str, Any] | None = None,
    allow_same: bool = False,
) -> PublishingJob:
    """
    Atomically validate and apply a PublishingJob state transition with row-level locking
    and immutable event logging.
    """
    with transaction.atomic():
        job = PublishingJob.objects.select_for_update().get(pk=job_id)
        prev_status = job.publishing_status

        if prev_status == new_status:
            if not allow_same:
                raise InvalidPublishingTransitionError(
                    f"Job {job_id} is already in '{new_status}'."
                )
            return job

        allowed = ALLOWED_JOB_TRANSITIONS.get(prev_status, set())
        if new_status not in allowed:
            raise InvalidPublishingTransitionError(
                f"Illegal PublishingJob transition: '{prev_status}' -> '{new_status}'."
            )

        is_sim = bool(job.is_simulated or job.provider_mode == "simulation")
        if is_sim and new_status == PublishingJobStatus.PUBLISHED:
            raise InvalidPublishingTransitionError(
                "Simulated PublishingJob cannot transition to PUBLISHED."
            )
        if not is_sim and new_status == PublishingJobStatus.SIMULATED_COMPLETE:
            raise InvalidPublishingTransitionError(
                "Real-provider PublishingJob cannot transition to SIMULATED_COMPLETE."
            )

        job.publishing_status = new_status
        job.status = _sync_legacy_execution_status(new_status)
        if current_stage is not None:
            job.current_stage = current_stage
        if error_message is not None:
            job.error_message = redact_sensitive_text(error_message)
        if error_classification is not None:
            job.error_classification = error_classification
        if new_status == PublishingJobStatus.SIMULATED_COMPLETE and job.simulation_completed_at is None:
            job.simulation_completed_at = timezone.now()

        update_fields = ["publishing_status", "status", "updated_at"]
        if current_stage is not None:
            update_fields.append("current_stage")
        if error_message is not None:
            update_fields.append("error_message")
        if error_classification is not None:
            update_fields.append("error_classification")
        if new_status == PublishingJobStatus.SIMULATED_COMPLETE:
            update_fields.append("simulation_completed_at")
        job.save(update_fields=update_fields)

        record_job_event(
            job,
            event_type=event_type,
            previous_status=prev_status,
            new_status=new_status,
            actor=actor,
            details=details or {},
        )
        return job


def create_or_get_publishing_job(
    *,
    release_pkg: YouTubeReleasePackage,
    channel_conn: YouTubeChannelConnection,
    initiating_operator: str = "",
    visibility: str = "private",
    scheduled_for=None,
    publication_timezone: str = "UTC",
    chunk_size_bytes: int | None = None,
    initial_status: str = PublishingJobStatus.PENDING_CONFIRMATION,
) -> tuple[PublishingJob, bool]:
    """
    Idempotently create or retrieve a PublishingJob protected by deterministic
    idempotency_key and the partial unique active-job constraint.
    """
    master_identity = release_pkg.video_master_path or f"vg:{release_pkg.video_generation_id or 0}"
    idem_key = build_publishing_idempotency_key(
        release_package_id=release_pkg.pk,
        version_number=release_pkg.version_number,
        video_master_identity=master_identity,
        channel_connection_id=channel_conn.pk,
    )
    chunk_size = int(
        chunk_size_bytes or getattr(settings, "YOUTUBE_UPLOAD_CHUNK_SIZE_BYTES", 5 * 1024 * 1024)
    )
    provider_mode = str(getattr(settings, "YOUTUBE_UPLOAD_PROVIDER", "simulation") or "simulation")

    with transaction.atomic():
        existing = PublishingJob.objects.select_for_update().filter(idempotency_key=idem_key).first()
        if existing is not None:
            return existing, False

        active_conflict = (
            PublishingJob.objects.select_for_update()
            .filter(
                release_package=release_pkg,
                channel_connection=channel_conn,
                publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
            )
            .first()
        )
        if active_conflict is not None:
            return active_conflict, False

        try:
            with transaction.atomic():
                job = PublishingJob.objects.create(
                    project=release_pkg.project,
                    release_package=release_pkg,
                    channel_connection=channel_conn,
                    video_generation=release_pkg.video_generation,
                    thumbnail=release_pkg.selected_thumbnail,
                    seo_data=release_pkg.seo_data,
                    visibility=visibility,
                    scheduled_for=scheduled_for,
                    publication_timezone=publication_timezone,
                    status=_sync_legacy_execution_status(initial_status),
                    publishing_status=initial_status,
                    initiating_operator=initiating_operator,
                    chunk_size_bytes=chunk_size,
                    provider_mode=provider_mode,
                    is_simulated=(provider_mode == "simulation"),
                    current_stage="created",
                    idempotency_key=idem_key,
                )
                record_job_event(
                    job,
                    event_type="job_created",
                    previous_status="",
                    new_status=initial_status,
                    actor=initiating_operator or "system",
                    details={"idempotency_key": idem_key, "provider_mode": provider_mode},
                )
                return job, True
        except IntegrityError:
            existing = PublishingJob.objects.filter(idempotency_key=idem_key).first()
            if existing is not None:
                return existing, False
            active_conflict = PublishingJob.objects.filter(
                release_package=release_pkg,
                channel_connection=channel_conn,
                publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
            ).first()
            if active_conflict is not None:
                return active_conflict, False
            raise


def run_publish_preflight(
    *,
    release_pkg: YouTubeReleasePackage | None,
    channel_conn: YouTubeChannelConnection | None,
    user=None,
    idempotency_key: str = "",
    current_job_id: int | None = None,
) -> dict[str, Any]:
    """
    Validate all preflight invariants for YouTube publishing without creating
    a PublishingJob or mutating approval/authorization state.
    """
    errors: list[str] = []
    checks: dict[str, Any] = {}

    if release_pkg is None:
        errors.append("Release package does not exist.")
        return {"passed": False, "errors": errors, "checks": checks, "idempotency_key": ""}

    # 1. Approval & Authorization
    is_approved = bool(
        release_pkg.approved_by
        and release_pkg.status
        in (
            ReleasePackageStatus.APPROVED,
            ReleasePackageStatus.PUBLISH_AUTHORIZED,
            ReleasePackageStatus.UPLOADING,
        )
    )
    is_authorized = bool(
        release_pkg.published_authorized_by
        and release_pkg.status == ReleasePackageStatus.PUBLISH_AUTHORIZED
    )
    if not is_approved:
        errors.append("Release package is not approved.")
    if not is_authorized:
        errors.append(
            f"Release package publishing authorization is missing or status is '{release_pkg.status}'."
        )
    checks["governance"] = {
        "status": release_pkg.status,
        "approved_by": release_pkg.approved_by,
        "authorized_by": release_pkg.published_authorized_by,
    }

    # 2. Not already externally published
    evidence = resolve_publication_evidence(release_pkg)
    if evidence.get("verified_externally") or release_pkg.status == ReleasePackageStatus.PUBLISHED:
        errors.append("Release package is already externally published.")
    checks["external_publication"] = {
        "verified_externally": bool(evidence.get("verified_externally")),
    }

    # 3. Video master exists, readable, duration & integrity valid
    master_path_str = (release_pkg.video_master_path or "").strip()
    master_path = Path(master_path_str) if master_path_str else None
    if not master_path or not master_path.is_file():
        errors.append("Selected video master file does not exist.")
        checks["video"] = {"exists": False}
    else:
        ext = master_path.suffix.lower()
        size_bytes = master_path.stat().st_size
        readable = False
        try:
            with master_path.open("rb") as fh:
                sample = fh.read(64)
            readable = len(sample) > 0
        except OSError:
            readable = False

        if not readable:
            errors.append("Selected video master file is not readable.")
        if ext not in SUPPORTED_VIDEO_EXTENSIONS:
            errors.append(f"Unsupported video format '{ext}'.")
        if size_bytes <= 0 or size_bytes > MAX_VIDEO_FILE_BYTES:
            errors.append("Video master file size is invalid or exceeds YouTube limit.")

        duration = None
        metrics = release_pkg.video_master_metrics or {}
        if isinstance(metrics, dict) and metrics.get("duration_seconds") is not None:
            duration = float(metrics["duration_seconds"])
        elif release_pkg.video_generation and release_pkg.video_generation.duration_seconds:
            duration = float(release_pkg.video_generation.duration_seconds)

        if duration is not None and (duration <= 0 or duration > MAX_VIDEO_DURATION_SECONDS):
            errors.append(f"Video duration ({duration}s) is outside allowed YouTube limits.")

        checks["video"] = {
            "exists": True,
            "readable": readable,
            "size_bytes": size_bytes,
            "extension": ext,
            "duration_seconds": duration,
        }

    # 4. Thumbnail exists & passed validation
    thumb = release_pkg.selected_thumbnail
    if not thumb or not thumb.validation_passed:
        errors.append("Selected thumbnail is missing or failed validation.")
        checks["thumbnail"] = {"valid": False}
    else:
        t_path = Path(thumb.file_path) if thumb.file_path else None
        if not t_path or not t_path.is_file():
            errors.append("Selected thumbnail image file is missing on disk.")
            checks["thumbnail"] = {"valid": False}
        else:
            t_ext = t_path.suffix.lower()
            t_size = t_path.stat().st_size
            if t_ext not in SUPPORTED_THUMBNAIL_EXTENSIONS:
                errors.append(f"Unsupported thumbnail format '{t_ext}'.")
            if t_size <= 0 or t_size > MAX_THUMBNAIL_BYTES:
                errors.append("Thumbnail file size exceeds 2 MB limit or is empty.")
            try:
                with Image.open(t_path) as img:
                    w, h = img.size
                if w < MIN_THUMBNAIL_WIDTH or h < MIN_THUMBNAIL_HEIGHT:
                    errors.append(
                        f"Thumbnail dimensions ({w}x{h}) are below {MIN_THUMBNAIL_WIDTH}x{MIN_THUMBNAIL_HEIGHT}."
                    )
                checks["thumbnail"] = {"valid": True, "width": w, "height": h, "size_bytes": t_size}
            except (UnidentifiedImageError, OSError) as exc:
                errors.append(f"Thumbnail file is unreadable: {exc}")
                checks["thumbnail"] = {"valid": False}

    # 5. Metadata completeness & AI disclosure
    title = (release_pkg.youtube_title or "").strip()
    description = (release_pkg.description or "").strip()
    tags = release_pkg.tags if isinstance(release_pkg.tags, list) else []
    tags_len = sum(len(str(t)) for t in tags)
    if not title or len(title) > 100:
        errors.append("YouTube title must be between 1 and 100 characters.")
    if not description or len(description) > 5000:
        errors.append("YouTube description must be between 1 and 5000 characters.")
    if tags_len > 500:
        errors.append("YouTube tags exceed 500 total characters.")
    if release_pkg.ai_disclosure_required and not release_pkg.ai_disclosure_confirmed:
        errors.append("AI disclosure confirmation is required.")
    checks["metadata"] = {
        "title_length": len(title),
        "description_length": len(description),
        "tags_length": tags_len,
        "ai_disclosure_confirmed": bool(release_pkg.ai_disclosure_confirmed),
    }

    # 6. Channel ownership & state
    if channel_conn is None:
        errors.append("YouTube channel connection is missing.")
        checks["channel"] = {"valid": False}
    else:
        if user is not None and channel_conn.owner_id != getattr(user, "pk", None) and not is_operator_user(user):
            errors.append("Channel connection does not belong to the requesting owner.")
        if channel_conn.status != YouTubeChannelStatus.CONNECTED:
            errors.append(f"Channel connection is not in 'connected' state (current: '{channel_conn.status}').")
        checks["channel"] = {
            "id": channel_conn.pk,
            "channel_id": channel_conn.channel_id,
            "status": channel_conn.status,
        }

    # 7. Active job conflict & idempotency key
    expected_key = ""
    if channel_conn is not None:
        master_id = release_pkg.video_master_path or f"vg:{release_pkg.video_generation_id or 0}"
        expected_key = build_publishing_idempotency_key(
            release_package_id=release_pkg.pk,
            version_number=release_pkg.version_number,
            video_master_identity=master_id,
            channel_connection_id=channel_conn.pk,
        )
        if idempotency_key and idempotency_key != expected_key:
            errors.append("Idempotency key does not match release package and channel identity.")

        conflict_qs = PublishingJob.objects.filter(
            release_package=release_pkg,
            channel_connection=channel_conn,
            publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
        )
        if current_job_id is not None:
            conflict_qs = conflict_qs.exclude(pk=current_job_id)
        if conflict_qs.exists():
            errors.append("A conflicting active PublishingJob already exists for this release and channel.")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "checks": checks,
        "idempotency_key": idempotency_key or expected_key,
    }
