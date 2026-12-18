from __future__ import annotations

import json
import mimetypes
from pathlib import Path
import re
import shutil
import struct
import subprocess
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.http import FileResponse, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from studio.models import (
    ExecutionStatus,
    MusicGeneration,
    ProductionProject,
    YouTubeReleasePackage,
)
from studio.permissions import IsProjectOwnerOrOperator, is_operator_user

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

VIDEO_VARIANT_PATTERNS: list[tuple[str, str, str]] = [
    ("v4", "V4 Clean Master", "*_final_v4.mp4"),
    ("v3", "V3 Clean Master", "*_final_v3.mp4"),
    ("v2", "V2 Master", "*_final_v2.mp4"),
    ("final", "Final Master", "*_final.mp4"),
]


def _check_project_access(request, project: ProductionProject) -> Response | None:
    perm = IsProjectOwnerOrOperator()
    if not perm.has_object_permission(request, None, project):
        return Response(
            {"detail": "Permission denied for this project."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _safe_media_path(raw_path: str) -> Path | None:
    if not raw_path or "\x00" in raw_path:
        return None
    media_root = Path(settings.MEDIA_ROOT).resolve()
    try:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            # Handle relative paths stored with or without leading 'media/'
            cleaned = raw_path.lstrip("/")
            if cleaned.startswith("media/"):
                cleaned = cleaned[len("media/") :]
            candidate = media_root / cleaned
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_relative_to(media_root) or not resolved.is_file():
        return None
    return resolved


def _file_iterator(path: Path, start: int, length: int, chunk_size: int = 65536):
    remaining = length
    with open(path, "rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _serve_ranged_file(
    request,
    path: Path,
    content_type: str,
    *,
    download: bool = False,
):
    file_size = path.stat().st_size
    disposition = "attachment" if download else "inline"

    # Use Nginx X-Accel-Redirect when enabled and no explicit Range header needs Python slicing
    use_x_accel = getattr(settings, "USE_X_ACCEL_REDIRECT", False)
    if use_x_accel:
        media_root = Path(settings.MEDIA_ROOT).resolve()
        rel_path = path.relative_to(media_root).as_posix()
        prefix = getattr(settings, "X_ACCEL_MEDIA_PREFIX", "/_internal_media/").rstrip("/")
        resp = HttpResponse(content_type=content_type)
        resp["X-Accel-Redirect"] = f"{prefix}/{rel_path}"
        resp["Content-Disposition"] = f'{disposition}; filename="{path.name}"'
        resp["Accept-Ranges"] = "bytes"
        return resp

    range_header = request.META.get("HTTP_RANGE", "").strip()
    if range_header:
        match = RANGE_RE.match(range_header)
        if not match:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{file_size}"
            return resp
        start_str, end_str = match.groups()
        if not start_str and not end_str:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{file_size}"
            return resp
        if start_str:
            start = int(start_str)
            end = int(end_str) if end_str else file_size - 1
        else:
            suffix_len = int(end_str)
            start = max(0, file_size - suffix_len)
            end = file_size - 1

        if start >= file_size or end < start:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{file_size}"
            return resp

        end = min(end, file_size - 1)
        length = end - start + 1
        resp = StreamingHttpResponse(
            _file_iterator(path, start, length),
            status=206,
            content_type=content_type,
        )
        resp["Content-Length"] = str(length)
        resp["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        resp["Accept-Ranges"] = "bytes"
        resp["Content-Disposition"] = f'{disposition}; filename="{path.name}"'
        return resp

    resp = FileResponse(open(path, "rb"), content_type=content_type)
    resp["Content-Length"] = str(file_size)
    resp["Accept-Ranges"] = "bytes"
    resp["Content-Disposition"] = f'{disposition}; filename="{path.name}"'
    return resp


def _probe_video(path: Path) -> dict[str, Any]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin or not path.is_file():
        return {"duration_seconds": 0.0, "resolution": "", "video_codec": "", "audio_codec": "", "fps": ""}
    try:
        raw = subprocess.check_output(
            [ffprobe_bin, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            text=True,
            timeout=10,
        )
        data = json.loads(raw or "{}")
        streams = data.get("streams", [])
        vs = next((s for s in streams if s.get("codec_type") == "video"), {})
        aus = next((s for s in streams if s.get("codec_type") == "audio"), {})
        fps_raw = vs.get("r_frame_rate", "")
        fps_val = fps_raw
        if "/" in fps_raw:
            num, den = fps_raw.split("/", 1)
            if den and float(den) != 0:
                fps_val = f"{round(float(num) / float(den), 2):g}"
        return {
            "duration_seconds": round(float(data.get("format", {}).get("duration") or 0.0), 3),
            "resolution": f"{vs.get('width', 0)}x{vs.get('height', 0)}",
            "video_codec": vs.get("codec_name", ""),
            "audio_codec": aus.get("codec_name", ""),
            "fps": fps_val,
        }
    except Exception:
        return {"duration_seconds": 0.0, "resolution": "", "video_codec": "", "audio_codec": "", "fps": ""}


def _resolve_project_video_masters(project: ProductionProject) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    assembly_dir = Path(settings.MEDIA_ROOT) / "projects" / str(project.pk) / "assembly"
    active_assigned = False
    if assembly_dir.is_dir():
        for variant, label, pattern in VIDEO_VARIANT_PATTERNS:
            matches = sorted(assembly_dir.glob(pattern))
            if matches and matches[0].is_file() and matches[0].stat().st_size > 0:
                p = matches[0]
                is_active = not active_assigned
                active_assigned = True
                probe = _probe_video(p)
                items.append(
                    {
                        "variant": variant,
                        "label": label,
                        "version_label": variant.upper(),
                        "file_size_bytes": p.stat().st_size,
                        "duration_seconds": probe["duration_seconds"],
                        "resolution": probe["resolution"],
                        "video_codec": probe["video_codec"],
                        "audio_codec": probe["audio_codec"],
                        "fps": probe["fps"],
                        "is_active": is_active,
                        "file_available": True,
                        "stream_url": f"/api/v1/media/video/{project.pk}/{variant}/stream/",
                        "download_url": f"/api/v1/media/video/{project.pk}/{variant}/stream/?download=1",
                    }
                )

    for vg in project.video_generations.filter(status=ExecutionStatus.COMPLETED).order_by("-version_number", "-id"):
        safe_p = _safe_media_path(vg.output_file_path)
        if not safe_p:
            continue
        val = vg.validations.order_by("-created_at", "-id").first()
        items.append(
            {
                "variant": f"gen-{vg.pk}",
                "label": f"VideoGeneration v{vg.version_number}",
                "version_label": f"v{vg.version_number}",
                "file_size_bytes": safe_p.stat().st_size,
                "duration_seconds": vg.duration_seconds or 0.0,
                "resolution": vg.resolution or "",
                "video_codec": "h264",
                "audio_codec": "aac",
                "fps": str(vg.fps or ""),
                "is_active": (not active_assigned and vg.is_approved),
                "is_approved": vg.is_approved,
                "validation_status": "PASSED" if (val and val.passed) else "PENDING",
                "file_available": True,
                "stream_url": f"/api/v1/media/video/{project.pk}/gen-{vg.pk}/stream/",
                "download_url": f"/api/v1/media/video/{project.pk}/gen-{vg.pk}/stream/?download=1",
                "created_at": vg.created_at.isoformat(),
            }
        )
    return items


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def stream_audio_generation(request, generation_id: int):
    mg = get_object_or_404(MusicGeneration.objects.select_related("project"), pk=generation_id)
    denied = _check_project_access(request, mg.project)
    if denied:
        return denied

    safe_path = _safe_media_path(mg.audio_file_path)
    if not safe_path:
        return Response({"detail": "Audio file not found or inaccessible."}, status=status.HTTP_404_NOT_FOUND)

    mime_type, _ = mimetypes.guess_type(str(safe_path))
    download = request.query_params.get("download") == "1"
    return _serve_ranged_file(request, safe_path, mime_type or "audio/mpeg", download=download)


def _compute_waveform_peaks(path: Path, bins: int = 120) -> list[float]:
    """Compute normalized RMS peaks from actual audio using ffmpeg PCM decode (read-only)."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        try:
            raw = subprocess.check_output(
                [
                    ffmpeg_bin,
                    "-v",
                    "error",
                    "-i",
                    str(path),
                    "-ac",
                    "1",
                    "-ar",
                    "4000",
                    "-f",
                    "s16le",
                    "-",
                ],
                timeout=20,
            )
            sample_count = len(raw) // 2
            if sample_count >= bins:
                samples = struct.unpack(f"<{sample_count}h", raw[: sample_count * 2])
                step = max(1, sample_count // bins)
                peaks: list[float] = []
                for i in range(bins):
                    chunk = samples[i * step : (i + 1) * step]
                    if not chunk:
                        peaks.append(0.05)
                        continue
                    peak = max(abs(s) for s in chunk) / 32768.0
                    peaks.append(round(max(0.05, min(1.0, peak)), 3))
                max_p = max(peaks) or 1.0
                return [round(max(0.08, p / max_p), 3) for p in peaks]
        except Exception:
            pass

    # Deterministic fallback from actual file bytes when ffmpeg is unavailable
    data = path.read_bytes()
    if not data:
        return [0.1] * bins
    step = max(1, len(data) // bins)
    peaks = []
    for i in range(bins):
        seg = data[i * step : (i + 1) * step]
        val = (max(seg) / 255.0) if seg else 0.1
        peaks.append(round(max(0.08, min(1.0, val)), 3))
    return peaks


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def stream_audio_waveform(request, generation_id: int):
    """Return cached normalized waveform peaks for an authorized MusicGeneration."""
    mg = get_object_or_404(MusicGeneration.objects.select_related("project"), pk=generation_id)
    denied = _check_project_access(request, mg.project)
    if denied:
        return denied

    safe_path = _safe_media_path(mg.audio_file_path)
    if not safe_path:
        return Response({"detail": "Audio file not found or inaccessible."}, status=status.HTTP_404_NOT_FOUND)

    st = safe_path.stat()
    cache_key = f"e750:waveform:{mg.pk}:{st.st_size}:{int(st.st_mtime)}"
    cached = cache.get(cache_key)
    if cached is not None:
        return Response({**cached, "cached": True})

    peaks = _compute_waveform_peaks(safe_path, bins=120)
    payload = {
        "generation_id": mg.pk,
        "duration_seconds": mg.duration_seconds or 0.0,
        "bins": len(peaks),
        "peaks": peaks,
    }
    cache.set(cache_key, payload, timeout=86400)
    return Response({**payload, "cached": False})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def stream_project_video(request, project_id: int, variant: str):
    project = get_object_or_404(ProductionProject, pk=project_id)
    denied = _check_project_access(request, project)
    if denied:
        return denied

    safe_path: Path | None = None
    variant_clean = str(variant).strip().lower()

    for var_key, _label, pattern in VIDEO_VARIANT_PATTERNS:
        if variant_clean == var_key:
            assembly_dir = Path(settings.MEDIA_ROOT) / "projects" / str(project.pk) / "assembly"
            if assembly_dir.is_dir():
                matches = sorted(assembly_dir.glob(pattern))
                if matches:
                    safe_path = _safe_media_path(str(matches[0]))
            break

    if safe_path is None and variant_clean.startswith("gen-"):
        try:
            vg_id = int(variant_clean[4:])
        except ValueError:
            return Response({"detail": "Invalid video variant."}, status=status.HTTP_400_BAD_REQUEST)
        vg = get_object_or_404(project.video_generations, pk=vg_id)
        safe_path = _safe_media_path(vg.output_file_path)

    if not safe_path:
        return Response({"detail": "Video master not found or inaccessible."}, status=status.HTTP_404_NOT_FOUND)

    mime_type, _ = mimetypes.guess_type(str(safe_path))
    download = request.query_params.get("download") == "1"
    return _serve_ranged_file(request, safe_path, mime_type or "video/mp4", download=download)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def media_library_list(request):
    """Return all authorized audio & video media assets with safe stream URLs (never raw paths)."""
    qs = ProductionProject.objects.all().order_by("-updated_at")
    if not is_operator_user(request.user):
        qs = qs.filter(owner=request.user)

    project_id_filter = request.query_params.get("project_id")
    if project_id_filter:
        qs = qs.filter(pk=project_id_filter)
    search = (request.query_params.get("search") or "").strip()
    if search:
        qs = qs.filter(title__icontains=search)

    asset_type_filter = (request.query_params.get("asset_type") or "").strip().lower()
    approved_only = request.query_params.get("approved_only") == "1"
    version_filter = (request.query_params.get("version") or "").strip().lower()

    items: list[dict[str, Any]] = []
    for proj in qs[:50]:
        if asset_type_filter in ("", "audio"):
            for mg in proj.music_generations.order_by("-version_number", "-id"):
                safe_p = _safe_media_path(mg.audio_file_path)
                val = mg.validations.order_by("-created_at", "-id").first()
                if approved_only and not mg.is_approved:
                    continue
                vlabel = f"v{mg.version_number}"
                if version_filter and version_filter not in vlabel.lower():
                    continue
                track_title = safe_p.stem if safe_p else f"MusicGeneration #{mg.pk}"
                items.append(
                    {
                        "asset_key": f"audio:{mg.pk}",
                        "id": mg.pk,
                        "project_id": proj.pk,
                        "project_title": proj.title,
                        "asset_type": "audio",
                        "title": track_title,
                        "version_label": vlabel,
                        "version_number": mg.version_number,
                        "duration_seconds": mg.duration_seconds or 0.0,
                        "file_size_bytes": safe_p.stat().st_size if safe_p else 0,
                        "created_at": mg.created_at.isoformat(),
                        "validation_status": "PASSED" if (val and val.passed) else ("FAILED" if val else "PENDING"),
                        "validation_score": val.overall_score if val else None,
                        "is_approved": mg.is_approved,
                        "is_selected": mg.is_approved,
                        "file_available": bool(safe_p),
                        "stream_url": f"/api/v1/media/audio/{mg.pk}/stream/",
                        "download_url": f"/api/v1/media/audio/{mg.pk}/stream/?download=1",
                    }
                )

        if asset_type_filter in ("", "video"):
            for vm in _resolve_project_video_masters(proj):
                is_appr = bool(vm.get("is_approved", vm.get("is_active")))
                if approved_only and not is_appr:
                    continue
                if version_filter and version_filter not in vm["version_label"].lower():
                    continue
                items.append(
                    {
                        "asset_key": f"video:{proj.pk}:{vm['variant']}",
                        "id": proj.pk,
                        "project_id": proj.pk,
                        "project_title": proj.title,
                        "asset_type": "video",
                        "title": vm["label"],
                        "version_label": vm["version_label"],
                        "version_number": vm["variant"],
                        "duration_seconds": vm["duration_seconds"],
                        "file_size_bytes": vm["file_size_bytes"],
                        "resolution": vm["resolution"],
                        "video_codec": vm["video_codec"],
                        "audio_codec": vm["audio_codec"],
                        "fps": vm["fps"],
                        "created_at": vm.get("created_at") or proj.updated_at.isoformat(),
                        "validation_status": vm.get("validation_status", "PASSED" if vm["file_available"] else "PENDING"),
                        "is_approved": is_appr,
                        "is_selected": vm["is_active"],
                        "file_available": vm["file_available"],
                        "stream_url": vm["stream_url"],
                        "download_url": vm["download_url"],
                    }
                )

    return Response({"total": len(items), "items": items})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def project_workspace_detail(request, project_id: int):
    """Return expandable Creative, Music, Video, and Release workspace details for a project."""
    project = get_object_or_404(ProductionProject, pk=project_id)
    denied = _check_project_access(request, project)
    if denied:
        return denied

    research = project.research_reports.order_by("-created_at").first()
    lyrics_list = [
        {
            "id": lv.pk,
            "version_number": lv.version_number,
            "language": lv.language,
            "is_approved": lv.is_approved,
            "content": lv.content,
            "created_at": lv.created_at.isoformat(),
        }
        for lv in project.lyrics_versions.order_by("-version_number")[:10]
    ]

    music_list = []
    for mg in project.music_generations.order_by("-version_number", "-id"):
        safe_p = _safe_media_path(mg.audio_file_path)
        val = mg.validations.order_by("-created_at", "-id").first()
        music_list.append(
            {
                "id": mg.pk,
                "version_number": mg.version_number,
                "title": safe_p.stem if safe_p else f"Track v{mg.version_number}",
                "duration_seconds": mg.duration_seconds or 0.0,
                "is_approved": mg.is_approved,
                "file_size_bytes": safe_p.stat().st_size if safe_p else 0,
                "file_available": bool(safe_p),
                "validation_id": val.pk if val else None,
                "validation_passed": val.passed if val else False,
                "validation_score": val.overall_score if val else None,
                "stream_url": f"/api/v1/media/audio/{mg.pk}/stream/",
                "download_url": f"/api/v1/media/audio/{mg.pk}/stream/?download=1",
            }
        )

    sb = project.storyboards.filter(is_approved=True).first() or project.storyboards.first()
    scenes_data = []
    if sb:
        for sc in sb.scenes.order_by("scene_number"):
            ref_paths = sc.reference_image_paths if isinstance(sc.reference_image_paths, list) else []
            has_storyboard_img = bool(ref_paths and _safe_media_path(str(ref_paths[0])))
            scenes_data.append(
                {
                    "id": sc.pk,
                    "scene_number": sc.scene_number,
                    "scene_title": sc.scene_title,
                    "start_time_seconds": sc.start_time_seconds,
                    "end_time_seconds": sc.end_time_seconds,
                    "narrative_purpose": sc.narrative_purpose,
                    "emotional_intensity": sc.emotional_intensity,
                    "camera_movement": sc.camera_movement,
                    "visual_description": sc.visual_description,
                    "preview_source": "storyboard" if has_storyboard_img else "none",
                }
            )
    video_masters = _resolve_project_video_masters(project)

    rel = YouTubeReleasePackage.objects.filter(project=project).select_related("selected_thumbnail").first()
    release_summary = None
    if rel:
        from agents.release_studio import resolve_publication_evidence

        th = rel.selected_thumbnail
        evidence = resolve_publication_evidence(rel)
        release_summary = {
            "id": rel.pk,
            "status": rel.status,
            "publication_evidence": evidence,
            "version_number": rel.version_number,
            "youtube_title": rel.youtube_title,
            "description": rel.description,
            "tags": rel.tags,
            "hashtags": rel.hashtags,
            "pinned_comment": rel.pinned_comment,
            "ai_disclosure_required": rel.ai_disclosure_required,
            "ai_disclosure_confirmed": rel.ai_disclosure_confirmed,
            "ai_disclosure_text": rel.ai_disclosure_text,
            "readiness_score": rel.readiness_score,
            "missing_requirements": rel.missing_requirements,
            "approved_by": rel.approved_by,
            "approved_at": rel.approved_at.isoformat() if rel.approved_at else None,
            "published_authorized_by": rel.published_authorized_by,
            "thumbnail": (
                {
                    "id": th.pk,
                    "width": th.width,
                    "height": th.height,
                    "validation_passed": th.validation_passed,
                    "media_url": f"/api/v1/projects/{project.pk}/release/thumbnails/{th.pk}/media/",
                }
                if th
                else None
            ),
        }

    return Response(
        {
            "project_id": project.pk,
            "title": project.title,
            "creative": {
                "research_summary": research.summary if research else "",
                "creative_brief": project.creative_brief,
                "language": project.language,
                "target_genre": project.target_genre,
                "lyrics_versions": lyrics_list,
                "lyrics_approved": any(l["is_approved"] for l in lyrics_list),
            },
            "music": {
                "generations": music_list,
            },
            "video": {
                "storyboard_id": sb.pk if sb else None,
                "storyboard_approved": sb.is_approved if sb else False,
                "scene_count": len(scenes_data),
                "scenes": scenes_data,
                "masters": video_masters,
            },
            "release": release_summary,
        }
    )
