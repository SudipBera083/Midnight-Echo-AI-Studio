from __future__ import annotations

import logging
import math
from pathlib import Path
import shutil
import subprocess
from typing import Any, Sequence
import uuid

from django.conf import settings

from agents.video_assembly import probe_video_file
from studio.models import MotionEffect, ProductionProject, SceneVisualShot, ShotTransitionType, VideoScene
from studio.storage import ensure_media_directories, get_project_artifact_path

logger = logging.getLogger(__name__)

OUTPUT_WIDTH = 1920
OUTPUT_HEIGHT = 1080
OUTPUT_FPS = 30
SUPPORTED_MOTION_EFFECTS: tuple[str, ...] = tuple(MotionEffect.values)
SUPPORTED_TRANSITIONS: tuple[str, ...] = tuple(ShotTransitionType.values)


def compute_effective_overlap(
    transition_type: str,
    transition_duration: float,
    dur_current: float,
    dur_next: float,
) -> float:
    """Compute safe, positive xfade overlap duration between two consecutive shots."""
    norm_trans = (transition_type or "fade").strip().lower()
    if norm_trans == ShotTransitionType.CUT or transition_duration <= 0.0:
        return 0.0
    max_safe = min(float(dur_current) * 0.4, float(dur_next) * 0.4)
    return round(min(float(transition_duration), max_safe), 3)


def calculate_sequence_duration(shots: Sequence[dict[str, Any] | SceneVisualShot]) -> float:
    """Calculate predictable total duration for an ordered shot sequence accounting for xfade overlaps."""
    if not shots:
        return 0.0

    def _get(item: dict[str, Any] | SceneVisualShot, attr: str, default: Any = None) -> Any:
        return item.get(attr, default) if isinstance(item, dict) else getattr(item, attr, default)

    total = 0.0
    for idx, shot in enumerate(shots):
        dur = float(_get(shot, "duration_seconds", 0.0))
        total += dur
        if idx < len(shots) - 1:
            next_dur = float(_get(shots[idx + 1], "duration_seconds", 0.0))
            t_type = str(_get(shot, "transition_type", ShotTransitionType.FADE))
            t_dur = float(_get(shot, "transition_duration", 0.0))
            total -= compute_effective_overlap(t_type, t_dur, dur, next_dur)
    return round(max(0.0, total), 3)


def build_zoompan_filter(
    motion_effect: str,
    duration_seconds: float,
    *,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = OUTPUT_FPS,
) -> str:
    """
    Build a smooth, jitter-free FFmpeg scale+crop+zoompan filter chain for a still image.

    Upscales input to 3840x2160 before zoompan so sub-pixel motion interpolates cleanly.
    """
    norm_motion = (motion_effect or "").strip().lower()
    if norm_motion not in SUPPORTED_MOTION_EFFECTS:
        raise ValueError(
            f"Unsupported motion_effect '{motion_effect}'. Allowed: {', '.join(SUPPORTED_MOTION_EFFECTS)}."
        )
    if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
        raise ValueError("duration_seconds must be a positive finite number.")

    n_frames = max(1, int(round(duration_seconds * fps)))
    denom = max(1, n_frames - 1)
    progress = f"(on/{denom})"

    if norm_motion == MotionEffect.ZOOM_IN:
        z_expr = f"1+0.12*{progress}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif norm_motion == MotionEffect.ZOOM_OUT:
        z_expr = f"1.12-0.12*{progress}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif norm_motion == MotionEffect.PAN_LEFT:
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*(1-{progress})"
        y_expr = "ih/2-(ih/zoom/2)"
    elif norm_motion == MotionEffect.PAN_RIGHT:
        z_expr = "1.10"
        x_expr = f"(iw-iw/zoom)*{progress}"
        y_expr = "ih/2-(ih/zoom/2)"
    else:  # static_breathe
        z_expr = f"1.02+0.02*sin(PI*{progress})"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"

    pre_w = width * 2
    pre_h = height * 2
    return (
        f"scale={pre_w}:{pre_h}:force_original_aspect_ratio=increase,"
        f"crop={pre_w}:{pre_h},setsar=1,"
        f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
        f"d={n_frames}:s={width}x{height}:fps={fps},"
        f"format=yuv420p"
    )


def build_single_shot_cmd(
    ffmpeg_bin: str,
    image_path: str,
    output_path: str,
    *,
    motion_effect: str,
    duration_seconds: float,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = OUTPUT_FPS,
) -> list[str]:
    """Construct FFmpeg command to render one still image into a silent 1920x1080 H.264 MP4 clip."""
    n_frames = max(1, int(round(duration_seconds * fps)))
    exact_t = f"{n_frames / fps:.6f}"
    vf = build_zoompan_filter(
        motion_effect,
        duration_seconds,
        width=width,
        height=height,
        fps=fps,
    )
    return [
        ffmpeg_bin,
        "-y",
        "-loop",
        "1",
        "-i",
        image_path,
        "-vf",
        vf,
        "-t",
        exact_t,
        "-an",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-preset",
        "medium",
        "-movflags",
        "+faststart",
        output_path,
    ]


def build_xfade_combine_cmd(
    ffmpeg_bin: str,
    clip_specs: Sequence[dict[str, Any]],
    output_path: str,
    *,
    fps: int = OUTPUT_FPS,
) -> list[str]:
    """
    Construct FFmpeg command to combine 2+ pre-rendered 1920x1080 clips using xfade transitions
    (or concat when all transitions are 'cut' / 0s overlap).
    """
    if len(clip_specs) < 2:
        raise ValueError("build_xfade_combine_cmd requires at least 2 clips.")

    cmd = [ffmpeg_bin, "-y"]
    for spec in clip_specs:
        cmd.extend(["-i", str(spec["clip_path"])])

    overlaps = [
        compute_effective_overlap(
            str(clip_specs[i].get("transition_type", ShotTransitionType.FADE)),
            float(clip_specs[i].get("transition_duration", 0.0)),
            float(clip_specs[i]["duration_seconds"]),
            float(clip_specs[i + 1]["duration_seconds"]),
        )
        for i in range(len(clip_specs) - 1)
    ]

    if all(ov <= 0.0 for ov in overlaps):
        inputs = "".join(f"[{i}:v]" for i in range(len(clip_specs)))
        filter_complex = f"{inputs}concat=n={len(clip_specs)}:v=1:a=0,format=yuv420p[vout]"
    else:
        chains: list[str] = []
        running_dur = float(clip_specs[0]["duration_seconds"])
        prev_label = "[0:v]"
        for i in range(len(clip_specs) - 1):
            next_label = f"[{i + 1}:v]"
            out_label = "[vout]" if i == len(clip_specs) - 2 else f"[vx{i}]"
            ov = overlaps[i]
            t_type = str(clip_specs[i].get("transition_type", ShotTransitionType.FADE)).lower()
            xfade_name = "dissolve" if t_type == ShotTransitionType.DISSOLVE else "fade"
            if ov <= 0.0:
                # Zero-overlap cut simulated cleanly with minimal 1-frame fade or concat
                offset = round(max(0.0, running_dur), 3)
                ov_eff = round(1.0 / fps, 3)
                chains.append(
                    f"{prev_label}{next_label}xfade=transition=fade:duration={ov_eff}:offset={offset}{out_label}"
                )
                running_dur += float(clip_specs[i + 1]["duration_seconds"]) - ov_eff
            else:
                offset = round(max(0.0, running_dur - ov), 3)
                chains.append(
                    f"{prev_label}{next_label}xfade=transition={xfade_name}:duration={ov}:offset={offset}{out_label}"
                )
                running_dur += float(clip_specs[i + 1]["duration_seconds"]) - ov
            prev_label = out_label
        filter_complex = ";".join(chains)

    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-preset",
            "medium",
            "-movflags",
            "+faststart",
            output_path,
        ]
    )
    return cmd


class ImageMotionRenderer:
    """Renders ordered SceneVisualShot stills into 1920x1080 H.264 MP4 clips via FFmpeg."""

    def render_scene_shots(
        self,
        project: ProductionProject,
        scene: VideoScene,
        shots: Sequence[SceneVisualShot] | None = None,
        *,
        replace_scene_file: bool = False,
    ) -> dict[str, Any]:
        shot_list = list(shots) if shots is not None else list(scene.visual_shots.order_by("shot_number"))
        if not shot_list:
            raise ValueError(f"VideoScene #{scene.pk} has no SceneVisualShot records to render.")

        for s in shot_list:
            if not s.image_path or not Path(s.image_path).is_file():
                raise ValueError(f"Shot #{s.shot_number} image file is missing on disk: {s.image_path}")
            if s.motion_effect not in SUPPORTED_MOTION_EFFECTS:
                raise ValueError(f"Shot #{s.shot_number} has unsupported motion_effect '{s.motion_effect}'.")
            if s.transition_type not in SUPPORTED_TRANSITIONS:
                raise ValueError(f"Shot #{s.shot_number} has unsupported transition_type '{s.transition_type}'.")

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg binary not found on PATH; cannot render motion video.")

        ensure_media_directories()
        work_dir = (
            Path(settings.MEDIA_ROOT)
            / "video_scenes"
            / str(project.production_id)
            / f"motion_work_{uuid.uuid4().hex[:8]}"
        )
        work_dir.mkdir(parents=True, exist_ok=True)

        expected_duration = calculate_sequence_duration(shot_list)
        output_path = get_project_artifact_path(
            "video_scenes",
            project.production_id,
            f"scene_{scene.scene_number}_motion.mp4",
        )

        try:
            clip_specs: list[dict[str, Any]] = []
            for s in shot_list:
                shot_clip = work_dir / f"shot_{s.shot_number}.mp4"
                cmd = build_single_shot_cmd(
                    ffmpeg_bin,
                    s.image_path,
                    str(shot_clip),
                    motion_effect=s.motion_effect,
                    duration_seconds=s.duration_seconds,
                )
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"FFmpeg shot render failed on shot {s.shot_number}: {proc.stderr[-400:]}"
                    )
                clip_specs.append(
                    {
                        "clip_path": str(shot_clip),
                        "duration_seconds": float(s.duration_seconds),
                        "transition_type": s.transition_type,
                        "transition_duration": float(s.transition_duration),
                    }
                )

            if len(clip_specs) == 1:
                shutil.copy2(clip_specs[0]["clip_path"], output_path)
            else:
                combine_cmd = build_xfade_combine_cmd(ffmpeg_bin, clip_specs, str(output_path))
                combine_proc = subprocess.run(combine_cmd, capture_output=True, text=True, timeout=600)
                if combine_proc.returncode != 0:
                    raise RuntimeError(
                        f"FFmpeg xfade combine failed: {combine_proc.stderr[-400:]}"
                    )

            probed = probe_video_file(output_path)
            actual_duration = round(float(probed.get("duration_seconds") or 0.0), 3)
            frame_tol = round((1.0 / OUTPUT_FPS) + 0.02, 3)
            duration_ok = abs(actual_duration - expected_duration) <= max(frame_tol, 0.15)
            passed = bool(
                probed.get("codec") == "h264"
                and probed.get("resolution") == f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}"
                and not probed.get("audio_present")
                and duration_ok
            )

            scene_file_updated = False
            if replace_scene_file and not scene.is_approved and not (scene.scene_file_path or "").strip():
                scene.scene_file_path = str(output_path)
                scene.save(update_fields=["scene_file_path", "updated_at"])
                scene_file_updated = True

            return {
                "output_file_path": str(output_path),
                "duration_seconds": actual_duration,
                "expected_duration_seconds": expected_duration,
                "resolution": probed.get("resolution"),
                "frame_rate": probed.get("frame_rate"),
                "codec": probed.get("codec"),
                "audio_present": bool(probed.get("audio_present")),
                "shot_count": len(shot_list),
                "scene_file_updated": scene_file_updated,
                "validation": {
                    "passed": passed,
                    "duration_within_tolerance": duration_ok,
                    "metrics": probed,
                },
            }
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
