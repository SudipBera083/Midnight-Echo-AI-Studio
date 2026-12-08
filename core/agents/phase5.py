import json
import logging
from pathlib import Path
import re
from typing import Any
from django.db.models import Max
from PIL import Image, ImageStat

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from studio.models import (
    ExecutionStatus,
    PipelineState,
    ProductionProject,
    SEOData,
    Thumbnail,
)
from studio.storage import get_project_artifact_path

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)

YOUTUBE_MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024  # 2 MB YouTube limit


class ThumbnailAgent(BaseAgent):
    name = "ThumbnailAgent"
    stage = PipelineState.THUMBNAIL_GENERATION
    provider_name = "gemini_image"
    target_phase = 5
    description = "Generates 16:9 high-contrast Midnight Echo Audio thumbnail concepts."

    def __init__(self, image_provider: GeminiImageProvider | None = None) -> None:
        self.image_provider = image_provider or GeminiImageProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}

        if not project.video_generations.filter(is_approved=True).exists():
            return AgentResult(
                success=False,
                error_message="An approved VideoGeneration is required before thumbnail generation.",
            )

        health = self.image_provider.check_health()
        if health["status"] != "configured":
            return AgentResult(
                success=False,
                output_payload={"integration_status": health["status"]},
                error_message=health.get("message") or "ImageProvider is not configured for thumbnails.",
                logs="Thumbnail generation aborted: ImageProvider unconfigured.",
            )

        song_idea = project.song_ideas.filter(is_selected=True).first()
        sb = project.storyboards.first()
        visual_dir = sb.visual_direction if sb else {}
        palette = visual_dir.get("color_grading", "deep charcoal, electric purple, midnight blue")
        chars = visual_dir.get("character_appearance", "expressive music artist")
        title = song_idea.song_title if song_idea else project.title
        theme = song_idea.emotional_theme if song_idea else "Atmospheric emotion"
        genre = song_idea.genre if song_idea else project.target_genre or "Music"

        concepts = payload.get("concepts") or [
            (
                "Emotional Close-Up",
                f"Cinematic 16:9 YouTube music thumbnail for '{title}' ({project.language}, {genre}). "
                f"Dramatic close-up portrait of {chars}, intense {theme} expression, "
                f"high-contrast rim lighting, color palette {palette}, clean negative space on left for title, "
                "no logos, no watermarks, no garbled text.",
            ),
            (
                "Atmospheric Wide Scene",
                f"Cinematic 16:9 YouTube music thumbnail for '{title}' ({project.language}, {genre}). "
                f"Wide atmospheric composition in {visual_dir.get('environment', 'rain-lit midnight cityscape')}, "
                f"color palette {palette}, high contrast, clean focal hierarchy, no watermarks, no clutter.",
            ),
        ]

        max_ver = project.thumbnails.aggregate(m=Max("version_number"))["m"] or 0
        created_ids: list[int] = []
        generated_files: list[str] = []

        for idx, (concept_name, prompt) in enumerate(concepts, start=1):
            ver = max_ver + idx
            dest_path = get_project_artifact_path(
                "thumbnails", project.production_id, f"thumbnail_{idx}.png", version=ver
            )
            try:
                saved = self.image_provider.generate_image(prompt, str(dest_path), aspect_ratio="16:9")
                img_path = Path(saved)
                # Normalize to exact 1280x720 target if needed
                with Image.open(img_path) as im:
                    if im.size != (1280, 720):
                        resized = im.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
                        resized.save(img_path, format="PNG")
                    w, h = 1280, 720
                thumb = Thumbnail.objects.create(
                    project=project,
                    version_number=ver,
                    concept_name=concept_name,
                    prompt=prompt,
                    overlay_text=title[:80],
                    aspect_ratio="16:9",
                    width=w,
                    height=h,
                    file_size_bytes=img_path.stat().st_size,
                    mime_type="image/png",
                    file_path=str(img_path),
                    status=ExecutionStatus.COMPLETED,
                )
                created_ids.append(thumb.pk)
                generated_files.append(str(img_path))
            except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
                return AgentResult(
                    success=False,
                    output_payload={"created_thumbnail_ids": created_ids},
                    generated_files=generated_files,
                    error_message=str(exc),
                )

        return AgentResult(
            success=True,
            output_payload={"created_thumbnail_ids": created_ids, "count": len(created_ids)},
            generated_files=generated_files,
            logs=f"Generated {len(created_ids)} thumbnail concepts.",
        )


class ThumbnailValidationAgent(BaseAgent):
    name = "ThumbnailValidationAgent"
    stage = PipelineState.THUMBNAIL_GENERATION
    provider_name = "pillow"
    target_phase = 5
    description = "Validates thumbnail decoding, 16:9 aspect ratio, 1280x720 resolution, size, and contrast."

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        thumb_id = (context.input_payload or {}).get("thumbnail_id")
        thumb = (
            project.thumbnails.filter(pk=thumb_id).first()
            if thumb_id
            else project.thumbnails.first()
        )
        if not thumb:
            return AgentResult(success=False, error_message="No Thumbnail found to validate.")

        errors: list[str] = []
        warnings: list[str] = []
        metrics: dict[str, Any] = {}

        path = Path(thumb.file_path) if thumb.file_path else None
        if not path or not path.exists() or not path.is_file():
            errors.append("Thumbnail file does not exist on disk.")
        elif path.stat().st_size == 0:
            errors.append("Thumbnail file is empty (0 bytes).")
        else:
            file_size = path.stat().st_size
            metrics["file_size_bytes"] = file_size
            if file_size > YOUTUBE_MAX_THUMBNAIL_BYTES:
                errors.append(f"Thumbnail exceeds YouTube 2MB limit ({file_size} bytes).")
            try:
                with Image.open(path) as im:
                    im.verify()
                with Image.open(path) as im2:
                    rgb = im2.convert("RGB")
                    w, h = rgb.size
                    fmt = (im2.format or "PNG").upper()
                    ratio = w / float(h) if h else 0.0
                    stat = ImageStat.Stat(rgb.convert("L"))
                    contrast_std = round(stat.stddev[0], 2)
                    metrics.update(
                        {
                            "width": w,
                            "height": h,
                            "format": fmt,
                            "aspect_ratio_value": round(ratio, 3),
                            "contrast_stddev": contrast_std,
                        }
                    )
                    if w < 1280 or h < 720:
                        errors.append(f"Resolution {w}x{h} is below 1280x720 minimum.")
                    if abs(ratio - (16.0 / 9.0)) > 0.05:
                        errors.append(f"Aspect ratio {ratio:.2f} is not 16:9.")
                    if contrast_std < 18.0:
                        warnings.append("Low visual contrast detected; title readability may be reduced.")
                    thumb.width = w
                    thumb.height = h
                    thumb.file_size_bytes = file_size
                    thumb.mime_type = f"image/{fmt.lower()}"
            except Exception as exc:
                errors.append(f"Corrupt or undecodable image file: {exc}")

        passed = len(errors) == 0
        report = {
            "thumbnail_id": thumb.pk,
            "passed": passed,
            "errors": errors,
            "warnings": warnings,
            "metrics": metrics,
            "note": "Technical image validation only; does not predict YouTube CTR.",
        }
        report_path = get_project_artifact_path(
            "validation_reports", project.production_id, f"thumbnail_validation_v{thumb.version_number}.json"
        )
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

        thumb.validation_passed = passed
        thumb.validation_notes = "; ".join(errors or warnings or ["Passed technical thumbnail validation."])
        thumb.validation_report = report
        thumb.save()

        return AgentResult(
            success=True,
            output_payload=report,
            generated_files=[str(report_path)],
            logs=f"Thumbnail v{thumb.version_number} validation passed={passed}.",
        )


def validate_seo_data(seo: SEOData) -> dict[str, Any]:
    """Validate YouTube SEO metadata limits, duplicates, and language consistency."""
    errors: list[str] = []
    warnings: list[str] = []

    title = (seo.youtube_title or "").strip()
    desc = (seo.description or "").strip()
    tags = [str(t).strip() for t in (seo.tags or []) if str(t).strip()]
    hashtags = [str(h).strip() for h in (seo.hashtags or []) if str(h).strip()]

    if not title:
        errors.append("YouTube title is required.")
    elif len(title) > 100:
        errors.append(f"Title exceeds 100 characters ({len(title)}).")
    elif len(title) > 70:
        warnings.append("Title exceeds 70 characters and may truncate in search results.")

    if len(desc) < 50:
        errors.append("Description is too short (minimum 50 characters).")
    elif len(desc) > 5000:
        errors.append("Description exceeds YouTube 5000-character limit.")

    if not tags:
        errors.append("At least one YouTube tag is required.")
    total_tag_chars = sum(len(t) for t in tags)
    if total_tag_chars > 500:
        errors.append(f"Combined tags exceed YouTube 500-character limit ({total_tag_chars}).")

    lower_tags = [t.lower() for t in tags]
    if len(lower_tags) != len(set(lower_tags)):
        warnings.append("Duplicate tags detected.")

    if len(hashtags) > 15:
        errors.append("YouTube allows at most 15 hashtags; more than 15 may be ignored.")
    elif len(hashtags) > 5:
        warnings.append("More than 5 hashtags may reduce visual cleanliness.")

    # Basic keyword stuffing check
    words = re.findall(r"[a-zA-Z]{4,}", desc.lower())
    if words:
        most_common_count = max(words.count(w) for w in set(words))
        if most_common_count > 12:
            warnings.append("Potential keyword repetition detected in description.")

    if seo.language and seo.project.language and seo.language.lower() != seo.project.language.lower():
        warnings.append(
            f"SEO language ({seo.language}) differs from project language ({seo.project.language})."
        )

    passed = len(errors) == 0
    report = {
        "seo_id": seo.pk,
        "passed": passed,
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "title_length": len(title),
            "description_length": len(desc),
            "tag_count": len(tags),
            "total_tag_chars": total_tag_chars,
            "hashtag_count": len(hashtags),
        },
        "note": "Metadata compliance check only; does not predict YouTube search ranking.",
    }
    seo.validation_passed = passed
    seo.validation_report = report
    seo.save(update_fields=["validation_passed", "validation_report", "updated_at"])
    return report


class SEOAgent(BaseAgent):
    name = "SEOAgent"
    stage = PipelineState.SEO_GENERATION
    provider_name = "gemini"
    target_phase = 5
    description = "Generates YouTube title, description, tags, hashtags, pinned comment, and community post."

    def __init__(self, gemini_provider: GeminiProvider | None = None) -> None:
        self.gemini_provider = gemini_provider or GeminiProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        song_idea = project.song_ideas.filter(is_selected=True).first()
        lyrics = project.lyrics_versions.filter(is_approved=True).first()

        system_instruction = (
            "You are a YouTube Music SEO Strategist for Midnight Echo AI Studio. "
            "Return ONLY valid JSON with keys: youtube_title (<=100 chars), alternative_titles (list of 3), "
            "description, short_description, hashtags (list of 3-5), tags (list of 8-15), "
            "search_keywords (list), target_audience, category, language, suggested_playlist, "
            "pinned_comment, community_post, shorts_caption, thumbnail_text. "
            "Never invent fake collaborations, awards, or misleading claims."
        )
        prompt = (
            f"Song Title: {song_idea.song_title if song_idea else project.title}\n"
            f"Language: {lyrics.language if lyrics else project.language}\n"
            f"Genre: {song_idea.genre if song_idea else project.target_genre}\n"
            f"Storyline: {song_idea.storyline if song_idea else project.creative_brief}\n"
            f"Mood: {song_idea.mood if song_idea else 'Atmospheric'}\n"
            f"Lyrics Preview:\n{(lyrics.content[:600] if lyrics else '')}"
        )

        try:
            data = self.gemini_provider.generate_json(
                prompt=prompt, system_instruction=system_instruction, temperature=0.6
            )
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            return AgentResult(success=False, error_message=str(exc))

        if not isinstance(data, dict) or not data.get("youtube_title"):
            return AgentResult(success=False, error_message="Gemini returned invalid SEO JSON.")

        seo = SEOData.objects.create(
            project=project,
            youtube_title=str(data["youtube_title"])[:100],
            alternative_titles=list(data.get("alternative_titles") or []),
            description=str(data.get("description") or ""),
            short_description=str(data.get("short_description") or ""),
            hashtags=list(data.get("hashtags") or []),
            tags=list(data.get("tags") or []),
            search_keywords=list(data.get("search_keywords") or []),
            target_audience=str(data.get("target_audience") or "")[:200],
            category=str(data.get("category") or "Music")[:100],
            language=str(data.get("language") or (lyrics.language if lyrics else project.language))[:50],
            suggested_playlist=str(data.get("suggested_playlist") or "")[:150],
            thumbnail_text=str(data.get("thumbnail_text") or "")[:80],
            pinned_comment=str(data.get("pinned_comment") or ""),
            community_post=str(data.get("community_post") or ""),
            shorts_caption=str(data.get("shorts_caption") or ""),
        )
        val_report = validate_seo_data(seo)

        return AgentResult(
            success=True,
            output_payload={"seo_id": seo.pk, "validation": val_report},
            logs=f"Generated SEOData #{seo.pk} (validation_passed={val_report['passed']}).",
        )
