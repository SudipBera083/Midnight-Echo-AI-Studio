import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from django.conf import settings
from django.db.models import Max

from studio.models import (
    ExecutionStatus,
    PipelineState,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
)
from studio.storage import ensure_media_directories, get_project_artifact_path

from .base import AgentContext, AgentResult, BaseAgent
from .phase4 import verify_audio_prerequisite

logger = logging.getLogger(__name__)


def build_ffmpeg_normalize_cmd(
    ffmpeg_bin: str,
    input_path: str,
    output_path: str,
    width: int,
    height: int,
    fps: int = 30,
) -> list[str]:
    """Construct FFmpeg command to normalize resolution, aspect ratio, FPS, and H.264 codec."""
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}"
    )
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        input_path,
        "-an",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "medium",
        output_path,
    ]


def build_ffmpeg_mux_cmd(
    ffmpeg_bin: str,
    concat_list_path: str,
    audio_path: str,
    output_path: str,
    *,
    normalize_audio: bool = False,
    use_shortest: bool = True,
) -> list[str]:
    """Construct FFmpeg command to concatenate normalized scenes and mux approved audio."""
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        concat_list_path,
        "-i",
        audio_path,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
    ]
    if normalize_audio:
        cmd.extend(["-af", "loudnorm=I=-14.0:TP=-1.5:LRA=11.0"])
    cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    if use_shortest:
        cmd.append("-shortest")
    cmd.append(output_path)
    return cmd


class VideoAssemblyAgent(BaseAgent):
    name = "VideoAssemblyAgent"
    stage = PipelineState.VIDEO_ASSEMBLY
    provider_name = "ffmpeg"
    target_phase = 4
    description = "Assembles normalized video scenes with approved music audio via FFmpeg (16:9 and 9:16)."

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}
        storyboard_id = payload.get("storyboard_id")
        aspect_ratio = payload.get("aspect_ratio", "16:9")
        is_short = aspect_ratio == "9:16" or bool(payload.get("is_short", False))
        if is_short:
            aspect_ratio = "9:16"
        normalize_audio = bool(payload.get("normalize_audio", False))
        enforce_completeness = bool(payload.get("enforce_timeline_completeness", False))
        preview_only = bool(payload.get("preview_only", False))
        run_validation = bool(payload.get("run_validation", False))
        use_shortest = bool(payload.get("use_shortest", not enforce_completeness or preview_only))
        raw_overrides = payload.get("scene_path_overrides") or {}
        manifest_path = payload.get("assembly_manifest_path")
        if manifest_path and Path(manifest_path).is_file():
            manifest_data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
            for item in manifest_data.get("scenes", []):
                if "scene_number" in item and "file_path" in item:
                    raw_overrides[int(item["scene_number"])] = str(item["file_path"])
        scene_path_overrides: dict[int, str] = {int(k): str(v) for k, v in raw_overrides.items()}
        target_fps = int(payload.get("target_fps") or 30)
        target_res = payload.get("target_resolution")

        storyboard = (
            project.storyboards.filter(pk=storyboard_id).first()
            if storyboard_id
            else project.storyboards.first()
        )
        if not storyboard:
            return AgentResult(success=False, error_message="No VideoStoryboard found for assembly.")

        mg, err = verify_audio_prerequisite(project, storyboard.music_generation)
        if not mg:
            return AgentResult(success=False, error_message=err)
        if not mg.audio_file_path or not Path(mg.audio_file_path).exists():
            return AgentResult(success=False, error_message="Approved music audio file is missing on disk.")

        scenes = list(storyboard.scenes.order_by("scene_number"))
        if not scenes:
            return AgentResult(success=False, error_message="Storyboard has no scenes to assemble.")

        def _scene_path(sc: VideoScene) -> str:
            return scene_path_overrides.get(sc.scene_number, sc.scene_file_path or "")

        missing = [s.scene_number for s in scenes if not _scene_path(s) or not Path(_scene_path(s)).exists()]
        if missing:
            return AgentResult(
                success=False,
                error_message=f"Missing generated video files for scenes: {missing}.",
            )

        timeline_summary = None
        if enforce_completeness and not preview_only:
            from agents.timeline_planner import plan_storyboard_timeline

            timeline_summary = plan_storyboard_timeline(
                storyboard, probe_files=True, scene_path_overrides=scene_path_overrides or None
            )
            if not timeline_summary["assembly_ready"]:
                return AgentResult(
                    success=False,
                    output_payload={"timeline": timeline_summary},
                    error_message=(
                        f"Storyboard timeline is incomplete for final assembly "
                        f"(registered={timeline_summary['registered_video_duration_seconds']}s, "
                        f"audio={timeline_summary['target_audio_duration_seconds']}s, "
                        f"missing={timeline_summary['missing_duration_seconds']}s)."
                    ),
                )

        max_ver = project.video_generations.aggregate(m=Max("version_number"))["m"] or 0
        next_ver = max_ver + 1
        video_gen = VideoGeneration.objects.create(
            project=project,
            storyboard=storyboard,
            music_generation=mg,
            version_number=next_ver,
            aspect_ratio=aspect_ratio,
            is_short=is_short,
            status=ExecutionStatus.RUNNING,
        )

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            msg = "ffmpeg binary not found on PATH; cannot assemble video."
            video_gen.status = ExecutionStatus.FAILED
            video_gen.error_message = msg
            video_gen.save(update_fields=["status", "error_message", "updated_at"])
            return AgentResult(
                success=False,
                output_payload={"video_generation_id": video_gen.pk},
                error_message=msg,
                logs=msg,
            )

        if target_res and len(target_res) == 2:
            width, height = int(target_res[0]), int(target_res[1])
        else:
            width, height = (1080, 1920) if aspect_ratio == "9:16" else (1920, 1080)
        ensure_media_directories()
        work_dir = (
            Path(settings.MEDIA_ROOT)
            / "final_videos"
            / str(project.production_id)
            / f"work_v{next_ver}"
        )
        work_dir.mkdir(parents=True, exist_ok=True)

        normalized_paths: list[Path] = []
        try:
            for scene in scenes:
                norm_out = work_dir / f"norm_scene_{scene.scene_number}.mp4"
                cmd = build_ffmpeg_normalize_cmd(
                    ffmpeg_bin, _scene_path(scene), str(norm_out), width=width, height=height, fps=target_fps
                )
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if proc.returncode != 0:
                    raise RuntimeError(f"FFmpeg normalize failed on scene {scene.scene_number}: {proc.stderr[-300:]}")
                normalized_paths.append(norm_out)

            concat_file = work_dir / "concat.txt"
            concat_file.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in normalized_paths),
                encoding="utf-8",
            )

            tag = "short_9x16" if is_short else "master_16x9"
            output_path = get_project_artifact_path(
                "final_videos", project.production_id, f"{tag}.mp4", version=next_ver
            )
            mux_cmd = build_ffmpeg_mux_cmd(
                ffmpeg_bin,
                str(concat_file),
                mg.audio_file_path,
                str(output_path),
                normalize_audio=normalize_audio,
                use_shortest=use_shortest,
            )
            mux_proc = subprocess.run(mux_cmd, capture_output=True, text=True, timeout=600)
            if mux_proc.returncode != 0:
                raise RuntimeError(f"FFmpeg audio/video mux failed: {mux_proc.stderr[-300:]}")

            video_gen.output_file_path = str(output_path)
            video_gen.status = ExecutionStatus.COMPLETED
            video_gen.save(update_fields=["output_file_path", "status", "updated_at"])

            validation_output = None
            if run_validation:
                val_res = VideoValidationAgent().execute_with_tracking(
                    AgentContext(
                        project=project,
                        stage=PipelineState.VIDEO_VALIDATION,
                        input_payload={
                            "video_generation_id": video_gen.pk,
                            "allow_audio_mismatch": preview_only,
                            "preview_only": preview_only,
                        },
                    )
                )
                validation_output = val_res.output_payload

            return AgentResult(
                success=True,
                output_payload={
                    "video_generation_id": video_gen.pk,
                    "version_number": next_ver,
                    "aspect_ratio": aspect_ratio,
                    "output_file_path": str(output_path),
                    "normalize_audio": normalize_audio,
                    "preview_only": preview_only,
                    "validation": validation_output,
                    "timeline": timeline_summary,
                },
                generated_files=[str(output_path)],
                logs=f"Assembled VideoGeneration v{next_ver} ({aspect_ratio}).",
            )
        except Exception as exc:
            err_msg = str(exc)
            video_gen.status = ExecutionStatus.FAILED
            video_gen.error_message = err_msg
            video_gen.save(update_fields=["status", "error_message", "updated_at"])
            return AgentResult(
                success=False,
                output_payload={"video_generation_id": video_gen.pk},
                error_message=err_msg,
                logs=f"VideoAssemblyAgent failed: {err_msg}",
            )


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        return round(float(num) / float(den), 3) if float(den) != 0 else 0.0
    return float(rate_str)


def probe_video_file(file_path: Path) -> dict[str, Any]:
    """Run ffprobe + optional ffmpeg blackdetect/freezedetect on a video file."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        raise RuntimeError("ffprobe binary not found on PATH; video stream integrity cannot be verified.")

    proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise ValueError(f"ffprobe failed to decode video: {proc.stderr.strip()}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not video_streams:
        raise ValueError("No video stream found in container.")

    v0 = video_streams[0]
    width = int(v0.get("width", 0))
    height = int(v0.get("height", 0))
    duration = float(data.get("format", {}).get("duration") or v0.get("duration") or 0.0)
    video_duration = float(v0.get("duration") or duration or 0.0)
    audio_duration = (
        float(audio_streams[0].get("duration") or duration or 0.0)
        if audio_streams
        else 0.0
    )
    fps = _parse_fps(str(v0.get("r_frame_rate", "0/1")))

    black_detected = False
    frozen_detected = False
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        det = subprocess.run(
            [
                ffmpeg_bin,
                "-i",
                str(file_path),
                "-vf",
                "blackdetect=d=1.5:pix_th=0.1,freezedetect=n=-60dB:d=2.0",
                "-an",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        stderr = det.stderr or ""
        black_detected = bool(re.search(r"black_start:", stderr))
        frozen_detected = bool(re.search(r"freeze_start:", stderr))

    return {
        "codec": v0.get("codec_name", ""),
        "container": data.get("format", {}).get("format_name", ""),
        "resolution": f"{width}x{height}",
        "width": width,
        "height": height,
        "frame_rate": fps,
        "duration_seconds": round(duration, 3),
        "video_duration_seconds": round(video_duration, 3),
        "audio_duration_seconds": round(audio_duration, 3) if audio_streams else None,
        "audio_video_diff_seconds": round(video_duration - audio_duration, 3) if audio_streams else None,
        "audio_present": len(audio_streams) > 0,
        "black_frames_detected": black_detected,
        "frozen_frames_detected": frozen_detected,
    }


class VideoValidationAgent(BaseAgent):
    name = "VideoValidationAgent"
    stage = PipelineState.VIDEO_VALIDATION
    provider_name = "ffprobe"
    target_phase = 4
    description = "Validates video resolution, FPS, audio sync, black frames, and frozen frames."

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}
        vg_id = payload.get("video_generation_id")
        scene_id = payload.get("scene_id")

        if scene_id and not vg_id:
            scene = VideoScene.objects.filter(pk=scene_id, storyboard__project=project).first()
            if not scene or not scene.scene_file_path:
                return AgentResult(success=False, error_message="VideoScene file not found.")
            try:
                metrics = probe_video_file(Path(scene.scene_file_path))
                return AgentResult(
                    success=True,
                    output_payload={"scene_id": scene.pk, "passed": True, "metrics": metrics},
                    logs=f"Scene #{scene.scene_number} validated ({metrics['resolution']}).",
                )
            except Exception as exc:
                return AgentResult(
                    success=False,
                    output_payload={"scene_id": scene.pk, "passed": False},
                    error_message=str(exc),
                )

        video_gen = (
            project.video_generations.filter(pk=vg_id).first()
            if vg_id
            else project.video_generations.filter(status=ExecutionStatus.COMPLETED).first()
        )
        if not video_gen:
            return AgentResult(success=False, error_message="No VideoGeneration found to validate.")

        critical_errors: list[str] = []
        warnings: list[str] = []
        metrics: dict[str, Any] = {}
        allow_audio_mismatch = bool(payload.get("allow_audio_mismatch") or payload.get("preview_only"))
        tolerance_seconds = float(payload.get("audio_sync_tolerance_seconds", 0.5))

        video_path = Path(video_gen.output_file_path) if video_gen.output_file_path else None
        if not video_path or not video_path.exists() or video_path.stat().st_size == 0:
            critical_errors.append("Final video file is missing or empty.")
        else:
            try:
                metrics = probe_video_file(video_path)
                if not metrics.get("audio_present"):
                    critical_errors.append("Final video is missing synchronized audio stream.")
                if metrics.get("duration_seconds", 0.0) <= 0.5:
                    critical_errors.append("Final video duration is invalid (<= 0.5s).")
                if metrics.get("audio_present"):
                    v_dur = float(metrics.get("video_duration_seconds") or metrics.get("duration_seconds") or 0.0)
                    a_dur = metrics.get("audio_duration_seconds")
                    if a_dur is not None and float(a_dur) > 0:
                        a_dur_f = float(a_dur)
                        diff = round(v_dur - a_dur_f, 3)
                        if diff > tolerance_seconds:
                            msg = (
                                f"Unintended silent ending: video duration ({v_dur}s) exceeds "
                                f"audio stream duration ({a_dur_f}s) by {diff}s."
                            )
                            if allow_audio_mismatch:
                                warnings.append(f"{msg} (Allowed via preview/override.)")
                            else:
                                critical_errors.append(msg)
                        elif -diff > tolerance_seconds:
                            msg = (
                                f"Audio coverage mismatch: audio stream duration ({a_dur_f}s) exceeds "
                                f"video duration ({v_dur}s) by {round(-diff, 3)}s."
                            )
                            if allow_audio_mismatch:
                                warnings.append(f"{msg} (Allowed via preview/override.)")
                            else:
                                critical_errors.append(msg)

                        mg = getattr(video_gen, "music_generation", None)
                        if mg is not None:
                            av = mg.validations.filter(passed=True).order_by("-created_at", "-id").first()
                            expected_a_dur = (
                                float(av.duration_seconds)
                                if av and getattr(av, "duration_seconds", None)
                                else float(getattr(mg, "duration_seconds", 0.0) or 0.0)
                            )
                            if expected_a_dur > 0 and (expected_a_dur - a_dur_f) > tolerance_seconds:
                                msg = (
                                    f"Final audio stream ({a_dur_f}s) does not cover full "
                                    f"approved audio ({round(expected_a_dur, 3)}s)."
                                )
                                if allow_audio_mismatch:
                                    warnings.append(f"{msg} (Allowed via preview/override.)")
                                else:
                                    critical_errors.append(msg)
                if metrics.get("black_frames_detected"):
                    warnings.append("Extended black frames detected in video.")
                if metrics.get("frozen_frames_detected"):
                    warnings.append("Frozen frames detected in video.")
            except Exception as exc:
                critical_errors.append(str(exc))

        file_integrity_ok = len(critical_errors) == 0
        score = 100.0 if file_integrity_ok else 0.0
        if file_integrity_ok:
            if warnings:
                score -= 10.0 * len(warnings)
            score = max(0.0, round(score, 2))

        passed = file_integrity_ok and score >= 75.0
        report_path = get_project_artifact_path(
            "validation_reports", project.production_id, f"video_validation_v{video_gen.version_number}.json"
        )
        report_path.write_text(
            json.dumps(
                {
                    "video_generation_id": video_gen.pk,
                    "passed": passed,
                    "overall_score": score,
                    "critical_errors": critical_errors,
                    "warnings": warnings,
                    "metrics": metrics,
                    "note": "Technical validation only; artistic quality requires human review.",
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        validation = VideoValidation.objects.create(
            video_generation=video_gen,
            file_integrity_ok=file_integrity_ok,
            resolution=str(metrics.get("resolution", "")),
            frame_rate=float(metrics.get("frame_rate", 0.0)),
            duration_seconds=float(metrics.get("duration_seconds", 0.0)),
            audio_present=bool(metrics.get("audio_present", False)),
            audio_synced=bool(metrics.get("audio_present", False) and file_integrity_ok),
            black_frames_detected=bool(metrics.get("black_frames_detected", False)),
            frozen_frames_detected=bool(metrics.get("frozen_frames_detected", False)),
            overall_score=score,
            passed=passed,
            warnings=warnings,
            critical_errors=critical_errors,
            metrics=metrics,
            report_file_path=str(report_path),
        )

        return AgentResult(
            success=True,
            output_payload={
                "validation_id": validation.pk,
                "video_generation_id": video_gen.pk,
                "passed": passed,
                "overall_score": score,
                "critical_errors": critical_errors,
                "warnings": warnings,
                "metrics": metrics,
            },
            validation_score=score,
            generated_files=[str(report_path)],
            logs=f"VideoValidation #{validation.pk}: score={score}, passed={passed}.",
        )
