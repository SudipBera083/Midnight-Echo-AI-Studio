import uuid as uuid_lib
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .models import (
    AgentExecution,
    ExecutionStatus,
    IncidentSeverity,
    IncidentStatus,
    MonitoringAlert,
    MonitoringIncident,
    PipelineState,
    ProductionProject,
)
from .monitoring import (
    acknowledge_incident,
    compute_reliability_metrics,
    get_celery_monitoring_status,
    resolve_incident,
    run_system_monitoring,
    safe_resume_project,
    safe_retry_project,
)
from .orchestrator import classify_failure
from .security import redact_sensitive_text


class IsMonitoringOperator(permissions.BasePermission):
    """Require an authenticated staff/superuser or explicit monitoring change permission."""

    message = "Operator authentication and staff privileges are required for this action."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return bool(
            getattr(user, "is_staff", False)
            or getattr(user, "is_superuser", False)
            or user.has_perm("studio.change_monitoringincident")
        )


class IncidentActionSerializer(serializers.Serializer):
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class ProjectRetrySerializer(serializers.Serializer):
    payload = serializers.DictField(required=False, default=dict)

    def validate_payload(self, value: dict) -> dict:
        sanitized = dict(value or {})
        sanitized.pop("force", None)
        sanitized.pop("bypass_gate", None)
        return sanitized


class MonitoringIncidentSerializer(serializers.ModelSerializer):
    project_title = serializers.CharField(source="project.title", read_only=True, default=None)

    class Meta:
        model = MonitoringIncident
        fields = [
            "id",
            "incident_id",
            "fingerprint",
            "project",
            "project_title",
            "stage",
            "execution",
            "task_id",
            "incident_type",
            "severity",
            "status",
            "title",
            "description",
            "sanitized_error",
            "detected_at",
            "last_occurred_at",
            "acknowledged_at",
            "acknowledged_by",
            "resolved_at",
            "resolved_by",
            "resolution_notes",
            "occurrence_count",
            "metadata",
            "created_at",
            "updated_at",
        ]


def _get_incident_by_key(incident_key: str) -> MonitoringIncident:
    try:
        parsed_uuid = uuid_lib.UUID(str(incident_key))
        return get_object_or_404(MonitoringIncident, incident_id=parsed_uuid)
    except ValueError:
        return get_object_or_404(MonitoringIncident, pk=int(incident_key))


def _actor_name(request) -> str:
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        return getattr(user, "username", "") or f"user:{user.pk}"
    raise PermissionError("Authenticated user required for operational actions.")


def _paginate_queryset(queryset, request, default_size: int = 20, max_size: int = 100):
    try:
        page = max(1, int(request.query_params.get("page", 1)))
    except ValueError:
        page = 1
    try:
        page_size = min(max_size, max(1, int(request.query_params.get("page_size", default_size))))
    except ValueError:
        page_size = default_size
    paginator = Paginator(queryset, page_size)
    page_obj = paginator.get_page(page)
    return page_obj, paginator.count, page, page_size


@api_view(["GET"])
def monitoring_summary(request):
    open_qs = MonitoringIncident.objects.filter(status=IncidentStatus.OPEN)
    ack_qs = MonitoringIncident.objects.filter(status=IncidentStatus.ACKNOWLEDGED)
    critical_open = open_qs.filter(severity=IncidentSeverity.CRITICAL).count()
    error_open = open_qs.filter(severity=IncidentSeverity.ERROR).count()
    open_count = open_qs.count()

    if critical_open > 0:
        overall_status = "CRITICAL"
    elif error_open > 0 or open_count > 0:
        overall_status = "WARNING"
    else:
        overall_status = "HEALTHY"

    reliability = compute_reliability_metrics()
    celery_status = get_celery_monitoring_status()
    recent_alerts = [
        {
            "id": a.pk,
            "incident_id": str(a.incident.incident_id) if a.incident else None,
            "channel": a.channel,
            "severity": a.severity,
            "title": redact_sensitive_text(a.title),
            "status": a.status,
            "created_at": a.created_at.isoformat(),
        }
        for a in MonitoringAlert.objects.select_related("incident").all()[:15]
    ]

    return Response(
        {
            "overall_status": overall_status,
            "incidents": {
                "open": open_count,
                "acknowledged": ack_qs.count(),
                "resolved": MonitoringIncident.objects.filter(status=IncidentStatus.RESOLVED).count(),
                "critical": critical_open,
                "error": error_open,
            },
            "executions": {
                "active": reliability["running_executions"],
                "failed": reliability["failed_executions"],
                "retry_exhausted": MonitoringIncident.objects.filter(
                    incident_type="RETRY_EXHAUSTED", status__in=(IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED)
                ).count(),
                "stuck_stages": reliability["stuck_project_count"],
                "pending_approvals": reliability["pending_approval_count"],
            },
            "system": celery_status,
            "recent_alerts": recent_alerts,
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsMonitoringOperator])
def monitoring_run_now(request):
    report = run_system_monitoring()
    return Response({"status": "ok", "actor": _actor_name(request), "report": report})


@api_view(["GET"])
def monitoring_incidents_list(request):
    qs = MonitoringIncident.objects.select_related("project").all()
    status_filter = request.query_params.get("status")
    severity_filter = request.query_params.get("severity")
    type_filter = request.query_params.get("incident_type")
    project_id = request.query_params.get("project_id")

    if status_filter:
        qs = qs.filter(status=status_filter)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if type_filter:
        qs = qs.filter(incident_type=type_filter)
    if project_id:
        qs = qs.filter(project_id=project_id)

    sort_by = request.query_params.get("sort", "-last_occurred_at")
    allowed_sorts = {"-last_occurred_at", "last_occurred_at", "-detected_at", "detected_at", "-occurrence_count", "severity"}
    if sort_by in allowed_sorts:
        qs = qs.order_by(sort_by)

    page_obj, total, page, page_size = _paginate_queryset(qs, request)
    serializer = MonitoringIncidentSerializer(page_obj.object_list, many=True)
    return Response({"total": total, "page": page, "page_size": page_size, "results": serializer.data})


@api_view(["GET"])
def monitoring_incident_detail(request, incident_id: str):
    try:
        incident = _get_incident_by_key(incident_id)
    except ValueError:
        return Response({"detail": "Invalid incident identifier."}, status=status.HTTP_404_NOT_FOUND)
    alerts = [
        {
            "id": a.pk,
            "channel": a.channel,
            "severity": a.severity,
            "title": a.title,
            "status": a.status,
            "created_at": a.created_at.isoformat(),
        }
        for a in incident.alerts.all()[:20]
    ]
    data = MonitoringIncidentSerializer(incident).data
    data["alerts"] = alerts
    return Response(data)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsMonitoringOperator])
def monitoring_incident_acknowledge(request, incident_id: str):
    try:
        incident = _get_incident_by_key(incident_id)
    except ValueError:
        return Response({"detail": "Invalid incident identifier."}, status=status.HTTP_404_NOT_FOUND)
    serializer = IncidentActionSerializer(data=request.data or {})
    serializer.is_valid(raise_exception=True)
    updated = acknowledge_incident(incident, actor=_actor_name(request), notes=serializer.validated_data.get("notes", ""))
    return Response(MonitoringIncidentSerializer(updated).data)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsMonitoringOperator])
def monitoring_incident_resolve(request, incident_id: str):
    try:
        incident = _get_incident_by_key(incident_id)
    except ValueError:
        return Response({"detail": "Invalid incident identifier."}, status=status.HTTP_404_NOT_FOUND)
    serializer = IncidentActionSerializer(data=request.data or {})
    serializer.is_valid(raise_exception=True)
    updated = resolve_incident(incident, actor=_actor_name(request), notes=serializer.validated_data.get("notes", ""))
    return Response(MonitoringIncidentSerializer(updated).data)


@api_view(["GET"])
def monitoring_executions_list(request):
    qs = AgentExecution.objects.select_related("project").all()
    status_filter = request.query_params.get("status")
    stage_filter = request.query_params.get("stage")
    project_id = request.query_params.get("project_id")

    if status_filter:
        qs = qs.filter(status=status_filter)
    if stage_filter:
        qs = qs.filter(stage=stage_filter)
    if project_id:
        qs = qs.filter(project_id=project_id)

    page_obj, total, page, page_size = _paginate_queryset(qs.order_by("-created_at"), request)
    results = []
    for ex in page_obj.object_list:
        dur = None
        if ex.started_at and ex.completed_at:
            dur = round((ex.completed_at - ex.started_at).total_seconds(), 2)
        safe_err = redact_sensitive_text(ex.error_message)
        failure_cat = classify_failure(safe_err, failed_attempts=ex.retry_count + 1) if ex.status == ExecutionStatus.FAILED else ""
        results.append(
            {
                "id": ex.pk,
                "project_id": ex.project_id,
                "project_title": ex.project.title if ex.project else None,
                "agent_name": ex.agent_name,
                "stage": ex.stage,
                "status": ex.status,
                "celery_task_id": ex.celery_task_id,
                "started_at": ex.started_at.isoformat() if ex.started_at else None,
                "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
                "duration_seconds": dur,
                "retry_count": ex.retry_count,
                "failure_category": failure_cat,
                "error_summary": safe_err[:500],
                "created_at": ex.created_at.isoformat(),
            }
        )
    return Response({"total": total, "page": page, "page_size": page_size, "results": results})


@api_view(["GET"])
def monitoring_reliability(request):
    return Response(compute_reliability_metrics())


@api_view(["GET"])
def monitoring_project_detail(request, project_id: int):
    project = get_object_or_404(ProductionProject, pk=project_id)
    incidents = MonitoringIncidentSerializer(
        MonitoringIncident.objects.filter(project=project).order_by("-last_occurred_at")[:50],
        many=True,
    ).data
    executions = [
        {
            "id": ex.pk,
            "agent_name": ex.agent_name,
            "stage": ex.stage,
            "status": ex.status,
            "retry_count": ex.retry_count,
            "started_at": ex.started_at.isoformat() if ex.started_at else None,
            "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
            "error_summary": redact_sensitive_text(ex.error_message)[:500],
        }
        for ex in AgentExecution.objects.filter(project=project).order_by("-created_at")[:30]
    ]
    return Response(
        {
            "project": {
                "id": project.pk,
                "title": project.title,
                "current_state": project.current_state,
                "previous_state": project.previous_state,
                "error_message": redact_sensitive_text(project.error_message),
                "can_retry": project.current_state in (PipelineState.FAILED, PipelineState.WAITING_FOR_USER),
                "can_resume": project.current_state == PipelineState.PAUSED,
            },
            "incidents": incidents,
            "executions": executions,
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsMonitoringOperator])
def monitoring_project_retry(request, project_id: int):
    project = get_object_or_404(ProductionProject, pk=project_id)
    serializer = ProjectRetrySerializer(data=request.data or {})
    serializer.is_valid(raise_exception=True)
    outcome = safe_retry_project(
        project,
        actor=_actor_name(request),
        payload=serializer.validated_data.get("payload") or None,
    )
    http_status = status.HTTP_200_OK if outcome.get("success") else status.HTTP_400_BAD_REQUEST
    return Response(outcome, status=http_status)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsMonitoringOperator])
def monitoring_project_resume(request, project_id: int):
    project = get_object_or_404(ProductionProject, pk=project_id)
    outcome = safe_resume_project(project, actor=_actor_name(request))
    http_status = status.HTTP_200_OK if outcome.get("success") else status.HTTP_400_BAD_REQUEST
    return Response(outcome, status=http_status)
