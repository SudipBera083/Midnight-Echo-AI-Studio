from pathlib import Path
from django.db import transaction
from django.utils import timezone

from .models import ExecutionStatus, PipelineState, ProductionProject

ORDERED_PIPELINE_STAGES: tuple[str, ...] = (
    PipelineState.IDEA_RESEARCH,
    PipelineState.IDEA_GENERATION,
    PipelineState.IDEA_VALIDATION,
    PipelineState.LYRICS_GENERATION,
    PipelineState.LYRICS_VALIDATION,
    PipelineState.MUSIC_GENERATION,
    PipelineState.AUDIO_VALIDATION,
    PipelineState.VIDEO_STORYBOARD,
    PipelineState.VIDEO_GENERATION,
    PipelineState.VIDEO_ASSEMBLY,
    PipelineState.VIDEO_VALIDATION,
    PipelineState.THUMBNAIL_GENERATION,
    PipelineState.SEO_GENERATION,
    PipelineState.FINAL_APPROVAL,
    PipelineState.YOUTUBE_UPLOAD,
    PipelineState.YOUTUBE_SCHEDULING,
    PipelineState.PUBLISHED,
    PipelineState.ANALYTICS_MONITORING,
)

CONTROL_STATES: frozenset[str] = frozenset(
    {
        PipelineState.FAILED,
        PipelineState.PAUSED,
        PipelineState.WAITING_FOR_USER,
        PipelineState.RETRYING,
        PipelineState.CANCELLED,
    }
)


class InvalidTransitionError(ValueError):
    """Raised when a requested pipeline state transition is invalid."""


class PrerequisiteGateError(ValueError):
    """Raised when a downstream stage's prerequisite validation has not passed."""


def get_next_stage(current_stage: str) -> str | None:
    """Return the next ordered pipeline stage, or None if at the end."""
    if current_stage not in ORDERED_PIPELINE_STAGES:
        return None
    idx = ORDERED_PIPELINE_STAGES.index(current_stage)
    if idx + 1 >= len(ORDERED_PIPELINE_STAGES):
        return None
    return ORDERED_PIPELINE_STAGES[idx + 1]


def check_prerequisite_gate(project: ProductionProject, target_stage: str) -> tuple[bool, str]:
    """
    Verify that all upstream validation gates pass before entering target_stage.

    Never executes a downstream stage if its prerequisite validation failed.
    """
    if target_stage == PipelineState.LYRICS_GENERATION:
        if not project.song_ideas.filter(is_selected=True).exists():
            return False, "A selected SongIdea is required before lyrics generation."

    if target_stage == PipelineState.MUSIC_GENERATION:
        from agents.phase3 import is_placeholder_lyrics

        approved_lyrics = project.lyrics_versions.filter(is_approved=True).first()
        if (
            not approved_lyrics
            or is_placeholder_lyrics(approved_lyrics)
            or not approved_lyrics.validations.filter(passed=True, overall_score__gte=85.0).exists()
        ):
            return False, "Approved and validated non-placeholder lyrics (score >= 85) are required before music generation."

    if target_stage == PipelineState.AUDIO_VALIDATION:
        if not project.music_generations.filter(status="COMPLETED").exists():
            return False, "A completed MusicGeneration is required before audio validation."

    if target_stage == PipelineState.VIDEO_STORYBOARD:
        approved_music = project.music_generations.filter(is_approved=True).first()
        if not approved_music or not approved_music.validations.filter(passed=True).exists():
            return False, "Approved and validated audio is required before video storyboard."

    if target_stage == PipelineState.VIDEO_GENERATION:
        sb = project.storyboards.first()
        if not sb or not sb.scenes.exists():
            return False, "A VideoStoryboard with scenes is required before video scene generation."

    if target_stage == PipelineState.VIDEO_ASSEMBLY:
        sb = project.storyboards.first()
        if not sb:
            return False, "A VideoStoryboard is required before video assembly."
        scenes = list(sb.scenes.all())
        if not scenes:
            return False, "VideoStoryboard has no scenes to assemble."
        incomplete = [s.scene_number for s in scenes if s.status != ExecutionStatus.COMPLETED]
        if incomplete:
            return False, f"All storyboard scenes must complete before assembly (incomplete: {incomplete})."
        missing_files = [
            s.scene_number
            for s in scenes
            if not s.scene_file_path or not Path(s.scene_file_path).is_file()
        ]
        if missing_files:
            return False, f"Scene output file(s) missing on disk for scenes: {missing_files}."
        mg = sb.music_generation
        if not mg or mg.project_id != project.pk or not mg.is_approved:
            return False, "Approved MusicGeneration for this project is required before video assembly."
        if not mg.audio_file_path or not Path(mg.audio_file_path).is_file():
            return False, "Approved audio file is missing on disk."

    if target_stage in (PipelineState.THUMBNAIL_GENERATION, PipelineState.SEO_GENERATION):
        approved_video = project.video_generations.filter(is_approved=True).first()
        if not approved_video:
            return False, f"An approved VideoGeneration is required before {target_stage}."

    if target_stage == PipelineState.YOUTUBE_UPLOAD:
        if project.manual_final_approval_required and not project.final_approved:
            return False, "Manual final approval is required before YouTube upload."
        approved_video = project.video_generations.filter(is_approved=True).first()
        if not approved_video or not approved_video.validations.filter(passed=True).exists():
            return False, "Approved and validated final video is required before YouTube upload."
        if not project.thumbnails.filter(is_selected=True, validation_passed=True).exists():
            return False, "A selected and validated Thumbnail is required before YouTube upload."
        if not project.seo_entries.filter(is_approved=True, validation_passed=True).exists():
            return False, "Approved and validated SEOData is required before YouTube upload."
        if not project.publishing_jobs.filter(is_approved=True).exists():
            return False, "An approved PublishingJob is required before YouTube upload."

    return True, ""


def can_transition(
    project: ProductionProject,
    target_state: str,
    *,
    allow_desktop_audio_handoff: bool = False,
) -> tuple[bool, str]:
    """Validate whether project can transition from current_state to target_state."""
    current = project.current_state

    if current == PipelineState.CANCELLED:
        return False, "Cancelled projects cannot transition to another state."

    if target_state == current:
        return False, f"Project is already in state {current}."

    # Control state transitions
    if target_state in (PipelineState.PAUSED, PipelineState.FAILED, PipelineState.WAITING_FOR_USER, PipelineState.CANCELLED):
        return True, ""

    if target_state == PipelineState.RETRYING:
        if current not in (PipelineState.FAILED, PipelineState.PAUSED, PipelineState.WAITING_FOR_USER):
            return False, f"Cannot retry from state {current}."
        return True, ""

    # Resuming from PAUSED / FAILED / WAITING_FOR_USER / RETRYING back to previous_state or next stage
    if current in (PipelineState.PAUSED, PipelineState.FAILED, PipelineState.WAITING_FOR_USER, PipelineState.RETRYING):
        gate_ok, reason = check_prerequisite_gate(project, target_state)
        return gate_ok, reason

    # Narrowly scoped Desktop FULL_SONG_LOOP Audio-to-Video Handoff: IDEA_RESEARCH -> VIDEO_STORYBOARD
    if (
        allow_desktop_audio_handoff
        and current == PipelineState.IDEA_RESEARCH
        and target_state == PipelineState.VIDEO_STORYBOARD
    ):
        if not project.desktop_jobs.filter(job_type="FULL_SONG_LOOP").exists():
            return False, "A FULL_SONG_LOOP DesktopAutomationJob is required for audio-to-video handoff."
        if not project.lyrics_versions.filter(is_approved=True).exists():
            return False, "An approved LyricsVersion is required before video storyboard handoff."
        return check_prerequisite_gate(project, PipelineState.VIDEO_STORYBOARD)

    # Normal forward progression
    expected_next = get_next_stage(current)
    if target_state != expected_next:
        return False, f"Invalid forward transition from {current} to {target_state}. Expected {expected_next}."

    return check_prerequisite_gate(project, target_state)


@transaction.atomic
def transition_project(
    project: ProductionProject,
    target_state: str,
    error_message: str = "",
    *,
    allow_desktop_audio_handoff: bool = False,
) -> ProductionProject:
    """Atomically transition a ProductionProject to target_state with gate checks."""
    locked = ProductionProject.objects.select_for_update().get(pk=project.pk)
    allowed, reason = can_transition(
        locked,
        target_state,
        allow_desktop_audio_handoff=allow_desktop_audio_handoff,
    )
    if not allowed:
        if "required" in reason.lower():
            raise PrerequisiteGateError(reason)
        raise InvalidTransitionError(reason)

    if locked.current_state not in CONTROL_STATES:
        locked.previous_state = locked.current_state
    locked.current_state = target_state
    locked.error_message = error_message if target_state == PipelineState.FAILED else ""
    locked.updated_at = timezone.now()
    locked.save(update_fields=["previous_state", "current_state", "error_message", "updated_at"])
    return locked
