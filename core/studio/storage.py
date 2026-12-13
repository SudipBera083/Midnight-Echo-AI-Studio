from pathlib import Path
import uuid
from django.conf import settings
from django.http import FileResponse, HttpResponse
from rest_framework import status
from rest_framework.response import Response


MEDIA_SUBDIRECTORIES = (
    "research",
    "lyrics",
    "audio",
    "storyboards",
    "video_scenes",
    "scene_images",
    "final_videos",
    "thumbnails",
    "validation_reports",
)


def ensure_media_directories() -> dict[str, Path]:
    """Ensure all Midnight Echo media subdirectories exist and return their paths."""
    root = Path(settings.MEDIA_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for sub in MEDIA_SUBDIRECTORIES:
        target = root / sub
        target.mkdir(parents=True, exist_ok=True)
        paths[sub] = target
    return paths


def get_project_artifact_path(
    category: str,
    production_id: str | uuid.UUID,
    filename: str,
    version: int | None = None,
) -> Path:
    """
    Build a deterministic, non-overwriting path for a production artifact.

    If the target file already exists (e.g. an approved version), appends a unique suffix
    so an approved artifact is never overwritten accidentally.
    """
    if category not in MEDIA_SUBDIRECTORIES:
        raise ValueError(f"Unsupported media category: {category}")

    ensure_media_directories()
    safe_name = Path(filename).name
    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix

    project_dir = Path(settings.MEDIA_ROOT) / category / str(production_id)
    project_dir.mkdir(parents=True, exist_ok=True)

    version_tag = f"_v{version}" if version is not None else ""
    candidate = project_dir / f"{stem}{version_tag}{suffix}"
    if candidate.exists():
        unique_tag = uuid.uuid4().hex[:8]
        candidate = project_dir / f"{stem}{version_tag}_{unique_tag}{suffix}"
    return candidate


def serve_protected_media(
    *,
    category: str,
    file_path: str,
    content_type: str,
    not_found_detail: str = "Media file not accessible.",
):
    """
    Validate path safety inside MEDIA_ROOT/<category> and deliver media either via
    Nginx X-Accel-Redirect (when USE_X_ACCEL_REDIRECT=True) or Django FileResponse.
    """
    if category not in MEDIA_SUBDIRECTORIES:
        return Response({"detail": not_found_detail}, status=status.HTTP_404_NOT_FOUND)
    if not file_path or not isinstance(file_path, str) or "\x00" in file_path:
        return Response({"detail": not_found_detail}, status=status.HTTP_404_NOT_FOUND)

    media_root = Path(settings.MEDIA_ROOT).resolve()
    category_root = (media_root / category).resolve()
    try:
        target = Path(file_path).resolve()
    except (OSError, ValueError):
        return Response({"detail": not_found_detail}, status=status.HTTP_404_NOT_FOUND)

    if not target.is_relative_to(category_root) or not target.exists() or not target.is_file():
        return Response({"detail": not_found_detail}, status=status.HTTP_404_NOT_FOUND)

    if getattr(settings, "USE_X_ACCEL_REDIRECT", False):
        rel_path = target.relative_to(media_root).as_posix()
        prefix = getattr(settings, "X_ACCEL_MEDIA_PREFIX", "/_internal_media/").rstrip("/")
        response = HttpResponse(status=200, content_type=content_type)
        response["X-Accel-Redirect"] = f"{prefix}/{rel_path}"
        response["Content-Disposition"] = f'inline; filename="{target.name}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response

    response = FileResponse(open(target, "rb"), content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
