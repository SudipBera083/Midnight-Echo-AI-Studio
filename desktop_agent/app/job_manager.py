from __future__ import annotations

from enum import StrEnum
import logging
from typing import Any, Callable

from .api_client import BackendAPIClient
from .checkpoint_store import CheckpointStore
from .heartbeat import send_step_heartbeat

logger = logging.getLogger("midnight_echo_desktop_agent.jobs")


class AgentState(StrEnum):
    IDLE = "IDLE"
    CLAIMED = "CLAIMED"
    CHECKING_SESSION = "CHECKING_SESSION"
    OPEN_CHATGPT = "OPEN_CHATGPT"
    SUBMIT_IDEA = "SUBMIT_IDEA"
    EXTRACT_RESPONSE = "EXTRACT_RESPONSE"
    OPEN_GEMINI = "OPEN_GEMINI"
    SUBMIT_PROMPT = "SUBMIT_PROMPT"
    WAIT_GENERATION = "WAIT_GENERATION"
    DOWNLOAD_AUDIO = "DOWNLOAD_AUDIO"
    UPLOAD_ASSET = "UPLOAD_ASSET"
    WAIT_USER_APPROVAL = "WAIT_USER_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"


ORDERED_EXECUTION_STEPS: tuple[AgentState, ...] = (
    AgentState.CHECKING_SESSION,
    AgentState.OPEN_CHATGPT,
    AgentState.SUBMIT_IDEA,
    AgentState.EXTRACT_RESPONSE,
    AgentState.OPEN_GEMINI,
    AgentState.SUBMIT_PROMPT,
    AgentState.WAIT_GENERATION,
    AgentState.DOWNLOAD_AUDIO,
    AgentState.UPLOAD_ASSET,
    AgentState.WAIT_USER_APPROVAL,
)

ALLOWED_TRANSITIONS: dict[AgentState, frozenset[AgentState]] = {
    AgentState.IDLE: frozenset({AgentState.CLAIMED}),
    AgentState.CLAIMED: frozenset({AgentState.CHECKING_SESSION, AgentState.OPEN_GEMINI, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.CHECKING_SESSION: frozenset({AgentState.OPEN_CHATGPT, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.OPEN_CHATGPT: frozenset({AgentState.SUBMIT_IDEA, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.SUBMIT_IDEA: frozenset({AgentState.EXTRACT_RESPONSE, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.EXTRACT_RESPONSE: frozenset({AgentState.OPEN_GEMINI, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.OPEN_GEMINI: frozenset({AgentState.SUBMIT_PROMPT, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.SUBMIT_PROMPT: frozenset({AgentState.WAIT_GENERATION, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.WAIT_GENERATION: frozenset({AgentState.DOWNLOAD_AUDIO, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.DOWNLOAD_AUDIO: frozenset({AgentState.UPLOAD_ASSET, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.UPLOAD_ASSET: frozenset({AgentState.WAIT_USER_APPROVAL, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.WAIT_USER_APPROVAL: frozenset({AgentState.COMPLETED, AgentState.PAUSED, AgentState.FAILED}),
    AgentState.PAUSED: frozenset({*ORDERED_EXECUTION_STEPS, AgentState.COMPLETED, AgentState.FAILED}),
    AgentState.COMPLETED: frozenset(),
    AgentState.FAILED: frozenset(),
}


def validate_transition(current: AgentState, target: AgentState) -> None:
    if target not in ALLOWED_TRANSITIONS.get(current, frozenset()):
        raise ValueError(f"Invalid agent state transition: {current} -> {target}")


class JobManager:
    """
    Executes desktop job state transitions with SQLite WAL checkpointing,
    duplicate-step prevention, and backend heartbeat synchronization.
    Phase E.2 simulates browser steps cleanly without opening real browsers.
    """

    def __init__(
        self,
        store: CheckpointStore,
        api_client: BackendAPIClient,
        *,
        step_handlers: dict[AgentState, Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]] | None = None,
    ) -> None:
        self.store = store
        self.api_client = api_client
        self.step_handlers = step_handlers or {}

    def _default_simulated_step(
        self, step: AgentState, backend_job: dict[str, Any], local_checkpoint: dict[str, Any]
    ) -> dict[str, Any]:
        """Phase E.2 simulated step handler (no real browser interaction)."""
        return {"simulated": True, "step": str(step), "job_id": backend_job["id"]}

    def claim_and_initialize(self, *, browser_connected: bool | None = None) -> dict[str, Any] | None:
        backend_job = self.api_client.claim_next_job(browser_connected=browser_connected)
        if not backend_job:
            return None
        job_uuid = str(backend_job["job_uuid"])
        local = self.store.upsert_job(
            job_uuid=job_uuid,
            backend_job_id=int(backend_job["id"]),
            project_id=int(backend_job["project"]),
            current_step=str(AgentState.CLAIMED),
            status=str(AgentState.CLAIMED),
            checkpoint_data={"job_type": backend_job.get("job_type")},
        )
        return {"backend_job": backend_job, "local": local}

    def run_job(self, backend_job: dict[str, Any]) -> dict[str, Any]:
        job_uuid = str(backend_job["job_uuid"])
        backend_job_id = int(backend_job["id"])
        local = self.store.get_job(job_uuid)
        if not local:
            local = self.store.upsert_job(
                job_uuid=job_uuid,
                backend_job_id=backend_job_id,
                project_id=int(backend_job["project"]),
                current_step=str(AgentState.CLAIMED),
                status=str(AgentState.CLAIMED),
            )

        completed_set = set(local.get("completed_steps") or [])
        current_state = AgentState(local["status"])
        job_type = str(backend_job.get("job_type") or "")
        input_payload = backend_job.get("input_payload") or {}
        lyrics_approved = bool(isinstance(input_payload, dict) and input_payload.get("lyrics_approved"))
        require_lyrics_approval = bool(
            isinstance(input_payload, dict) and input_payload.get("require_lyrics_approval")
        )

        # Isolate version-specific execution checkpoints when a new active_prompt_version is targeted
        active_ver_raw = input_payload.get("active_prompt_version") if isinstance(input_payload, dict) else None
        if active_ver_raw is not None:
            cp_data = dict(local.get("checkpoint_data") or {})
            if cp_data.get("active_prompt_version") != active_ver_raw:
                gemini_steps = {
                    str(AgentState.OPEN_GEMINI),
                    str(AgentState.SUBMIT_PROMPT),
                    str(AgentState.WAIT_GENERATION),
                    str(AgentState.DOWNLOAD_AUDIO),
                }
                completed_set = {s for s in completed_set if s not in gemini_steps}
                cp_data.pop("manual_fallback_since", None)
                cp_data.pop("manual_fallback_version", None)
                cp_data["active_prompt_version"] = active_ver_raw
                local = self.store.upsert_job(
                    job_uuid=job_uuid,
                    backend_job_id=backend_job_id,
                    project_id=int(backend_job["project"]),
                    current_step=str(local.get("current_step") or AgentState.CLAIMED),
                    status=str(local.get("status") or AgentState.CLAIMED),
                    checkpoint_data=cp_data,
                    completed_steps=sorted(completed_set),
                    retry_count=int(local.get("retry_count") or 0),
                )

        # If backend confirms lyrics were explicitly approved, never regenerate ChatGPT steps
        if (
            job_type == "FULL_SONG_LOOP"
            and lyrics_approved
            and str(backend_job.get("retrieved_lyrics") or "").strip()
            and str(backend_job.get("retrieved_prompt") or "").strip()
        ):
            for pre_step in (
                AgentState.CHECKING_SESSION,
                AgentState.OPEN_CHATGPT,
                AgentState.SUBMIT_IDEA,
                AgentState.EXTRACT_RESPONSE,
            ):
                completed_set.add(str(pre_step))

        for step in ORDERED_EXECUTION_STEPS:
            if str(step) in completed_set:
                logger.info("Skipping already completed step %s for job %s.", step, job_uuid)
                continue

            validate_transition(current_state, step)
            local = self.store.update_status(job_uuid, str(step), current_step=str(step))
            current_state = step

            try:
                if step in self.step_handlers:
                    step_output = self.step_handlers[step](backend_job, local)
                else:
                    step_output = self._default_simulated_step(step, backend_job, local)
                if isinstance(step_output, dict) and step_output.get("pause_status"):
                    pause_status = str(step_output["pause_status"])
                    reason = str(step_output.get("reason") or f"Paused at {step}")
                    if isinstance(step_output.get("checkpoint_updates"), dict):
                        merged_cp = dict(local.get("checkpoint_data") or {})
                        merged_cp.update(step_output["checkpoint_updates"])
                        local = self.store.upsert_job(
                            job_uuid=job_uuid,
                            backend_job_id=backend_job_id,
                            project_id=int(backend_job["project"]),
                            current_step=str(step),
                            status=str(AgentState.PAUSED),
                            checkpoint_data=merged_cp,
                            completed_steps=list(local.get("completed_steps") or []),
                            retry_count=int(local.get("retry_count") or 0),
                        )
                    else:
                        local = self.store.update_status(job_uuid, str(AgentState.PAUSED), current_step=str(step))
                    self.api_client.pause_for_human(backend_job_id, status=pause_status, reason=reason)
                    return local

                extra_hb: dict[str, Any] = {}
                if step == AgentState.EXTRACT_RESPONSE and isinstance(step_output, dict):
                    if step_output.get("retrieved_lyrics"):
                        extra_hb["retrieved_lyrics"] = step_output["retrieved_lyrics"]
                    if step_output.get("retrieved_prompt"):
                        extra_hb["retrieved_prompt"] = step_output["retrieved_prompt"]
                if step == AgentState.DOWNLOAD_AUDIO and isinstance(step_output, dict):
                    if step_output.get("downloaded_file_path"):
                        extra_hb["downloaded_file_path"] = step_output["downloaded_file_path"]

                send_step_heartbeat(
                    self.store,
                    self.api_client,
                    job_uuid=job_uuid,
                    backend_job_id=backend_job_id,
                    step=str(step),
                    message=f"Completed {step}",
                    extra_payload=extra_hb,
                )
                local = self.store.mark_step_completed(
                    job_uuid,
                    str(step),
                    extra_data=step_output if isinstance(step_output, dict) else None,
                )
                completed_set.add(str(step))

                if (
                    step == AgentState.EXTRACT_RESPONSE
                    and job_type == "FULL_SONG_LOOP"
                    and require_lyrics_approval
                    and not lyrics_approved
                ):
                    self.api_client.pause_for_human(
                        backend_job_id,
                        status="WAITING_FOR_HUMAN_FEEDBACK",
                        reason="Lyrics and Gemini prompt extracted; awaiting explicit human lyrics approval.",
                        retrieved_lyrics=extra_hb.get("retrieved_lyrics"),
                        retrieved_prompt=extra_hb.get("retrieved_prompt"),
                    )
                    return self.store.update_status(
                        job_uuid, str(AgentState.PAUSED), current_step=str(AgentState.EXTRACT_RESPONSE)
                    )

                if step == AgentState.WAIT_USER_APPROVAL:
                    self.api_client.pause_for_human(
                        backend_job_id,
                        status="WAITING_FOR_HUMAN_FEEDBACK",
                        reason="Simulated Phase E.2 track ready for operator approval.",
                    )
                    return self.store.update_status(
                        job_uuid, str(AgentState.PAUSED), current_step=str(AgentState.WAIT_USER_APPROVAL)
                    )
            except Exception as exc:
                self.store.increment_retry(job_uuid)
                self.api_client.report_failure(backend_job_id, str(exc))
                return self.store.update_status(job_uuid, str(AgentState.FAILED), current_step=str(step))

        return local
