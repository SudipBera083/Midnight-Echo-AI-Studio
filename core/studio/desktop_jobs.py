from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.utils import timezone

from .gemini_workspace import SUPPORTED_AUDIO_EXTS, import_gemini_asset
from .models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    ProductionProject,
)
from .security import redact_sensitive_text

FORBIDDEN_CREDENTIAL_KEYS: frozenset[str] = frozenset(
    {
        "cookie",
        "cookies",
        "password",
        "passwd",
        "auth_token",
        "access_token",
        "refresh_token",
        "bearer",
        "authorization",
        "session_cookie",
        "local_storage",
        "credentials",
        "secret_key",
    }
)

ALLOWED_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    DesktopJobStatus.QUEUED: frozenset({DesktopJobStatus.RUNNING, DesktopJobStatus.CANCELLED}),
    DesktopJobStatus.RUNNING: frozenset(
        {
            DesktopJobStatus.WAITING_FOR_LOGIN,
            DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            DesktopJobStatus.COMPLETED,
            DesktopJobStatus.FAILED,
            DesktopJobStatus.CANCELLED,
        }
    ),
    DesktopJobStatus.WAITING_FOR_LOGIN: frozenset(
        {DesktopJobStatus.RUNNING, DesktopJobStatus.FAILED, DesktopJobStatus.CANCELLED}
    ),
    DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK: frozenset(
        {DesktopJobStatus.COMPLETED, DesktopJobStatus.CANCELLED}
    ),
    DesktopJobStatus.COMPLETED: frozenset(),
    DesktopJobStatus.FAILED: frozenset(),
    DesktopJobStatus.CANCELLED: frozenset(),
}


def reject_sensitive_payload_keys(obj: Any, path: str = "") -> None:
    """Reject any payload containing browser cookies, passwords, or auth tokens."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_norm = str(k).strip().lower()
            if key_norm in FORBIDDEN_CREDENTIAL_KEYS:
                raise ValueError(f"Sensitive credential field '{k}' is forbidden in desktop job payloads.")
            reject_sensitive_payload_keys(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            reject_sensitive_payload_keys(item, f"{path}[{idx}]")


def sanitize_action_entries(entries: Any) -> list[dict[str, Any]]:
    """Sanitize and redact action log entries before persisting."""
    if not entries:
        return []
    if not isinstance(entries, list):
        raise ValueError("action_log must be a list of log entries.")
    reject_sensitive_payload_keys(entries)
    sanitized: list[dict[str, Any]] = []
    for item in entries:
        if isinstance(item, dict):
            clean = {
                "timestamp": str(item.get("timestamp") or timezone.now().isoformat())[:64],
                "step": redact_sensitive_text(str(item.get("step") or ""))[:120],
                "message": redact_sensitive_text(str(item.get("message") or ""))[:500],
            }
        else:
            clean = {
                "timestamp": timezone.now().isoformat(),
                "step": "",
                "message": redact_sensitive_text(str(item))[:500],
            }
        sanitized.append(clean)
    return sanitized


def validate_safe_audio_download_path(raw_path: str) -> Path:
    """Validate that a downloaded audio path is safe, non-traversal, and inside an allowed root."""
    if not raw_path or "\x00" in raw_path:
        raise ValueError("A valid downloaded audio file path is required.")
    candidate = Path(raw_path).resolve()
    if not candidate.exists() or not candidate.is_file():
        raise ValueError("Downloaded audio file does not exist on disk.")
    if candidate.suffix.lower() not in SUPPORTED_AUDIO_EXTS:
        raise ValueError(f"Unsupported downloaded audio format '{candidate.suffix.lower()}'.")

    allowed_roots: list[Path] = [Path(settings.MEDIA_ROOT).resolve()]
    extra_dir = getattr(settings, "DESKTOP_AGENT_DOWNLOAD_DIR", "") or ""
    if extra_dir:
        allowed_roots.append(Path(extra_dir).resolve())

    if not any(candidate.is_relative_to(root) for root in allowed_roots):
        raise ValueError("Downloaded audio path is outside allowed media/download directories.")
    return candidate


def validate_job_transition(job: DesktopAutomationJob, target_status: str) -> None:
    allowed = ALLOWED_JOB_TRANSITIONS.get(job.status, frozenset())
    if target_status not in allowed:
        raise ValueError(f"Invalid desktop job state transition from {job.status} to {target_status}.")


def create_desktop_job(
    project: ProductionProject,
    *,
    job_type: str = DesktopJobType.FULL_SONG_LOOP,
    input_payload: dict[str, Any] | None = None,
    chatgpt_project_url: str = "",
    gemini_url: str = "",
) -> DesktopAutomationJob:
    if job_type not in DesktopJobType.values:
        raise ValueError(f"Unsupported job_type '{job_type}'.")
    payload = input_payload or {}
    if not isinstance(payload, dict):
        raise ValueError("input_payload must be a JSON object.")
    reject_sensitive_payload_keys(payload)
    return DesktopAutomationJob.objects.create(
        project=project,
        job_type=job_type,
        status=DesktopJobStatus.QUEUED,
        current_step="queued",
        input_payload=payload,
        chatgpt_project_url=str(chatgpt_project_url or "").strip()[:500],
        gemini_url=str(gemini_url or "").strip()[:500],
    )


def claim_next_desktop_job(agent_name: str = "windows_desktop_agent") -> DesktopAutomationJob | None:
    """Atomically claim the oldest QUEUED DesktopAutomationJob, preventing duplicate claims."""
    clean_agent = redact_sensitive_text(str(agent_name or "windows_desktop_agent")).strip()[:120]
    with transaction.atomic():
        qs = DesktopAutomationJob.objects.filter(status=DesktopJobStatus.QUEUED).order_by("created_at", "id")
        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        else:
            qs = qs.select_for_update()
        job = qs.first()
        if job is None:
            return None
        now = timezone.now()
        job.status = DesktopJobStatus.RUNNING
        job.attempt_count = int(job.attempt_count) + 1
        job.claimed_by = clean_agent
        job.heartbeat_at = now
        job.current_step = job.current_step or "claimed"
        logs = list(job.action_log or [])
        logs.append(
            {
                "timestamp": now.isoformat(),
                "step": "claimed",
                "message": f"Claimed by {clean_agent} (attempt {job.attempt_count}).",
            }
        )
        job.action_log = logs[-100:]
        job.save(
            update_fields=[
                "status",
                "attempt_count",
                "claimed_by",
                "heartbeat_at",
                "current_step",
                "action_log",
                "updated_at",
            ]
        )
        return job


def update_desktop_job_heartbeat(
    job: DesktopAutomationJob,
    *,
    current_step: str = "",
    action_entries: list[Any] | None = None,
    screenshot_paths: list[str] | None = None,
    retrieved_lyrics: str | None = None,
    retrieved_prompt: str | None = None,
    downloaded_file_path: str | None = None,
    resume_from_login: bool = False,
) -> DesktopAutomationJob:
    with transaction.atomic():
        locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
        if locked.status == DesktopJobStatus.WAITING_FOR_LOGIN and resume_from_login:
            validate_job_transition(locked, DesktopJobStatus.RUNNING)
            locked.status = DesktopJobStatus.RUNNING
        elif locked.status != DesktopJobStatus.RUNNING:
            raise ValueError(f"Cannot send heartbeat while job status is {locked.status}.")

        now = timezone.now()
        locked.heartbeat_at = now
        if current_step:
            locked.current_step = redact_sensitive_text(current_step).strip()[:120]
        if action_entries:
            logs = list(locked.action_log or [])
            logs.extend(sanitize_action_entries(action_entries))
            locked.action_log = logs[-100:]
        if screenshot_paths is not None:
            if not isinstance(screenshot_paths, list):
                raise ValueError("screenshot_paths must be a list.")
            shots = list(locked.screenshot_paths or [])
            for sp in screenshot_paths:
                shots.append(redact_sensitive_text(str(sp))[:500])
            locked.screenshot_paths = shots[-50:]
        if retrieved_lyrics is not None:
            locked.retrieved_lyrics = str(retrieved_lyrics)
        if retrieved_prompt is not None:
            locked.retrieved_prompt = str(retrieved_prompt)
        if downloaded_file_path is not None:
            locked.downloaded_file_path = str(downloaded_file_path).strip()[:500]

        locked.save()
        return locked


def pause_desktop_job_for_human(
    job: DesktopAutomationJob,
    *,
    target_status: str,
    reason: str = "",
    downloaded_file_path: str | None = None,
    retrieved_lyrics: str | None = None,
    retrieved_prompt: str | None = None,
) -> DesktopAutomationJob:
    if target_status not in (
        DesktopJobStatus.WAITING_FOR_LOGIN,
        DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
    ):
        raise ValueError("pause-for-human only supports WAITING_FOR_LOGIN or WAITING_FOR_HUMAN_FEEDBACK.")

    with transaction.atomic():
        locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
        validate_job_transition(locked, target_status)
        now = timezone.now()
        locked.status = target_status
        locked.heartbeat_at = now
        locked.current_step = "waiting_for_login" if target_status == DesktopJobStatus.WAITING_FOR_LOGIN else "waiting_for_human_feedback"
        if downloaded_file_path is not None:
            locked.downloaded_file_path = str(downloaded_file_path).strip()[:500]
        if retrieved_lyrics is not None:
            locked.retrieved_lyrics = str(retrieved_lyrics)
        if retrieved_prompt is not None:
            locked.retrieved_prompt = str(retrieved_prompt)

        logs = list(locked.action_log or [])
        logs.append(
            {
                "timestamp": now.isoformat(),
                "step": locked.current_step,
                "message": redact_sensitive_text(reason or f"Paused for human action ({target_status}).")[:500],
            }
        )
        locked.action_log = logs[-100:]
        locked.save()
        return locked


def submit_desktop_job_feedback(
    job: DesktopAutomationJob,
    *,
    action: str,
    feedback: str = "",
    uploaded_file: Any = None,
    actor: str = "",
) -> dict[str, Any]:
    norm_action = (action or "").strip().lower()
    if norm_action not in ("approve", "revise", "cancel"):
        raise ValueError("action must be one of: approve, revise, cancel.")

    if norm_action == "cancel":
        with transaction.atomic():
            locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
            validate_job_transition(locked, DesktopJobStatus.CANCELLED)
            now = timezone.now()
            locked.status = DesktopJobStatus.CANCELLED
            locked.current_step = "cancelled"
            logs = list(locked.action_log or [])
            logs.append(
                {
                    "timestamp": now.isoformat(),
                    "step": "cancelled",
                    "message": redact_sensitive_text(feedback or "Cancelled by operator.")[:500],
                }
            )
            locked.action_log = logs[-100:]
            locked.save()
            return {"job": locked, "revision_job": None, "imported_assets": []}

    if norm_action == "revise":
        clean_fb = redact_sensitive_text(str(feedback or "")).strip()
        if not clean_fb:
            raise ValueError("Revision feedback text is required when action='revise'.")
        with transaction.atomic():
            locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
            validate_job_transition(locked, DesktopJobStatus.COMPLETED)
            now = timezone.now()
            locked.status = DesktopJobStatus.COMPLETED
            locked.current_step = "revision_requested"
            logs = list(locked.action_log or [])
            logs.append(
                {
                    "timestamp": now.isoformat(),
                    "step": "revision_requested",
                    "message": f"Operator requested revision: {clean_fb[:300]}",
                }
            )
            locked.action_log = logs[-100:]
            locked.save()

            rev_job = DesktopAutomationJob.objects.create(
                project=locked.project,
                job_type=DesktopJobType.CHATGPT_REVISION,
                status=DesktopJobStatus.QUEUED,
                current_step="queued_revision",
                input_payload={
                    "parent_job_id": locked.pk,
                    "feedback": clean_fb,
                    "previous_prompt": locked.retrieved_prompt,
                },
                chatgpt_project_url=locked.chatgpt_project_url,
                gemini_url=locked.gemini_url,
                retrieved_lyrics=locked.retrieved_lyrics,
            )
            return {"job": locked, "revision_job": rev_job, "imported_assets": []}

    # action == "approve"
    with transaction.atomic():
        locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
        if locked.status not in (
            DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            DesktopJobStatus.RUNNING,
        ):
            raise ValueError(f"Cannot approve track when job status is {locked.status}.")

        imported_records: list[dict[str, Any]] = []
        if locked.retrieved_lyrics.strip():
            lyr_rec = import_gemini_asset(
                locked.project,
                asset_type="lyrics",
                text_content=locked.retrieved_lyrics,
                notes=f"Imported via DesktopAutomationJob #{locked.pk}",
                actor=actor,
            )
            imported_records.append(lyr_rec)

        if uploaded_file is not None:
            file_obj = uploaded_file
        else:
            safe_path = validate_safe_audio_download_path(locked.downloaded_file_path)
            file_obj = SimpleUploadedFile(safe_path.name, safe_path.read_bytes(), content_type="audio/mpeg")

        aud_rec = import_gemini_asset(
            locked.project,
            asset_type="audio",
            file_obj=file_obj,
            notes=f"Imported via DesktopAutomationJob #{locked.pk} (unapproved until operator audio approval)",
            actor=actor,
        )
        imported_records.append(aud_rec)

        now = timezone.now()
        locked.status = DesktopJobStatus.COMPLETED
        locked.current_step = "approved_and_imported"
        locked.imported_asset_id = str(aud_rec.get("id", ""))
        logs = list(locked.action_log or [])
        logs.append(
            {
                "timestamp": now.isoformat(),
                "step": "approved_and_imported",
                "message": f"Transferred audio asset #{aud_rec.get('object_id')} to Midnight Echo (is_approved=False).",
            }
        )
        locked.action_log = logs[-100:]
        locked.save()
        return {"job": locked, "revision_job": None, "imported_assets": imported_records}
