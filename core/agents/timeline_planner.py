from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import subprocess
from typing import Any, Sequence

from agents.motion_renderer import (
    SUPPORTED_TRANSITIONS,
    calculate_sequence_duration,
    compute_effective_overlap,
)
from agents.video_assembly import probe_video_file
from studio.models import MusicGeneration, ProductionProject, ShotTransitionType, VideoStoryboard


def _probe_audio_duration(file_path: Path) -> float | None:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    proc = subprocess.run(
        [ffprobe_bin, "-v", "quiet", "-print_format", "json", "-show_format", str(file_path)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout or "{}")
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    return round(dur, 6) if dur > 0 else None


def get_approved_audio_duration(
    project: ProductionProject,
    music_generation: MusicGeneration | None = None,
) -> float | None:
    """Return the exact approved audio duration in seconds without modifying the source MP3."""
    mg = music_generation or project.music_generations.filter(is_approved=True).first()
    if mg is None or not mg.is_approved:
        return None

    val = mg.validations.filter(passed=True).order_by("-created_at", "-id").first()
    if val and getattr(val, "duration_seconds", None) and float(val.duration_seconds) > 0:
        return round(float(val.duration_seconds), 6)

    if getattr(mg, "duration_seconds", None) and float(mg.duration_seconds) > 0:
        return round(float(mg.duration_seconds), 6)

    if mg.audio_file_path and Path(mg.audio_file_path).is_file():
        try:
            dur = _probe_audio_duration(Path(mg.audio_file_path))
            if dur and dur > 0:
                return dur
        except Exception:
            return None
    return None


def distribute_shot_durations(
    target_duration_seconds: float,
    shot_specs: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """
    Distribute `target_duration_seconds` across ordered visual shots while accounting
    for xfade transition overlaps so the resulting sequence duration matches the target.
    Never stretches or loops; rejects negative/invalid inputs.
    """
    if not math.isfinite(target_duration_seconds) or target_duration_seconds <= 0.0:
        raise ValueError("target_duration_seconds must be a positive finite number.")
    if not shot_specs:
        raise ValueError("At least one shot specification is required.")

    parsed: list[dict[str, Any]] = []
    for idx, spec in enumerate(shot_specs):
        weight = float(spec.get("weight", 1.0) if spec.get("weight") is not None else 1.0)
        if not math.isfinite(weight) or weight <= 0.0:
            raise ValueError(f"Shot #{idx + 1} weight must be positive.")
        t_type = str(spec.get("transition_type") or ShotTransitionType.FADE).strip().lower()
        if t_type not in SUPPORTED_TRANSITIONS:
            raise ValueError(
                f"Shot #{idx + 1} has unsupported transition_type '{t_type}'. Allowed: {', '.join(SUPPORTED_TRANSITIONS)}."
            )
        default_td = 0.0 if t_type == ShotTransitionType.CUT else 0.5
        t_dur = float(spec.get("transition_duration") if spec.get("transition_duration") is not None else default_td)
        if not math.isfinite(t_dur) or t_dur < 0.0:
            raise ValueError(f"Shot #{idx + 1} transition_duration must be non-negative.")
        parsed.append(
            {
                "shot_number": int(spec.get("shot_number") or (idx + 1)),
                "weight": weight,
                "transition_type": t_type,
                "transition_duration": 0.0 if t_type == ShotTransitionType.CUT else t_dur,
            }
        )

    total_weight = sum(s["weight"] for s in parsed)
    # Iteratively converge raw durations so total effective duration == target_duration_seconds
    raw_durs = [target_duration_seconds * (s["weight"] / total_weight) for s in parsed]
    for _ in range(8):
        overlaps = [
            compute_effective_overlap(
                parsed[i]["transition_type"],
                parsed[i]["transition_duration"],
                raw_durs[i],
                raw_durs[i + 1],
            )
            for i in range(len(parsed) - 1)
        ]
        needed_raw = target_duration_seconds + sum(overlaps)
        raw_durs = [needed_raw * (s["weight"] / total_weight) for s in parsed]

    # Round each shot duration to 3 decimals and absorb any sub-millisecond remainder on last shot
    rounded_durs = [round(d, 3) for d in raw_durs]
    if any(d <= 0.0 for d in rounded_durs):
        raise ValueError("Target duration is too short for the requested shot count and transition overlaps.")

    scheduled: list[dict[str, Any]] = []
    for i, s in enumerate(parsed):
        scheduled.append(
            {
                "shot_number": s["shot_number"],
                "duration_seconds": rounded_durs[i],
                "transition_type": s["transition_type"],
                "transition_duration": s["transition_duration"],
            }
        )

    eff_dur = calculate_sequence_duration(scheduled)
    diff = round(target_duration_seconds - eff_dur, 3)
    if abs(diff) > 0.0:
        scheduled[-1]["duration_seconds"] = round(scheduled[-1]["duration_seconds"] + diff, 3)
        if scheduled[-1]["duration_seconds"] <= 0.0:
            raise ValueError("Adjusted final shot duration must remain positive.")
        eff_dur = calculate_sequence_duration(scheduled)

    return {
        "target_duration_seconds": round(target_duration_seconds, 3),
        "effective_duration_seconds": eff_dur,
        "shot_count": len(scheduled),
        "shots": scheduled,
    }


def plan_storyboard_timeline(
    storyboard: VideoStoryboard,
    *,
    probe_files: bool = True,
    completeness_tolerance_seconds: float = 0.5,
    scene_path_overrides: dict[int, str] | None = None,
) -> dict[str, Any]:
    """
    Inspect a VideoStoryboard's ordered VideoScenes against its approved MusicGeneration.
    Never loops, stretches, duplicates footage, or shortens music.
    """
    project = storyboard.project
    mg = storyboard.music_generation
    audio_approved = bool(mg and mg.project_id == project.pk and mg.is_approved)
    audio_duration = get_approved_audio_duration(project, mg) if audio_approved else None

    scenes_qs = list(storyboard.scenes.order_by("scene_number"))
    scene_entries: list[dict[str, Any]] = []
    missing_files: list[int] = []
    invalid_durations: list[int] = []
    gaps: list[dict[str, Any]] = []
    overlaps: list[dict[str, Any]] = []

    total_video_duration = 0.0
    prev_end: float | None = None

    for sc in scenes_qs:
        planned_dur = round(max(0.0, float(sc.end_time_seconds) - float(sc.start_time_seconds)), 3)
        override_fp = (scene_path_overrides or {}).get(sc.scene_number)
        fp = (override_fp if override_fp else sc.scene_file_path or "").strip()
        file_exists = bool(fp and Path(fp).is_file())
        actual_dur: float | None = None
        probe_error = ""

        if not file_exists:
            missing_files.append(sc.scene_number)
        elif probe_files:
            try:
                probed = probe_video_file(Path(fp))
                raw_d = float(probed.get("duration_seconds") or 0.0)
                if math.isfinite(raw_d) and raw_d > 0.0:
                    actual_dur = round(raw_d, 3)
                else:
                    invalid_durations.append(sc.scene_number)
                    probe_error = "Probed video duration must be positive."
            except Exception as exc:
                invalid_durations.append(sc.scene_number)
                probe_error = str(exc)
        else:
            if planned_dur > 0.0:
                actual_dur = planned_dur
            else:
                invalid_durations.append(sc.scene_number)

        if actual_dur is not None:
            total_video_duration += actual_dur

        if prev_end is not None:
            delta = round(float(sc.start_time_seconds) - prev_end, 3)
            if delta > 0.05:
                gaps.append({"after_scene_end": prev_end, "before_scene": sc.scene_number, "gap_seconds": delta})
            elif delta < -0.05:
                overlaps.append({"scene_number": sc.scene_number, "overlap_seconds": abs(delta)})
        prev_end = float(sc.end_time_seconds)

        shots_data = [
            {
                "id": sh.pk,
                "shot_number": sh.shot_number,
                "duration_seconds": sh.duration_seconds,
                "motion_effect": sh.motion_effect,
                "transition_type": sh.transition_type,
                "transition_duration": sh.transition_duration,
                "width": sh.width,
                "height": sh.height,
                "file_size_bytes": sh.file_size_bytes,
                "is_approved": sh.is_approved,
                "media_url": f"/api/v1/projects/{project.pk}/scenes/{sc.pk}/shots/{sh.pk}/media/",
            }
            for sh in sc.visual_shots.order_by("shot_number")
        ]

        scene_entries.append(
            {
                "id": sc.pk,
                "scene_number": sc.scene_number,
                "scene_title": sc.scene_title,
                "start_time_seconds": sc.start_time_seconds,
                "end_time_seconds": sc.end_time_seconds,
                "planned_duration_seconds": planned_dur,
                "actual_duration_seconds": actual_dur,
                "file_exists": file_exists,
                "source_path": fp,
                "is_derived_override": bool(override_fp),
                "is_approved": sc.is_approved,
                "probe_error": probe_error,
                "visual_shots": shots_data,
            }
        )

    total_video_duration = round(total_video_duration, 3)
    audio_dur_rounded = round(audio_duration, 3) if audio_duration is not None else None

    if audio_dur_rounded is not None:
        missing_duration = round(max(0.0, audio_dur_rounded - total_video_duration), 3)
        excess_duration = round(max(0.0, total_video_duration - audio_dur_rounded), 3)
        is_complete = bool(
            len(scenes_qs) > 0
            and not missing_files
            and not invalid_durations
            and (total_video_duration + completeness_tolerance_seconds) >= audio_dur_rounded
        )
        expected_final_duration = audio_dur_rounded if is_complete else total_video_duration
    else:
        missing_duration = None
        excess_duration = None
        is_complete = False
        expected_final_duration = total_video_duration

    assembly_ready = bool(
        audio_approved
        and audio_dur_rounded is not None
        and is_complete
        and not gaps
    )

    return {
        "project_id": project.pk,
        "storyboard_id": storyboard.pk,
        "music_generation_id": mg.pk if mg else None,
        "audio_approved": audio_approved,
        "target_audio_duration_seconds": audio_duration,
        "registered_video_duration_seconds": total_video_duration,
        "missing_duration_seconds": missing_duration,
        "excess_duration_seconds": excess_duration,
        "expected_final_duration_seconds": expected_final_duration,
        "scene_count": len(scene_entries),
        "missing_files": missing_files,
        "invalid_durations": invalid_durations,
        "gaps": gaps,
        "overlaps": overlaps,
        "is_complete": is_complete,
        "assembly_ready": assembly_ready,
        "scenes": scene_entries,
    }
