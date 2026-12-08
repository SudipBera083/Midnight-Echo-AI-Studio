from datetime import timedelta
import logging
from typing import Any
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.utils import timezone

from .alerting import emit_incident_alert
from .models import (
    AgentExecution,
    ExecutionStatus,
    HealthStatus,
    IncidentSeverity,
    IncidentStatus,
    IncidentType,
    LyricsVersion,
    MonitoringIncident,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ProviderHealthCheck,
    PublishingJob,
    SEOData,
    Thumbnail,
    VideoGeneration,
)
from .orchestrator import FailureCategory, ProductionOrchestrator, classify_failure
from .security import redact_sensitive_text
from .state_machine import ORDERED_PIPELINE_STAGES, InvalidTransitionError, PrerequisiteGateError

logger = logging.getLogger(__name__)

DEFAULT_STAGE_TIMEOUTS: dict[str, int] = {
    PipelineState.IDEA_RESEARCH: 180,
    PipelineState.IDEA_GENERATION: 240,
    PipelineState.IDEA_VALIDATION: 120,
    PipelineState.LYRICS_GENERATION: 300,
    PipelineState.LYRICS_VALIDATION: 300,
    PipelineState.MUSIC_GENERATION: 600,
    PipelineState.AUDIO_VALIDATION: 180,
    PipelineState.VIDEO_STORYBOARD: 300,
    PipelineState.VIDEO_GENERATION: 1800,
    PipelineState.VIDEO_ASSEMBLY: 600,
    PipelineState.VIDEO_VALIDATION: 180,
    PipelineState.THUMBNAIL_GENERATION: 300,
    PipelineState.SEO_GENERATION: 180,
    PipelineState.FINAL_APPROVAL: 120,
    PipelineState.YOUTUBE_UPLOAD: 900,
    PipelineState.YOUTUBE_SCHEDULING: 180,
    PipelineState.PUBLISHED: 180,
    PipelineState.ANALYTICS_MONITORING: 300,
}

NON_ACTIVE_PROJECT_STATES = {
    PipelineState.PAUSED,
    PipelineState.WAITING_FOR_USER,
    PipelineState.CANCELLED,
    PipelineState.FAILED,
    PipelineState.PUBLISHED,
}


def get_stage_timeout_seconds(stage: str) -> int:
    configured = getattr(settings, "MONITORING_STAGE_TIMEOUTS", {}) or {}
    if stage in configured:
        return int(configured[stage])
    return DEFAULT_STAGE_TIMEOUTS.get(stage, 600)


def acquire_monitoring_lock(lock_name: str, ttl_seconds: int = 90) -> bool:
    """Acquire a distributed lock via Django cache; fail-safe if Redis is down."""
    try:
        return bool(cache.add(f"midnight_echo:monitoring:lock:{lock_name}", "locked", timeout=ttl_seconds))
    except Exception as exc:
        logger.warning("Monitoring lock cache unavailable (%s); continuing safely.", redact_sensitive_text(str(exc)))
        return True


def release_monitoring_lock(lock_name: str) -> None:
    try:
        cache.delete(f"midnight_echo:monitoring:lock:{lock_name}")
    except Exception:
        pass


def build_incident_fingerprint(
    incident_type: str,
    project_id: int | None = None,
    stage: str = "",
    qualifier: str = "",
) -> str:
    return f"{incident_type}:{project_id or 'system'}:{stage or 'none'}:{qualifier or 'default'}"[:128]


def record_incident(
    *,
    incident_type: str,
    severity: str,
    title: str,
    description: str = "",
    sanitized_error: str = "",
    project: ProductionProject | None = None,
    stage: str = "",
    execution: AgentExecution | None = None,
    task_id: str = "",
    qualifier: str = "",
    metadata: dict[str, Any] | None = None,
) -> tuple[MonitoringIncident, bool]:
    """
    Create or deduplicate an active MonitoringIncident atomically.
    Returns (incident, created_new).
    """
    now = timezone.now()
    safe_title = redact_sensitive_text(title)[:255]
    safe_desc = redact_sensitive_text(description)
    safe_err = redact_sensitive_text(sanitized_error)
    fingerprint = build_incident_fingerprint(
        incident_type=incident_type,
        project_id=project.pk if project else None,
        stage=stage,
        qualifier=qualifier,
    )
    active_statuses = (IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED, IncidentStatus.SUPPRESSED)

    def _update_existing(existing: MonitoringIncident) -> tuple[MonitoringIncident, bool]:
        existing.occurrence_count += 1
        existing.last_occurred_at = now
        if safe_err:
            existing.sanitized_error = safe_err
        if safe_desc:
            existing.description = safe_desc
        if execution and not existing.execution_id:
            existing.execution = execution
        if task_id and not existing.task_id:
            existing.task_id = task_id
        if metadata:
            merged = dict(existing.metadata or {})
            merged.update(metadata)
            existing.metadata = merged
        existing.save(
            update_fields=[
                "occurrence_count",
                "last_occurred_at",
                "sanitized_error",
                "description",
                "execution",
                "task_id",
                "metadata",
                "updated_at",
            ]
        )
        return existing, False

    with transaction.atomic():
        existing = (
            MonitoringIncident.objects.select_for_update()
            .filter(fingerprint=fingerprint, status__in=active_statuses)
            .first()
        )
        if existing:
            return _update_existing(existing)

        try:
            incident = MonitoringIncident.objects.create(
                fingerprint=fingerprint,
                project=project,
                stage=stage,
                execution=execution,
                task_id=task_id,
                incident_type=incident_type,
                severity=severity,
                status=IncidentStatus.OPEN,
                title=safe_title,
                description=safe_desc,
                sanitized_error=safe_err,
                detected_at=now,
                last_occurred_at=now,
                occurrence_count=1,
                metadata=metadata or {},
            )
            emit_incident_alert(incident)
            return incident, True
        except IntegrityError:
            # Concurrent worker inserted the active fingerprint first
            existing = (
                MonitoringIncident.objects.select_for_update()
                .filter(fingerprint=fingerprint, status__in=active_statuses)
                .first()
            )
            if existing:
                return _update_existing(existing)
            raise


def acknowledge_incident(incident: MonitoringIncident, actor: str, notes: str = "") -> MonitoringIncident:
    now = timezone.now()
    if incident.status == IncidentStatus.RESOLVED:
        return incident
    incident.status = IncidentStatus.ACKNOWLEDGED
    incident.acknowledged_at = incident.acknowledged_at or now
    incident.acknowledged_by = actor or "operator"
    if notes:
        meta = dict(incident.metadata or {})
        meta["acknowledgement_notes"] = redact_sensitive_text(notes)
        incident.metadata = meta
    incident.save(
        update_fields=["status", "acknowledged_at", "acknowledged_by", "metadata", "updated_at"]
    )
    return incident


def resolve_incident(incident: MonitoringIncident, actor: str, notes: str = "") -> MonitoringIncident:
    now = timezone.now()
    incident.status = IncidentStatus.RESOLVED
    incident.resolved_at = now
    incident.resolved_by = actor or "operator"
    if notes:
        incident.resolution_notes = redact_sensitive_text(notes)
    incident.save(
        update_fields=["status", "resolved_at", "resolved_by", "resolution_notes", "updated_at"]
    )
    return incident


def detect_stuck_stages(now=None) -> list[dict[str, Any]]:
    """
    Detect genuinely stuck RUNNING executions and projects without misclassifying
    PAUSED or WAITING_FOR_USER states or missing execution timestamps.
    Does NOT auto-retry or mutate project state.
    """
    now = now or timezone.now()
    stuck_items: list[dict[str, Any]] = []

    running_execs = (
        AgentExecution.objects.select_related("project")
        .filter(status=ExecutionStatus.RUNNING, started_at__isnull=False)
        .order_by("-started_at")[:200]
    )

    for exec_obj in running_execs:
        project = exec_obj.project
        if not project or project.current_state in NON_ACTIVE_PROJECT_STATES:
            continue
        # Ensure this execution has not been superseded by a newer finished execution
        superseded = AgentExecution.objects.filter(
            project=project,
            stage=exec_obj.stage,
            created_at__gt=exec_obj.created_at,
        ).exclude(status=ExecutionStatus.RUNNING).exists()
        if superseded:
            continue

        threshold = get_stage_timeout_seconds(exec_obj.stage)
        elapsed = (now - exec_obj.started_at).total_seconds()
        if elapsed <= threshold:
            continue

        incident, _ = record_incident(
            incident_type=IncidentType.STAGE_TIMEOUT,
            severity=IncidentSeverity.WARNING if elapsed < threshold * 2 else IncidentSeverity.ERROR,
            title=f"Stage {exec_obj.stage} exceeded {threshold}s threshold on {project.title}",
            description=f"Execution #{exec_obj.pk} ({exec_obj.agent_name}) has been RUNNING for {int(elapsed)}s.",
            project=project,
            stage=exec_obj.stage,
            execution=exec_obj,
            task_id=exec_obj.celery_task_id,
            qualifier=str(exec_obj.pk),
            metadata={"elapsed_seconds": round(elapsed, 1), "threshold_seconds": threshold},
        )
        stuck_items.append(
            {
                "project_id": project.pk,
                "project_title": project.title,
                "stage": exec_obj.stage,
                "execution_id": exec_obj.pk,
                "elapsed_seconds": round(elapsed, 1),
                "threshold_seconds": threshold,
                "incident_id": str(incident.incident_id),
            }
        )

    return stuck_items


def _check_recent_failures_and_projects(max_retries: int = 3) -> int:
    incidents_touched = 0
    recent_failed = (
        AgentExecution.objects.select_related("project")
        .filter(status=ExecutionStatus.FAILED)
        .order_by("-created_at")[:100]
    )
    for exec_obj in recent_failed:
        project = exec_obj.project
        if not project:
            continue
        # Skip if stage later succeeded
        if AgentExecution.objects.filter(
            project=project,
            stage=exec_obj.stage,
            status=ExecutionStatus.COMPLETED,
            created_at__gt=exec_obj.created_at,
        ).exists():
            continue

        failed_attempts = AgentExecution.objects.filter(
            project=project, stage=exec_obj.stage, status=ExecutionStatus.FAILED
        ).count()
        err = redact_sensitive_text(exec_obj.error_message)
        category = classify_failure(err, failed_attempts=failed_attempts, max_retries=max_retries)

        if "dispatch" in err.lower() or "broker" in err.lower():
            inc_type = IncidentType.TASK_DISPATCH_FAILURE
            severity = IncidentSeverity.ERROR
        elif failed_attempts >= max_retries or category == FailureCategory.TERMINAL:
            inc_type = IncidentType.RETRY_EXHAUSTED if failed_attempts >= max_retries else IncidentType.TASK_FAILURE
            severity = IncidentSeverity.ERROR
        else:
            inc_type = IncidentType.TASK_FAILURE
            severity = IncidentSeverity.WARNING

        record_incident(
            incident_type=inc_type,
            severity=severity,
            title=f"{inc_type.replace('_', ' ').title()}: {exec_obj.stage} ({project.title})",
            description=f"Execution #{exec_obj.pk} failed ({failed_attempts} total failures in stage).",
            sanitized_error=err,
            project=project,
            stage=exec_obj.stage,
            execution=exec_obj,
            task_id=exec_obj.celery_task_id,
            qualifier=exec_obj.stage,
            metadata={"failed_attempts": failed_attempts, "failure_category": category},
        )
        incidents_touched += 1

    # Also record PIPELINE_FAILURE for projects currently in FAILED state
    for project in ProductionProject.objects.filter(current_state=PipelineState.FAILED)[:50]:
        record_incident(
            incident_type=IncidentType.PIPELINE_FAILURE,
            severity=IncidentSeverity.ERROR,
            title=f"Pipeline FAILED for {project.title}",
            description=f"Project #{project.pk} entered FAILED state from {project.previous_state or 'unknown'}.",
            sanitized_error=project.error_message,
            project=project,
            stage=project.previous_state or project.current_state,
            qualifier="failed_state",
        )
        incidents_touched += 1

    return incidents_touched


def _check_persisted_provider_health() -> dict[str, Any]:
    """Reuse latest persisted Phase 7.5 ProviderHealthCheck snapshots (zero duplicate checks)."""
    seen: dict[str, ProviderHealthCheck] = {}
    for row in ProviderHealthCheck.objects.order_by("-created_at")[:100]:
        if row.provider_id not in seen:
            seen[row.provider_id] = row

    provider_map = {
        "database": (IncidentType.DATABASE_ERROR, IncidentSeverity.CRITICAL),
        "redis": (IncidentType.REDIS_UNAVAILABLE, IncidentSeverity.CRITICAL),
        "celery_worker": (IncidentType.WORKER_UNAVAILABLE, IncidentSeverity.ERROR),
    }

    for pid, row in seen.items():
        if row.status in (HealthStatus.HEALTHY, HealthStatus.NOT_CONFIGURED, HealthStatus.UNKNOWN):
            continue
        inc_type, default_sev = provider_map.get(pid, (IncidentType.PROVIDER_DEGRADATION, IncidentSeverity.WARNING))
        sev = (
            IncidentSeverity.CRITICAL
            if pid in ("database", "redis") and row.status == HealthStatus.UNAVAILABLE
            else default_sev
        )
        record_incident(
            incident_type=inc_type,
            severity=sev,
            title=f"{row.provider_name} is {row.status}",
            description=f"Provider '{pid}' reported status {row.status} (check_type={row.check_type}).",
            sanitized_error=row.error_message,
            qualifier=pid,
            metadata={"provider_id": pid, "status": row.status, "check_type": row.check_type},
        )

    return {
        "total": len(seen),
        "healthy": sum(1 for r in seen.values() if r.status == HealthStatus.HEALTHY),
        "degraded": sum(1 for r in seen.values() if r.status == HealthStatus.DEGRADED),
        "unavailable": sum(
            1 for r in seen.values() if r.status in (HealthStatus.UNAVAILABLE, HealthStatus.AUTHENTICATION_ERROR)
        ),
        "unknown": sum(1 for r in seen.values() if r.status == HealthStatus.UNKNOWN),
        "not_configured": sum(1 for r in seen.values() if r.status == HealthStatus.NOT_CONFIGURED),
        "last_checked_at": max((r.created_at for r in seen.values()), default=None),
    }


def reconcile_monitoring_incidents() -> int:
    """Auto-resolve incidents whose underlying condition has cleared."""
    resolved_count = 0
    open_incidents = MonitoringIncident.objects.select_related("project", "execution").filter(
        status__in=(IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED)
    )[:200]

    latest_health: dict[str, ProviderHealthCheck] = {}
    for row in ProviderHealthCheck.objects.order_by("-created_at")[:100]:
        if row.provider_id not in latest_health:
            latest_health[row.provider_id] = row

    for inc in open_incidents:
        should_resolve = False
        reason = ""
        if inc.incident_type in (IncidentType.STAGE_TIMEOUT, IncidentType.STUCK_PROJECT):
            if inc.execution and inc.execution.status != ExecutionStatus.RUNNING:
                should_resolve = True
                reason = f"Execution #{inc.execution_id} transitioned to {inc.execution.status}."
            elif inc.project and inc.project.current_state in NON_ACTIVE_PROJECT_STATES:
                should_resolve = True
                reason = f"Project transitioned to {inc.project.current_state}."
        elif inc.incident_type == IncidentType.PIPELINE_FAILURE and inc.project:
            if inc.project.current_state != PipelineState.FAILED:
                should_resolve = True
                reason = f"Project recovered to {inc.project.current_state}."
        elif inc.incident_type in (
            IncidentType.DATABASE_ERROR,
            IncidentType.REDIS_UNAVAILABLE,
            IncidentType.WORKER_UNAVAILABLE,
            IncidentType.PROVIDER_DEGRADATION,
        ):
            pid = (inc.metadata or {}).get("provider_id")
            if pid and pid in latest_health and latest_health[pid].status == HealthStatus.HEALTHY:
                should_resolve = True
                reason = f"Provider '{pid}' reported HEALTHY."

        if should_resolve:
            resolve_incident(inc, actor="system_reconciler", notes=reason)
            resolved_count += 1

    return resolved_count


def run_system_monitoring() -> dict[str, Any]:
    """Execute one bounded, idempotent monitoring cycle."""
    now = timezone.now()
    stuck = detect_stuck_stages(now=now)
    failure_count = _check_recent_failures_and_projects()
    health = _check_persisted_provider_health()
    reconciled = reconcile_monitoring_incidents()
    return {
        "checked_at": now.isoformat(),
        "stuck_stages_detected": len(stuck),
        "failure_checks_processed": failure_count,
        "incidents_reconciled": reconciled,
        "provider_health_summary": {
            "total": health["total"],
            "healthy": health["healthy"],
            "degraded": health["degraded"],
            "unavailable": health["unavailable"],
        },
    }


def compute_reliability_metrics() -> dict[str, Any]:
    """Compute honest reliability metrics directly from persisted DB records."""
    exec_qs = AgentExecution.objects.all()
    total_executions = exec_qs.count()
    successful_executions = exec_qs.filter(status=ExecutionStatus.COMPLETED).count()
    failed_executions = exec_qs.filter(status=ExecutionStatus.FAILED).count()
    running_executions = exec_qs.filter(status=ExecutionStatus.RUNNING).count()
    finished_count = successful_executions + failed_executions

    retry_count_sum = sum(exec_qs.values_list("retry_count", flat=True))
    retryable_failures = 0
    terminal_failures = 0
    dispatch_failures = 0
    for exec_obj in exec_qs.filter(status=ExecutionStatus.FAILED).only("error_message", "retry_count")[:500]:
        err = exec_obj.error_message or ""
        if "dispatch" in err.lower() or "broker" in err.lower():
            dispatch_failures += 1
        cat = classify_failure(err, failed_attempts=exec_obj.retry_count + 1)
        if cat == FailureCategory.RETRYABLE:
            retryable_failures += 1
        elif cat == FailureCategory.TERMINAL:
            terminal_failures += 1

    avg_duration_expr = ExpressionWrapper(
        F("completed_at") - F("started_at"),
        output_field=DurationField(),
    )
    avg_dur = (
        exec_qs.filter(started_at__isnull=False, completed_at__isnull=False)
        .aggregate(avg=Avg(avg_duration_expr))
        .get("avg")
    )
    avg_duration_seconds = round(avg_dur.total_seconds(), 2) if avg_dur is not None else None

    success_rate = round((successful_executions / finished_count) * 100.0, 2) if finished_count > 0 else None
    failure_rate = round((failed_executions / finished_count) * 100.0, 2) if finished_count > 0 else None
    retry_rate = round((retry_count_sum / total_executions) * 100.0, 2) if total_executions > 0 else None

    # Stage-level reliability
    stage_rows = (
        exec_qs.values("stage")
        .annotate(
            total=Count("id"),
            completed=Count("id", filter=Q(status=ExecutionStatus.COMPLETED)),
            failed=Count("id", filter=Q(status=ExecutionStatus.FAILED)),
            running=Count("id", filter=Q(status=ExecutionStatus.RUNNING)),
        )
    )
    stage_map = {r["stage"]: r for r in stage_rows}
    stage_reliability = []
    for stage in ORDERED_PIPELINE_STAGES:
        row = stage_map.get(stage, {"total": 0, "completed": 0, "failed": 0, "running": 0})
        fin = row["completed"] + row["failed"]
        stage_reliability.append(
            {
                "stage": stage,
                "total": row["total"],
                "completed": row["completed"],
                "failed": row["failed"],
                "running": row["running"],
                "failure_rate_percent": round((row["failed"] / fin) * 100.0, 2) if fin > 0 else None,
                "timeout_threshold_seconds": get_stage_timeout_seconds(stage),
            }
        )

    pending_approvals = (
        LyricsVersion.objects.filter(is_approved=False).count()
        + MusicGeneration.objects.filter(status=ExecutionStatus.COMPLETED, is_approved=False).count()
        + VideoGeneration.objects.filter(status=ExecutionStatus.COMPLETED, is_approved=False).count()
        + Thumbnail.objects.filter(status=ExecutionStatus.COMPLETED, validation_passed=True, is_selected=False).count()
        + SEOData.objects.filter(is_approved=False).count()
        + PublishingJob.objects.filter(is_approved=False).count()
    )

    stuck_project_count = (
        MonitoringIncident.objects.filter(
            incident_type__in=(IncidentType.STAGE_TIMEOUT, IncidentType.STUCK_PROJECT),
            status__in=(IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED),
        )
        .values("project_id")
        .distinct()
        .count()
    )

    return {
        "total_executions": total_executions,
        "successful_executions": successful_executions,
        "failed_executions": failed_executions,
        "running_executions": running_executions,
        "retryable_failures": retryable_failures,
        "terminal_failures": terminal_failures,
        "average_execution_duration_seconds": avg_duration_seconds,
        "success_rate_percent": success_rate,
        "stage_failure_rate_percent": failure_rate,
        "retry_rate_percent": retry_rate,
        "stuck_project_count": stuck_project_count,
        "pending_approval_count": pending_approvals,
        "task_dispatch_failure_count": dispatch_failures,
        "stage_reliability": stage_reliability,
    }


def get_celery_monitoring_status() -> dict[str, Any]:
    beat_schedule = list((getattr(settings, "CELERY_BEAT_SCHEDULE", {}) or {}).keys())
    worker_status = "UNKNOWN"
    workers: list[str] = []
    # Check latest persisted celery_worker health snapshot first (non-blocking)
    latest_worker = ProviderHealthCheck.objects.filter(provider_id="celery_worker").order_by("-created_at").first()
    if latest_worker:
        worker_status = latest_worker.status
        workers = (latest_worker.metadata or {}).get("workers", [])

    db_ok = True
    try:
        connection.ensure_connection()
    except Exception:
        db_ok = False

    return {
        "database_available": db_ok,
        "worker_status": worker_status,
        "workers": workers,
        "beat_configured": bool(beat_schedule),
        "beat_schedules": beat_schedule,
    }


def safe_retry_project(project: ProductionProject, actor: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Request a retry strictly through ProductionOrchestrator.
    Never overrides prerequisite gates, approval gates, or retry limits.
    """
    orchestrator = ProductionOrchestrator()
    if project.current_state not in (PipelineState.FAILED, PipelineState.WAITING_FOR_USER):
        return {
            "success": False,
            "error": f"Project must be in FAILED or WAITING_FOR_USER state to retry (current: {project.current_state}).",
            "status": project.current_state,
        }
    try:
        result = orchestrator.retry(project, payload=payload)
    except (InvalidTransitionError, PrerequisiteGateError) as exc:
        return {
            "success": False,
            "error": redact_sensitive_text(str(exc)),
            "status": project.current_state,
            "actor": actor,
        }
    logger.info("Monitoring safe retry by %s for project=%s -> %s", actor, project.pk, result.status)
    return {
        "success": result.status in (ExecutionStatus.COMPLETED, PipelineState.PUBLISHED),
        "result": result.to_dict(),
        "actor": actor,
    }


def safe_resume_project(project: ProductionProject, actor: str) -> dict[str, Any]:
    """Resume a PAUSED project strictly through ProductionOrchestrator."""
    if project.current_state != PipelineState.PAUSED:
        return {
            "success": False,
            "error": f"Project must be PAUSED to resume (current: {project.current_state}).",
            "status": project.current_state,
        }
    orchestrator = ProductionOrchestrator()
    try:
        updated = orchestrator.resume(project)
        logger.info("Monitoring safe resume by %s for project=%s -> %s", actor, project.pk, updated.current_state)
        return {"success": True, "current_state": updated.current_state, "actor": actor}
    except Exception as exc:
        return {"success": False, "error": redact_sensitive_text(str(exc)), "status": project.current_state}
