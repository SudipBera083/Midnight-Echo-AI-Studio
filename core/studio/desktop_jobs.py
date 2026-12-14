from __future__ import annotations

from pathlib import Path
import mimetypes
from typing import Any
import wave

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.utils import timezone

from .gemini_workspace import SUPPORTED_AUDIO_EXTS, import_gemini_asset
from .models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
)
from .security import redact_sensitive_text
from .state_machine import transition_project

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
        {DesktopJobStatus.QUEUED, DesktopJobStatus.COMPLETED, DesktopJobStatus.CANCELLED}
    ),
    DesktopJobStatus.COMPLETED: frozenset(),
    DesktopJobStatus.FAILED: frozenset(),
    DesktopJobStatus.CANCELLED: frozenset(),
}


ALLOWED_FEEDBACK_TARGETS: frozenset[str] = frozenset(
    {
        "Lyrics",
        "Vocal performance",
        "Melody",
        "Arrangement",
        "Instrumentation",
        "Production quality",
        "Overall emotional impact",
    }
)

AGENT_STATUS_CACHE_KEY = "desktop_agent_status:latest"
AGENT_ONLINE_TTL_SECONDS = 30


def record_agent_status(
    *,
    agent_name: str,
    browser_connected: bool | None = None,
    current_job_id: int | None = None,
    current_step: str = "",
) -> dict[str, Any]:
    """Record latest Windows Desktop Agent heartbeat and browser connection status in cache."""
    now = timezone.now()
    existing = cache.get(AGENT_STATUS_CACHE_KEY) or {}
    clean_agent = redact_sensitive_text(str(agent_name or existing.get("agent_name") or "windows_desktop_agent")).strip()[:120]
    if browser_connected is None:
        resolved_browser = existing.get("browser_connected")
    else:
        resolved_browser = bool(browser_connected)

    payload: dict[str, Any] = {
        "agent_name": clean_agent,
        "last_heartbeat": now.isoformat(),
        "browser_connected": resolved_browser,
        "browser_status": (
            "connected"
            if resolved_browser is True
            else ("disconnected" if resolved_browser is False else "unknown")
        ),
        "current_job_id": current_job_id if current_job_id is not None else existing.get("current_job_id"),
        "current_step": redact_sensitive_text(current_step).strip()[:120] if current_step else existing.get("current_step", ""),
    }
    cache.set(AGENT_STATUS_CACHE_KEY, payload, timeout=3600)
    return payload


def get_agent_status() -> dict[str, Any]:
    """Return current Windows Desktop Agent online/offline and browser connection status."""
    cached = cache.get(AGENT_STATUS_CACHE_KEY)
    now = timezone.now()
    latest_job = DesktopAutomationJob.objects.order_by("-heartbeat_at", "-updated_at").first()

    last_hb_str = cached.get("last_heartbeat") if isinstance(cached, dict) else None
    if not last_hb_str and latest_job and latest_job.heartbeat_at:
        last_hb_str = latest_job.heartbeat_at.isoformat()

    online = False
    if last_hb_str:
        try:
            from datetime import datetime

            hb_dt = datetime.fromisoformat(last_hb_str)
            if hb_dt.tzinfo is None:
                hb_dt = timezone.make_aware(hb_dt, timezone.get_current_timezone())
            online = (now - hb_dt).total_seconds() <= AGENT_ONLINE_TTL_SECONDS
        except (TypeError, ValueError):
            online = False

    browser_connected = cached.get("browser_connected") if isinstance(cached, dict) else None
    browser_status = (
        "connected"
        if browser_connected is True
        else ("disconnected" if browser_connected is False else "unknown")
    )
    if not online and browser_connected is None:
        browser_status = "disconnected"

    return {
        "online": online,
        "agent_name": (cached.get("agent_name") if isinstance(cached, dict) else None)
        or (latest_job.claimed_by if latest_job and latest_job.claimed_by else "windows_desktop_agent"),
        "browser_connected": bool(browser_connected) if online and browser_connected is not None else False,
        "browser_status": browser_status if online else "disconnected",
        "last_heartbeat": last_hb_str,
        "current_job_id": (cached.get("current_job_id") if isinstance(cached, dict) else None)
        or (latest_job.pk if latest_job and latest_job.status in (DesktopJobStatus.RUNNING, DesktopJobStatus.WAITING_FOR_LOGIN, DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK) else None),
        "current_step": (cached.get("current_step") if isinstance(cached, dict) else "")
        or (latest_job.current_step if latest_job else ""),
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
    payload = dict(input_payload or {})
    if not isinstance(input_payload or {}, dict):
        raise ValueError("input_payload must be a JSON object.")
    reject_sensitive_payload_keys(payload)
    if job_type == DesktopJobType.FULL_SONG_LOOP:
        payload.setdefault("require_lyrics_approval", True)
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
    target_areas: list[str] | None = None,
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
        clean_targets: list[str] = []
        if isinstance(target_areas, list):
            for area in target_areas:
                area_str = str(area or "").strip()
                if area_str in ALLOWED_FEEDBACK_TARGETS and area_str not in clean_targets:
                    clean_targets.append(area_str)

        with transaction.atomic():
            locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
            validate_job_transition(locked, DesktopJobStatus.COMPLETED)

            # Prevent duplicate revision job execution for the same project/parent job
            existing_active_rev = DesktopAutomationJob.objects.filter(
                project=locked.project,
                job_type=DesktopJobType.CHATGPT_REVISION,
                status__in=[DesktopJobStatus.QUEUED, DesktopJobStatus.RUNNING],
            ).exists()
            if existing_active_rev:
                raise ValueError("A revision job is already queued or running for this project.")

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

            orig_payload = locked.input_payload if isinstance(locked.input_payload, dict) else {}
            original_prompt = str(orig_payload.get("original_prompt") or locked.retrieved_prompt or "")
            rev_number = int(orig_payload.get("revision_number") or 0) + 1

            rev_job = DesktopAutomationJob.objects.create(
                project=locked.project,
                job_type=DesktopJobType.CHATGPT_REVISION,
                status=DesktopJobStatus.QUEUED,
                current_step="queued_revision",
                input_payload={
                    "parent_job_id": locked.pk,
                    "revision_number": rev_number,
                    "feedback": clean_fb,
                    "target_areas": clean_targets,
                    "previous_prompt": locked.retrieved_prompt,
                    "original_prompt": original_prompt,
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
        if not locked.downloaded_file_path and aud_rec.get("file_path"):
            locked.downloaded_file_path = str(aud_rec["file_path"]).strip()[:500]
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


def inspect_desktop_job_audio(job: DesktopAutomationJob) -> dict[str, Any]:
    """
    Inspect the downloaded audio file for a DesktopAutomationJob without auto-approving.
    Never claims audio generation succeeded unless an actual valid audio file exists on disk.
    """
    raw_path = (job.downloaded_file_path or "").strip()
    if not raw_path:
        return {
            "exists": False,
            "valid": False,
            "filename": "",
            "size_bytes": 0,
            "mime_type": "",
            "duration_seconds": 0.0,
            "sample_rate": 0,
            "channels": 0,
            "validation_passed": False,
            "error": "No downloaded audio file recorded for this job.",
        }

    try:
        safe_path = validate_safe_audio_download_path(raw_path)
    except ValueError as exc:
        return {
            "exists": False,
            "valid": False,
            "filename": Path(raw_path).name,
            "size_bytes": 0,
            "mime_type": "",
            "duration_seconds": 0.0,
            "sample_rate": 0,
            "channels": 0,
            "validation_passed": False,
            "error": str(exc),
        }

    size_bytes = safe_path.stat().st_size
    if size_bytes <= 0:
        return {
            "exists": True,
            "valid": False,
            "filename": safe_path.name,
            "size_bytes": 0,
            "mime_type": mimetypes.guess_type(safe_path.name)[0] or "application/octet-stream",
            "duration_seconds": 0.0,
            "sample_rate": 0,
            "channels": 0,
            "validation_passed": False,
            "error": "Downloaded audio file is empty (0 bytes).",
        }

    mime_type = mimetypes.guess_type(safe_path.name)[0] or "audio/mpeg"
    duration_seconds = 0.0
    sample_rate = 0
    channels = 0
    valid_audio = False
    parse_error = ""

    if safe_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(safe_path), "rb") as wf:
                channels = wf.getnchannels()
                sample_rate = wf.getframerate()
                frames = wf.getnframes()
                duration_seconds = round(frames / float(sample_rate), 2) if sample_rate > 0 else 0.0
                valid_audio = frames > 0 and sample_rate > 0 and channels > 0
                if not valid_audio:
                    parse_error = "WAV file contains zero audio frames."
        except (wave.Error, EOFError, OSError) as exc:
            parse_error = f"Invalid WAV file: {exc}"
    else:
        # Non-WAV formats (.mp3, .flac, .ogg, .m4a, .aac)
        valid_audio = size_bytes >= 128
        if not valid_audio:
            parse_error = "Audio file is too small to be a valid audio track."

    # Check if already imported & validated via AudioValidation
    imported_mg = None
    if job.imported_asset_id:
        imported_mg = (
            MusicGeneration.objects.filter(
                project=job.project,
                generation_prompt__icontains=f"DesktopAutomationJob #{job.pk}",
            )
            .order_by("-created_at")
            .first()
        )
    latest_val = imported_mg.validations.first() if imported_mg else None
    if imported_mg and imported_mg.duration_seconds > 0 and duration_seconds == 0.0:
        duration_seconds = round(float(imported_mg.duration_seconds), 2)
    if imported_mg and imported_mg.sample_rate > 0 and sample_rate == 0:
        sample_rate = int(imported_mg.sample_rate)
    if imported_mg and imported_mg.channels > 0 and channels == 0:
        channels = int(imported_mg.channels)

    validation_passed = bool(latest_val.passed) if latest_val else valid_audio

    return {
        "exists": True,
        "valid": valid_audio,
        "filename": safe_path.name,
        "size_bytes": size_bytes,
        "mime_type": mime_type,
        "duration_seconds": duration_seconds,
        "sample_rate": sample_rate,
        "channels": channels,
        "validation_passed": validation_passed,
        "validation_score": float(latest_val.overall_score) if latest_val else None,
        "validation_warnings": list(latest_val.warnings or []) if latest_val else [],
        "validation_errors": list(latest_val.critical_errors or []) if latest_val else ([] if valid_audio else [parse_error]),
        "imported_music_generation_id": imported_mg.pk if imported_mg else None,
        "is_approved": bool(imported_mg.is_approved) if imported_mg else False,
        "error": parse_error,
    }


def explicit_approve_desktop_job_track(
    job: DesktopAutomationJob,
    *,
    actor: str = "",
    approval_notes: str = "",
    uploaded_file: Any = None,
    allow_force: bool = False,
) -> dict[str, Any]:
    """
    Explicitly approve and register the downloaded audio & lyrics from a DesktopAutomationJob.
    - Reuses import_gemini_asset via submit_desktop_job_feedback(action='approve').
    - Preserves all existing project records (never un-approves prior tracks/lyrics).
    - Prepares the project for downstream video production without starting video generation.
    """
    clean_actor = (actor or "studio_operator").strip()[:150]
    clean_notes = redact_sensitive_text(str(approval_notes or "")).strip()

    if job.status in (DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK, DesktopJobStatus.RUNNING):
        res = submit_desktop_job_feedback(
            job,
            action="approve",
            uploaded_file=uploaded_file,
            actor=clean_actor,
        )
        locked_job = res["job"]
        imported_assets = res["imported_assets"]
    elif job.status == DesktopJobStatus.COMPLETED and job.imported_asset_id:
        locked_job = job
        imported_assets = []
    else:
        raise ValueError(f"Cannot explicitly approve track when job status is {job.status}.")

    audio_rec = next((a for a in imported_assets if a.get("asset_type") == "audio"), None)
    lyrics_rec = next((a for a in imported_assets if a.get("asset_type") == "lyrics"), None)

    mg = None
    if audio_rec and audio_rec.get("object_id"):
        mg = MusicGeneration.objects.filter(pk=audio_rec["object_id"], project=locked_job.project).first()
    if mg is None:
        mg = (
            MusicGeneration.objects.filter(
                project=locked_job.project,
                generation_prompt__icontains=f"DesktopAutomationJob #{locked_job.pk}",
            )
            .order_by("-created_at")
            .first()
        )
    if mg is None:
        raise ValueError("Imported MusicGeneration record could not be located for explicit approval.")

    latest_val = mg.validations.first()
    if (not latest_val or not latest_val.passed) and not allow_force:
        raise ValueError("AudioValidation must pass before explicitly approving this track.")

    now = timezone.now()
    with transaction.atomic():
        mg.is_approved = True
        mg.is_selected = True
        mg.force_approved = bool(allow_force and not (latest_val and latest_val.passed))
        mg.approved_by = clean_actor
        mg.approved_at = now
        mg.approval_notes = clean_notes or f"Explicitly approved in Command Center (Job #{locked_job.pk})."
        mg.save(
            update_fields=[
                "is_approved",
                "is_selected",
                "force_approved",
                "approved_by",
                "approved_at",
                "approval_notes",
                "updated_at",
            ]
        )

        lv = None
        if lyrics_rec and lyrics_rec.get("object_id"):
            lv = LyricsVersion.objects.filter(pk=lyrics_rec["object_id"], project=locked_job.project).first()
        elif mg.lyrics_version_id:
            cand_lv = mg.lyrics_version
            if not (cand_lv.structured_sections or {}).get("is_placeholder"):
                lv = cand_lv

        if lv is not None:
            lv.is_approved = True
            lv.save(update_fields=["is_approved", "updated_at"])

        if locked_job.project.current_state == PipelineState.AUDIO_VALIDATION and not mg.force_approved:
            transition_project(locked_job.project, PipelineState.VIDEO_STORYBOARD)

        logs = list(locked_job.action_log or [])
        logs.append(
            {
                "timestamp": now.isoformat(),
                "step": "explicitly_approved",
                "message": f"Operator {clean_actor} explicitly approved MusicGeneration #{mg.pk}"
                + (f" and LyricsVersion #{lv.pk}" if lv else "")
                + ". Ready for downstream video production.",
            }
        )
        locked_job.action_log = logs[-100:]
        locked_job.current_step = "explicitly_approved"
        locked_job.save(update_fields=["action_log", "current_step", "updated_at"])

    return {
        "job": locked_job,
        "music_generation_id": mg.pk,
        "lyrics_version_id": lv.pk if lv else None,
        "validation_passed": bool(latest_val and latest_val.passed),
        "ready_for_video_production": True,
        "video_production_started": False,
        "imported_assets": imported_assets,
    }


def approve_desktop_job_lyrics(
    job: DesktopAutomationJob,
    *,
    actor: str = "",
    notes: str = "",
) -> DesktopAutomationJob:
    """
    Explicitly approve extracted lyrics & Gemini prompt for a FULL_SONG_LOOP job
    paused at WAITING_FOR_HUMAN_FEEDBACK, queuing it to resume at OPEN_GEMINI.
    """
    clean_actor = (actor or "studio_operator").strip()[:150]
    clean_notes = redact_sensitive_text(str(notes or "")).strip()

    with transaction.atomic():
        locked = DesktopAutomationJob.objects.select_for_update().get(pk=job.pk)
        if locked.job_type != DesktopJobType.FULL_SONG_LOOP:
            raise ValueError("Pre-Gemini lyrics approval only applies to FULL_SONG_LOOP jobs.")
        if locked.status != DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK:
            raise ValueError(f"Cannot approve lyrics when job status is {locked.status}.")

        payload = dict(locked.input_payload or {})
        if payload.get("lyrics_approved") is True:
            raise ValueError("Lyrics have already been approved for this job.")
        if not (locked.retrieved_lyrics or "").strip() or not (locked.retrieved_prompt or "").strip():
            raise ValueError("Both retrieved_lyrics and retrieved_prompt must be persisted before lyrics approval.")

        validate_job_transition(locked, DesktopJobStatus.QUEUED)
        now = timezone.now()
        payload["lyrics_approved"] = True
        payload["lyrics_approved_by"] = clean_actor
        payload["lyrics_approved_at"] = now.isoformat()
        if clean_notes:
            payload["lyrics_approval_notes"] = clean_notes[:300]

        locked.input_payload = payload
        locked.status = DesktopJobStatus.QUEUED
        locked.current_step = "lyrics_approved_queued_for_gemini"
        logs = list(locked.action_log or [])
        logs.append(
            {
                "timestamp": now.isoformat(),
                "step": "lyrics_approved",
                "message": f"Operator {clean_actor} explicitly approved lyrics; queued for Gemini music generation.",
            }
        )
        locked.action_log = logs[-100:]
        locked.save(
            update_fields=[
                "input_payload",
                "status",
                "current_step",
                "action_log",
                "updated_at",
            ]
        )
        return locked
