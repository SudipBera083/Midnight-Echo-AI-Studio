import json
import logging
from pathlib import Path
from typing import Any
from django.conf import settings
from django.db.models import Max

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from ai_providers.veo_provider import VeoVideoProvider
from studio.models import (
    ExecutionStatus,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoScene,
    VideoStoryboard,
)
from studio.security import redact_sensitive_text
from studio.storage import ensure_media_directories, get_project_artifact_path

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)

SONG_ANALYSIS_KEYS = (
    "song_theme",
    "core_story",
    "main_characters",
    "setting",
    "emotional_progression",
    "visual_symbolism",
    "color_palette",
    "cinematic_style",
    "narrative_structure",
    "chorus_visual_identity",
    "recurring_motifs",
    "scene_transitions",
    "ending_concept",
)

VISUAL_DIRECTION_KEYS = (
    "overall_visual_concept",
    "cinematic_treatment",
    "color_grading",
    "lighting",
    "camera_movement",
    "lens_and_composition",
    "character_appearance",
    "character_wardrobe",
    "locations",
    "environment",
    "atmosphere",
    "visual_symbolism",
    "continuity_rules",
    "scene_transitions",
    "aspect_ratio",
    "resolution_target",
)


def verify_audio_prerequisite(
    project: ProductionProject,
    music_generation: MusicGeneration | None = None,
) -> tuple[MusicGeneration | None, str]:
    """Verify an approved MusicGeneration with passing AudioValidation exists for `project`."""
    mg = music_generation or project.music_generations.filter(is_approved=True).first()
    if not mg:
        return None, "An approved MusicGeneration is required before video production."
    if mg.project_id != project.pk:
        return None, "Selected MusicGeneration does not belong to this project."
    if not mg.is_approved:
        return None, "Selected MusicGeneration must be approved before video production."
    if not mg.force_approved and not mg.validations.filter(passed=True).exists():
        return None, "Approved MusicGeneration must have a passing AudioValidation."
    return mg, ""


class SongAnalysisAgent(BaseAgent):
    name = "SongAnalysisAgent"
    stage = PipelineState.VIDEO_STORYBOARD
    provider_name = "gemini"
    target_phase = 4
    description = "Analyzes approved lyrics and music direction into visual themes and narrative progression."

    def __init__(self, gemini_provider: GeminiProvider | None = None) -> None:
        self.gemini_provider = gemini_provider

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        mg, err = verify_audio_prerequisite(project)
        if not mg:
            return AgentResult(success=False, error_message=err)

        lyrics = mg.lyrics_version
        song_idea = lyrics.song_idea or project.song_ideas.filter(is_selected=True).first()
        fallback = {
            "song_theme": song_idea.emotional_theme if song_idea else project.title,
            "core_story": song_idea.storyline if song_idea else project.creative_brief or project.title,
            "main_characters": ["Protagonist — reflective solitary wanderer"],
            "setting": "Rain-slicked midnight city streets and quiet lakeside dusk",
            "emotional_progression": "Quiet longing -> rising tension -> cathartic chorus -> peaceful resolution",
            "visual_symbolism": "Neon reflections, falling rain, glowing streetlights, drifting mist",
            "color_palette": "Deep midnight indigo, electric violet, warm amber highlights",
            "cinematic_style": "Anamorphic neo-noir atmospheric music video",
            "narrative_structure": "Parallel visual storytelling synced to song sections",
            "chorus_visual_identity": "Wide sweeping camera motion with dramatic rim lighting",
            "recurring_motifs": "Reflections on wet glass, warm lantern glow",
            "scene_transitions": "Smooth atmospheric crossfades and match-cuts on rhythm",
            "ending_concept": "Slow pull-back into dawn horizon as final notes fade",
        }

        analysis = fallback
        if getattr(settings, "GEMINI_API_KEY", None) or self.gemini_provider is not None:
            provider = self.gemini_provider or GeminiProvider()
            try:
                data = provider.generate_json(
                    prompt=(
                        f"Title: {project.title}\nLanguage: {lyrics.language}\n"
                        f"Genre: {mg.genre}\nMood: {mg.mood}\n"
                        f"Music Direction: {json.dumps(mg.music_direction)}\n"
                        f"Approved Lyrics:\n{lyrics.content}"
                    ),
                    system_instruction=(
                        "Return ONLY valid JSON with these exact keys: "
                        + ", ".join(SONG_ANALYSIS_KEYS)
                        + ". Never rewrite the lyrics."
                    ),
                    temperature=0.5,
                )
                if isinstance(data, dict):
                    analysis = {k: data.get(k) or fallback[k] for k in SONG_ANALYSIS_KEYS}
            except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
                logger.warning("SongAnalysisAgent fell back to structured analysis: %s", exc)

        artifact_path = get_project_artifact_path(
            "storyboards", project.production_id, "song_analysis.json"
        )
        artifact_path.write_text(json.dumps(analysis, indent=2), encoding="utf-8")

        return AgentResult(
            success=True,
            output_payload={"song_analysis": analysis, "music_generation_id": mg.pk},
            generated_files=[str(artifact_path)],
            logs="Generated song visual & narrative analysis.",
        )


class VideoCreativeDirectorAgent(BaseAgent):
    name = "VideoCreativeDirectorAgent"
    stage = PipelineState.VIDEO_STORYBOARD
    provider_name = "gemini"
    target_phase = 4
    description = "Creates 16-field visual direction with strict character, wardrobe, and location continuity."

    def __init__(self, gemini_provider: GeminiProvider | None = None) -> None:
        self.gemini_provider = gemini_provider

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}
        mg, err = verify_audio_prerequisite(project)
        if not mg:
            return AgentResult(success=False, error_message=err)

        song_analysis = payload.get("song_analysis") or {}
        aspect_ratio = payload.get("aspect_ratio", "16:9")
        video_style = payload.get("video_style", "cinematic storytelling")

        fallback = {
            "overall_visual_concept": f"{video_style} visual narrative for '{project.title}'",
            "cinematic_treatment": song_analysis.get("cinematic_style", "Anamorphic filmic look, shallow DOF"),
            "color_grading": song_analysis.get("color_palette", "Deep charcoal shadows, purple-blue midtones, warm amber skin tones"),
            "lighting": "Motivated practical streetlamps, soft volumetric haze, golden-hour rim light",
            "camera_movement": "Slow stabilized gimbal pushes, subtle handheld intimacy in verses, sweeping crane in chorus",
            "lens_and_composition": "35mm/50mm anamorphic framing, rule of thirds, foreground depth elements",
            "character_appearance": "Single consistent protagonist: mid-20s expressive artist with dark windswept hair",
            "character_wardrobe": "Dark charcoal tailored overcoat over muted slate knitwear (maintained across all scenes)",
            "locations": [song_analysis.get("setting", "Rain-lit city avenue & rooftop overlook")],
            "environment": "Atmospheric night-to-dawn urban & natural landscapes",
            "atmosphere": "Dreamy, emotionally resonant, subtle mist and rain particles",
            "visual_symbolism": song_analysis.get("visual_symbolism", "Glowing reflections symbolizing memory"),
            "continuity_rules": "Maintain exact protagonist appearance, wardrobe, and color grade across every scene.",
            "scene_transitions": song_analysis.get("scene_transitions", "Beat-synced crossfades"),
            "aspect_ratio": aspect_ratio,
            "resolution_target": "1920x1080" if aspect_ratio == "16:9" else "1080x1920",
        }

        direction = fallback
        if getattr(settings, "GEMINI_API_KEY", None) or self.gemini_provider is not None:
            provider = self.gemini_provider or GeminiProvider()
            try:
                data = provider.generate_json(
                    prompt=(
                        f"Project: {project.title} ({mg.lyrics_version.language}, {mg.genre})\n"
                        f"Style: {video_style}\nAspect Ratio: {aspect_ratio}\n"
                        f"Song Analysis: {json.dumps(song_analysis)}"
                    ),
                    system_instruction=(
                        "Return ONLY valid JSON with these exact 16 keys: "
                        + ", ".join(VISUAL_DIRECTION_KEYS)
                    ),
                    temperature=0.5,
                )
                if isinstance(data, dict):
                    direction = {k: data.get(k) or fallback[k] for k in VISUAL_DIRECTION_KEYS}
                    direction["aspect_ratio"] = aspect_ratio
            except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
                logger.warning("VideoCreativeDirectorAgent fell back to structured defaults: %s", exc)

        return AgentResult(
            success=True,
            output_payload={"visual_direction": direction},
            logs="Generated 16-field video creative direction.",
        )


def _partition_duration_into_scenes(total_seconds: float, preferred_clip: int = 8) -> list[tuple[float, float]]:
    """Break total audio duration into Veo-compatible scene intervals (preferring 8s clips)."""
    total = max(4.0, float(total_seconds))
    intervals: list[tuple[float, float]] = []
    cursor = 0.0
    while cursor < total - 0.01:
        remaining = total - cursor
        step = float(preferred_clip) if remaining >= preferred_clip else round(remaining, 2)
        if step < 2.0 and intervals:
            # Merge tiny tail into previous clip
            prev_start, _ = intervals[-1]
            intervals[-1] = (prev_start, round(total, 2))
            break
        end = round(min(total, cursor + step), 2)
        intervals.append((round(cursor, 2), end))
        cursor = end
    return intervals


def generate_visual_references(
    storyboard: VideoStoryboard,
    image_provider: GeminiImageProvider | None = None,
) -> list[dict[str, Any]]:
    """Generate reference images for character, wardrobe, and location when ImageProvider is enabled."""
    provider = image_provider or GeminiImageProvider()
    health = provider.check_health()
    if health["status"] != "configured":
        assets = [
            {
                "role": "character_and_location_references",
                "status": health["status"],
                "limitation": health.get("message") or "Image provider not configured; text continuity rules enforced.",
                "file_path": "",
            }
        ]
        storyboard.reference_assets = assets
        storyboard.save(update_fields=["reference_assets", "updated_at"])
        return assets

    direction = storyboard.visual_direction or {}
    specs = [
        ("protagonist", f"Cinematic character sheet: {direction.get('character_appearance')}, wearing {direction.get('character_wardrobe')}, {direction.get('lighting')}"),
        ("location", f"Establishing environment concept art: {direction.get('environment')}, {direction.get('color_grading')}, {direction.get('atmosphere')}"),
    ]
    ensure_media_directories()
    ref_dir = (
        Path(settings.MEDIA_ROOT)
        / "storyboards"
        / str(storyboard.project.production_id)
        / f"references_v{storyboard.version_number}"
    )
    assets: list[dict[str, Any]] = []
    for role, prompt in specs:
        target = ref_dir / f"{role}.png"
        try:
            saved_path = provider.generate_image(prompt, str(target), aspect_ratio=storyboard.aspect_ratio)
            assets.append({"role": role, "status": "generated", "prompt": prompt, "file_path": saved_path})
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            assets.append({"role": role, "status": "failed", "error": str(exc), "file_path": ""})

    storyboard.reference_assets = assets
    storyboard.save(update_fields=["reference_assets", "updated_at"])
    return assets


class VideoDirectorAgent(BaseAgent):
    name = "VideoDirectorAgent"
    stage = PipelineState.VIDEO_STORYBOARD
    provider_name = "gemini"
    target_phase = 4
    description = "Builds SongAnalysis, VideoCreativeDirector direction, visual references, and VideoStoryboard."

    def __init__(
        self,
        gemini_provider: GeminiProvider | None = None,
        image_provider: GeminiImageProvider | None = None,
    ) -> None:
        self.gemini_provider = gemini_provider
        self.image_provider = image_provider

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}
        mg, err = verify_audio_prerequisite(project)
        if not mg:
            return AgentResult(success=False, error_message=err)

        analysis_res = SongAnalysisAgent(self.gemini_provider).run(context)
        if not analysis_res.success:
            return analysis_res
        song_analysis = analysis_res.output_payload["song_analysis"]

        dir_ctx = AgentContext(
            project=project,
            stage=context.stage,
            input_payload={**payload, "song_analysis": song_analysis},
        )
        dir_res = VideoCreativeDirectorAgent(self.gemini_provider).run(dir_ctx)
        if not dir_res.success:
            return dir_res
        visual_direction = dir_res.output_payload["visual_direction"]

        total_duration = float(mg.duration_seconds or mg.target_duration_seconds or 24.0)
        aspect_ratio = payload.get("aspect_ratio", visual_direction.get("aspect_ratio", "16:9"))
        intervals = _partition_duration_into_scenes(total_duration, preferred_clip=8)

        sections = list((mg.lyrics_version.structured_sections or {}).keys()) or ["INTRO", "VERSE 1", "CHORUS", "OUTRO"]
        max_ver = project.storyboards.aggregate(m=Max("version_number"))["m"] or 0
        next_ver = max_ver + 1

        storyboard = VideoStoryboard.objects.create(
            project=project,
            music_generation=mg,
            version_number=next_ver,
            aspect_ratio=aspect_ratio,
            song_analysis=song_analysis,
            visual_direction=visual_direction,
            character_bible={
                "appearance": visual_direction.get("character_appearance", ""),
                "wardrobe": visual_direction.get("character_wardrobe", ""),
                "continuity_rules": visual_direction.get("continuity_rules", ""),
            },
            visual_style=str(visual_direction.get("cinematic_treatment", ""))[:200],
            total_duration_seconds=total_duration,
        )

        ref_assets = generate_visual_references(storyboard, image_provider=self.image_provider)
        ref_paths = [a["file_path"] for a in ref_assets if a.get("file_path")]

        for idx, (start_t, end_t) in enumerate(intervals, start=1):
            sec_name = sections[(idx - 1) % len(sections)]
            intensity = "high" if "CHORUS" in sec_name else "medium"
            char_desc = visual_direction.get("character_appearance", "")
            wardrobe = visual_direction.get("character_wardrobe", "")
            location = (visual_direction.get("locations") or ["Atmospheric night avenue"])[0]
            cam = visual_direction.get("camera_movement", "Smooth cinematic dolly")
            lighting = visual_direction.get("lighting", "Moody atmospheric lighting")
            palette = visual_direction.get("color_grading", "Midnight purple and blue")
            style = visual_direction.get("cinematic_treatment", "Anamorphic film")

            veo_prompt = (
                f"Cinematic music video scene ({sec_name}), {style}. "
                f"Subject: {char_desc}, wearing {wardrobe}. "
                f"Location: {location}. Camera: {cam}. Lighting: {lighting}. Color palette: {palette}. "
                f"Emotional intensity: {intensity}. Silent visual clip with strict character continuity."
            )

            VideoScene.objects.create(
                storyboard=storyboard,
                scene_number=idx,
                scene_title=f"Scene {idx} — {sec_name}",
                start_time_seconds=start_t,
                end_time_seconds=end_t,
                narrative_purpose=f"Visualizes {sec_name} ({song_analysis.get('song_theme', '')})",
                lyrics_section=sec_name,
                emotional_intensity=intensity,
                visual_description=f"{sec_name}: {char_desc} in {location}",
                characters=[char_desc],
                environment=str(location)[:255],
                camera_movement=str(cam)[:150],
                lighting=str(lighting)[:150],
                color_palette=str(palette)[:200],
                cinematic_style=str(style)[:150],
                transition=str(visual_direction.get("scene_transitions", "crossfade"))[:100],
                video_prompt=veo_prompt,
                reference_requirements=["protagonist", "location"],
                reference_image_paths=ref_paths,
                status=ExecutionStatus.PENDING,
            )

        sb_path = get_project_artifact_path(
            "storyboards", project.production_id, f"storyboard_v{next_ver}.json"
        )
        sb_path.write_text(
            json.dumps(
                {
                    "storyboard_id": storyboard.pk,
                    "version_number": next_ver,
                    "total_duration_seconds": total_duration,
                    "scene_count": len(intervals),
                    "song_analysis": song_analysis,
                    "visual_direction": visual_direction,
                    "reference_assets": ref_assets,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        storyboard.storyboard_file_path = str(sb_path)
        storyboard.save(update_fields=["storyboard_file_path", "updated_at"])

        return AgentResult(
            success=True,
            output_payload={
                "storyboard_id": storyboard.pk,
                "version_number": next_ver,
                "scene_count": len(intervals),
                "total_duration_seconds": total_duration,
                "reference_assets": ref_assets,
            },
            generated_files=[str(sb_path)],
            logs=f"Created VideoStoryboard v{next_ver} with {len(intervals)} scenes covering {total_duration}s.",
        )


class VideoProductionAgent(BaseAgent):
    name = "VideoProductionAgent"
    stage = PipelineState.VIDEO_GENERATION
    provider_name = "veo"
    target_phase = 4
    description = "Generates individual VideoScene clips via Google Veo with scene-level retries and idempotency."

    def __init__(self, veo_provider: VeoVideoProvider | None = None) -> None:
        self.veo_provider = veo_provider or VeoVideoProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        payload = context.input_payload or {}
        storyboard_id = payload.get("storyboard_id")
        scene_id = payload.get("scene_id")
        force_regenerate = bool(payload.get("force", False))

        storyboard = (
            project.storyboards.filter(pk=storyboard_id).first()
            if storyboard_id
            else project.storyboards.first()
        )
        if not storyboard:
            return AgentResult(success=False, error_message="No VideoStoryboard found for this project.")

        scenes_qs = storyboard.scenes.filter(pk=scene_id) if scene_id else storyboard.scenes.all()
        scenes = list(scenes_qs.order_by("scene_number"))
        if not scenes:
            return AgentResult(success=False, error_message="No VideoScene records found to generate.")

        ensure_media_directories()
        scenes_dir = (
            Path(settings.MEDIA_ROOT)
            / "video_scenes"
            / str(project.production_id)
            / f"storyboard_v{storyboard.version_number}"
        )
        scenes_dir.mkdir(parents=True, exist_ok=True)

        generated_ids: list[int] = []
        failed_scenes: list[dict[str, Any]] = []
        generated_files: list[str] = []

        for scene in scenes:
            # Never overwrite or discard already completed/approved scenes unless explicitly forced on a single scene
            if scene.status == ExecutionStatus.COMPLETED and scene.scene_file_path and not force_regenerate:
                generated_ids.append(scene.pk)
                continue
            if scene.is_approved and not force_regenerate:
                generated_ids.append(scene.pk)
                continue

            idem_key = f"sb{storyboard.pk}_sc{scene.scene_number}_{len(list(scenes_dir.glob(f'scene_{scene.scene_number}_*.mp4'))) + 1}"
            if payload.get("idempotency_key") and scene_id:
                idem_key = str(payload["idempotency_key"])
                if VideoScene.objects.filter(idempotency_key=idem_key, status=ExecutionStatus.COMPLETED).exists():
                    generated_ids.append(scene.pk)
                    continue

            attempt_idx = len(list(scenes_dir.glob(f"scene_{scene.scene_number}_*.mp4"))) + 1
            dest_path = scenes_dir / f"scene_{scene.scene_number}_attempt{attempt_idx}.mp4"
            clip_duration = max(4.0, scene.end_time_seconds - scene.start_time_seconds)

            scene.status = ExecutionStatus.RUNNING
            scene.error_message = ""
            scene.save(update_fields=["status", "error_message", "updated_at"])

            try:
                res = self.veo_provider.generate_scene(
                    {
                        "prompt": scene.video_prompt,
                        "aspect_ratio": storyboard.aspect_ratio,
                        "duration_seconds": clip_duration,
                        "reference_image_path": scene.reference_image_paths[0] if scene.reference_image_paths else None,
                        "model": payload.get("model") or self.veo_provider.model,
                    },
                    str(dest_path),
                )
                scene.scene_file_path = res["file_path"]
                scene.provider_request_id = res.get("request_id", "")
                scene.model_used = res.get("model", self.veo_provider.model)
                scene.idempotency_key = idem_key
                scene.status = ExecutionStatus.COMPLETED
                scene.save()
                generated_ids.append(scene.pk)
                generated_files.append(scene.scene_file_path)
            except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
                safe_err = redact_sensitive_text(str(exc))
                scene.status = ExecutionStatus.FAILED
                scene.error_message = safe_err
                scene.save(update_fields=["status", "error_message", "updated_at"])
                failed_scenes.append({"scene_id": scene.pk, "scene_number": scene.scene_number, "error": safe_err})

        if failed_scenes:
            return AgentResult(
                success=False,
                output_payload={
                    "storyboard_id": storyboard.pk,
                    "completed_scene_ids": generated_ids,
                    "failed_scenes": failed_scenes,
                },
                generated_files=generated_files,
                error_message=failed_scenes[0]["error"],
                logs=f"Generated {len(generated_ids)} scenes; {len(failed_scenes)} failed.",
            )

        return AgentResult(
            success=True,
            output_payload={
                "storyboard_id": storyboard.pk,
                "completed_scene_ids": generated_ids,
                "failed_scenes": [],
            },
            generated_files=generated_files,
            logs=f"All {len(generated_ids)} scenes ready for assembly.",
        )
