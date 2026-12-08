from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any
from django.core.cache import cache
from django.utils import timezone

from agents.base import AgentContext, AgentResult
from agents.phase2 import (
    CreativeDirectorAgent,
    LyricsCriticAgent,
    LyricsWriterAgent,
    YouTubeResearchAgent,
    run_lyrics_with_critic_loop,
)
from agents.phase3 import AudioValidationAgent, MusicProductionAgent
from agents.phase4 import VideoDirectorAgent, VideoProductionAgent
from agents.phase5 import SEOAgent, ThumbnailAgent, ThumbnailValidationAgent
from agents.phase6 import AnalyticsAgent, sync_analytics_data
from agents.publishing import PublishingAgent
from agents.video_assembly import VideoAssemblyAgent, VideoValidationAgent
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from .models import (
    AgentExecution,
    ExecutionStatus,
    PipelineState,
    ProductionProject,
)
from .security import redact_sensitive_text
from .state_machine import (
    InvalidTransitionError,
    PrerequisiteGateError,
    check_prerequisite_gate,
    get_next_stage,
    transition_project,
)

logger = logging.getLogger(__name__)


class FailureCategory:
    RETRYABLE = "RETRYABLE"
    USER_ACTION_REQUIRED = "USER_ACTION_REQUIRED"
    TERMINAL = "TERMINAL"


@dataclass
class StageResult:
    status: str
    production_project_id: int
    stage: str
    execution_id: int | None
    output_artifact: dict[str, Any]
    error: str
    started_at: datetime
    completed_at: datetime
    failure_category: str = ""
    retryable: bool = False
    user_action_required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "production_project_id": self.production_project_id,
            "stage": self.stage,
            "execution_id": self.execution_id,
            "output_artifact": self.output_artifact,
            "error": self.error,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat(),
            "failure_category": self.failure_category,
            "retryable": self.retryable,
            "user_action_required": self.user_action_required,
        }


def classify_failure(error_message: str, failed_attempts: int = 0, max_retries: int = 3) -> str:
    """
    Classify a failure into FailureCategory:
    - USER_ACTION_REQUIRED: credentials, OAuth, permissions, quota, disabled provider, approvals
    - TERMINAL: invalid input, corrupt artifacts, unsupported operations, exhausted retries
    - RETRYABLE: connection errors, timeouts, temporary 5xx
    """
    msg = (error_message or "").lower()
    if any(
        kw in msg
        for kw in (
            "unconfigured",
            "disabled",
            "=false",
            "not configured",
            "api_key",
            "oauth",
            "permission",
            "unauthorized",
            "quota",
            "approval",
            "required",
        )
    ):
        return FailureCategory.USER_ACTION_REQUIRED
    if any(
        kw in msg
        for kw in (
            "corrupt",
            "invalid",
            "unsupported",
            "safety",
            "blocked",
            "empty",
            "not found on path",
            "does not exist",
            "exhausted",
        )
    ):
        return FailureCategory.TERMINAL
    if failed_attempts >= max_retries:
        return FailureCategory.TERMINAL
    if any(kw in msg for kw in ("timeout", "timed out", "connection", "503", "502", "504", "reset", "transient")):
        return FailureCategory.RETRYABLE
    return FailureCategory.TERMINAL


class ProductionOrchestrator:
    """
    Central coordinator for the Midnight Echo AI Studio production pipeline.

    Coordinates existing Phase 2–6 agents, enforces prerequisite & approval gates,
    prevents duplicate executions, preserves completed artifacts, and classifies
    failures for safe recovery.
    """

    def __init__(self, agent_overrides: dict[str, Any] | None = None, max_retries: int = 3) -> None:
        self.agent_overrides = agent_overrides or {}
        self.max_retries = max_retries

    def _get_agent(self, key: str, default_factory):
        return self.agent_overrides.get(key) or default_factory()

    def _existing_completed_artifact(self, project: ProductionProject, stage: str) -> dict[str, Any] | None:
        """Return existing completed/approved artifact for idempotent stage skipping."""
        if stage == PipelineState.IDEA_RESEARCH:
            rep = project.research_reports.filter(status="completed").first()
            if rep:
                return {"report_id": rep.pk, "reused": True}
        elif stage == PipelineState.IDEA_GENERATION:
            ideas = project.song_ideas.all()
            if ideas.exists():
                return {"count": ideas.count(), "reused": True}
        elif stage == PipelineState.LYRICS_GENERATION:
            lv = project.lyrics_versions.filter(is_approved=True).first()
            if lv:
                return {"lyrics_version_id": lv.pk, "reused": True}
        elif stage == PipelineState.MUSIC_GENERATION:
            mg = project.music_generations.filter(is_approved=True, status=ExecutionStatus.COMPLETED).first()
            if mg:
                return {"music_generation_id": mg.pk, "reused": True}
        elif stage == PipelineState.AUDIO_VALIDATION:
            mg = project.music_generations.filter(is_approved=True).first()
            if mg and mg.validations.filter(passed=True).exists():
                return {"validation_id": mg.validations.filter(passed=True).first().pk, "reused": True}
        elif stage == PipelineState.VIDEO_STORYBOARD:
            sb = project.storyboards.first()
            if sb:
                return {"storyboard_id": sb.pk, "reused": True}
        elif stage == PipelineState.VIDEO_ASSEMBLY:
            vg = project.video_generations.filter(is_approved=True, status=ExecutionStatus.COMPLETED).first()
            if vg:
                return {"video_generation_id": vg.pk, "reused": True}
        elif stage == PipelineState.VIDEO_VALIDATION:
            vg = project.video_generations.filter(is_approved=True).first()
            if vg and vg.validations.filter(passed=True).exists():
                return {"validation_id": vg.validations.filter(passed=True).first().pk, "reused": True}
        elif stage == PipelineState.YOUTUBE_UPLOAD:
            job = project.publishing_jobs.filter(status=ExecutionStatus.COMPLETED, youtube_video__isnull=False).first()
            if job:
                return {
                    "publishing_job_id": job.pk,
                    "youtube_video_id": job.youtube_video.youtube_video_id,
                    "reused": True,
                }
        return None

    def _check_approval_gate_for_stage(self, project: ProductionProject, stage: str) -> str | None:
        """Return a user-action message if human approval is required at this stage."""
        if stage == PipelineState.IDEA_VALIDATION and not project.song_ideas.filter(is_selected=True).exists():
            return "Select a SongIdea before proceeding to lyrics generation."
        if stage == PipelineState.FINAL_APPROVAL and not project.publishing_jobs.filter(is_approved=True).exists():
            return "Explicit user approval of the publishing preview is required before YouTube upload."
        return None

    def execute_stage(
        self,
        project: ProductionProject,
        stage: str | None = None,
        payload: dict[str, Any] | None = None,
        force: bool = False,
        celery_task_id: str = "",
    ) -> StageResult:
        started_at = timezone.now()
        target_stage = stage or project.current_state
        data = payload or {}

        if project.current_state == PipelineState.CANCELLED:
            return StageResult(
                status=PipelineState.CANCELLED,
                production_project_id=project.pk,
                stage=target_stage,
                execution_id=None,
                output_artifact={},
                error="Project is cancelled and cannot execute further stages.",
                started_at=started_at,
                completed_at=timezone.now(),
            )

        if project.current_state == PipelineState.PAUSED:
            return StageResult(
                status=PipelineState.PAUSED,
                production_project_id=project.pk,
                stage=target_stage,
                execution_id=None,
                output_artifact={},
                error="Project is paused. Resume before executing stages.",
                started_at=started_at,
                completed_at=timezone.now(),
                user_action_required=True,
            )

        lock_key = f"midnight_echo:orchestrator:project:{project.pk}:stage:{target_stage}"
        if not cache.add(lock_key, celery_task_id or "orchestrator", timeout=600):
            return StageResult(
                status="skipped",
                production_project_id=project.pk,
                stage=target_stage,
                execution_id=None,
                output_artifact={},
                error=f"Stage {target_stage} is already locked/running for project {project.pk}.",
                started_at=started_at,
                completed_at=timezone.now(),
            )

        try:
            gate_ok, gate_reason = check_prerequisite_gate(project, target_stage)
            if not gate_ok:
                transition_project(project, PipelineState.WAITING_FOR_USER, error_message=gate_reason)
                return StageResult(
                    status=PipelineState.WAITING_FOR_USER,
                    production_project_id=project.pk,
                    stage=target_stage,
                    execution_id=None,
                    output_artifact={},
                    error=gate_reason,
                    started_at=started_at,
                    completed_at=timezone.now(),
                    failure_category=FailureCategory.USER_ACTION_REQUIRED,
                    user_action_required=True,
                )

            approval_msg = self._check_approval_gate_for_stage(project, target_stage)
            if approval_msg:
                transition_project(project, PipelineState.WAITING_FOR_USER, error_message=approval_msg)
                return StageResult(
                    status=PipelineState.WAITING_FOR_USER,
                    production_project_id=project.pk,
                    stage=target_stage,
                    execution_id=None,
                    output_artifact={},
                    error=approval_msg,
                    started_at=started_at,
                    completed_at=timezone.now(),
                    failure_category=FailureCategory.USER_ACTION_REQUIRED,
                    user_action_required=True,
                )

            if not force:
                reused = self._existing_completed_artifact(project, target_stage)
                if reused is not None:
                    return StageResult(
                        status=ExecutionStatus.COMPLETED,
                        production_project_id=project.pk,
                        stage=target_stage,
                        execution_id=None,
                        output_artifact=reused,
                        error="",
                        started_at=started_at,
                        completed_at=timezone.now(),
                    )

            ctx = AgentContext(
                project=project,
                stage=target_stage,
                input_payload=data,
                celery_task_id=celery_task_id,
            )
            agent_res = self._dispatch_stage_agent(project, target_stage, ctx)
            latest_exec = AgentExecution.objects.filter(project=project, stage=target_stage).first()

            if not agent_res.success:
                err_msg = redact_sensitive_text(agent_res.error_message or "Stage execution failed.")
                failed_count = AgentExecution.objects.filter(
                    project=project, stage=target_stage, status=ExecutionStatus.FAILED
                ).count()
                category = classify_failure(err_msg, failed_attempts=failed_count, max_retries=self.max_retries)
                retryable = category == FailureCategory.RETRYABLE
                user_req = category == FailureCategory.USER_ACTION_REQUIRED
                next_ctrl = PipelineState.WAITING_FOR_USER if user_req else PipelineState.FAILED
                transition_project(project, next_ctrl, error_message=err_msg)
                return StageResult(
                    status=next_ctrl,
                    production_project_id=project.pk,
                    stage=target_stage,
                    execution_id=latest_exec.pk if latest_exec else None,
                    output_artifact=agent_res.output_payload,
                    error=err_msg,
                    started_at=started_at,
                    completed_at=timezone.now(),
                    failure_category=category,
                    retryable=retryable,
                    user_action_required=user_req,
                )

            return StageResult(
                status=ExecutionStatus.COMPLETED,
                production_project_id=project.pk,
                stage=target_stage,
                execution_id=latest_exec.pk if latest_exec else None,
                output_artifact=agent_res.output_payload,
                error="",
                started_at=started_at,
                completed_at=timezone.now(),
            )
        except Exception as exc:
            safe_err = redact_sensitive_text(str(exc))
            failed_count = AgentExecution.objects.filter(
                project=project, stage=target_stage, status=ExecutionStatus.FAILED
            ).count()
            category = classify_failure(safe_err, failed_attempts=failed_count, max_retries=self.max_retries)
            retryable = category == FailureCategory.RETRYABLE
            user_req = category == FailureCategory.USER_ACTION_REQUIRED
            next_ctrl = PipelineState.WAITING_FOR_USER if user_req else PipelineState.FAILED
            if project.current_state != next_ctrl:
                transition_project(project, next_ctrl, error_message=safe_err)
            latest_exec = AgentExecution.objects.filter(project=project, stage=target_stage).first()
            return StageResult(
                status=next_ctrl,
                production_project_id=project.pk,
                stage=target_stage,
                execution_id=latest_exec.pk if latest_exec else None,
                output_artifact={},
                error=safe_err,
                started_at=started_at,
                completed_at=timezone.now(),
                failure_category=category,
                retryable=retryable,
                user_action_required=user_req,
            )
        finally:
            cache.delete(lock_key)

    def _dispatch_stage_agent(self, project: ProductionProject, stage: str, ctx: AgentContext) -> AgentResult:
        if stage == PipelineState.IDEA_RESEARCH:
            return self._get_agent("research", YouTubeResearchAgent).execute_with_tracking(ctx)
        if stage == PipelineState.IDEA_GENERATION:
            return self._get_agent("creative_director", CreativeDirectorAgent).execute_with_tracking(ctx)
        if stage == PipelineState.LYRICS_GENERATION:
            return self._get_agent("lyrics_writer", LyricsWriterAgent).execute_with_tracking(ctx)
        if stage == PipelineState.LYRICS_VALIDATION:
            if "writer" in self.agent_overrides or "critic" in self.agent_overrides or ctx.input_payload.get("with_critic_loop"):
                idea = project.song_ideas.filter(is_selected=True).first()
                loop_res = run_lyrics_with_critic_loop(
                    project,
                    song_idea=idea,
                    writer=self.agent_overrides.get("lyrics_writer"),
                    critic=self.agent_overrides.get("lyrics_critic"),
                )
                return AgentResult(
                    success=bool(loop_res.get("success") and loop_res.get("passed")),
                    output_payload=loop_res,
                    error_message=loop_res.get("error_message", "")
                    if not loop_res.get("passed")
                    else "",
                )
            return self._get_agent("lyrics_critic", LyricsCriticAgent).execute_with_tracking(ctx)
        if stage == PipelineState.MUSIC_GENERATION:
            return self._get_agent("music_production", MusicProductionAgent).execute_with_tracking(ctx)
        if stage == PipelineState.AUDIO_VALIDATION:
            return self._get_agent("audio_validation", AudioValidationAgent).execute_with_tracking(ctx)
        if stage == PipelineState.VIDEO_STORYBOARD:
            return self._get_agent("video_director", VideoDirectorAgent).execute_with_tracking(ctx)
        if stage == PipelineState.VIDEO_GENERATION:
            return self._get_agent("video_production", VideoProductionAgent).execute_with_tracking(ctx)
        if stage == PipelineState.VIDEO_ASSEMBLY:
            return self._get_agent("video_assembly", VideoAssemblyAgent).execute_with_tracking(ctx)
        if stage == PipelineState.VIDEO_VALIDATION:
            return self._get_agent("video_validation", VideoValidationAgent).execute_with_tracking(ctx)
        if stage == PipelineState.THUMBNAIL_GENERATION:
            thumb_res = self._get_agent("thumbnail", ThumbnailAgent).execute_with_tracking(ctx)
            if not thumb_res.success:
                return thumb_res
            val_agent = self._get_agent("thumbnail_validation", ThumbnailValidationAgent)
            for tid in thumb_res.output_payload.get("created_thumbnail_ids", []):
                val_agent.execute_with_tracking(
                    AgentContext(project=project, stage=stage, input_payload={"thumbnail_id": tid})
                )
            return thumb_res
        if stage == PipelineState.SEO_GENERATION:
            return self._get_agent("seo", SEOAgent).execute_with_tracking(ctx)
        if stage == PipelineState.YOUTUBE_UPLOAD:
            return self._get_agent("publishing", PublishingAgent).execute_with_tracking(ctx)
        if stage in (PipelineState.PUBLISHED, PipelineState.ANALYTICS_MONITORING):
            if "analytics_provider" in self.agent_overrides:
                provider = self.agent_overrides["analytics_provider"]
                today = timezone.now().date()
                job = sync_analytics_data(provider, today, today)
                if job.status != ExecutionStatus.COMPLETED:
                    return AgentResult(success=False, error_message=job.error_message)
            return self._get_agent("analytics", AnalyticsAgent).execute_with_tracking(ctx)
        if stage in (PipelineState.IDEA_VALIDATION, PipelineState.FINAL_APPROVAL, PipelineState.YOUTUBE_SCHEDULING):
            return AgentResult(success=True, output_payload={"stage": stage, "status": "gate_passed"})
        raise ValueError(f"Unsupported pipeline stage: {stage}")

    def advance_pipeline(self, project: ProductionProject, payload: dict[str, Any] | None = None) -> StageResult:
        """Execute current stage; if completed and next stage gate passes, advance project state."""
        res = self.execute_stage(project, stage=project.current_state, payload=payload)
        if res.status == ExecutionStatus.COMPLETED:
            next_stage = get_next_stage(project.current_state)
            if next_stage:
                try:
                    transition_project(project, next_stage)
                except (InvalidTransitionError, PrerequisiteGateError) as exc:
                    transition_project(project, PipelineState.WAITING_FOR_USER, error_message=str(exc))
                    res.status = PipelineState.WAITING_FOR_USER
                    res.error = str(exc)
                    res.user_action_required = True
        return res

    def pause(self, project: ProductionProject) -> ProductionProject:
        return transition_project(project, PipelineState.PAUSED)

    def resume(self, project: ProductionProject) -> ProductionProject:
        target = project.previous_state or PipelineState.IDEA_RESEARCH
        return transition_project(project, target)

    def retry(self, project: ProductionProject, payload: dict[str, Any] | None = None) -> StageResult:
        now = timezone.now()
        target = project.previous_state or PipelineState.IDEA_RESEARCH
        failed_count = AgentExecution.objects.filter(
            project=project, stage=target, status=ExecutionStatus.FAILED
        ).count()
        if failed_count >= self.max_retries:
            return StageResult(
                status=PipelineState.FAILED,
                production_project_id=project.pk,
                stage=target,
                execution_id=None,
                output_artifact={},
                error=f"Maximum retry limit ({self.max_retries}) exhausted for stage {target}.",
                started_at=now,
                completed_at=now,
                failure_category=FailureCategory.TERMINAL,
                retryable=False,
                user_action_required=False,
            )
        updated = transition_project(project, PipelineState.RETRYING)
        updated = transition_project(updated, target)
        return self.execute_stage(updated, stage=target, payload=payload, force=False)

    def cancel(self, project: ProductionProject) -> ProductionProject:
        return transition_project(project, PipelineState.CANCELLED)
