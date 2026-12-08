from pathlib import Path
import uuid
from django.conf import settings


MEDIA_SUBDIRECTORIES = (
    "research",
    "lyrics",
    "audio",
    "storyboards",
    "video_scenes",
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
