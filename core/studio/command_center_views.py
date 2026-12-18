from pathlib import Path
from typing import Any
from django.db.models import Count, Prefetch, Q, Sum
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from ai_providers.registry import get_provider_readiness_summary
from ai_providers.youtube_oauth import YouTubeOAuthManager
from .gemini_workspace import get_latest_external_generation_status
from .models import (
    AgentExecution,
    AnalyticsSyncJob,
    AudioValidation,
    DailyAnalyticsRecord,
    DesktopAutomationJob,
    ExecutionStatus,
    HealthStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ProviderConfiguration,
    ProviderHealthCheck,
    PublishingJob,
    ReleasePackageStatus,
    SEOData,
    Thumbnail,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    YouTubeReleasePackage,
    YouTubeVideo,
)
from .orchestrator import ProductionOrchestrator, classify_failure
from .permissions import IsStudioOperator
from .security import redact_sensitive_text
from .state_machine import ORDERED_PIPELINE_STAGES


def _file_available(file_path: str) -> bool:
    if not file_path:
        return False
    return Path(file_path).is_file()


def _project_progress(current_state: str, previous_state: str) -> int:
    stage = current_state if current_state in ORDERED_PIPELINE_STAGES else previous_state
    if stage not in ORDERED_PIPELINE_STAGES:
        return 0
    idx = ORDERED_PIPELINE_STAGES.index(stage)
    return int(round(((idx + 1) / len(ORDERED_PIPELINE_STAGES)) * 100))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_summary(request):
    """Executive overview, publishing summary, analytics summary, and provider health summary."""
    proj_counts = ProductionProject.objects.aggregate(
        total_projects=Count("id"),
        completed_projects=Count(
            "id",
            filter=Q(current_state__in=[PipelineState.PUBLISHED, PipelineState.ANALYTICS_MONITORING]),
        ),
        failed_projects=Count("id", filter=Q(current_state=PipelineState.FAILED)),
        waiting_for_user_projects=Count("id", filter=Q(current_state=PipelineState.WAITING_FOR_USER)),
        paused_projects=Count("id", filter=Q(current_state=PipelineState.PAUSED)),
        active_projects=Count(
            "id",
            filter=~Q(
                current_state__in=[
                    PipelineState.PUBLISHED,
                    PipelineState.ANALYTICS_MONITORING,
                    PipelineState.FAILED,
                    PipelineState.PAUSED,
                    PipelineState.CANCELLED,
                    PipelineState.WAITING_FOR_USER,
                ]
            ),
        ),
    )

    executive = {
        **proj_counts,
        "songs_generated": MusicGeneration.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "audio_validations_completed": AudioValidation.objects.count(),
        "videos_generated": VideoGeneration.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "thumbnails_generated": Thumbnail.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "scheduled_uploads": PublishingJob.objects.filter(scheduled_for__isnull=False)
        .exclude(status=ExecutionStatus.COMPLETED)
        .count(),
        "published_videos": YouTubeVideo.objects.filter(published_at__isnull=False).count(),
        "approved_releases": YouTubeReleasePackage.objects.filter(
            status__in=[
                ReleasePackageStatus.APPROVED,
                ReleasePackageStatus.PUBLISH_AUTHORIZED,
                ReleasePackageStatus.PUBLISHED,
            ]
        ).count(),
        "pending_release_approvals": YouTubeReleasePackage.objects.filter(
            status=ReleasePackageStatus.READY_FOR_REVIEW
        ).count(),
        "failed_blocked_jobs": DesktopAutomationJob.objects.filter(
            status__in=["FAILED", "WAITING_FOR_HUMAN_FEEDBACK"]
        ).count(),
    }

    publishing = {
        "draft_videos": VideoGeneration.objects.filter(status=ExecutionStatus.COMPLETED, is_approved=False).count(),
        "approved_videos": VideoGeneration.objects.filter(is_approved=True).count(),
        "scheduled_videos": YouTubeVideo.objects.filter(scheduled_publish_at__isnull=False, published_at__isnull=True).count(),
        "published_videos": YouTubeVideo.objects.filter(published_at__isnull=False).count(),
        "failed_publishing_jobs": PublishingJob.objects.filter(status=ExecutionStatus.FAILED).count(),
        "latest_publishing_activity": [
            {
                "id": j.pk,
                "project_id": j.project_id,
                "project_title": j.project.title,
                "visibility": j.visibility,
                "status": j.status,
                "upload_progress": j.upload_progress,
                "scheduled_for": j.scheduled_for.isoformat() if j.scheduled_for else None,
                "updated_at": j.updated_at.isoformat(),
            }
            for j in PublishingJob.objects.select_related("project")[:5]
        ],
    }

    daily_qs = DailyAnalyticsRecord.objects.filter(youtube_video__isnull=True)
    analytics_agg = daily_qs.aggregate(
        views=Sum("views"),
        watch_time_minutes=Sum("watch_time_minutes"),
        subscribers_gained=Sum("subscribers_gained"),
        likes=Sum("likes"),
        comments=Sum("comments"),
    )
    last_sync = AnalyticsSyncJob.objects.filter(status=ExecutionStatus.COMPLETED).first()
    top_videos = [
        {
            "id": v.pk,
            "title": v.title,
            "youtube_video_id": v.youtube_video_id,
            "content_format": v.content_format,
            "views": v.video_analytics_snapshots.first().views if v.video_analytics_snapshots.exists() else None,
        }
        for v in YouTubeVideo.objects.prefetch_related("video_analytics_snapshots")[:5]
    ]

    # Latest persisted provider health snapshot per provider_id (zero live network calls)
    seen_providers: dict[str, ProviderHealthCheck] = {}
    for row in ProviderHealthCheck.objects.order_by("-created_at")[:100]:
        if row.provider_id not in seen_providers:
            seen_providers[row.provider_id] = row

    health_values = list(seen_providers.values())
    health_summary = {
        "total": len(health_values),
        "healthy": sum(1 for h in health_values if h.status == HealthStatus.HEALTHY),
        "degraded": sum(1 for h in health_values if h.status == HealthStatus.DEGRADED),
        "unavailable": sum(
            1 for h in health_values if h.status in (HealthStatus.UNAVAILABLE, HealthStatus.AUTHENTICATION_ERROR)
        ),
        "not_configured": sum(1 for h in health_values if h.status == HealthStatus.NOT_CONFIGURED),
        "last_checked_at": health_values[0].created_at.isoformat() if health_values else None,
        "overall_status": (
            HealthStatus.UNKNOWN
            if not health_values
            else (
                HealthStatus.DEGRADED
                if any(h.status != HealthStatus.HEALTHY for h in health_values)
                else HealthStatus.HEALTHY
            )
        ),
    }

    usage_agg = ProviderConfiguration.objects.aggregate(
        total_usage_today=Sum("usage_today"),
        total_estimated_cost_usd=Sum("estimated_cost_usd"),
    )
    provider_readiness = get_provider_readiness_summary()
    yt_readiness = YouTubeOAuthManager().get_readiness_status()

    return Response(
        {
            "executive": executive,
            "publishing": publishing,
            "analytics": {
                "metrics": analytics_agg,
                "last_successful_sync_at": last_sync.completed_at.isoformat() if last_sync and last_sync.completed_at else None,
                "top_videos": top_videos,
            },
            "provider_health": health_summary,
            "provider_readiness": provider_readiness,
            "ai_usage": {
                "total_usage_today": int(usage_agg.get("total_usage_today") or 0),
                "total_estimated_cost_usd": float(usage_agg.get("total_estimated_cost_usd") or 0.0),
            },
            "youtube_readiness": yt_readiness,
            "pipeline_stages": list(ORDERED_PIPELINE_STAGES),
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_projects(request):
    """Filterable, sortable, paginated project listing with pipeline stage details."""
    qs = ProductionProject.objects.prefetch_related(
        Prefetch("agent_executions", queryset=AgentExecution.objects.order_by("-created_at")),
        Prefetch("publishing_jobs", queryset=PublishingJob.objects.order_by("-created_at")),
    )

    search = (request.query_params.get("search") or "").strip()
    if search:
        qs = qs.filter(Q(title__icontains=search) | Q(target_genre__icontains=search) | Q(language__icontains=search))

    state_filter = (request.query_params.get("status") or "").strip()
    if state_filter:
        qs = qs.filter(current_state=state_filter)

    language_filter = (request.query_params.get("language") or "").strip()
    if language_filter:
        qs = qs.filter(language__iexact=language_filter)

    allowed_sorts = {"-created_at", "created_at", "-updated_at", "updated_at", "title", "-title"}
    sort = request.query_params.get("sort", "-created_at")
    if sort not in allowed_sorts:
        sort = "-created_at"
    qs = qs.order_by(sort)

    page = max(1, int(request.query_params.get("page", "1")))
    page_size = min(50, max(1, int(request.query_params.get("page_size", "10"))))
    total = qs.count()
    items = list(qs[(page - 1) * page_size : page * page_size])

    serialized = []
    for p in items:
        execs = list(p.agent_executions.all())
        latest_exec = execs[0] if execs else None
        pub_job = list(p.publishing_jobs.all())[0] if p.publishing_jobs.all() else None

        stage_map: dict[str, dict[str, Any]] = {}
        for ex in execs:
            if ex.stage not in stage_map:
                dur = (
                    round((ex.completed_at - ex.started_at).total_seconds(), 2)
                    if ex.started_at and ex.completed_at
                    else None
                )
                cat = classify_failure(ex.error_message) if ex.status == ExecutionStatus.FAILED else ""
                stage_map[ex.stage] = {
                    "status": ex.status,
                    "started_at": ex.started_at.isoformat() if ex.started_at else None,
                    "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
                    "duration_seconds": dur,
                    "error_message": redact_sensitive_text(ex.error_message),
                    "failure_category": cat,
                }

        serialized.append(
            {
                "id": p.pk,
                "production_id": str(p.production_id),
                "title": p.title,
                "language": p.language,
                "target_genre": p.target_genre,
                "current_state": p.current_state,
                "previous_state": p.previous_state,
                "progress_percent": _project_progress(p.current_state, p.previous_state),
                "publishing_status": pub_job.status if pub_job else "NOT_STARTED",
                "final_approved": p.final_approved,
                "error_message": redact_sensitive_text(p.error_message),
                "created_at": p.created_at.isoformat(),
                "updated_at": p.updated_at.isoformat(),
                "last_activity_at": (latest_exec.created_at if latest_exec else p.updated_at).isoformat(),
                "external_generation_status": get_latest_external_generation_status(p),
                "stage_details": stage_map,
            }
        )

    return Response(
        {
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": serialized,
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_approvals(request):
    """Aggregate all pending human approval items without bypassing any state-machine rules."""
    lyrics_pending = [
        {"id": lv.pk, "project_id": lv.project_id, "project_title": lv.project.title, "version": lv.version_number, "language": lv.language}
        for lv in LyricsVersion.objects.select_related("project").filter(is_approved=False)[:20]
    ]
    music_pending = [
        {"id": mg.pk, "project_id": mg.project_id, "project_title": mg.project.title, "version": mg.version_number, "genre": mg.genre}
        for mg in MusicGeneration.objects.select_related("project").filter(status=ExecutionStatus.COMPLETED, is_approved=False)[:20]
    ]
    video_pending = [
        {"id": vg.pk, "project_id": vg.project_id, "project_title": vg.project.title, "version": vg.version_number, "aspect_ratio": vg.aspect_ratio}
        for vg in VideoGeneration.objects.select_related("project").filter(status=ExecutionStatus.COMPLETED, is_approved=False)[:20]
    ]
    thumbs_pending = [
        {"id": t.pk, "project_id": t.project_id, "project_title": t.project.title, "version": t.version_number, "concept_name": t.concept_name}
        for t in Thumbnail.objects.select_related("project").filter(validation_passed=True, is_selected=False)[:20]
    ]
    seo_pending = [
        {"id": s.pk, "project_id": s.project_id, "project_title": s.project.title, "youtube_title": s.youtube_title}
        for s in SEOData.objects.select_related("project").filter(is_approved=False)[:20]
    ]
    publishing_pending = [
        {"id": j.pk, "project_id": j.project_id, "project_title": j.project.title, "visibility": j.visibility}
        for j in PublishingJob.objects.select_related("project").filter(is_approved=False)[:20]
    ]
    waiting_projects = [
        {"id": p.pk, "title": p.title, "previous_state": p.previous_state, "reason": redact_sensitive_text(p.error_message)}
        for p in ProductionProject.objects.filter(current_state=PipelineState.WAITING_FOR_USER)[:20]
    ]
    releases_pending = [
        {
            "id": r.pk,
            "project_id": r.project_id,
            "project_title": r.project.title,
            "readiness_score": r.readiness_score,
            "youtube_title": r.youtube_title,
        }
        for r in YouTubeReleasePackage.objects.select_related("project").filter(
            status=ReleasePackageStatus.READY_FOR_REVIEW
        )[:20]
    ]

    total_pending = (
        len(lyrics_pending)
        + len(music_pending)
        + len(video_pending)
        + len(thumbs_pending)
        + len(seo_pending)
        + len(publishing_pending)
        + len(waiting_projects)
        + len(releases_pending)
    )

    return Response(
        {
            "total_pending": total_pending,
            "lyrics_awaiting_approval": lyrics_pending,
            "music_awaiting_approval": music_pending,
            "video_awaiting_approval": video_pending,
            "thumbnails_awaiting_selection": thumbs_pending,
            "seo_awaiting_approval": seo_pending,
            "publishing_awaiting_approval": publishing_pending,
            "projects_waiting_for_user": waiting_projects,
            "releases_awaiting_approval": releases_pending,
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_assets(request):
    """Summarize generated assets with verified file availability on disk."""
    assets: list[dict[str, Any]] = []

    for lv in LyricsVersion.objects.select_related("project")[:15]:
        assets.append(
            {
                "asset_type": "lyrics",
                "id": lv.pk,
                "project_id": lv.project_id,
                "project_title": lv.project.title,
                "version": lv.version_number,
                "status": "APPROVED" if lv.is_approved else "DRAFT",
                "validation_status": "PASSED" if lv.validations.filter(passed=True).exists() else "PENDING",
                "file_available": _file_available(lv.file_path),
                "created_at": lv.created_at.isoformat(),
            }
        )

    for mg in MusicGeneration.objects.select_related("project")[:15]:
        assets.append(
            {
                "asset_type": "audio",
                "id": mg.pk,
                "project_id": mg.project_id,
                "project_title": mg.project.title,
                "version": mg.version_number,
                "status": mg.status,
                "validation_status": "PASSED" if mg.validations.filter(passed=True).exists() else "PENDING",
                "file_available": _file_available(mg.audio_file_path),
                "created_at": mg.created_at.isoformat(),
            }
        )

    for vg in VideoGeneration.objects.select_related("project")[:15]:
        assets.append(
            {
                "asset_type": "final_video",
                "id": vg.pk,
                "project_id": vg.project_id,
                "project_title": vg.project.title,
                "version": vg.version_number,
                "status": vg.status,
                "validation_status": "PASSED" if vg.validations.filter(passed=True).exists() else "PENDING",
                "file_available": _file_available(vg.output_file_path),
                "created_at": vg.created_at.isoformat(),
            }
        )

    for th in Thumbnail.objects.select_related("project")[:15]:
        assets.append(
            {
                "asset_type": "thumbnail",
                "id": th.pk,
                "project_id": th.project_id,
                "project_title": th.project.title,
                "version": th.version_number,
                "status": th.status,
                "validation_status": "PASSED" if th.validation_passed else "PENDING",
                "file_available": _file_available(th.file_path),
                "created_at": th.created_at.isoformat(),
            }
        )

    counts = {
        "lyrics_versions": LyricsVersion.objects.count(),
        "audio_files": MusicGeneration.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "storyboards": VideoStoryboard.objects.count(),
        "video_scenes": VideoScene.objects.count(),
        "final_videos": VideoGeneration.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "thumbnails": Thumbnail.objects.filter(status=ExecutionStatus.COMPLETED).count(),
        "seo_entries": SEOData.objects.count(),
    }

    return Response({"counts": counts, "assets": assets})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_activity(request):
    """Unified sanitized activity timeline across agent executions and provider health incidents."""
    timeline: list[dict[str, Any]] = []

    for ex in AgentExecution.objects.select_related("project")[:25]:
        timeline.append(
            {
                "event_type": "agent_execution",
                "title": f"{ex.agent_name} · {ex.stage}",
                "status": ex.status,
                "project_id": ex.project_id,
                "project_title": ex.project.title if ex.project else None,
                "detail": redact_sensitive_text(ex.error_message or ex.execution_logs[:160]),
                "timestamp": ex.created_at.isoformat(),
            }
        )

    for hc in ProviderHealthCheck.objects.exclude(status=HealthStatus.HEALTHY)[:15]:
        timeline.append(
            {
                "event_type": "provider_health_incident",
                "title": f"Provider {hc.provider_name}",
                "status": hc.status,
                "project_id": None,
                "project_title": None,
                "detail": redact_sensitive_text(hc.error_message or hc.remediation),
                "timestamp": hc.created_at.isoformat(),
            }
        )

    timeline.sort(key=lambda item: item["timestamp"], reverse=True)
    return Response({"activity": timeline[:30]})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def command_center_project_pipeline_status(request, project_id: int):
    """Return full 18-stage pipeline status, progress, attempts, and audit history for a project."""
    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(ProductionOrchestrator().get_pipeline_status(project))
