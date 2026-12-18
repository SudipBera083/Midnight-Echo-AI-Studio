from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from django.conf import settings
from django.db.models import Max
from django.utils import timezone
from PIL import Image

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from ai_providers.ollama_provider import OllamaProvider
from studio.models import (
    ExecutionStatus,
    PipelineState,
    ProductionProject,
    PublishingJob,
    ReleasePackageStatus,
    Thumbnail,
    YouTubeReleaseAuditLog,
    YouTubeReleasePackage,
    YouTubeReleaseVersion,
    YouTubeVideo,
)
from studio.storage import get_project_artifact_path

from .base import AgentContext
from .phase5 import ThumbnailValidationAgent

logger = logging.getLogger(__name__)

ASSEMBLY_MASTER_CANDIDATES = (
    ("V4 Clean Master", "*_final_v4.mp4"),
    ("V3 Clean Master", "*_final_v3.mp4"),
    ("V2 Master", "*_final_v2.mp4"),
    ("Final Master", "*_final.mp4"),
)


def _probe_video_summary(file_path: Path) -> dict[str, Any]:
    """Read-only ffprobe summary for an assembled MP4 without modifying the file."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin or not file_path.is_file():
        return {"file_exists": file_path.is_file(), "size_bytes": file_path.stat().st_size if file_path.is_file() else 0}
    try:
        raw = subprocess.check_output(
            [ffprobe_bin, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(file_path)],
            text=True,
            timeout=15,
        )
        data = json.loads(raw or "{}")
        streams = data.get("streams", [])
        vs = next((s for s in streams if s.get("codec_type") == "video"), {})
        aus = next((s for s in streams if s.get("codec_type") == "audio"), {})
        return {
            "file_exists": True,
            "size_bytes": file_path.stat().st_size,
            "duration_seconds": round(float(data.get("format", {}).get("duration") or 0.0), 6),
            "resolution": f"{vs.get('width', 0)}x{vs.get('height', 0)}",
            "video_codec": vs.get("codec_name", ""),
            "audio_codec": aus.get("codec_name", ""),
            "fps": vs.get("r_frame_rate", ""),
        }
    except Exception as exc:
        return {"file_exists": file_path.is_file(), "probe_error": str(exc)}


def resolve_project_masters(project: ProductionProject) -> dict[str, Any]:
    """Resolve approved audio, storyboard, and best validated video master non-destructively."""
    mg = project.music_generations.filter(is_approved=True).first()
    av = mg.validations.filter(passed=True).order_by("-created_at", "-id").first() if mg else None
    sb = project.storyboards.filter(is_approved=True).first() or project.storyboards.first()

    vg = (
        project.video_generations.filter(status=ExecutionStatus.COMPLETED, is_approved=True)
        .order_by("-version_number", "-id")
        .first()
        or project.video_generations.filter(status=ExecutionStatus.COMPLETED)
        .order_by("-version_number", "-id")
        .first()
    )

    video_path = ""
    video_label = ""
    video_metrics: dict[str, Any] = {}

    # Check non-destructive assembly directory first (supports V4 > V3 > V2 > Final)
    assembly_dir = Path(settings.MEDIA_ROOT) / "projects" / str(project.pk) / "assembly"
    if assembly_dir.is_dir():
        for label, pattern in ASSEMBLY_MASTER_CANDIDATES:
            matches = sorted(assembly_dir.glob(pattern))
            if matches and matches[0].is_file() and matches[0].stat().st_size > 0:
                chosen = matches[0]
                video_path = str(chosen)
                video_label = label
                video_metrics = _probe_video_summary(chosen)
                break

    if not video_path and vg and vg.output_file_path and Path(vg.output_file_path).is_file():
        chosen = Path(vg.output_file_path)
        video_path = str(chosen)
        video_label = f"VideoGeneration v{vg.version_number}"
        video_metrics = _probe_video_summary(chosen)

    return {
        "music_generation": mg,
        "audio_validation": av,
        "storyboard": sb,
        "video_generation": vg,
        "video_master_path": video_path,
        "video_master_label": video_label,
        "video_master_metrics": video_metrics,
    }


def snapshot_release(release_pkg: YouTubeReleasePackage) -> dict[str, Any]:
    """Return a serializable snapshot of the release package's creative & compliance fields."""
    return {
        "status": release_pkg.status,
        "youtube_title": release_pkg.youtube_title,
        "title_options": release_pkg.title_options,
        "description": release_pkg.description,
        "tags": release_pkg.tags,
        "hashtags": release_pkg.hashtags,
        "pinned_comment": release_pkg.pinned_comment,
        "community_post": release_pkg.community_post,
        "shorts_title": release_pkg.shorts_title,
        "shorts_description": release_pkg.shorts_description,
        "thumbnail_concepts": release_pkg.thumbnail_concepts,
        "thumbnail_prompt": release_pkg.thumbnail_prompt,
        "selected_thumbnail_id": release_pkg.selected_thumbnail_id,
        "video_master_path": release_pkg.video_master_path,
        "video_master_label": release_pkg.video_master_label,
        "ai_disclosure_required": release_pkg.ai_disclosure_required,
        "ai_disclosure_confirmed": release_pkg.ai_disclosure_confirmed,
        "ai_disclosure_text": release_pkg.ai_disclosure_text,
    }


def record_release_version(
    release_pkg: YouTubeReleasePackage,
    *,
    source: str,
    actor: str = "",
    change_note: str = "",
) -> YouTubeReleaseVersion:
    """Persist an immutable version snapshot without overwriting prior versions."""
    max_v = release_pkg.versions.aggregate(m=Max("version_number"))["m"] or 0
    next_v = max_v + 1
    release_pkg.version_number = next_v
    release_pkg.save(update_fields=["version_number", "updated_at"])
    return YouTubeReleaseVersion.objects.create(
        release_package=release_pkg,
        version_number=next_v,
        source=source,
        snapshot=snapshot_release(release_pkg),
        created_by=actor,
        change_note=change_note[:255],
    )


def log_release_audit(
    release_pkg: YouTubeReleasePackage,
    action: str,
    actor: str = "",
    details: dict[str, Any] | None = None,
) -> YouTubeReleaseAuditLog:
    return YouTubeReleaseAuditLog.objects.create(
        release_package=release_pkg,
        action=action,
        actor=actor,
        details=details or {},
    )


RELEASE_AUDIT_ACTIONS = (
    "publish_authorized",
    "upload_started",
    "upload_completed",
    "publication_verified",
    "publication_status_unknown",
)


def resolve_publication_evidence(release_pkg: YouTubeReleasePackage) -> dict[str, Any]:
    """
    Centralized publication evidence resolver.
    Never infers external publication from published_authorized_by or status alone.
    """
    from studio.models import ACTIVE_PUBLISHING_JOB_STATUSES

    yt_video = (
        YouTubeVideo.objects.filter(project_id=release_pkg.project_id)
        .order_by("-published_at", "-id")
        .first()
    )
    active_job = (
        PublishingJob.objects.filter(
            project_id=release_pkg.project_id,
            publishing_status__in=ACTIVE_PUBLISHING_JOB_STATUSES,
        )
        .order_by("-id")
        .first()
    )
    if active_job is None:
        active_job = (
            PublishingJob.objects.filter(
                project_id=release_pkg.project_id,
                status__in=[ExecutionStatus.PENDING, ExecutionStatus.RUNNING],
            )
            .order_by("-id")
            .first()
        )

    video_id = (yt_video.youtube_video_id or "").strip() if yt_video else ""
    published_at = yt_video.published_at if yt_video else None
    has_verified_video = bool(yt_video and video_id and published_at)

    if release_pkg.status == ReleasePackageStatus.PUBLISHED:
        if has_verified_video:
            effective_status = ReleasePackageStatus.PUBLISHED
            display_label = "Published Externally"
            verified_externally = True
        else:
            effective_status = ReleasePackageStatus.PUBLICATION_UNKNOWN
            display_label = "Publication Status Unknown"
            verified_externally = False
    elif release_pkg.status == ReleasePackageStatus.PUBLICATION_UNKNOWN:
        effective_status = ReleasePackageStatus.PUBLICATION_UNKNOWN
        display_label = "Publication Status Unknown"
        verified_externally = False
    elif release_pkg.status == ReleasePackageStatus.UPLOADING or active_job is not None:
        effective_status = ReleasePackageStatus.UPLOADING
        display_label = "Upload in Progress"
        verified_externally = False
    elif release_pkg.status == ReleasePackageStatus.PUBLISH_AUTHORIZED:
        effective_status = ReleasePackageStatus.PUBLISH_AUTHORIZED
        display_label = "Publish Authorized — Pending Upload"
        verified_externally = False
    elif release_pkg.status == ReleasePackageStatus.APPROVED:
        effective_status = ReleasePackageStatus.APPROVED
        display_label = "Approved"
        verified_externally = False
    elif release_pkg.status == ReleasePackageStatus.READY_FOR_REVIEW:
        effective_status = ReleasePackageStatus.READY_FOR_REVIEW
        display_label = "Ready for Review"
        verified_externally = False
    else:
        effective_status = ReleasePackageStatus.DRAFT
        display_label = "Draft"
        verified_externally = False

    return {
        "effective_status": effective_status,
        "display_label": display_label,
        "verified_externally": verified_externally,
        "youtube_video_id": video_id if has_verified_video else "",
        "youtube_url": (yt_video.youtube_url or "") if has_verified_video and yt_video else "",
        "published_at": published_at.isoformat() if has_verified_video and published_at else None,
        "publishing_job_id": active_job.pk if active_job else None,
        "publishing_job_status": active_job.publishing_status if active_job else None,
        "is_simulated": bool(active_job.is_simulated) if active_job else False,
        "authorized_by": release_pkg.published_authorized_by,
        "authorized_at": (
            release_pkg.published_authorized_at.isoformat()
            if release_pkg.published_authorized_at
            else None
        ),
    }


def compute_release_readiness(release_pkg: YouTubeReleasePackage) -> dict[str, Any]:
    """Evaluate release-readiness checklist, score (0-100), and missing requirements."""
    audio_ok = bool(
        release_pkg.music_generation
        and release_pkg.music_generation.is_approved
        and release_pkg.audio_validation
        and release_pkg.audio_validation.passed
    )
    video_ok = bool(
        release_pkg.video_master_path
        or (release_pkg.video_generation and release_pkg.video_generation.output_file_path)
    )
    title_clean = (release_pkg.youtube_title or "").strip()
    desc_clean = (release_pkg.description or "").strip()
    meta_ok = bool(1 <= len(title_clean) <= 100 and len(desc_clean) >= 50)

    tags = [str(t).strip() for t in (release_pkg.tags or []) if str(t).strip()]
    hashtags = [str(h).strip() for h in (release_pkg.hashtags or []) if str(h).strip()]
    tags_ok = bool(len(tags) >= 3 and sum(len(t) for t in tags) <= 500 and 1 <= len(hashtags) <= 15)

    engagement_ok = bool(
        (release_pkg.pinned_comment or "").strip()
        and (release_pkg.community_post or "").strip()
        and (release_pkg.shorts_title or "").strip()
    )
    thumb = release_pkg.selected_thumbnail
    thumb_ok = bool(thumb and thumb.validation_passed and thumb.width >= 1280 and thumb.height >= 720)
    disclosure_ok = bool(not release_pkg.ai_disclosure_required or release_pkg.ai_disclosure_confirmed)

    items = [
        {"key": "audio_master", "label": "Approved audio master & AudioValidation", "passed": audio_ok, "weight": 20},
        {"key": "video_master", "label": "Validated video master (16:9)", "passed": video_ok, "weight": 20},
        {"key": "title_description", "label": "YouTube title (<=100 chars) & description (>=50 chars)", "passed": meta_ok, "weight": 15},
        {"key": "tags_hashtags", "label": "Tags (>=3, <=500 chars) & hashtags (1-15)", "passed": tags_ok, "weight": 10},
        {"key": "shorts_community", "label": "Pinned comment, community teaser & Shorts metadata", "passed": engagement_ok, "weight": 10},
        {"key": "thumbnail", "label": "Selected & validated 1280x720 16:9 thumbnail", "passed": thumb_ok, "weight": 15},
        {"key": "ai_disclosure", "label": "AI-content disclosure confirmed", "passed": disclosure_ok, "weight": 10},
    ]

    score = float(sum(item["weight"] for item in items if item["passed"]))
    missing = [item["label"] for item in items if not item["passed"]]

    release_pkg.readiness_score = score
    release_pkg.checklist = items
    release_pkg.missing_requirements = missing
    release_pkg.save(update_fields=["readiness_score", "checklist", "missing_requirements", "updated_at"])
    return {"readiness_score": score, "checklist": items, "missing_requirements": missing}


def _synthesize_fallback_creative(project: ProductionProject) -> dict[str, Any]:
    """Deterministic zero-cost Creative Director fallback when external LLMs are unavailable."""
    idea = project.song_ideas.filter(is_selected=True).first() or project.song_ideas.first()
    lyrics = project.lyrics_versions.filter(is_approved=True).first() or project.lyrics_versions.first()
    sb = project.storyboards.filter(is_approved=True).first() or project.storyboards.first()

    song_name = (idea.song_title if idea else project.title).strip()
    clean_name = re.sub(r"^Phase\s+E\d+.*?—\s*", "", song_name).strip() or song_name
    genre = (idea.genre if idea else project.target_genre or "Cinematic Atmospheric").strip()
    mood = (idea.mood if idea else "Reflective, Hopeful, Serene").strip()
    theme = (idea.emotional_theme if idea else "Reflection to Inner Transformation").strip()
    lang = (lyrics.language if lyrics else project.language or "English").strip()

    t1 = f"{clean_name} | Original {genre} Music Video (4K/HD)"[:100]
    t2 = f"{clean_name} — {mood.split(',')[0].strip()} Dawn Journey | Midnight Echo Audio"[:100]
    t3 = f"Listen: {clean_name} ({lang} {genre})"[:100]

    title_options = [
        {"title": t2, "angle": "Cinematic Storytelling", "score": 9.3, "recommended": True},
        {"title": t1, "angle": "Search-First Music Video", "score": 8.9, "recommended": False},
        {"title": t3, "angle": "Minimalist Listener Focus", "score": 8.4, "recommended": False},
    ]

    scene_count = sb.scenes.count() if sb else 0
    description = (
        f"'{clean_name}' by Midnight Echo Audio — an original {genre} release in {lang}.\n\n"
        f"Emotional Arc: {theme}\n"
        f"Mood: {mood}\n"
        + (f"Visual Storyboard: {scene_count} continuous scenes following a quiet journey from pre-dawn reflection to golden sunrise.\n\n" if scene_count else "\n")
        + "Best experienced with headphones.\n\n"
        "AI Disclosure: This release includes AI-assisted visual and musical production crafted in Midnight Echo AI Studio.\n\n"
        "#MidnightEchoAudio #OriginalMusic #CinematicMusic"
    )

    base_tag = re.sub(r"[^a-zA-Z0-9\s]", "", clean_name).strip()
    tags = [
        base_tag,
        "Midnight Echo Audio",
        genre,
        f"{genre} music",
        "cinematic music video",
        "ambient dawn music",
        "peaceful instrumental vocal",
        f"{lang} original song",
        "relaxing sunrise music",
        "independent ai music studio",
    ]
    tags = [t for t in tags if t][:10]
    hashtags = ["#MidnightEchoAudio", f"#{re.sub(r'[^a-zA-Z0-9]', '', clean_name) or 'OriginalMusic'}", "#CinematicMusic", "#AmbientDawn"]

    pinned_comment = (
        f"Welcome to '{clean_name}'. Which moment in the journey from pre-dawn stillness to sunrise resonated most with you?"
    )
    community_post = (
        f"New Release Preview: '{clean_name}' is almost here on Midnight Echo Audio. "
        f"A {genre.lower()} journey exploring {theme.lower()} — premiering soon."
    )
    shorts_title = f"{clean_name} — Golden Dawn Moment #Shorts"[:100]
    shorts_description = (
        f"A quiet glimpse from '{clean_name}' by Midnight Echo Audio. Watch the full music video on the channel. #Shorts #MidnightEchoAudio"
    )
    thumbnail_concepts = [
        {
            "concept_name": "Golden Sunrise Solitude",
            "overlay_text": clean_name[:40],
            "prompt": (
                f"16:9 1280x720 YouTube music thumbnail for '{clean_name}' ({genre}). "
                "Cinematic golden-hour riverside portrait of an East Asian woman in a stone-grey linen coat, "
                "warm sunrise rim light, misty river valley behind, clean negative space on left for title, high contrast, no logos, no text."
            ),
            "recommended": True,
        },
        {
            "concept_name": "Pre-Dawn Mist Horizon",
            "overlay_text": clean_name[:40],
            "prompt": (
                f"16:9 1280x720 YouTube music thumbnail for '{clean_name}' ({genre}). "
                "Wide atmospheric shot of a misty river transitioning from cool pre-dawn blue to warm golden sunrise, "
                "dramatic contrast, clean composition, no logos, no text."
            ),
            "recommended": False,
        },
    ]

    return {
        "provider_used": "creative_director_deterministic_zero_cost",
        "youtube_title": t2,
        "title_options": title_options,
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "pinned_comment": pinned_comment,
        "community_post": community_post,
        "shorts_title": shorts_title,
        "shorts_description": shorts_description,
        "thumbnail_concepts": thumbnail_concepts,
        "thumbnail_prompt": thumbnail_concepts[0]["prompt"],
        "ai_disclosure_text": "This release contains AI-assisted visual and audio elements produced in Midnight Echo AI Studio.",
    }


def _try_zero_cost_llm(project: ProductionProject) -> dict[str, Any] | None:
    """Attempt zero-cost Ollama first, then free-tier Gemini if configured; never enable paid billing."""
    idea = project.song_ideas.filter(is_selected=True).first() or project.song_ideas.first()
    lyrics = project.lyrics_versions.filter(is_approved=True).first() or project.lyrics_versions.first()
    prompt = (
        f"Project: {project.title}\n"
        f"Song: {idea.song_title if idea else project.title}\n"
        f"Genre: {idea.genre if idea else project.target_genre}\n"
        f"Mood: {idea.mood if idea else 'Atmospheric'}\n"
        f"Language: {lyrics.language if lyrics else project.language}\n"
        f"Brief: {project.creative_brief}\n"
    )
    sys_inst = (
        "You are the Creative Director of Midnight Echo Audio. Return ONLY JSON with keys: "
        "youtube_title, title_options (list of 3 {title, angle, score, recommended}), description, "
        "tags (list), hashtags (list), pinned_comment, community_post, shorts_title, shorts_description, "
        "thumbnail_concepts (list of 2 {concept_name, overlay_text, prompt, recommended})."
    )
    for name, provider in (("ollama", OllamaProvider()), ("gemini", GeminiProvider())):
        try:
            health = provider.check_health()
            if health.get("status") != "configured":
                continue
            data = provider.generate_json(prompt=prompt, system_instruction=sys_inst, temperature=0.5)
            if isinstance(data, dict) and data.get("youtube_title") and data.get("description"):
                data["provider_used"] = name
                return data
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError, Exception) as exc:
            logger.info("Zero-cost provider %s unavailable for release creative engine: %s", name, exc)
    return None


def generate_release_creative_package(
    release_pkg: YouTubeReleasePackage,
    *,
    actor: str = "",
    prefer_llm: bool = True,
) -> dict[str, Any]:
    """Generate and persist creative release metadata + version snapshot."""
    data = _try_zero_cost_llm(release_pkg.project) if prefer_llm else None
    if not data:
        data = _synthesize_fallback_creative(release_pkg.project)

    release_pkg.youtube_title = str(data.get("youtube_title") or "")[:100]
    release_pkg.title_options = list(data.get("title_options") or [])
    release_pkg.description = str(data.get("description") or "")
    release_pkg.tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
    release_pkg.hashtags = [str(h).strip() for h in (data.get("hashtags") or []) if str(h).strip()]
    release_pkg.pinned_comment = str(data.get("pinned_comment") or "")
    release_pkg.community_post = str(data.get("community_post") or "")
    release_pkg.shorts_title = str(data.get("shorts_title") or "")[:100]
    release_pkg.shorts_description = str(data.get("shorts_description") or "")
    release_pkg.thumbnail_concepts = list(data.get("thumbnail_concepts") or [])
    if release_pkg.thumbnail_concepts:
        rec = next((c for c in release_pkg.thumbnail_concepts if c.get("recommended")), release_pkg.thumbnail_concepts[0])
        release_pkg.thumbnail_prompt = str(rec.get("prompt") or "")
    if not release_pkg.ai_disclosure_text:
        release_pkg.ai_disclosure_text = str(
            data.get("ai_disclosure_text")
            or "This release contains AI-assisted visual and audio elements produced in Midnight Echo AI Studio."
        )
    release_pkg.save()

    version = record_release_version(
        release_pkg,
        source="ai_creative_engine",
        actor=actor,
        change_note=f"Generated creative package via {data.get('provider_used', 'creative_engine')}",
    )
    readiness = compute_release_readiness(release_pkg)
    log_release_audit(
        release_pkg,
        "creative_generated",
        actor=actor,
        details={"provider": data.get("provider_used"), "version_number": version.version_number},
    )
    return {
        "provider_used": data.get("provider_used"),
        "version_number": version.version_number,
        "readiness": readiness,
    }


def generate_and_validate_release_thumbnail(
    release_pkg: YouTubeReleasePackage,
    *,
    actor: str = "",
    concept_name: str = "",
    prompt: str = "",
    overlay_text: str = "",
    image_provider: GeminiImageProvider | None = None,
) -> dict[str, Any]:
    """Generate a 1280x720 16:9 thumbnail using existing GeminiImageProvider + ThumbnailValidationAgent."""
    provider = image_provider or GeminiImageProvider()
    health = provider.check_health()
    if health.get("status") != "configured":
        return {"success": False, "error_message": health.get("message") or "Image provider is not configured."}

    project = release_pkg.project
    max_ver = project.thumbnails.aggregate(m=Max("version_number"))["m"] or 0
    ver = max_ver + 1
    dest_path = get_project_artifact_path("thumbnails", project.production_id, "release_thumb.png", version=ver)
    final_prompt = (prompt or release_pkg.thumbnail_prompt or f"16:9 1280x720 cinematic music thumbnail for {project.title}").strip()
    final_concept = (concept_name or "Release Studio Concept")[:120]
    final_overlay = (overlay_text or release_pkg.youtube_title or project.title)[:80]

    try:
        saved = provider.generate_image(final_prompt, str(dest_path), aspect_ratio="16:9")
        img_path = Path(saved)
        with Image.open(img_path) as im:
            if im.size != (1280, 720):
                im.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS).save(img_path, format="PNG")
        thumb = Thumbnail.objects.create(
            project=project,
            version_number=ver,
            concept_name=final_concept,
            prompt=final_prompt,
            overlay_text=final_overlay,
            aspect_ratio="16:9",
            width=1280,
            height=720,
            file_size_bytes=img_path.stat().st_size,
            mime_type="image/png",
            file_path=str(img_path),
            status=ExecutionStatus.COMPLETED,
        )
        val_res = ThumbnailValidationAgent().execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.THUMBNAIL_GENERATION,
                input_payload={"thumbnail_id": thumb.pk},
            )
        )
        thumb.refresh_from_db()
        if thumb.validation_passed:
            project.thumbnails.exclude(pk=thumb.pk).update(is_selected=False)
            thumb.is_selected = True
            thumb.save(update_fields=["is_selected", "updated_at"])
            release_pkg.selected_thumbnail = thumb
            release_pkg.save(update_fields=["selected_thumbnail", "updated_at"])
            compute_release_readiness(release_pkg)
        log_release_audit(
            release_pkg,
            "thumbnail_generated",
            actor=actor,
            details={"thumbnail_id": thumb.pk, "validation_passed": thumb.validation_passed},
        )
        return {"success": True, "thumbnail_id": thumb.pk, "validation": val_res.output_payload}
    except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
        return {"success": False, "error_message": str(exc)}
