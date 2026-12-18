import logging
from celery import shared_task

from .monitoring import (
    acquire_monitoring_lock,
    detect_stuck_stages,
    reconcile_monitoring_incidents,
    release_monitoring_lock,
    run_system_monitoring,
)
from .security import redact_sensitive_text

logger = logging.getLogger(__name__)


@shared_task(bind=True, name="studio.run_system_monitoring", max_retries=0)
def run_system_monitoring_task(self) -> dict:
    if not acquire_monitoring_lock("run_system_monitoring", ttl_seconds=110):
        return {"status": "skipped", "reason": "System monitoring is already running."}
    try:
        return {"status": "ok", **run_system_monitoring()}
    except Exception as exc:
        err = redact_sensitive_text(str(exc))
        logger.exception("System monitoring task failed: %s", err)
        return {"status": "failed", "error": err}
    finally:
        release_monitoring_lock("run_system_monitoring")


@shared_task(bind=True, name="studio.detect_stuck_pipeline_stages", max_retries=0)
def detect_stuck_pipeline_stages_task(self) -> dict:
    if not acquire_monitoring_lock("detect_stuck_stages", ttl_seconds=90):
        return {"status": "skipped", "reason": "Stuck-stage detection is already running."}
    try:
        stuck = detect_stuck_stages()
        return {"status": "ok", "stuck_count": len(stuck), "stuck_stages": stuck}
    except Exception as exc:
        err = redact_sensitive_text(str(exc))
        logger.exception("Stuck-stage detection task failed: %s", err)
        return {"status": "failed", "error": err}
    finally:
        release_monitoring_lock("detect_stuck_stages")


@shared_task(bind=True, name="studio.reconcile_monitoring_incidents", max_retries=0)
def reconcile_monitoring_incidents_task(self) -> dict:
    if not acquire_monitoring_lock("reconcile_incidents", ttl_seconds=90):
        return {"status": "skipped", "reason": "Incident reconciliation is already running."}
    try:
        resolved = reconcile_monitoring_incidents()
        return {"status": "ok", "resolved_count": resolved}
    except Exception as exc:
        err = redact_sensitive_text(str(exc))
        logger.exception("Incident reconciliation task failed: %s", err)
        return {"status": "failed", "error": err}
    finally:
        release_monitoring_lock("reconcile_incidents")
