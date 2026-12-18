from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
import logging
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from celery import chain
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from agents.release_studio import log_release_audit, resolve_publication_evidence
from studio.models import (
    ACTIVE_PUBLISHING_JOB_STATUSES,
    PublishingJob,
    PublishingJobStatus,
    ReleasePackageStatus,
    Thumbnail,
    VideoGeneration,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeReleasePackage,
)
from studio.permissions import IsStudioOperator, is_operator_user
from studio.publishing_lifecycle import (
    InvalidPublishingTransitionError,
    build_publishing_idempotency_key,
    create_or_get_publishing_job,
    record_job_event,
    run_publish_preflight,
    transition_publishing_job,
)
from studio.publishing_tasks import (
    publish_initiate_task,
    publish_upload_chunks_task,
    publish_verify_processing_task,
    publish_verify_publication_task,
)
from studio.publishing_views import PublishingJobMonitorSerializer
from studio.serializers import YouTubeChannelConnectionSerializer

logger = logging.getLogger(__name__)

VALID_PRIVACY_OPTIONS = ("private", "unlisted", "public")


def _validate_privacy_and_schedule(
    visibility: str,
    scheduled_for_raw: str | None,
    publication_timezone: str,
) -> tuple[bool, list[str], dict[str, Any]]:
    errors: list[str] = []
    vis = (visibility or "private").strip().lower()
    if vis not in VALID_PRIVACY_OPTIONS:
        errors.append(f"Invalid privacy setting '{vis}'. Must be private, unlisted, or public.")

    tz_name = (publication_timezone or "UTC").strip()
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError):
        errors.append(f"Invalid timezone '{tz_name}'.")
        tz = ZoneInfo("UTC")
        tz_name = "UTC"

    scheduled_utc: datetime | None = None
    if scheduled_for_raw:
        try:
            dt = datetime.fromisoformat(str(scheduled_for_raw).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            scheduled_utc = dt.astimezone(dt_timezone.utc)
            if scheduled_utc <= timezone.now():
                errors.append("Scheduled publication timestamp must be in the future.")
        except ValueError:
            errors.append("Invalid scheduled_for ISO datetime format.")

    return (
        len(errors) == 0,
        errors,
        {
            "visibility": vis,
            "publication_timezone": tz_name,
            "scheduled_for": scheduled_utc,
            "scheduled_for_utc": scheduled_utc.isoformat() if scheduled_utc else None,
        },
    )


def _build_readiness_checklist(
    pkg: YouTubeReleasePackage | None,
    channel: YouTubeChannelConnection | None,
    preflight: dict[str, Any],
    sched_ok: bool,
    sched_errors: list[str],
    user=None,
) -> list[dict[str, Any]]:
    if pkg is None:
        return [{"key": "release_approved", "label": "Release Approved", "status": "FAIL", "detail": "Release package not found."}]

    checks = preflight.get("checks", {})
    video_info = checks.get("video", {})
    thumb_info = checks.get("thumbnail", {})
    meta_info = checks.get("metadata", {})
    err_text = " ".join(preflight.get("errors", [])).lower()

    active_conflict = False
    if channel is not None:
        active_conflict = PublishingJob.objects.filter(
            release_package=pkg,
            channel_connection=channel,
            publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
        ).exclude(publishing_status=PublishingJobStatus.PENDING_CONFIRMATION).exists()

    items = [
        {
            "key": "release_approved",
            "label": "Release Approved",
            "status": "PASS" if pkg.approved_by else "FAIL",
            "detail": f"Approved by {pkg.approved_by}" if pkg.approved_by else "Human approval required.",
        },
        {
            "key": "publish_authorized",
            "label": "Publish Authorization",
            "status": "PASS" if (pkg.published_authorized_by and pkg.status == ReleasePackageStatus.PUBLISH_AUTHORIZED) else "FAIL",
            "detail": f"Authorized by {pkg.published_authorized_by}" if pkg.published_authorized_by else f"Status is {pkg.status}.",
        },
        {
            "key": "channel_selected",
            "label": "Valid Channel Selected",
            "status": "PASS" if channel is not None else "FAIL",
            "detail": channel.channel_title if channel else "Select a YouTube channel connection.",
        },
        {
            "key": "channel_active",
            "label": "Channel Connection Active",
            "status": "PASS" if (channel is not None and channel.status == YouTubeChannelStatus.CONNECTED and (user is None or channel.owner_id == user.pk or is_operator_user(user))) else "FAIL",
            "detail": channel.status if channel else "Disconnected",
        },
        {
            "key": "video_master",
            "label": "Video Master Selected & Valid",
            "status": "PASS" if (video_info.get("exists") and video_info.get("readable")) else "FAIL",
            "detail": pkg.video_master_label or pkg.video_master_path or "Missing video master.",
        },
        {
            "key": "thumbnail_valid",
            "label": "Thumbnail Validated",
            "status": "PASS" if thumb_info.get("valid") else "FAIL",
            "detail": f"{thumb_info.get('width')}x{thumb_info.get('height')}" if thumb_info.get("valid") else "Valid 1280x720 thumbnail required.",
        },
        {
            "key": "metadata_valid",
            "label": "Metadata Complete",
            "status": "PASS" if (meta_info.get("title_length", 0) > 0 and meta_info.get("description_length", 0) > 0 and "title" not in err_text and "description" not in err_text and "tags" not in err_text) else "FAIL",
            "detail": f"Title ({meta_info.get('title_length', 0)}/100 chars)",
        },
        {
            "key": "ai_disclosure",
            "label": "AI Disclosure Confirmed",
            "status": "PASS" if (not pkg.ai_disclosure_required or pkg.ai_disclosure_confirmed) else "FAIL",
            "detail": "Confirmed" if pkg.ai_disclosure_confirmed else "AI disclosure confirmation required.",
        },
        {
            "key": "privacy_schedule",
            "label": "Privacy & Scheduling Valid",
            "status": "PASS" if sched_ok else "FAIL",
            "detail": "; ".join(sched_errors) if sched_errors else "Simulation metadata valid.",
        },
        {
            "key": "no_conflict",
            "label": "No Conflicting Active Job",
            "status": "FAIL" if active_conflict else "PASS",
            "detail": "Conflicting active job exists." if active_conflict else "Clear.",
        },
        {
            "key": "idempotency_key",
            "label": "Idempotency Key Generated",
            "status": "PASS" if preflight.get("idempotency_key") else "WARNING",
            "detail": preflight.get("idempotency_key", "Generated upon channel selection."),
        },
    ]
    return items


def _serialize_console_release(pkg: YouTubeReleasePackage) -> dict[str, Any]:
    evidence = resolve_publication_evidence(pkg)
    eligible = bool(
        pkg.approved_by
        and pkg.published_authorized_by
        and pkg.status == ReleasePackageStatus.PUBLISH_AUTHORIZED
        and not evidence.get("verified_externally")
    )
    ineligible_reason = ""
    if evidence.get("verified_externally") or pkg.status == ReleasePackageStatus.PUBLISHED:
        ineligible_reason = "Already externally published."
    elif pkg.status != ReleasePackageStatus.PUBLISH_AUTHORIZED or not pkg.published_authorized_by:
        ineligible_reason = f"Requires publish_authorized status (current: {pkg.status})."
    elif not pkg.approved_by:
        ineligible_reason = "Release approval missing."

    vg = pkg.video_generation
    video_masters = []
    if pkg.video_master_path:
        p = Path(pkg.video_master_path)
        size_bytes = p.stat().st_size if p.is_file() else 0
        video_masters.append(
            {
                "path": pkg.video_master_path,
                "label": pkg.video_master_label or p.name,
                "metrics": pkg.video_master_metrics or {},
                "size_bytes": size_bytes,
                "exists": p.is_file(),
                "stream_url": f"/api/v1/media/video/{pkg.project_id}/v4/stream/" if "v4" in (pkg.video_master_label or "").lower() else f"/api/v1/media/video/{pkg.project_id}/v3/stream/",
                "video_generation_id": vg.pk if vg else None,
            }
        )

    thumbs = []
    for t in Thumbnail.objects.filter(project_id=pkg.project_id).order_by("-id")[:12]:
        thumbs.append(
            {
                "id": t.pk,
                "file_path": t.file_path,
                "width": t.width,
                "height": t.height,
                "validation_passed": t.validation_passed,
                "is_selected": pkg.selected_thumbnail_id == t.pk,
                "media_url": f"/api/v1/projects/{pkg.project_id}/release/thumbnails/{t.pk}/media/",
            }
        )

    return {
        "id": pkg.pk,
        "project_id": pkg.project_id,
        "project_title": pkg.project.title,
        "language": pkg.project.language,
        "target_genre": pkg.project.target_genre,
        "youtube_title": pkg.youtube_title,
        "description": pkg.description,
        "tags": pkg.tags,
        "hashtags": pkg.hashtags,
        "pinned_comment": pkg.pinned_comment,
        "version_number": pkg.version_number,
        "status": pkg.status,
        "approved_by": pkg.approved_by,
        "approved_at": pkg.approved_at.isoformat() if pkg.approved_at else None,
        "published_authorized_by": pkg.published_authorized_by,
        "published_authorized_at": pkg.published_authorized_at.isoformat() if pkg.published_authorized_at else None,
        "ai_disclosure_required": pkg.ai_disclosure_required,
        "ai_disclosure_confirmed": pkg.ai_disclosure_confirmed,
        "ai_disclosure_text": pkg.ai_disclosure_text,
        "readiness_score": pkg.readiness_score,
        "publication_evidence": evidence,
        "eligible": eligible,
        "ineligible_reason": ineligible_reason,
        "video_masters": video_masters,
        "thumbnails": thumbs,
        "selected_thumbnail_id": pkg.selected_thumbnail_id,
    }


def _check_pkg_access(user, pkg: YouTubeReleasePackage) -> bool:
    if is_operator_user(user):
        return True
    return pkg.project.owner_id == user.pk


def _check_job_access(user, job: PublishingJob) -> bool:
    if is_operator_user(user):
        return True
    return job.project.owner_id == user.pk or (
        job.channel_connection is not None and job.channel_connection.owner_id == user.pk
    )


def _build_confirmation_snapshot(job: PublishingJob, actor: str, confirmed_at: datetime) -> dict[str, Any]:
    pkg = job.release_package
    return {
        "release_package_id": pkg.pk if pkg else None,
        "release_version": pkg.version_number if pkg else None,
        "project_id": job.project_id,
        "project_title": job.project.title,
        "channel_connection_id": job.channel_connection_id,
        "channel_id": job.channel_connection.channel_id if job.channel_connection else "",
        "channel_title": job.channel_connection.channel_title if job.channel_connection else "",
        "video_master_path": pkg.video_master_path if pkg else "",
        "video_master_label": pkg.video_master_label if pkg else "",
        "thumbnail_id": job.thumbnail_id,
        "metadata": {
            "youtube_title": pkg.youtube_title if pkg else "",
            "description": pkg.description if pkg else "",
            "tags": list(pkg.tags) if pkg and isinstance(pkg.tags, list) else [],
            "hashtags": list(pkg.hashtags) if pkg and isinstance(pkg.hashtags, list) else [],
            "pinned_comment": pkg.pinned_comment if pkg else "",
            "language": job.project.language,
        },
        "privacy_status": job.visibility,
        "scheduled_for": job.scheduled_for.isoformat() if job.scheduled_for else None,
        "publication_timezone": job.publication_timezone,
        "ai_disclosure_required": pkg.ai_disclosure_required if pkg else True,
        "ai_disclosure_confirmed": pkg.ai_disclosure_confirmed if pkg else False,
        "confirming_operator": actor,
        "confirmed_at": confirmed_at.isoformat(),
        "idempotency_key": job.idempotency_key,
        "provider_mode": job.provider_mode,
        "is_simulated": job.is_simulated,
    }


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_console_options(request):
    """Return releases, verified/available channel connections, and simulation config."""
    pkg_qs = YouTubeReleasePackage.objects.select_related(
        "project", "selected_thumbnail", "video_generation"
    ).order_by("-updated_at")
    ch_qs = YouTubeChannelConnection.objects.all()
    if not is_operator_user(request.user):
        pkg_qs = pkg_qs.filter(project__owner=request.user)
        ch_qs = ch_qs.filter(owner=request.user)

    releases = [_serialize_console_release(pkg) for pkg in pkg_qs[:50]]
    channels = YouTubeChannelConnectionSerializer(ch_qs, many=True).data
    return Response(
        {
            "releases": releases,
            "channels": channels,
            "privacy_options": list(VALID_PRIVACY_OPTIONS),
            "youtube_publishing_enabled": bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False)),
            "provider_mode": str(getattr(settings, "YOUTUBE_UPLOAD_PROVIDER", "simulation")),
            "simulation_warning": "SIMULATION MODE ACTIVE — No OAuth, Google API, or real YouTube uploads will occur.",
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publishing_console_preflight(request):
    """Run authoritative backend preflight and return PASS/FAIL/WARNING readiness checklist."""
    data = request.data if isinstance(request.data, dict) else {}
    pkg = get_object_or_404(
        YouTubeReleasePackage.objects.select_related("project", "selected_thumbnail", "video_generation"),
        pk=data.get("release_package_id"),
    )
    if not _check_pkg_access(request.user, pkg):
        return Response({"detail": "Permission denied for this release."}, status=status.HTTP_403_FORBIDDEN)

    channel_id = data.get("channel_connection_id")
    channel = YouTubeChannelConnection.objects.filter(pk=channel_id).first() if channel_id else None

    sched_ok, sched_errors, sched_data = _validate_privacy_and_schedule(
        data.get("visibility", "private"),
        data.get("scheduled_for"),
        data.get("publication_timezone", "UTC"),
    )
    preflight = run_publish_preflight(
        release_pkg=pkg,
        channel_conn=channel,
        user=request.user,
    )
    checklist = _build_readiness_checklist(pkg, channel, preflight, sched_ok, sched_errors, user=request.user)
    all_errors = list(preflight["errors"]) + sched_errors

    return Response(
        {
            "passed": bool(preflight["passed"] and sched_ok),
            "errors": all_errors,
            "checklist": checklist,
            "idempotency_key": preflight["idempotency_key"],
            "schedule_preview": sched_data,
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publishing_console_prepare(request):
    """Stage 1: Validate preflight and create/reuse PublishingJob in PENDING_CONFIRMATION."""
    data = request.data if isinstance(request.data, dict) else {}
    pkg = get_object_or_404(
        YouTubeReleasePackage.objects.select_related("project", "selected_thumbnail", "video_generation"),
        pk=data.get("release_package_id"),
    )
    if not _check_pkg_access(request.user, pkg):
        return Response({"detail": "Permission denied for this release."}, status=status.HTTP_403_FORBIDDEN)

    channel_id = data.get("channel_connection_id")
    channel = YouTubeChannelConnection.objects.filter(pk=channel_id).first() if channel_id else None

    sched_ok, sched_errors, sched_data = _validate_privacy_and_schedule(
        data.get("visibility", "private"),
        data.get("scheduled_for"),
        data.get("publication_timezone", "UTC"),
    )
    preflight = run_publish_preflight(
        release_pkg=pkg,
        channel_conn=channel,
        user=request.user,
    )
    checklist = _build_readiness_checklist(pkg, channel, preflight, sched_ok, sched_errors, user=request.user)
    all_errors = list(preflight["errors"]) + sched_errors

    if not (preflight["passed"] and sched_ok) or channel is None:
        return Response(
            {"passed": False, "errors": all_errors, "checklist": checklist},
            status=status.HTTP_400_BAD_REQUEST,
        )

    job, created = create_or_get_publishing_job(
        release_pkg=pkg,
        channel_conn=channel,
        initiating_operator=request.user.username,
        visibility=sched_data["visibility"],
        scheduled_for=sched_data["scheduled_for"],
        publication_timezone=sched_data["publication_timezone"],
        initial_status=PublishingJobStatus.PENDING_CONFIRMATION,
    )
    if created:
        log_release_audit(
            pkg,
            "publishing_job_prepared",
            actor=request.user.username,
            details={"publishing_job_id": job.pk, "idempotency_key": job.idempotency_key, "is_simulated": True},
        )

    return Response(
        {
            "created": created,
            "job": PublishingJobMonitorSerializer(job).data,
            "checklist": checklist,
        },
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_console_review(request, job_id: int):
    """Return read-only Stage 2 confirmation review payload for a prepared PublishingJob."""
    job = get_object_or_404(
        PublishingJob.objects.select_related(
            "project", "release_package", "channel_connection", "thumbnail"
        ).prefetch_related("events"),
        pk=job_id,
    )
    if not _check_job_access(request.user, job):
        return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)

    pkg = job.release_package
    return Response(
        {
            "job": PublishingJobMonitorSerializer(job).data,
            "release": _serialize_console_release(pkg) if pkg else None,
            "channel": YouTubeChannelConnectionSerializer(job.channel_connection).data if job.channel_connection else None,
            "simulation_warning": "SIMULATION — NO YOUTUBE UPLOAD. Confirming executes local simulation tasks only.",
            "youtube_publishing_enabled": bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False)),
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publishing_console_confirm(request, job_id: int):
    """Stage 2: Explicit human confirmation -> immutable snapshot -> QUEUED -> enqueue simulation Celery chain."""
    data = request.data if isinstance(request.data, dict) else {}
    if data.get("confirm_publish") is not True:
        return Response(
            {"detail": "Explicit confirmation (confirm_publish=true) is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    confirmation_note = str(data.get("confirmation_note", "") or "")[:1000]
    actor = request.user.username

    with transaction.atomic():
        job = get_object_or_404(
            PublishingJob.objects.select_for_update(of=("self",)).select_related(
                "project", "release_package", "channel_connection", "release_package__selected_thumbnail"
            ),
            pk=job_id,
        )
        if not _check_job_access(request.user, job):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)

        # Idempotent handling for duplicate confirmation of already-confirmed active/completed job
        if job.final_confirmation_operator and job.publishing_status in (
            PublishingJobStatus.QUEUED,
            PublishingJobStatus.UPLOADING,
            PublishingJobStatus.UPLOAD_PAUSED,
            PublishingJobStatus.PROCESSING,
            PublishingJobStatus.PUBLICATION_SCHEDULED,
            PublishingJobStatus.SIMULATED_COMPLETE,
            PublishingJobStatus.PUBLICATION_UNKNOWN,
        ):
            return Response(
                {
                    "already_confirmed": True,
                    "job": PublishingJobMonitorSerializer(job).data,
                },
                status=status.HTTP_200_OK,
            )

        if job.publishing_status != PublishingJobStatus.PENDING_CONFIRMATION:
            return Response(
                {"detail": f"Job in status '{job.publishing_status}' cannot be confirmed."},
                status=status.HTTP_409_CONFLICT,
            )

        preflight = run_publish_preflight(
            release_pkg=job.release_package,
            channel_conn=job.channel_connection,
            user=request.user,
            idempotency_key=job.idempotency_key,
            current_job_id=job.pk,
        )
        if not preflight["passed"]:
            return Response(
                {"detail": "Preflight validation failed at confirmation.", "errors": preflight["errors"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        snapshot = _build_confirmation_snapshot(job, actor, now)
        job.final_confirmation_operator = actor
        job.final_confirmed_at = now
        job.confirmation_note = confirmation_note
        job.confirmation_snapshot = snapshot
        job.save(
            update_fields=[
                "final_confirmation_operator",
                "final_confirmed_at",
                "confirmation_note",
                "confirmation_snapshot",
                "updated_at",
            ]
        )

        job = transition_publishing_job(
            job.pk,
            PublishingJobStatus.QUEUED,
            actor=actor,
            event_type="human_confirmed_simulation",
            current_stage="queued_for_simulation",
            details={
                "idempotency_key": job.idempotency_key,
                "is_simulated": True,
                "privacy_status": job.visibility,
            },
        )
        if job.release_package:
            log_release_audit(
                job.release_package,
                "publish_confirmed_simulation",
                actor=actor,
                details={
                    "publishing_job_id": job.pk,
                    "idempotency_key": job.idempotency_key,
                    "is_simulated": True,
                },
            )

        def _enqueue_simulation():
            workflow = chain(
                publish_initiate_task.si(job.pk, actor=actor),
                publish_upload_chunks_task.si(job.pk, actor=actor),
                publish_verify_processing_task.si(job.pk, actor=actor),
                publish_verify_publication_task.si(job.pk, actor=actor),
            )
            workflow.apply_async()

        transaction.on_commit(_enqueue_simulation)

    return Response(
        {
            "already_confirmed": False,
            "job": PublishingJobMonitorSerializer(job).data,
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def publishing_console_cancel(request, job_id: int):
    """Cancel an eligible non-terminal PublishingJob cleanly."""
    actor = request.user.username
    with transaction.atomic():
        job = get_object_or_404(
            PublishingJob.objects.select_for_update(of=("self",)).select_related("project", "release_package", "channel_connection"),
            pk=job_id,
        )
        if not _check_job_access(request.user, job):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)

        if job.publishing_status == PublishingJobStatus.CANCELLED:
            return Response({"job": PublishingJobMonitorSerializer(job).data}, status=status.HTTP_200_OK)

        if job.publishing_status not in (
            PublishingJobStatus.PENDING_CONFIRMATION,
            PublishingJobStatus.QUEUED,
            PublishingJobStatus.UPLOAD_PAUSED,
        ):
            return Response(
                {"detail": f"Job in status '{job.publishing_status}' cannot be cancelled."},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            job = transition_publishing_job(
                job.pk,
                PublishingJobStatus.CANCELLED,
                actor=actor,
                event_type="job_cancelled",
                current_stage="cancelled",
                details={"reason": "Cancelled by operator in Publishing Console"},
            )
        except InvalidPublishingTransitionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        if job.release_package:
            log_release_audit(
                job.release_package,
                "publishing_job_cancelled",
                actor=actor,
                details={"publishing_job_id": job.pk},
            )

    return Response({"job": PublishingJobMonitorSerializer(job).data}, status=status.HTTP_200_OK)
