from __future__ import annotations

import json
import logging
from pathlib import Path
import uuid
from typing import Any

from django.db.models import Max
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from agents.phase3 import AudioValidationAgent
from agents.phase5 import validate_seo_data
from agents.base import AgentContext
from .models import (
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    SEOData,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
)
from .storage import ensure_media_directories, get_project_artifact_path

logger = logging.getLogger(__name__)

GEMINI_MANUAL_SOURCE = "gemini_manual_import"

GEMINI_PROMPT_TYPES: tuple[dict[str, str], ...] = (
    {
        "id": "song_concept",
        "label": "Song Concept",
        "description": "Complete song concept, storyline, mood, BPM, and musical direction.",
    },
    {
        "id": "lyrics",
        "label": "Lyrics (Hindi / Bengali / Sanskrit / English)",
        "description": "Structured, original song lyrics with section markers and vocal delivery notes.",
    },
    {
        "id": "music_composition",
        "label": "Music Composition & Production",
        "description": "Tempo, key, chord progression, instrumentation, arrangement, and mix targets.",
    },
    {
        "id": "audio_generation",
        "label": "Audio Generation",
        "description": "Self-contained audio generation prompt ready for Gemini audio workflows.",
    },
    {
        "id": "artwork",
        "label": "Artwork & Cover Image",
        "description": "High-impact cover art and 16:9 thumbnail visual prompt without text clutter.",
    },
    {
        "id": "video_scenes",
        "label": "Music Video & Visual Scenes",
        "description": "Scene-by-scene visual storyboard with camera, lighting, and transitions.",
    },
    {
        "id": "youtube_seo",
        "label": "YouTube Title, Description & Tags",
        "description": "SEO-optimized YouTube title, description, tags, hashtags, and pinned comment.",
    },
)

VALID_PROMPT_TYPE_IDS = {item["id"] for item in GEMINI_PROMPT_TYPES}

VALID_GENERATION_STATUSES: tuple[str, ...] = (
    "idle",
    "pending",
    "completed",
    "failed",
    "cancelled",
    "timed_out",
)
VALID_GENERATION_STATUS_SET = set(VALID_GENERATION_STATUSES)

SUPPORTED_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg"}
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
MAX_UPLOAD_BYTES_BY_CATEGORY = {
    "audio": 100 * 1024 * 1024,
    "thumbnails": 5 * 1024 * 1024,
    "final_videos": 512 * 1024 * 1024,
}


def _project_context_values(project: ProductionProject, language_override: str | None = None) -> dict[str, str]:
    """Gather real, non-empty project context values (never placeholders)."""
    title = (project.title or "Midnight Echo Original").strip()
    language = (language_override or project.language or "English").strip()
    genre = (project.target_genre or "Ambient Lo-Fi").strip()
    brief = (
        (project.creative_brief or "").strip()
        or f"An atmospheric {genre} composition in {language} titled '{title}' designed for late-night listening."
    )

    selected_idea = project.song_ideas.filter(is_selected=True).first() or project.song_ideas.first()
    idea_summary = ""
    if selected_idea:
        idea_summary = (
            f"Selected Song Idea: {selected_idea.song_title} | "
            f"Mood: {selected_idea.mood} | Theme: {selected_idea.emotional_theme} | "
            f"BPM: {selected_idea.bpm_recommendation} | Storyline: {selected_idea.storyline}"
        )

    approved_lyrics = project.lyrics_versions.filter(is_approved=True).first() or project.lyrics_versions.first()
    lyrics_excerpt = ""
    if approved_lyrics and approved_lyrics.content:
        lyrics_excerpt = approved_lyrics.content.strip()[:1200]

    return {
        "title": title,
        "language": language,
        "genre": genre,
        "brief": brief,
        "idea_summary": idea_summary,
        "lyrics_excerpt": lyrics_excerpt,
    }


def build_self_contained_gemini_prompt(
    project: ProductionProject,
    prompt_type: str,
    *,
    language: str | None = None,
    extra_instructions: str = "",
) -> str:
    """Build a complete, self-contained, copy-paste-ready prompt for Gemini (Google AI Pro)."""
    if prompt_type not in VALID_PROMPT_TYPE_IDS:
        raise ValueError(f"Unsupported Gemini prompt type '{prompt_type}'.")

    ctx = _project_context_values(project, language_override=language)
    extra = (extra_instructions or "").strip()
    extra_block = f"\nAdditional Operator Direction:\n{extra}\n" if extra else ""
    idea_block = f"\n{ctx['idea_summary']}\n" if ctx["idea_summary"] else ""
    lyrics_block = f"\nReference Lyrics:\n{ctx['lyrics_excerpt']}\n" if ctx["lyrics_excerpt"] else ""

    if prompt_type == "song_concept":
        return (
            f"Act as an executive music producer and A&R creative director for Midnight Echo AI Studio.\n"
            f"Create a complete, original song concept for the project '{ctx['title']}'.\n"
            f"Primary Language: {ctx['language']}\n"
            f"Target Genre: {ctx['genre']}\n"
            f"Creative Brief: {ctx['brief']}\n"
            f"{extra_block}\n"
            f"Deliver:\n"
            f"1. Final song title and 2-sentence emotional hook.\n"
            f"2. Core storyline and listener imagery.\n"
            f"3. Recommended BPM, musical key, and target duration (3:00 to 4:00).\n"
            f"4. Core instrumentation palette and vocal tone.\n"
            f"5. Target YouTube audience and listening mood."
        ).strip()

    if prompt_type == "lyrics":
        script_note = (
            "Write in authentic Devanagari/native script with an optional transliteration line per verse if helpful."
            if ctx["language"].lower() in ("hindi", "sanskrit")
            else (
                "Write in authentic Bengali script with rich poetic imagery."
                if ctx["language"].lower() == "bengali"
                else f"Write natural, singable lyrics in {ctx['language']}."
            )
        )
        return (
            f"Act as an award-winning lyricist specializing in {ctx['language']} {ctx['genre']} music.\n"
            f"Write complete, original, singable song lyrics for '{ctx['title']}'.\n"
            f"Creative Brief: {ctx['brief']}\n"
            f"{idea_block}{extra_block}\n"
            f"Requirements:\n"
            f"- {script_note}\n"
            f"- Structure clearly with [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Bridge], and [Outro].\n"
            f"- Keep meter and syllable flow consistent for vocal phrasing.\n"
            f"- Include brief vocal delivery cues (e.g., soft breathy lead, layered harmonies in chorus)."
        ).strip()

    if prompt_type == "music_composition":
        return (
            f"Act as a senior music composer and mix engineer.\n"
            f"Create a complete music composition and production blueprint for '{ctx['title']}'.\n"
            f"Language: {ctx['language']} | Genre: {ctx['genre']}\n"
            f"Creative Brief: {ctx['brief']}\n"
            f"{idea_block}{lyrics_block}{extra_block}\n"
            f"Provide exact specifications:\n"
            f"1. Key signature, scale/mode, and exact BPM.\n"
            f"2. Verse, chorus, and bridge chord progressions.\n"
            f"3. Bar-by-bar arrangement map (Intro, Verse 1, Chorus, Verse 2, Bridge, Final Chorus, Outro).\n"
            f"4. Sound design, percussion groove, bassline, and melodic lead instruments.\n"
            f"5. Mixing & mastering targets (-14 LUFS integrated, -1.5 dBTP true peak, stereo width)."
        ).strip()

    if prompt_type == "audio_generation":
        return (
            f"Generate a studio-quality {ctx['genre']} audio track for '{ctx['title']}' ({ctx['language']}).\n"
            f"Creative Direction: {ctx['brief']}\n"
            f"{idea_block}{lyrics_block}{extra_block}\n"
            f"Audio Style & Mastering Requirements:\n"
            f"- Warm, balanced low end, clear midrange vocals/lead, crisp non-fatiguing highs.\n"
            f"- Smooth dynamic build into the chorus and clean fade-out ending.\n"
            f"- Export clean stereo audio suitable for 44.1 kHz / 16-bit WAV or high-bitrate MP3."
        ).strip()

    if prompt_type == "artwork":
        return (
            f"Create a cinematic, album-grade cover artwork and 16:9 YouTube thumbnail visual for '{ctx['title']}'.\n"
            f"Genre: {ctx['genre']} | Language/Culture Context: {ctx['language']}\n"
            f"Creative Brief: {ctx['brief']}\n"
            f"{idea_block}{extra_block}\n"
            f"Visual Requirements:\n"
            f"- Aspect ratio: 16:9 widescreen composition with strong focal subject and depth.\n"
            f"- Atmospheric lighting, cohesive midnight color palette, high contrast for small-screen legibility.\n"
            f"- Do NOT include watermarks, logos, or cluttered text overlays."
        ).strip()

    if prompt_type == "video_scenes":
        return (
            f"Act as a music video director. Design a cohesive 6-scene visual storyboard for '{ctx['title']}'.\n"
            f"Genre: {ctx['genre']} | Language: {ctx['language']}\n"
            f"Creative Brief: {ctx['brief']}\n"
            f"{idea_block}{lyrics_block}{extra_block}\n"
            f"For each of the 6 scenes, specify:\n"
            f"- Timecode window (covering a 3-minute song).\n"
            f"- Visual environment, subject action, camera movement, lighting, and color palette.\n"
            f"- Transition style into the next scene (e.g., slow crossfade, match cut)."
        ).strip()

    # youtube_seo
    return (
        f"Act as a YouTube Music growth strategist.\n"
        f"Create complete, publish-ready YouTube metadata for '{ctx['title']}' ({ctx['language']} {ctx['genre']}).\n"
        f"Creative Brief: {ctx['brief']}\n"
        f"{idea_block}{lyrics_block}{extra_block}\n"
        f"Deliver:\n"
        f"1. Primary YouTube Title (strictly under 100 characters, high CTR, no clickbait).\n"
        f"2. 3 alternative titles.\n"
        f"3. Full YouTube Description (compelling hook in first 2 lines, credits, listening context, under 5000 chars).\n"
        f"4. 15–20 relevant comma-separated tags (total under 500 characters) and 3 hashtags.\n"
        f"5. Pinned comment prompt to encourage listener engagement."
    ).strip()


def _normalize_prompt_record(item: dict[str, Any]) -> dict[str, Any]:
    """Ensure backward-compatible defaults for prompt external-generation tracking fields."""
    return {
        **item,
        "generation_status": item.get("generation_status") or "idle",
        "status_note": item.get("status_note") or "",
        "status_updated_at": item.get("status_updated_at"),
    }


def get_gemini_workspace_state(project: ProductionProject) -> dict[str, Any]:
    """Return prompt history and manually imported Gemini assets for a project."""
    ws = dict((project.metadata or {}).get("gemini_workspace") or {})
    prompts = [_normalize_prompt_record(item) for item in (ws.get("prompts") or [])]
    return {
        "project_id": project.pk,
        "project_title": project.title,
        "integration_mode": "google_ai_pro_manual_workspace",
        "gemini_api_required": False,
        "prompt_types": list(GEMINI_PROMPT_TYPES),
        "valid_generation_statuses": list(VALID_GENERATION_STATUSES),
        "prompts": prompts,
        "imported_assets": list(ws.get("imported_assets") or []),
    }


def get_latest_external_generation_status(project: ProductionProject) -> dict[str, Any] | None:
    """Return the latest non-idle external Gemini generation status summary for a project."""
    ws = dict((project.metadata or {}).get("gemini_workspace") or {})
    candidates = [
        _normalize_prompt_record(item)
        for item in (ws.get("prompts") or [])
        if (item.get("generation_status") or "idle") != "idle"
    ]
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: item.get("status_updated_at") or item.get("created_at") or "",
        reverse=True,
    )
    latest = candidates[0]
    return {
        "prompt_id": latest.get("id", ""),
        "prompt_type": latest.get("prompt_type", ""),
        "generation_status": latest["generation_status"],
        "status_note": latest["status_note"],
        "status_updated_at": latest["status_updated_at"],
    }


def generate_gemini_prompt(
    project: ProductionProject,
    prompt_type: str,
    *,
    language: str | None = None,
    extra_instructions: str = "",
    actor: str = "",
) -> dict[str, Any]:
    """Generate and persist a self-contained Gemini prompt in project prompt history."""
    prompt_text = build_self_contained_gemini_prompt(
        project,
        prompt_type,
        language=language,
        extra_instructions=extra_instructions,
    )
    record = {
        "id": uuid.uuid4().hex[:12],
        "prompt_type": prompt_type,
        "language": (language or project.language or "English").strip(),
        "prompt_text": prompt_text,
        "source": "gemini_workspace_prompt",
        "created_at": timezone.now().isoformat(),
        "created_by": actor or "studio_operator",
        "copied_count": 0,
        "last_copied_at": None,
        "generation_status": "idle",
        "status_note": "",
        "status_updated_at": None,
    }
    meta = dict(project.metadata or {})
    ws = dict(meta.get("gemini_workspace") or {})
    prompts = list(ws.get("prompts") or [])
    prompts.insert(0, record)
    ws["prompts"] = prompts[:50]
    meta["gemini_workspace"] = ws
    project.metadata = meta
    project.save(update_fields=["metadata", "updated_at"])
    return record


def update_prompt_generation_status(
    project: ProductionProject,
    prompt_id: str,
    *,
    generation_status: str,
    status_note: str = "",
) -> dict[str, Any]:
    """Update external-generation status metadata for a prompt owned by `project`."""
    norm_status = (generation_status or "").strip().lower()
    if norm_status not in VALID_GENERATION_STATUS_SET:
        raise ValueError(
            f"Unsupported generation_status '{generation_status}'. "
            f"Allowed: {', '.join(VALID_GENERATION_STATUSES)}."
        )
    meta = dict(project.metadata or {})
    ws = dict(meta.get("gemini_workspace") or {})
    prompts = list(ws.get("prompts") or [])
    updated_record = None
    now_iso = timezone.now().isoformat()
    clean_note = str(status_note or "").strip()[:500]
    for idx, item in enumerate(prompts):
        if item.get("id") == prompt_id:
            updated = _normalize_prompt_record(item)
            updated["generation_status"] = norm_status
            updated["status_note"] = clean_note
            updated["status_updated_at"] = now_iso
            prompts[idx] = updated
            updated_record = updated
            break
    if updated_record is None:
        raise LookupError(f"Prompt '{prompt_id}' not found in project history.")
    ws["prompts"] = prompts
    meta["gemini_workspace"] = ws
    project.metadata = meta
    project.save(update_fields=["metadata", "updated_at"])
    return updated_record


def mark_prompt_copied(project: ProductionProject, prompt_id: str) -> dict[str, Any]:
    """Increment copy counter for a prompt in project history."""
    meta = dict(project.metadata or {})
    ws = dict(meta.get("gemini_workspace") or {})
    prompts = list(ws.get("prompts") or [])
    updated_record = None
    for item in prompts:
        if item.get("id") == prompt_id:
            item["copied_count"] = int(item.get("copied_count", 0)) + 1
            item["last_copied_at"] = timezone.now().isoformat()
            updated_record = item
            break
    if updated_record is None:
        raise ValueError(f"Prompt '{prompt_id}' not found in project history.")
    ws["prompts"] = prompts
    meta["gemini_workspace"] = ws
    project.metadata = meta
    project.save(update_fields=["metadata", "updated_at"])
    return updated_record


def _save_uploaded_file(project: ProductionProject, category: str, filename: str, file_obj: Any) -> Path:
    max_bytes = MAX_UPLOAD_BYTES_BY_CATEGORY.get(category, 100 * 1024 * 1024)
    declared_size = getattr(file_obj, "size", None)
    if declared_size is not None and declared_size > max_bytes:
        raise ValueError(f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes) for {category}.")
    ensure_media_directories()
    safe_name = Path(filename or f"import_{uuid.uuid4().hex[:8]}").name
    dest_path = get_project_artifact_path(category, project.production_id, f"{uuid.uuid4().hex[:8]}_{safe_name}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with dest_path.open("wb") as fh:
        if hasattr(file_obj, "chunks"):
            for chunk in file_obj.chunks():
                written += len(chunk)
                if written > max_bytes:
                    fh.close()
                    dest_path.unlink(missing_ok=True)
                    raise ValueError(f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes) for {category}.")
                fh.write(chunk)
        else:
            data = file_obj.read()
            if len(data) > max_bytes:
                fh.close()
                dest_path.unlink(missing_ok=True)
                raise ValueError(f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes) for {category}.")
            fh.write(data)
    return dest_path


def import_gemini_asset(
    project: ProductionProject,
    *,
    asset_type: str,
    file_obj: Any = None,
    text_content: str = "",
    title: str = "",
    notes: str = "",
    prompt_id: str = "",
    actor: str = "",
) -> dict[str, Any]:
    """
    Import operator-generated Gemini output (file or text) into the project.
    Clearly tags origin as `gemini_manual_import` and never auto-approves or auto-publishes.
    """
    norm_type = (asset_type or "").strip().lower()
    if norm_type not in ("audio", "artwork", "thumbnail", "video", "lyrics", "song_concept", "seo"):
        raise ValueError(f"Unsupported asset_type '{asset_type}'.")

    obj_id: int | None = None
    saved_path = ""
    extra_info: dict[str, Any] = {}

    if norm_type == "audio":
        if file_obj is None:
            raise ValueError("An audio file upload is required for asset_type='audio'.")
        ext = Path(getattr(file_obj, "name", "audio.wav")).suffix.lower()
        if ext not in SUPPORTED_AUDIO_EXTS:
            raise ValueError(f"Unsupported audio format '{ext}'.")
        dest = _save_uploaded_file(project, "audio", getattr(file_obj, "name", "gemini_audio.wav"), file_obj)
        saved_path = str(dest)
        next_ver = (project.music_generations.aggregate(Max("version_number")).get("version_number__max") or 0) + 1
        lv = project.lyrics_versions.filter(is_approved=True).first() or project.lyrics_versions.first()
        if lv is None:
            lv = LyricsVersion.objects.create(
                project=project,
                version_number=1,
                language=project.language or "English",
                model_used="placeholder_pending_lyrics",
                content="Instrumental / Pending Lyrics (Placeholder - not valid for lyrics approval)",
                structured_sections={"source": GEMINI_MANUAL_SOURCE, "is_placeholder": True},
                revision_notes="Auto-created placeholder for audio import prior to lyrics; cannot be approved.",
                is_approved=False,
            )
        mg = MusicGeneration.objects.create(
            project=project,
            lyrics_version=lv,
            version_number=next_ver,
            provider_name=GEMINI_MANUAL_SOURCE,
            model_used="google_ai_pro_manual",
            genre=project.target_genre or "Ambient",
            generation_prompt=notes or f"Imported from Gemini manual workflow (prompt {prompt_id or 'custom'})",
            audio_file_path=saved_path,
            status=ExecutionStatus.COMPLETED,
            is_approved=False,
        )
        obj_id = mg.pk
        val_res = AudioValidationAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.AUDIO_VALIDATION, input_payload={"music_generation_id": mg.pk})
        )
        extra_info["validation_passed"] = val_res.success

    elif norm_type in ("artwork", "thumbnail"):
        if file_obj is None:
            raise ValueError("An image file upload is required for artwork/thumbnail import.")
        ext = Path(getattr(file_obj, "name", "thumb.png")).suffix.lower()
        if ext not in SUPPORTED_IMAGE_EXTS:
            raise ValueError(f"Unsupported image format '{ext}'.")
        dest = _save_uploaded_file(project, "thumbnails", getattr(file_obj, "name", "gemini_art.png"), file_obj)
        saved_path = str(dest)
        size_bytes = dest.stat().st_size
        try:
            with Image.open(dest) as img:
                width, height = img.size
        except (UnidentifiedImageError, OSError) as exc:
            dest.unlink(missing_ok=True)
            raise ValueError(f"Uploaded file is not a valid image: {exc}") from exc
        val_ok = width >= 640 and height >= 360 and 0 < size_bytes <= 2 * 1024 * 1024
        next_ver = (project.thumbnails.aggregate(Max("version_number")).get("version_number__max") or 0) + 1
        th = Thumbnail.objects.create(
            project=project,
            version_number=next_ver,
            concept_name=GEMINI_MANUAL_SOURCE,
            prompt=notes or f"Manually imported Gemini artwork (prompt {prompt_id or 'custom'})",
            width=width,
            height=height,
            file_size_bytes=size_bytes,
            mime_type="image/jpeg" if ext in (".jpg", ".jpeg") else "image/png",
            file_path=saved_path,
            status=ExecutionStatus.COMPLETED,
            validation_passed=val_ok,
            is_selected=False,
            is_approved=False,
        )
        obj_id = th.pk
        extra_info.update({"width": width, "height": height, "validation_passed": val_ok})

    elif norm_type == "video":
        if file_obj is None:
            raise ValueError("A video file upload is required for asset_type='video'.")
        ext = Path(getattr(file_obj, "name", "video.mp4")).suffix.lower()
        if ext not in SUPPORTED_VIDEO_EXTS:
            raise ValueError(f"Unsupported video format '{ext}'.")
        dest = _save_uploaded_file(project, "final_videos", getattr(file_obj, "name", "gemini_video.mp4"), file_obj)
        saved_path = str(dest)
        mg = project.music_generations.filter(is_approved=True).first() or project.music_generations.first()
        sb = project.storyboards.first() or VideoStoryboard.objects.create(
            project=project, music_generation=mg, is_approved=False
        )
        next_ver = (project.video_generations.aggregate(Max("version_number")).get("version_number__max") or 0) + 1
        vg = VideoGeneration.objects.create(
            project=project,
            storyboard=sb,
            music_generation=mg,
            version_number=next_ver,
            status=ExecutionStatus.COMPLETED,
            output_file_path=saved_path,
            is_approved=False,
            approval_notes=f"Imported via {GEMINI_MANUAL_SOURCE}",
        )
        obj_id = vg.pk

    elif norm_type == "lyrics":
        content = (text_content or "").strip()
        if not content and file_obj is not None:
            content = file_obj.read().decode("utf-8", errors="replace").strip()
        if not content:
            raise ValueError("Lyrics text or file is required.")
        next_ver = (project.lyrics_versions.aggregate(Max("version_number")).get("version_number__max") or 0) + 1
        lv = LyricsVersion.objects.create(
            project=project,
            version_number=next_ver,
            language=project.language or "English",
            model_used="google_ai_pro_manual",
            content=content,
            structured_sections={"source": GEMINI_MANUAL_SOURCE, "prompt_id": prompt_id},
            revision_notes=notes or "Imported from Gemini manual workspace.",
            is_approved=False,
        )
        obj_id = lv.pk

    elif norm_type == "song_concept":
        content = (text_content or "").strip()
        if not content:
            raise ValueError("Song concept text is required.")
        idea = SongIdea.objects.create(
            project=project,
            song_title=(title or project.title)[:255],
            language=project.language or "English",
            genre=project.target_genre or "Ambient",
            emotional_theme="Operator imported from Gemini",
            target_audience="YouTube Music listeners",
            storyline=content,
            mood="Atmospheric",
            musical_direction=notes or content[:300],
            originality_assessment=f"Imported via {GEMINI_MANUAL_SOURCE}",
            is_selected=False,
        )
        obj_id = idea.pk

    elif norm_type == "seo":
        raw = (text_content or "").strip()
        if not raw:
            raise ValueError("SEO text or JSON is required.")
        parsed: dict[str, Any] = {}
        try:
            maybe = json.loads(raw)
            if isinstance(maybe, dict):
                parsed = maybe
        except json.JSONDecodeError:
            parsed = {}
        yt_title = str(parsed.get("youtube_title") or title or project.title)[:100]
        desc = str(parsed.get("description") or raw)[:5000]
        tags = list(parsed.get("tags") or [])
        seo = SEOData.objects.create(
            project=project,
            youtube_title=yt_title,
            description=desc,
            tags=tags,
            category=str(parsed.get("category") or "Music"),
            language=project.language or "English",
            is_approved=False,
        )
        val_report = validate_seo_data(seo)
        seo.validation_passed = bool(val_report.get("passed"))
        seo.validation_report = val_report
        seo.save(update_fields=["validation_passed", "validation_report", "updated_at"])
        obj_id = seo.pk
        extra_info["validation_passed"] = seo.validation_passed

    import_record = {
        "id": uuid.uuid4().hex[:12],
        "asset_type": norm_type,
        "object_id": obj_id,
        "source": GEMINI_MANUAL_SOURCE,
        "file_path": saved_path,
        "prompt_id": prompt_id,
        "notes": notes,
        "imported_by": actor or "studio_operator",
        "imported_at": timezone.now().isoformat(),
        "requires_approval": True,
        **extra_info,
    }
    meta = dict(project.metadata or {})
    ws = dict(meta.get("gemini_workspace") or {})
    imported = list(ws.get("imported_assets") or [])
    imported.insert(0, import_record)
    ws["imported_assets"] = imported[:50]
    if prompt_id:
        prompts = list(ws.get("prompts") or [])
        now_iso = timezone.now().isoformat()
        for idx, item in enumerate(prompts):
            if item.get("id") == prompt_id:
                updated = _normalize_prompt_record(item)
                updated["generation_status"] = "completed"
                updated["status_note"] = (notes or f"Imported {norm_type} asset #{obj_id}.").strip()[:500]
                updated["status_updated_at"] = now_iso
                prompts[idx] = updated
                ws["prompts"] = prompts
                break
    meta["gemini_workspace"] = ws
    project.metadata = meta
    project.save(update_fields=["metadata", "updated_at"])
    return import_record
