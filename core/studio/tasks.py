from datetime import date, timedelta
import logging
from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

from agents.base import AgentContext, PhaseNotImplementedError
from agents.phase2 import run_lyrics_with_critic_loop
from agents.phase3 import AudioValidationAgent, MusicProductionAgent
from agents.phase4 import VideoDirectorAgent, VideoProductionAgent
from agents.phase5 import SEOAgent, ThumbnailAgent, ThumbnailValidationAgent
from agents.phase6 import AnalyticsAgent, compute_performance_profile, sync_analytics_data
from agents.publishing import PublishingAgent
from agents.video_assembly import VideoAssemblyAgent, VideoValidationAgent
from agents.registry import AGENT_BY_STAGE
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from .models import ExecutionStatus, MusicGeneration, PipelineState, ProductionProject, Thumbnail, VideoGeneration, YouTubeVideo
from .security import redact_sensitive_text
from .state_machine import check_prerequisite_gate, transition_project

logger = logging.getLogger(__name__)


def _stage_already_completed(project: ProductionProject, stage: str) -> bool:
    """Avoid repeating completed Phase 2 stages unless forced."""
    if stage == PipelineState.IDEA_RESEARCH:
        return project.research_reports.filter(status="completed").exists()
    if stage == PipelineState.IDEA_GENERATION:
        return project.song_ideas.exists()
    if stage == PipelineState.LYRICS_GENERATION:
        return project.lyrics_versions.filter(is_approved=True).exists()
    if stage == PipelineState.LYRICS_VALIDATION:
        approved = project.lyrics_versions.filter(is_approved=True).first()
        return bool(approved and approved.validations.filter(passed=True).exists())
    if stage == PipelineState.MUSIC_GENERATION:
        return project.music_generations.filter(is_approved=True).exists()
    if stage == PipelineState.AUDIO_VALIDATION:
        approved_music = project.music_generations.filter(is_approved=True).first()
        return bool(approved_music and approved_music.validations.filter(passed=True).exists())
    return False


@shared_task(bind=True, name="studio.health_ping")
def health_ping_task(self, message: str = "ping") -> dict:
    """Lightweight task to verify Celery worker + Redis broker round-trip."""
    return {
        "status": "ok",
        "echo": message,
        "task_id": self.request.id,
        "timestamp": timezone.now().isoformat(),
    }


@shared_task(
    bind=True,
    name="studio.run_pipeline_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=3,
)
def run_pipeline_stage_task(
    self,
    project_id: int,
    stage: str,
    input_payload: dict | None = None,
    force: bool = False,
) -> dict:
    """
    Execute a single pipeline stage with idempotency locking, gate checks,
    and persistent AgentExecution logging.
    """
    lock_key = f"midnight_echo:lock:project:{project_id}:stage:{stage}"
    if not cache.add(lock_key, self.request.id or "local", timeout=600):
        return {
            "status": "skipped",
            "reason": f"Stage {stage} is already locked for project {project_id}.",
        }

    try:
        project = ProductionProject.objects.get(pk=project_id)
        if project.current_state in (PipelineState.PAUSED, PipelineState.CANCELLED):
            return {
                "status": "skipped",
                "reason": f"Project is {project.current_state}.",
            }

        if not force and _stage_already_completed(project, stage):
            return {
                "status": "skipped",
                "stage": stage,
                "reason": f"Stage {stage} already completed for project {project_id}.",
            }

        gate_ok, gate_reason = check_prerequisite_gate(project, stage)
        if not gate_ok:
            transition_project(project, PipelineState.WAITING_FOR_USER, error_message=gate_reason)
            return {
                "status": ExecutionStatus.WAITING_FOR_USER,
                "reason": gate_reason,
            }

        agent_cls = AGENT_BY_STAGE.get(stage)
        if not agent_cls:
            return {
                "status": "no_agent",
                "reason": f"No agent registered for stage {stage}.",
            }

        agent = agent_cls()
        payload = {"project_id": project.pk, "production_id": str(project.production_id)}
        if input_payload:
            payload.update(input_payload)

        context = AgentContext(
            project=project,
            stage=stage,
            input_payload=payload,
            celery_task_id=self.request.id or "",
            retry_count=self.request.retries,
        )
        result = agent.execute_with_tracking(context)
        return {
            "status": ExecutionStatus.COMPLETED if result.success else ExecutionStatus.FAILED,
            "agent": agent.name,
            "stage": stage,
            "output": result.output_payload,
            "error_message": result.error_message,
        }
    except PhaseNotImplementedError as exc:
        logger.info("Stage %s deferred to future phase: %s", stage, exc)
        return {
            "status": "phase_deferred",
            "stage": stage,
            "message": str(exc),
        }
    except Exception as exc:
        safe_msg = redact_sensitive_text(str(exc))
        logger.exception("Pipeline stage %s failed for project %s: %s", stage, project_id, safe_msg)
        project = ProductionProject.objects.filter(pk=project_id).first()
        if project and project.current_state != PipelineState.FAILED:
            transition_project(project, PipelineState.FAILED, error_message=safe_msg)
        raise
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()


@shared_task(bind=True, name="studio.run_lyrics_critic_loop")
def run_lyrics_critic_loop_task(
    self,
    project_id: int,
    song_idea_id: int | None = None,
    max_revisions: int = 3,
) -> dict:
    """Execute Qwen3 lyrics generation + independent critic 3-revision loop."""
    project = ProductionProject.objects.get(pk=project_id)
    idea = (
        project.song_ideas.filter(pk=song_idea_id).first()
        if song_idea_id
        else project.song_ideas.filter(is_selected=True).first()
    )
    return run_lyrics_with_critic_loop(project, song_idea=idea, max_revisions=max_revisions)


@shared_task(
    bind=True,
    name="studio.generate_music",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=2,
)
def generate_music_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    """Execute MusicProductionAgent asynchronously with task locking."""
    lock_key = f"midnight_echo:lock:project:{project_id}:music_gen"
    if not cache.add(lock_key, self.request.id or "local", timeout=600):
        return {"status": "skipped", "reason": "Music generation is already running for this project."}
    try:
        project = ProductionProject.objects.get(pk=project_id)
        agent = MusicProductionAgent()
        res = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=input_payload or {},
                celery_task_id=self.request.id or "",
                retry_count=self.request.retries,
            )
        )
        return {
            "success": res.success,
            "output": res.output_payload,
            "error_message": res.error_message,
        }
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()


@shared_task(bind=True, name="studio.validate_audio")
def validate_audio_task(self, music_generation_id: int) -> dict:
    """Execute AudioValidationAgent asynchronously for a MusicGeneration."""
    generation = MusicGeneration.objects.select_related("project").get(pk=music_generation_id)
    agent = AudioValidationAgent()
    res = agent.execute_with_tracking(
        AgentContext(
            project=generation.project,
            stage=PipelineState.AUDIO_VALIDATION,
            input_payload={"music_generation_id": generation.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {
        "success": res.success,
        "output": res.output_payload,
        "error_message": res.error_message,
    }


@shared_task(bind=True, name="studio.generate_storyboard")
def generate_storyboard_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = VideoDirectorAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.VIDEO_STORYBOARD,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_thumbnails")
def generate_thumbnails_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = ThumbnailAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.validate_thumbnail")
def validate_thumbnail_task(self, thumbnail_id: int) -> dict:
    thumb = Thumbnail.objects.select_related("project").get(pk=thumbnail_id)
    res = ThumbnailValidationAgent().execute_with_tracking(
        AgentContext(
            project=thumb.project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload={"thumbnail_id": thumb.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_seo")
def generate_seo_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = SEOAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.SEO_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(
    bind=True,
    name="studio.publish_youtube",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=2,
)
def publish_youtube_task(self, project_id: int, publishing_job_id: int) -> dict:
    lock_key = f"midnight_echo:lock:publish:job:{publishing_job_id}"
    if not cache.add(lock_key, self.request.id or "local", timeout=900):
        return {"status": "skipped", "reason": "Publishing job is already locked."}
    try:
        project = ProductionProject.objects.get(pk=project_id)
        res = PublishingAgent().execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": publishing_job_id},
                celery_task_id=self.request.id or "",
                retry_count=self.request.retries,
            )
        )
        return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()


@shared_task(bind=True, name="studio.generate_scene_video")
def generate_scene_video_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = VideoProductionAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.VIDEO_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_thumbnails")
def generate_thumbnails_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = ThumbnailAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.validate_thumbnail")
def validate_thumbnail_task(self, thumbnail_id: int) -> dict:
    thumb = Thumbnail.objects.select_related("project").get(pk=thumbnail_id)
    res = ThumbnailValidationAgent().execute_with_tracking(
        AgentContext(
            project=thumb.project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload={"thumbnail_id": thumb.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_seo")
def generate_seo_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = SEOAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.SEO_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(
    bind=True,
    name="studio.publish_youtube",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=2,
)
def publish_youtube_task(self, project_id: int, publishing_job_id: int) -> dict:
    lock_key = f"midnight_echo:lock:publish:job:{publishing_job_id}"
    if not cache.add(lock_key, self.request.id or "local", timeout=900):
        return {"status": "skipped", "reason": "Publishing job is already locked."}
    try:
        project = ProductionProject.objects.get(pk=project_id)
        res = PublishingAgent().execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": publishing_job_id},
                celery_task_id=self.request.id or "",
                retry_count=self.request.retries,
            )
        )
        return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()


@shared_task(bind=True, name="studio.assemble_video")
def assemble_video_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = VideoAssemblyAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.VIDEO_ASSEMBLY,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_thumbnails")
def generate_thumbnails_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = ThumbnailAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.validate_thumbnail")
def validate_thumbnail_task(self, thumbnail_id: int) -> dict:
    thumb = Thumbnail.objects.select_related("project").get(pk=thumbnail_id)
    res = ThumbnailValidationAgent().execute_with_tracking(
        AgentContext(
            project=thumb.project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload={"thumbnail_id": thumb.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_seo")
def generate_seo_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = SEOAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.SEO_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(
    bind=True,
    name="studio.publish_youtube",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=2,
)
def publish_youtube_task(self, project_id: int, publishing_job_id: int) -> dict:
    lock_key = f"midnight_echo:lock:publish:job:{publishing_job_id}"
    if not cache.add(lock_key, self.request.id or "local", timeout=900):
        return {"status": "skipped", "reason": "Publishing job is already locked."}
    try:
        project = ProductionProject.objects.get(pk=project_id)
        res = PublishingAgent().execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": publishing_job_id},
                celery_task_id=self.request.id or "",
                retry_count=self.request.retries,
            )
        )
        return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()


@shared_task(bind=True, name="studio.validate_video")
def validate_video_task(self, video_generation_id: int) -> dict:
    vg = VideoGeneration.objects.select_related("project").get(pk=video_generation_id)
    res = VideoValidationAgent().execute_with_tracking(
        AgentContext(
            project=vg.project,
            stage=PipelineState.VIDEO_VALIDATION,
            input_payload={"video_generation_id": vg.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_thumbnails")
def generate_thumbnails_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = ThumbnailAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.validate_thumbnail")
def validate_thumbnail_task(self, thumbnail_id: int) -> dict:
    thumb = Thumbnail.objects.select_related("project").get(pk=thumbnail_id)
    res = ThumbnailValidationAgent().execute_with_tracking(
        AgentContext(
            project=thumb.project,
            stage=PipelineState.THUMBNAIL_GENERATION,
            input_payload={"thumbnail_id": thumb.pk},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_seo")
def generate_seo_task(self, project_id: int, input_payload: dict | None = None) -> dict:
    project = ProductionProject.objects.get(pk=project_id)
    res = SEOAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.SEO_GENERATION,
            input_payload=input_payload or {},
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(
    bind=True,
    name="studio.publish_youtube",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=2,
)
def publish_youtube_task(self, project_id: int, publishing_job_id: int) -> dict:
    lock_key = f"midnight_echo:lock:publish:job:{publishing_job_id}"
    if not cache.add(lock_key, self.request.id or "local", timeout=900):
        return {"status": "skipped", "reason": "Publishing job is already locked."}
    try:
        project = ProductionProject.objects.get(pk=project_id)
        res = PublishingAgent().execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": publishing_job_id},
                celery_task_id=self.request.id or "",
                retry_count=self.request.retries,
            )
        )
        return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}
    finally:
        cache.delete(lock_key)


@shared_task(
    bind=True,
    name="studio.sync_channel_analytics",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def sync_channel_analytics_task(self, start_date_iso: str | None = None, end_date_iso: str | None = None) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    job = sync_analytics_data(
        provider=YouTubeAnalyticsProvider(),
        start_date=start_d,
        end_date=end_d,
        sync_type="channel_daily",
        celery_task_id=self.request.id or "",
    )
    return {
        "sync_job_id": job.pk,
        "status": job.status,
        "integration_status": job.integration_status,
        "records_synced": job.records_synced,
        "error_message": job.error_message,
    }


@shared_task(bind=True, name="studio.sync_video_analytics")
def sync_video_analytics_task(
    self, youtube_video_id: str, start_date_iso: str | None = None, end_date_iso: str | None = None
) -> dict:
    end_d = date.fromisoformat(end_date_iso) if end_date_iso else timezone.now().date()
    start_d = date.fromisoformat(start_date_iso) if start_date_iso else (end_d - timedelta(days=30))
    res = YouTubeAnalyticsProvider().get_daily_video_report(start_d.isoformat(), end_d.isoformat(), youtube_video_id)
    return {"youtube_video_id": youtube_video_id, "integration_status": res.get("integration_status"), "rows": len(res.get("rows", []))}


@shared_task(bind=True, name="studio.refresh_content_performance_profiles")
def refresh_content_performance_profiles_task(self) -> dict:
    profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
    return {"profiles_refreshed": len(profiles)}


@shared_task(bind=True, name="studio.generate_analytics_insights")
def generate_analytics_insights_task(self, project_id: int | None = None) -> dict:
    project = (
        ProductionProject.objects.filter(pk=project_id).first()
        if project_id
        else ProductionProject.objects.first()
    )
    if not project:
        return {"success": False, "error_message": "No ProductionProject available."}
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(
            project=project,
            stage=PipelineState.ANALYTICS_MONITORING,
            celery_task_id=self.request.id or "",
        )
    )
    return {"success": res.success, "output": res.output_payload, "error_message": res.error_message}


@shared_task(bind=True, name="studio.generate_next_content_recommendations")
def generate_next_content_recommendations_task(self, project_id: int | None = None) -> dict:
    return generate_analytics_insights_task(project_id=project_id)


@shared_task(
    bind=True,
    name="studio.orchestrate_project_stage",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    max_retries=2,
)
def orchestrate_project_stage_task(
    self,
    project_id: int,
    stage: str | None = None,
    payload: dict | None = None,
    advance: bool = False,
) -> dict:
    from .orchestrator import ProductionOrchestrator

    project = ProductionProject.objects.get(pk=project_id)
    orchestrator = ProductionOrchestrator()
    if advance:
        res = orchestrator.advance_pipeline(project, payload=payload)
    else:
        res = orchestrator.execute_stage(
            project, stage=stage, payload=payload, celery_task_id=self.request.id or ""
        )
    return res.to_dict()
