from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from studio.models import (
    ACTIVE_PUBLISHING_JOB_STATUSES,
    PublishingJob,
    PublishingJobEvent,
    PublishingJobStatus,
)
from studio.permissions import is_operator_user
from studio.security import redact_sensitive_text


class PublishingJobEventMonitorSerializer(serializers.ModelSerializer):
    class Meta:
        model = PublishingJobEvent
        fields = [
            "id",
            "event_type",
            "previous_status",
            "new_status",
            "actor",
            "details",
            "created_at",
        ]
        read_only_fields = fields


def resolve_job_status_presentation(obj: PublishingJob) -> tuple[bool, str, str]:
    """Return (verified_externally, effective_status, display_label) for a PublishingJob."""
    verified = bool(
        not obj.is_simulated
        and obj.provider_mode != "simulation"
        and obj.publishing_status == PublishingJobStatus.PUBLISHED
        and obj.external_video_id
        and obj.actual_published_at
    )
    if obj.publishing_status == PublishingJobStatus.SIMULATED_COMPLETE:
        return (False, PublishingJobStatus.SIMULATED_COMPLETE, "Simulation Complete — Not Published to YouTube")
    if obj.publishing_status == PublishingJobStatus.PUBLISHED:
        if verified:
            return (True, PublishingJobStatus.PUBLISHED, "Published Externally — Verified")
        return (False, PublishingJobStatus.PUBLICATION_UNKNOWN, "Publication Status Unknown")
    if obj.publishing_status == PublishingJobStatus.PUBLICATION_UNKNOWN:
        return (False, PublishingJobStatus.PUBLICATION_UNKNOWN, "Publication Status Unknown")
    return (False, obj.publishing_status, obj.get_publishing_status_display())


class PublishingJobMonitorSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.title", read_only=True)
    release_title = serializers.SerializerMethodField()
    release_version = serializers.SerializerMethodField()
    channel_name = serializers.SerializerMethodField()
    channel_status = serializers.SerializerMethodField()
    last_error = serializers.SerializerMethodField()
    verified_externally = serializers.SerializerMethodField()
    effective_status = serializers.SerializerMethodField()
    display_label = serializers.SerializerMethodField()
    events = PublishingJobEventMonitorSerializer(many=True, read_only=True)

    class Meta:
        model = PublishingJob
        fields = [
            "id",
            "project",
            "project_name",
            "release_package",
            "release_title",
            "release_version",
            "channel_connection",
            "channel_name",
            "channel_status",
            "publishing_status",
            "effective_status",
            "display_label",
            "verified_externally",
            "current_stage",
            "is_simulated",
            "provider_mode",
            "upload_progress",
            "bytes_uploaded",
            "total_bytes",
            "chunk_size_bytes",
            "last_confirmed_offset",
            "retry_count",
            "error_classification",
            "last_error",
            "visibility",
            "scheduled_for",
            "publication_timezone",
            "actual_published_at",
            "simulation_completed_at",
            "external_video_id",
            "final_confirmation_operator",
            "final_confirmed_at",
            "confirmation_note",
            "confirmation_snapshot",
            "idempotency_key",
            "reconciled_at",
            "created_at",
            "updated_at",
            "events",
        ]
        read_only_fields = fields

    def get_verified_externally(self, obj: PublishingJob) -> bool:
        return resolve_job_status_presentation(obj)[0]

    def get_effective_status(self, obj: PublishingJob) -> str:
        return resolve_job_status_presentation(obj)[1]

    def get_display_label(self, obj: PublishingJob) -> str:
        return resolve_job_status_presentation(obj)[2]

    def get_release_title(self, obj: PublishingJob) -> str:
        return obj.release_package.youtube_title if obj.release_package else ""

    def get_release_version(self, obj: PublishingJob) -> int | None:
        return obj.release_package.version_number if obj.release_package else None

    def get_channel_name(self, obj: PublishingJob) -> str:
        if not obj.channel_connection:
            return "Disconnected"
        return obj.channel_connection.channel_title or obj.channel_connection.channel_id or "Disconnected"

    def get_channel_status(self, obj: PublishingJob) -> str:
        return obj.channel_connection.status if obj.channel_connection else "disconnected"

    def get_last_error(self, obj: PublishingJob) -> str:
        return redact_sensitive_text(obj.error_message or "")


def _scoped_jobs_queryset(user):
    qs = PublishingJob.objects.select_related(
        "project", "release_package", "channel_connection"
    ).prefetch_related("events")
    if is_operator_user(user):
        return qs
    return qs.filter(Q(project__owner=user) | Q(channel_connection__owner=user))


def _check_job_access(user, job: PublishingJob) -> bool:
    if is_operator_user(user):
        return True
    owns_project = getattr(job.project, "owner_id", None) == user.pk
    owns_channel = job.channel_connection is not None and job.channel_connection.owner_id == user.pk
    return bool(owns_project or owns_channel)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_jobs_list(request):
    """Read-only list of publishing jobs scoped to the authenticated owner/operator."""
    qs = _scoped_jobs_queryset(request.user)
    status_filter = request.query_params.get("status")
    if status_filter:
        qs = qs.filter(publishing_status=status_filter)
    project_id = request.query_params.get("project_id")
    if project_id and str(project_id).isdigit():
        qs = qs.filter(project_id=int(project_id))

    jobs = list(qs[:100])
    serializer = PublishingJobMonitorSerializer(jobs, many=True)
    return Response(
        {
            "jobs": serializer.data,
            "count": len(jobs),
            "publishing_enabled": bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False)),
            "provider_mode": str(getattr(settings, "YOUTUBE_UPLOAD_PROVIDER", "simulation")),
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_job_detail(request, job_id: int):
    """Read-only detail for a single PublishingJob."""
    job = get_object_or_404(
        PublishingJob.objects.select_related("project", "release_package", "channel_connection").prefetch_related("events"),
        pk=job_id,
    )
    if not _check_job_access(request.user, job):
        return Response(
            {"detail": "You do not have permission to view this publishing job."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return Response(PublishingJobMonitorSerializer(job).data)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_job_progress(request, job_id: int):
    """Read-only upload progress snapshot for a PublishingJob."""
    job = get_object_or_404(
        PublishingJob.objects.select_related("project", "channel_connection"),
        pk=job_id,
    )
    if not _check_job_access(request.user, job):
        return Response(
            {"detail": "You do not have permission to view this publishing job."},
            status=status.HTTP_403_FORBIDDEN,
        )
    verified_externally, effective_status, display_label = resolve_job_status_presentation(job)
    return Response(
        {
            "job_id": job.pk,
            "publishing_status": job.publishing_status,
            "effective_status": effective_status,
            "display_label": display_label,
            "verified_externally": verified_externally,
            "current_stage": job.current_stage,
            "upload_progress": job.upload_progress,
            "bytes_uploaded": job.bytes_uploaded,
            "total_bytes": job.total_bytes,
            "chunk_size_bytes": job.chunk_size_bytes,
            "last_confirmed_offset": job.last_confirmed_offset,
            "retry_count": job.retry_count,
            "is_simulated": job.is_simulated,
            "provider_mode": job.provider_mode,
            "simulation_completed_at": job.simulation_completed_at.isoformat() if job.simulation_completed_at else None,
            "updated_at": job.updated_at.isoformat(),
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_job_events(request, job_id: int):
    """Read-only event history for a PublishingJob."""
    job = get_object_or_404(
        PublishingJob.objects.select_related("project", "channel_connection"),
        pk=job_id,
    )
    if not _check_job_access(request.user, job):
        return Response(
            {"detail": "You do not have permission to view this publishing job."},
            status=status.HTTP_403_FORBIDDEN,
        )
    events = job.events.all()[:100]
    return Response(
        {
            "job_id": job.pk,
            "events": PublishingJobEventMonitorSerializer(events, many=True).data,
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_simulation_status(request):
    """Read-only summary of simulation mode configuration and safety lock."""
    return Response(
        {
            "youtube_publishing_enabled": bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False)),
            "upload_provider": str(getattr(settings, "YOUTUBE_UPLOAD_PROVIDER", "simulation")),
            "simulation_active": True,
            "external_api_calls_allowed": False,
            "chunk_size_bytes": int(getattr(settings, "YOUTUBE_UPLOAD_CHUNK_SIZE_BYTES", 5 * 1024 * 1024)),
            "max_retries": int(getattr(settings, "YOUTUBE_UPLOAD_MAX_RETRIES", 3)),
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def publishing_reconciliation_status(request):
    """Read-only summary of jobs needing or recently undergoing reconciliation."""
    stale_seconds = int(getattr(settings, "YOUTUBE_UPLOAD_STALE_SECONDS", 300))
    cutoff = timezone.now() - timedelta(seconds=stale_seconds)
    qs = _scoped_jobs_queryset(request.user)

    stale_count = qs.filter(
        publishing_status__in=[
            PublishingJobStatus.UPLOADING,
            PublishingJobStatus.UPLOAD_PAUSED,
            PublishingJobStatus.PUBLICATION_UNKNOWN,
        ],
        updated_at__lte=cutoff,
    ).count()
    unknown_count = qs.filter(publishing_status=PublishingJobStatus.PUBLICATION_UNKNOWN).count()
    paused_count = qs.filter(publishing_status=PublishingJobStatus.UPLOAD_PAUSED).count()
    active_count = qs.filter(publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES).count()

    simulated_complete_count = qs.filter(publishing_status=PublishingJobStatus.SIMULATED_COMPLETE).count()

    return Response(
        {
            "stale_threshold_seconds": stale_seconds,
            "stale_jobs_count": stale_count,
            "publication_unknown_count": unknown_count,
            "simulated_complete_count": simulated_complete_count,
            "paused_jobs_count": paused_count,
            "active_jobs_count": active_count,
        }
    )
