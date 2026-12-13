from __future__ import annotations

import logging
from typing import Any

from .api_client import BackendAPIClient, BackendAPIError
from .checkpoint_store import CheckpointStore

logger = logging.getLogger("midnight_echo_desktop_agent.recovery")

NON_RESUMABLE_BACKEND_STATUSES: frozenset[str] = frozenset(
    {"COMPLETED", "FAILED", "CANCELLED", "WAITING_FOR_LOGIN", "WAITING_FOR_HUMAN_FEEDBACK"}
)


def reconcile_unfinished_jobs(
    store: CheckpointStore,
    api_client: BackendAPIClient,
) -> dict[str, list[dict[str, Any]]]:
    """
    On agent restart, compare unfinished local SQLite checkpoints with Django backend state.
    - Never duplicates an already completed generation or upload/import.
    - Resumes only safe in-progress jobs.
    - Flags ambiguous or human-waiting states as PAUSED for operator review.
    """
    resumable: list[dict[str, Any]] = []
    paused_for_human: list[dict[str, Any]] = []
    skipped_terminal: list[dict[str, Any]] = []

    unfinished = store.list_unfinished_jobs()
    if not unfinished:
        return {"resumable": resumable, "paused": paused_for_human, "terminal": skipped_terminal}

    backend_cache: dict[int, dict[int, dict[str, Any]]] = {}
    for local_job in unfinished:
        proj_id = int(local_job["project_id"])
        backend_id = int(local_job["backend_job_id"])
        job_uuid = local_job["job_uuid"]

        if proj_id not in backend_cache:
            try:
                items = api_client.list_project_jobs(proj_id)
                backend_cache[proj_id] = {int(item["id"]): item for item in items}
            except BackendAPIError as exc:
                logger.warning("Recovery could not reach backend for job %s: %s", job_uuid, exc)
                updated = store.update_status(job_uuid, "PAUSED", current_step="recovery_backend_unreachable")
                paused_for_human.append(updated)
                continue

        backend_job = backend_cache[proj_id].get(backend_id)
        if not backend_job:
            logger.warning("Job %s (backend #%s) missing on backend; pausing.", job_uuid, backend_id)
            updated = store.update_status(job_uuid, "PAUSED", current_step="recovery_missing_on_backend")
            paused_for_human.append(updated)
            continue

        b_status = str(backend_job.get("status", ""))
        completed_steps = set(local_job.get("completed_steps") or [])

        # Never duplicate already completed / uploaded / terminal jobs
        if b_status in ("COMPLETED", "FAILED", "CANCELLED"):
            updated = store.update_status(job_uuid, b_status, current_step=f"synced_{b_status.lower()}")
            skipped_terminal.append(updated)
            continue

        if b_status in ("WAITING_FOR_LOGIN", "WAITING_FOR_HUMAN_FEEDBACK"):
            updated = store.update_status(job_uuid, "PAUSED", current_step=f"awaiting_{b_status.lower()}")
            paused_for_human.append(updated)
            continue

        if "UPLOAD_ASSET" in completed_steps or backend_job.get("imported_asset_id"):
            updated = store.update_status(job_uuid, "PAUSED", current_step="already_uploaded_awaiting_approval")
            paused_for_human.append(updated)
            continue

        if b_status == "RUNNING":
            resumable.append(local_job)
        else:
            # Ambiguous mismatch (e.g., backend QUEUED while local had active steps)
            updated = store.update_status(job_uuid, "PAUSED", current_step=f"ambiguous_backend_{b_status.lower()}")
            paused_for_human.append(updated)

    return {"resumable": resumable, "paused": paused_for_human, "terminal": skipped_terminal}
