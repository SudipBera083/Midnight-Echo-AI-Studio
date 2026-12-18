from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from .api_client import BackendAPIClient, BackendAPIError
from .checkpoint_store import CheckpointStore

logger = logging.getLogger("midnight_echo_desktop_agent.heartbeat")


def send_step_heartbeat(
    store: CheckpointStore,
    api_client: BackendAPIClient,
    *,
    job_uuid: str,
    backend_job_id: int,
    step: str,
    message: str = "",
    extra_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record local WAL heartbeat and push sanitized step progress to Django backend."""
    store.record_heartbeat(job_uuid)
    action_log = [
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "step": step,
            "message": message or f"Step {step}",
        }
    ]
    kwargs = dict(extra_payload or {})
    try:
        return api_client.send_heartbeat(
            backend_job_id,
            current_step=step,
            action_log=action_log,
            **kwargs,
        )
    except BackendAPIError as exc:
        logger.warning("Heartbeat delivery failed for job %s (%s): %s", job_uuid, step, exc)
        raise
