from datetime import date, timedelta
from pathlib import Path
from django.conf import settings
from django.db import connection
from django.db.models import Sum
from django.http import FileResponse
from django.utils import timezone
import redis as redis_lib
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from agents.base import AgentContext
from agents.phase2 import (
    CreativeDirectorAgent,
    LyricsCriticAgent,
    LyricsWriterAgent,
    YouTubeResearchAgent,
    run_lyrics_with_critic_loop,
)
from agents.phase3 import (
    AudioValidationAgent,
    MusicProductionAgent,
    generate_music_direction,
    verify_lyrics_prerequisite,
)
from agents.phase4 import VideoDirectorAgent, VideoProductionAgent
from agents.phase5 import SEOAgent, ThumbnailAgent, ThumbnailValidationAgent, validate_seo_data
from agents.phase6 import AnalyticsAgent, compute_performance_profile, sync_analytics_data
from agents.publishing import PublishingAgent, convert_schedule_to_utc
from agents.video_assembly import VideoAssemblyAgent, VideoValidationAgent
from agents.registry import list_registered_agents
from ai_providers.base import ProviderError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from ai_providers.lyria_provider import LyriaMusicProvider
from ai_providers.ollama_provider import OllamaProvider
from ai_providers.veo_provider import VeoVideoProvider
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from ai_providers.youtube_oauth import YouTubeOAuthManager
from ai_providers.youtube_provider import YouTubeDataProvider
from config.celery import app as celery_app
from .models import (
    AgentExecution,
    AnalyticsInsight,
    AnalyticsSnapshot,
    AnalyticsSyncJob,
    AudioValidation,
    ContentPerformanceProfile,
    DailyAnalyticsRecord,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ProviderConfiguration,
    PublishingJob,
    ResearchReport,
    SEOData,
    SongIdea,
    SystemSetting,
    Thumbnail,
    VideoAnalyticsSnapshot,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
    YouTubeVideo,
)
from .orchestrator import ProductionOrchestrator
from .serializers import (
    AgentExecutionSerializer,
    AnalyticsInsightSerializer,
    AnalyticsSnapshotSerializer,
    AnalyticsSyncJobSerializer,
    AudioValidationSerializer,
    ContentPerformanceProfileSerializer,
    DailyAnalyticsRecordSerializer,
    LyricsValidationSerializer,
    LyricsVersionSerializer,
    MusicGenerationSerializer,
    ProductionProjectSerializer,
    ProviderConfigurationSerializer,
    PublishingJobSerializer,
    ResearchReportSerializer,
    SEODataSerializer,
    SongIdeaSerializer,
    SystemSettingSerializer,
    ThumbnailSerializer,
    VideoGenerationSerializer,
    VideoSceneSerializer,
    VideoStoryboardSerializer,
    VideoValidationSerializer,
    YouTubeVideoSerializer,
)
from .state_machine import (
    ORDERED_PIPELINE_STAGES,
    InvalidTransitionError,
    PrerequisiteGateError,
    check_prerequisite_gate,
    get_next_stage,
    transition_project,
)
from .storage import ensure_media_directories


class ProductionProjectViewSet(viewsets.ModelViewSet):
    queryset = ProductionProject.objects.all()
    serializer_class = ProductionProjectSerializer

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        project = self.get_object()
        try:
            updated = transition_project(project, PipelineState.PAUSED)
            return Response(self.get_serializer(updated).data)
        except (InvalidTransitionError, PrerequisiteGateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        project = self.get_object()
        target = project.previous_state or PipelineState.IDEA_RESEARCH
        try:
            updated = transition_project(project, target)
            return Response(self.get_serializer(updated).data)
        except (InvalidTransitionError, PrerequisiteGateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        project = self.get_object()
        try:
            updated = transition_project(project, PipelineState.RETRYING)
            target = project.previous_state or PipelineState.IDEA_RESEARCH
            updated = transition_project(updated, target)
            return Response(self.get_serializer(updated).data)
        except (InvalidTransitionError, PrerequisiteGateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        project = self.get_object()
        try:
            updated = transition_project(project, PipelineState.CANCELLED)
            return Response(self.get_serializer(updated).data)
        except (InvalidTransitionError, PrerequisiteGateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def advance(self, request, pk=None):
        project = self.get_object()
        next_stage = get_next_stage(project.current_state)
        if not next_stage:
            return Response({"detail": "Project has no next pipeline stage."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            updated = transition_project(project, next_stage)
            return Response(self.get_serializer(updated).data)
        except (InvalidTransitionError, PrerequisiteGateError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        project = self.get_object()
        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(self.get_serializer(project).data)

    @action(detail=True, methods=["post"], url_path="start-research")
    def start_research(self, request, pk=None):
        project = self.get_object()
        agent = YouTubeResearchAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.IDEA_RESEARCH,
                input_payload=request.data if isinstance(request.data, dict) else {},
            )
        )
        if result.success and project.current_state == PipelineState.IDEA_RESEARCH:
            transition_project(project, PipelineState.IDEA_GENERATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-music")
    def generate_music(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.MUSIC_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        agent = MusicProductionAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=data,
            )
        )
        if result.success and project.current_state in (
            PipelineState.LYRICS_VALIDATION,
            PipelineState.MUSIC_GENERATION,
        ):
            if project.current_state == PipelineState.LYRICS_VALIDATION:
                transition_project(project, PipelineState.MUSIC_GENERATION)
            transition_project(project, PipelineState.AUDIO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="music-generations")
    def music_generations_list(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.all()
        return Response(MusicGenerationSerializer(gens, many=True).data)

    @action(detail=True, methods=["get", "post"], url_path="music-direction")
    def music_direction(self, request, pk=None):
        project = self.get_object()
        lv, err = verify_lyrics_prerequisite(project)
        if not lv:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        song_idea = lv.song_idea or project.song_ideas.filter(is_selected=True).first()
        prefs = request.data if request.method == "POST" and isinstance(request.data, dict) else {}
        direction = generate_music_direction(
            project=project,
            lyrics_version=lv,
            song_idea=song_idea,
            preferences=prefs,
        )
        return Response({"lyrics_version_id": lv.pk, "music_direction": direction})

    @action(detail=True, methods=["get"], url_path="audio-comparison")
    def audio_comparison(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.prefetch_related("validations").all()
        comparison = []
        for g in gens:
            latest_val = g.validations.first()
            comparison.append(
                {
                    "generation": MusicGenerationSerializer(g).data,
                    "latest_validation": AudioValidationSerializer(latest_val).data if latest_val else None,
                }
            )
        return Response({"project_id": project.pk, "versions": comparison})

    @action(detail=True, methods=["post"], url_path="generate-storyboard")
    def generate_storyboard(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_STORYBOARD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_STORYBOARD, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_STORYBOARD:
            transition_project(project, PipelineState.VIDEO_GENERATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="orchestrate")
    def orchestrate(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        orchestrator = ProductionOrchestrator()
        if data.get("advance", True):
            res = orchestrator.advance_pipeline(project, payload=data)
        else:
            res = orchestrator.execute_stage(
                project, stage=data.get("stage"), payload=data, force=bool(data.get("force", False))
            )
        http_status = (
            status.HTTP_200_OK
            if res.status in ("COMPLETED", "WAITING_FOR_USER", "skipped")
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(res.to_dict(), status=http_status)

    @action(detail=True, methods=["post"], url_path="generate-scenes")
    def generate_scenes(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoProductionAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_GENERATION, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_GENERATION:
            transition_project(project, PipelineState.VIDEO_ASSEMBLY)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="assemble-video")
    def assemble_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_ASSEMBLY)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoAssemblyAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_ASSEMBLY, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_ASSEMBLY:
            transition_project(project, PipelineState.VIDEO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-ideas")
    def generate_ideas(self, request, pk=None):
        project = self.get_object()
        agent = CreativeDirectorAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.IDEA_GENERATION,
                input_payload=request.data if isinstance(request.data, dict) else {},
            )
        )
        if result.success and project.current_state in (
            PipelineState.IDEA_RESEARCH,
            PipelineState.IDEA_GENERATION,
        ):
            if project.current_state == PipelineState.IDEA_RESEARCH:
                transition_project(project, PipelineState.IDEA_GENERATION)
            transition_project(project, PipelineState.IDEA_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-music")
    def generate_music(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.MUSIC_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        agent = MusicProductionAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=data,
            )
        )
        if result.success and project.current_state in (
            PipelineState.LYRICS_VALIDATION,
            PipelineState.MUSIC_GENERATION,
        ):
            if project.current_state == PipelineState.LYRICS_VALIDATION:
                transition_project(project, PipelineState.MUSIC_GENERATION)
            transition_project(project, PipelineState.AUDIO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="music-generations")
    def music_generations_list(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.all()
        return Response(MusicGenerationSerializer(gens, many=True).data)

    @action(detail=True, methods=["get", "post"], url_path="music-direction")
    def music_direction(self, request, pk=None):
        project = self.get_object()
        lv, err = verify_lyrics_prerequisite(project)
        if not lv:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        song_idea = lv.song_idea or project.song_ideas.filter(is_selected=True).first()
        prefs = request.data if request.method == "POST" and isinstance(request.data, dict) else {}
        direction = generate_music_direction(
            project=project,
            lyrics_version=lv,
            song_idea=song_idea,
            preferences=prefs,
        )
        return Response({"lyrics_version_id": lv.pk, "music_direction": direction})

    @action(detail=True, methods=["get"], url_path="audio-comparison")
    def audio_comparison(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.prefetch_related("validations").all()
        comparison = []
        for g in gens:
            latest_val = g.validations.first()
            comparison.append(
                {
                    "generation": MusicGenerationSerializer(g).data,
                    "latest_validation": AudioValidationSerializer(latest_val).data if latest_val else None,
                }
            )
        return Response({"project_id": project.pk, "versions": comparison})

    @action(detail=True, methods=["post"], url_path="generate-storyboard")
    def generate_storyboard(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_STORYBOARD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_STORYBOARD, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_STORYBOARD:
            transition_project(project, PipelineState.VIDEO_GENERATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="orchestrate")
    def orchestrate(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        orchestrator = ProductionOrchestrator()
        if data.get("advance", True):
            res = orchestrator.advance_pipeline(project, payload=data)
        else:
            res = orchestrator.execute_stage(
                project, stage=data.get("stage"), payload=data, force=bool(data.get("force", False))
            )
        http_status = (
            status.HTTP_200_OK
            if res.status in ("COMPLETED", "WAITING_FOR_USER", "skipped")
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(res.to_dict(), status=http_status)

    @action(detail=True, methods=["post"], url_path="generate-scenes")
    def generate_scenes(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoProductionAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_GENERATION, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_GENERATION:
            transition_project(project, PipelineState.VIDEO_ASSEMBLY)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="assemble-video")
    def assemble_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_ASSEMBLY)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoAssemblyAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_ASSEMBLY, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_ASSEMBLY:
            transition_project(project, PipelineState.VIDEO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="rank-ideas")
    def rank_ideas(self, request, pk=None):
        project = self.get_object()
        ideas = list(project.song_ideas.order_by("-opportunity_score", "id"))
        for idx, idea in enumerate(ideas, start=1):
            idea.rank = idx
            idea.is_recommended = idx == 1
            idea.save(update_fields=["rank", "is_recommended", "updated_at"])
        return Response(SongIdeaSerializer(ideas, many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-lyrics")
    def generate_lyrics(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        with_critic = bool(data.get("with_critic", True))
        song_idea_id = data.get("song_idea_id")
        idea = (
            project.song_ideas.filter(pk=song_idea_id).first()
            if song_idea_id
            else project.song_ideas.filter(is_selected=True).first()
        )
        if not idea:
            return Response(
                {"detail": "Select a SongIdea before generating lyrics."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if with_critic:
            loop_result = run_lyrics_with_critic_loop(project, song_idea=idea)
            code = status.HTTP_200_OK if loop_result.get("success") else status.HTTP_400_BAD_REQUEST
            return Response(loop_result, status=code)

        agent = LyricsWriterAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.LYRICS_GENERATION,
                input_payload={"song_idea_id": idea.pk, "feedback": data.get("feedback", "")},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-music")
    def generate_music(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.MUSIC_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        agent = MusicProductionAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=data,
            )
        )
        if result.success and project.current_state in (
            PipelineState.LYRICS_VALIDATION,
            PipelineState.MUSIC_GENERATION,
        ):
            if project.current_state == PipelineState.LYRICS_VALIDATION:
                transition_project(project, PipelineState.MUSIC_GENERATION)
            transition_project(project, PipelineState.AUDIO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="music-generations")
    def music_generations_list(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.all()
        return Response(MusicGenerationSerializer(gens, many=True).data)

    @action(detail=True, methods=["get", "post"], url_path="music-direction")
    def music_direction(self, request, pk=None):
        project = self.get_object()
        lv, err = verify_lyrics_prerequisite(project)
        if not lv:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        song_idea = lv.song_idea or project.song_ideas.filter(is_selected=True).first()
        prefs = request.data if request.method == "POST" and isinstance(request.data, dict) else {}
        direction = generate_music_direction(
            project=project,
            lyrics_version=lv,
            song_idea=song_idea,
            preferences=prefs,
        )
        return Response({"lyrics_version_id": lv.pk, "music_direction": direction})

    @action(detail=True, methods=["get"], url_path="audio-comparison")
    def audio_comparison(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.prefetch_related("validations").all()
        comparison = []
        for g in gens:
            latest_val = g.validations.first()
            comparison.append(
                {
                    "generation": MusicGenerationSerializer(g).data,
                    "latest_validation": AudioValidationSerializer(latest_val).data if latest_val else None,
                }
            )
        return Response({"project_id": project.pk, "versions": comparison})

    @action(detail=True, methods=["post"], url_path="generate-storyboard")
    def generate_storyboard(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_STORYBOARD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_STORYBOARD, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_STORYBOARD:
            transition_project(project, PipelineState.VIDEO_GENERATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="orchestrate")
    def orchestrate(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        orchestrator = ProductionOrchestrator()
        if data.get("advance", True):
            res = orchestrator.advance_pipeline(project, payload=data)
        else:
            res = orchestrator.execute_stage(
                project, stage=data.get("stage"), payload=data, force=bool(data.get("force", False))
            )
        http_status = (
            status.HTTP_200_OK
            if res.status in ("COMPLETED", "WAITING_FOR_USER", "skipped")
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(res.to_dict(), status=http_status)

    @action(detail=True, methods=["post"], url_path="generate-scenes")
    def generate_scenes(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoProductionAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_GENERATION, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_GENERATION:
            transition_project(project, PipelineState.VIDEO_ASSEMBLY)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="assemble-video")
    def assemble_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_ASSEMBLY)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoAssemblyAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_ASSEMBLY, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_ASSEMBLY:
            transition_project(project, PipelineState.VIDEO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )


class ResearchReportViewSet(viewsets.ModelViewSet):
    queryset = ResearchReport.objects.all()
    serializer_class = ResearchReportSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs


class SongIdeaViewSet(viewsets.ModelViewSet):
    queryset = SongIdea.objects.all()
    serializer_class = SongIdeaSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def select(self, request, pk=None):
        idea = self.get_object()
        idea.project.song_ideas.update(is_selected=False)
        idea.is_selected = True
        idea.save(update_fields=["is_selected", "updated_at"])
        if idea.project.current_state == PipelineState.IDEA_VALIDATION:
            transition_project(idea.project, PipelineState.LYRICS_GENERATION)
        return Response(self.get_serializer(idea).data)


class LyricsVersionViewSet(viewsets.ModelViewSet):
    queryset = LyricsVersion.objects.all()
    serializer_class = LyricsVersionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        lyrics_version = self.get_object()
        attempt_number = lyrics_version.validations.count() + 1
        agent = LyricsCriticAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=lyrics_version.project,
                stage=PipelineState.LYRICS_VALIDATION,
                input_payload={"lyrics_version_id": lyrics_version.pk, "attempt_number": attempt_number},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-music")
    def generate_music(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.MUSIC_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        agent = MusicProductionAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=data,
            )
        )
        if result.success and project.current_state in (
            PipelineState.LYRICS_VALIDATION,
            PipelineState.MUSIC_GENERATION,
        ):
            if project.current_state == PipelineState.LYRICS_VALIDATION:
                transition_project(project, PipelineState.MUSIC_GENERATION)
            transition_project(project, PipelineState.AUDIO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="music-generations")
    def music_generations_list(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.all()
        return Response(MusicGenerationSerializer(gens, many=True).data)

    @action(detail=True, methods=["get", "post"], url_path="music-direction")
    def music_direction(self, request, pk=None):
        project = self.get_object()
        lv, err = verify_lyrics_prerequisite(project)
        if not lv:
            return Response({"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        song_idea = lv.song_idea or project.song_ideas.filter(is_selected=True).first()
        prefs = request.data if request.method == "POST" and isinstance(request.data, dict) else {}
        direction = generate_music_direction(
            project=project,
            lyrics_version=lv,
            song_idea=song_idea,
            preferences=prefs,
        )
        return Response({"lyrics_version_id": lv.pk, "music_direction": direction})

    @action(detail=True, methods=["get"], url_path="audio-comparison")
    def audio_comparison(self, request, pk=None):
        project = self.get_object()
        gens = project.music_generations.prefetch_related("validations").all()
        comparison = []
        for g in gens:
            latest_val = g.validations.first()
            comparison.append(
                {
                    "generation": MusicGenerationSerializer(g).data,
                    "latest_validation": AudioValidationSerializer(latest_val).data if latest_val else None,
                }
            )
        return Response({"project_id": project.pk, "versions": comparison})

    @action(detail=True, methods=["post"], url_path="generate-storyboard")
    def generate_storyboard(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_STORYBOARD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_STORYBOARD, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_STORYBOARD:
            transition_project(project, PipelineState.VIDEO_GENERATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="orchestrate")
    def orchestrate(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        orchestrator = ProductionOrchestrator()
        if data.get("advance", True):
            res = orchestrator.advance_pipeline(project, payload=data)
        else:
            res = orchestrator.execute_stage(
                project, stage=data.get("stage"), payload=data, force=bool(data.get("force", False))
            )
        http_status = (
            status.HTTP_200_OK
            if res.status in ("COMPLETED", "WAITING_FOR_USER", "skipped")
            else status.HTTP_400_BAD_REQUEST
        )
        return Response(res.to_dict(), status=http_status)

    @action(detail=True, methods=["post"], url_path="generate-scenes")
    def generate_scenes(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoProductionAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_GENERATION, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_GENERATION:
            transition_project(project, PipelineState.VIDEO_ASSEMBLY)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="assemble-video")
    def assemble_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.VIDEO_ASSEMBLY)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoAssemblyAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.VIDEO_ASSEMBLY, input_payload=data)
        )
        if result.success and project.current_state == PipelineState.VIDEO_ASSEMBLY:
            transition_project(project, PipelineState.VIDEO_VALIDATION)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        lyrics_version = self.get_object()
        force = bool((request.data or {}).get("force", False)) if isinstance(request.data, dict) else False
        has_passed = lyrics_version.validations.filter(passed=True).exists()
        if not has_passed and not force:
            return Response(
                {"detail": "LyricsVersion has not passed critic validation (score >= 85). Pass force=true to override."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        lyrics_version.project.lyrics_versions.update(is_approved=False)
        lyrics_version.is_approved = True
        lyrics_version.save(update_fields=["is_approved", "updated_at"])
        return Response(self.get_serializer(lyrics_version).data)


class LyricsValidationViewSet(viewsets.ModelViewSet):
    queryset = LyricsValidation.objects.all()
    serializer_class = LyricsValidationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        lyrics_id = self.request.query_params.get("lyrics_version")
        return qs.filter(lyrics_version_id=lyrics_id) if lyrics_id else qs


class MusicGenerationViewSet(viewsets.ModelViewSet):
    queryset = MusicGeneration.objects.all()
    serializer_class = MusicGenerationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def regenerate(self, request, pk=None):
        original = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        payload = {
            "lyrics_version_id": original.lyrics_version_id,
            "genre": data.get("genre", original.genre),
            "bpm": data.get("bpm", original.bpm),
            "vocal_style": data.get("vocal_style", original.vocal_style),
            "instruments": data.get("instruments", original.instruments),
            "target_duration_seconds": data.get("target_duration_seconds", original.target_duration_seconds),
            "attempt_number": original.attempt_number + 1,
        }
        agent = MusicProductionAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=original.project,
                stage=PipelineState.MUSIC_GENERATION,
                input_payload=payload,
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        generation = self.get_object()
        agent = AudioValidationAgent()
        result = agent.execute_with_tracking(
            AgentContext(
                project=generation.project,
                stage=PipelineState.AUDIO_VALIDATION,
                input_payload={"music_generation_id": generation.pk},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {
                "success": result.success,
                "output": result.output_payload,
                "error_message": result.error_message,
            },
            status=code,
        )

    @action(detail=True, methods=["get"])
    def validation(self, request, pk=None):
        generation = self.get_object()
        validations = generation.validations.all()
        return Response(AudioValidationSerializer(validations, many=True).data)

    @action(detail=True, methods=["post"])
    def select(self, request, pk=None):
        generation = self.get_object()
        generation.project.music_generations.update(is_selected=False)
        generation.is_selected = True
        generation.save(update_fields=["is_selected", "updated_at"])
        return Response(self.get_serializer(generation).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        generation = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        force = bool(data.get("force", False))
        reason = str(data.get("reason", "")).strip()
        latest_val = generation.validations.first()

        if not latest_val or not latest_val.passed:
            if not force:
                return Response(
                    {"detail": "AudioValidation must pass before approving MusicGeneration."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user = getattr(request, "user", None)
            if not user or not user.is_authenticated or not user.is_staff:
                return Response(
                    {"detail": "Force approval requires an authenticated staff user."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if not reason:
                return Response(
                    {"detail": "Force approval requires an explicit reason."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        generation.project.music_generations.update(is_approved=False, is_selected=False)
        generation.is_approved = True
        generation.is_selected = True
        generation.force_approved = force and not (latest_val and latest_val.passed)
        generation.approved_by = approver
        generation.approved_at = timezone.now()
        generation.approval_notes = reason or "Approved after technical validation."
        generation.save(
            update_fields=[
                "is_approved",
                "is_selected",
                "force_approved",
                "approved_by",
                "approved_at",
                "approval_notes",
                "updated_at",
            ]
        )
        if generation.project.current_state == PipelineState.AUDIO_VALIDATION and not generation.force_approved:
            transition_project(generation.project, PipelineState.VIDEO_STORYBOARD)
        return Response(self.get_serializer(generation).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        generation = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        generation.is_approved = False
        generation.is_selected = False
        generation.approval_notes = str(data.get("reason", "Rejected by operator.")).strip()
        generation.save(update_fields=["is_approved", "is_selected", "approval_notes", "updated_at"])
        return Response(self.get_serializer(generation).data)

    @action(detail=True, methods=["get"])
    def audio(self, request, pk=None):
        """Protected media delivery endpoint with strict path-traversal validation."""
        generation = self.get_object()
        if not generation.audio_file_path:
            return Response({"detail": "No audio file attached to this generation."}, status=status.HTTP_404_NOT_FOUND)
        audio_root = (Path(settings.MEDIA_ROOT) / "audio").resolve()
        target = Path(generation.audio_file_path).resolve()
        if not target.is_relative_to(audio_root) or not target.exists() or not target.is_file():
            return Response({"detail": "Audio file not accessible."}, status=status.HTTP_404_NOT_FOUND)
        return FileResponse(open(target, "rb"), content_type=generation.mime_type or "audio/wav")


class AudioValidationViewSet(viewsets.ModelViewSet):
    queryset = AudioValidation.objects.all()
    serializer_class = AudioValidationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        gen_id = self.request.query_params.get("music_generation")
        return qs.filter(music_generation_id=gen_id) if gen_id else qs


class VideoStoryboardViewSet(viewsets.ModelViewSet):
    queryset = VideoStoryboard.objects.all()
    serializer_class = VideoStoryboardSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs


class VideoSceneViewSet(viewsets.ModelViewSet):
    queryset = VideoScene.objects.all()
    serializer_class = VideoSceneSerializer

    @action(detail=True, methods=["post"])
    def regenerate(self, request, pk=None):
        scene = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        result = VideoProductionAgent().execute_with_tracking(
            AgentContext(
                project=scene.storyboard.project,
                stage=PipelineState.VIDEO_GENERATION,
                input_payload={
                    "storyboard_id": scene.storyboard_id,
                    "scene_id": scene.pk,
                    "force": True,
                    **data,
                },
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )


class VideoGenerationViewSet(viewsets.ModelViewSet):
    queryset = VideoGeneration.objects.all()
    serializer_class = VideoGenerationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        vg = self.get_object()
        result = VideoValidationAgent().execute_with_tracking(
            AgentContext(
                project=vg.project,
                stage=PipelineState.VIDEO_VALIDATION,
                input_payload={"video_generation_id": vg.pk},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"], url_path="generate-thumbnails")
    def generate_thumbnails(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.THUMBNAIL_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = ThumbnailAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.THUMBNAIL_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="thumbnails")
    def list_thumbnails(self, request, pk=None):
        project = self.get_object()
        return Response(ThumbnailSerializer(project.thumbnails.all(), many=True).data)

    @action(detail=True, methods=["post"], url_path="generate-seo")
    def generate_seo(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.SEO_GENERATION)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = SEOAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.SEO_GENERATION, input_payload=data)
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"], url_path="seo")
    def list_seo(self, request, pk=None):
        project = self.get_object()
        return Response(SEODataSerializer(project.seo_entries.all(), many=True).data)

    @action(detail=True, methods=["get"], url_path="publishing-preview")
    def publishing_preview(self, request, pk=None):
        project = self.get_object()
        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first() or project.seo_entries.first()
        jobs = project.publishing_jobs.all()
        return Response(
            {
                "project": ProductionProjectSerializer(project).data,
                "approved_video": VideoGenerationSerializer(vg).data if vg else None,
                "selected_thumbnail": ThumbnailSerializer(thumb).data if thumb else None,
                "seo_data": SEODataSerializer(seo).data if seo else None,
                "publishing_jobs": PublishingJobSerializer(jobs, many=True).data,
                "youtube_connection": YouTubeOAuthManager().get_connection_status(),
            }
        )

    @action(detail=True, methods=["post"], url_path="approve-publishing")
    def approve_publishing(self, request, pk=None):
        project = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}

        vg = project.video_generations.filter(is_approved=True).first()
        thumb = project.thumbnails.filter(is_selected=True).first() or project.thumbnails.filter(is_approved=True).first()
        seo = project.seo_entries.filter(is_approved=True).first()

        if not vg:
            return Response({"detail": "Approved VideoGeneration required."}, status=status.HTTP_400_BAD_REQUEST)
        if not thumb or not thumb.validation_passed:
            return Response({"detail": "Selected & validated Thumbnail required."}, status=status.HTTP_400_BAD_REQUEST)
        if not seo or not seo.validation_passed:
            return Response({"detail": "Approved & validated SEOData required."}, status=status.HTTP_400_BAD_REQUEST)

        visibility = str(data.get("visibility", "private")).lower()
        if visibility not in ("private", "unlisted", "public"):
            return Response({"detail": "Invalid visibility."}, status=status.HTTP_400_BAD_REQUEST)

        tz_name = str(data.get("publication_timezone", "UTC"))
        scheduled_iso = data.get("scheduled_for")
        scheduled_utc = None
        if scheduled_iso:
            try:
                scheduled_utc = convert_schedule_to_utc(str(scheduled_iso), tz_name)
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, "user", None)
        approver = user.username if (user and user.is_authenticated) else "studio_operator"
        idem_key = str(data.get("idempotency_key") or f"pub_{project.pk}_{vg.pk}_{thumb.pk}_{seo.pk}_{visibility}")

        job, created = PublishingJob.objects.get_or_create(
            idempotency_key=idem_key,
            defaults={
                "project": project,
                "video_generation": vg,
                "thumbnail": thumb,
                "seo_data": seo,
                "visibility": visibility,
                "scheduled_for": scheduled_utc,
                "publication_timezone": tz_name,
                "is_approved": True,
                "approved_by": approver,
                "approved_at": timezone.now(),
            },
        )
        if not created:
            job.visibility = visibility
            job.scheduled_for = scheduled_utc
            job.publication_timezone = tz_name
            job.is_approved = True
            job.approved_by = approver
            job.approved_at = timezone.now()
            job.save()

        project.final_approved = True
        project.final_approved_at = timezone.now()
        project.save(update_fields=["final_approved", "final_approved_at", "updated_at"])
        return Response(PublishingJobSerializer(job).data)

    @action(detail=True, methods=["post"], url_path="publish")
    def publish_video(self, request, pk=None):
        project = self.get_object()
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.YOUTUBE_UPLOAD)
        if not gate_ok:
            return Response({"detail": gate_err}, status=status.HTTP_400_BAD_REQUEST)
        data = request.data if isinstance(request.data, dict) else {}
        result = PublishingAgent().execute_with_tracking(
            AgentContext(project=project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload=data)
        )
        if result.success and project.current_state in (
            PipelineState.FINAL_APPROVAL,
            PipelineState.YOUTUBE_UPLOAD,
            PipelineState.YOUTUBE_SCHEDULING,
        ):
            transition_project(project, PipelineState.PUBLISHED)
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["get"])
    def validation(self, request, pk=None):
        vg = self.get_object()
        return Response(VideoValidationSerializer(vg.validations.all(), many=True).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        vg = self.get_object()
        latest_val = vg.validations.first()
        if not latest_val or not latest_val.passed:
            return Response(
                {"detail": "VideoValidation must pass before approving VideoGeneration."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user = getattr(request, "user", None)
        vg.project.video_generations.update(is_approved=False)
        vg.is_approved = True
        vg.approved_by = user.username if (user and user.is_authenticated) else "studio_operator"
        vg.approved_at = timezone.now()
        vg.approval_notes = str((request.data or {}).get("reason", "Approved after video validation.")).strip()
        vg.save(update_fields=["is_approved", "approved_by", "approved_at", "approval_notes", "updated_at"])
        if vg.project.current_state == PipelineState.VIDEO_VALIDATION:
            transition_project(vg.project, PipelineState.THUMBNAIL_GENERATION)
        return Response(self.get_serializer(vg).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        vg = self.get_object()
        vg.is_approved = False
        vg.approval_notes = str((request.data or {}).get("reason", "Rejected by operator.")).strip()
        vg.save(update_fields=["is_approved", "approval_notes", "updated_at"])
        return Response(self.get_serializer(vg).data)

    @action(detail=True, methods=["get"])
    def stream(self, request, pk=None):
        vg = self.get_object()
        if not vg.output_file_path:
            return Response({"detail": "No video file attached."}, status=status.HTTP_404_NOT_FOUND)
        video_root = (Path(settings.MEDIA_ROOT) / "final_videos").resolve()
        target = Path(vg.output_file_path).resolve()
        if not target.is_relative_to(video_root) or not target.exists() or not target.is_file():
            return Response({"detail": "Video file not accessible."}, status=status.HTTP_404_NOT_FOUND)
        return FileResponse(open(target, "rb"), content_type="video/mp4")


class VideoValidationViewSet(viewsets.ModelViewSet):
    queryset = VideoValidation.objects.all()
    serializer_class = VideoValidationSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        vg_id = self.request.query_params.get("video_generation")
        return qs.filter(video_generation_id=vg_id) if vg_id else qs


class ThumbnailViewSet(viewsets.ModelViewSet):
    queryset = Thumbnail.objects.all()
    serializer_class = ThumbnailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        thumb = self.get_object()
        result = ThumbnailValidationAgent().execute_with_tracking(
            AgentContext(
                project=thumb.project,
                stage=PipelineState.THUMBNAIL_GENERATION,
                input_payload={"thumbnail_id": thumb.pk},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )

    @action(detail=True, methods=["post"])
    def select(self, request, pk=None):
        thumb = self.get_object()
        if not thumb.validation_passed:
            return Response(
                {"detail": "Thumbnail must pass validation before selection."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        thumb.project.thumbnails.update(is_selected=False, is_approved=False)
        thumb.is_selected = True
        thumb.is_approved = True
        thumb.save(update_fields=["is_selected", "is_approved", "updated_at"])
        return Response(self.get_serializer(thumb).data)

    @action(detail=True, methods=["get"])
    def image(self, request, pk=None):
        thumb = self.get_object()
        if not thumb.file_path:
            return Response({"detail": "No thumbnail image file."}, status=status.HTTP_404_NOT_FOUND)
        thumb_root = (Path(settings.MEDIA_ROOT) / "thumbnails").resolve()
        target = Path(thumb.file_path).resolve()
        if not target.is_relative_to(thumb_root) or not target.exists() or not target.is_file():
            return Response({"detail": "Thumbnail file not accessible."}, status=status.HTTP_404_NOT_FOUND)
        return FileResponse(open(target, "rb"), content_type=thumb.mime_type or "image/png")


class SEODataViewSet(viewsets.ModelViewSet):
    queryset = SEOData.objects.all()
    serializer_class = SEODataSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        seo = self.get_object()
        report = validate_seo_data(seo)
        return Response(report)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        seo = self.get_object()
        report = validate_seo_data(seo)
        if not report["passed"]:
            return Response(
                {"detail": "SEO validation failed.", "validation": report},
                status=status.HTTP_400_BAD_REQUEST,
            )
        seo.project.seo_entries.update(is_approved=False)
        seo.is_approved = True
        seo.save(update_fields=["is_approved", "updated_at"])
        return Response(self.get_serializer(seo).data)


class PublishingJobViewSet(viewsets.ModelViewSet):
    queryset = PublishingJob.objects.all()
    serializer_class = PublishingJobSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        job = self.get_object()
        result = PublishingAgent().execute_with_tracking(
            AgentContext(
                project=job.project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": job.pk},
            )
        )
        code = status.HTTP_200_OK if result.success else status.HTTP_400_BAD_REQUEST
        return Response(
            {"success": result.success, "output": result.output_payload, "error_message": result.error_message},
            status=code,
        )


class YouTubeVideoViewSet(viewsets.ModelViewSet):
    queryset = YouTubeVideo.objects.all()
    serializer_class = YouTubeVideoSerializer


class AnalyticsSnapshotViewSet(viewsets.ModelViewSet):
    queryset = AnalyticsSnapshot.objects.all()
    serializer_class = AnalyticsSnapshotSerializer


class AgentExecutionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AgentExecution.objects.all()
    serializer_class = AgentExecutionSerializer


class ProviderConfigurationViewSet(viewsets.ModelViewSet):
    queryset = ProviderConfiguration.objects.all()
    serializer_class = ProviderConfigurationSerializer


class SystemSettingViewSet(viewsets.ModelViewSet):
    queryset = SystemSetting.objects.all()
    serializer_class = SystemSettingSerializer


@api_view(["GET"])
def dashboard_overview(request):
    """Aggregate overview metrics, pipeline stages, and recent activity."""
    ensure_media_directories()
    total_projects = ProductionProject.objects.count()
    active_generations = ProductionProject.objects.exclude(
        current_state__in=[
            PipelineState.PUBLISHED,
            PipelineState.ANALYTICS_MONITORING,
            PipelineState.FAILED,
            PipelineState.CANCELLED,
            PipelineState.PAUSED,
        ]
    ).count()
    completed_productions = ProductionProject.objects.filter(
        current_state__in=[PipelineState.PUBLISHED, PipelineState.ANALYTICS_MONITORING]
    ).count()
    failed_tasks = AgentExecution.objects.filter(status=ExecutionStatus.FAILED).count()
    scheduled_uploads = PublishingJob.objects.filter(scheduled_for__isnull=False).exclude(
        status=ExecutionStatus.COMPLETED
    ).count()
    published_videos = YouTubeVideo.objects.filter(published_at__isnull=False).count()

    latest_projects = ProductionProjectSerializer(ProductionProject.objects.all()[:10], many=True).data
    recent_executions = AgentExecutionSerializer(AgentExecution.objects.all()[:15], many=True).data

    return Response(
        {
            "metrics": {
                "total_projects": total_projects,
                "active_generations": active_generations,
                "completed_productions": completed_productions,
                "failed_tasks": failed_tasks,
                "scheduled_uploads": scheduled_uploads,
                "published_videos": published_videos,
            },
            "pipeline_stages": list(ORDERED_PIPELINE_STAGES),
            "latest_projects": latest_projects,
            "recent_executions": recent_executions,
        }
    )


@api_view(["GET"])
def agents_registry(request):
    """List all 13 registered AI agents and their Phase 1 status."""
    return Response({"agents": list_registered_agents()})


@api_view(["GET"])
def system_health(request):
    """Check real-time connectivity for Database, Redis, Celery, Ollama, and Gemini."""
    # 1. Database
    db_status = {"status": "online", "engine": settings.DATABASES["default"]["ENGINE"]}
    try:
        connection.ensure_connection()
    except Exception as exc:
        db_status = {"status": "offline", "error": str(exc)}

    # 2. Redis
    redis_status = {"status": "offline", "url": settings.CELERY_BROKER_URL}
    try:
        client = redis_lib.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
        if client.ping():
            redis_status = {"status": "online", "url": settings.CELERY_BROKER_URL}
    except Exception as exc:
        redis_status = {"status": "offline", "url": settings.CELERY_BROKER_URL, "error": str(exc)}

    # 3. Celery workers
    celery_status = {"status": "offline", "workers": []}
    if redis_status["status"] == "online":
        try:
            inspector = celery_app.control.inspect(timeout=1.5)
            ping_result = inspector.ping() or {}
            workers = list(ping_result.keys())
            celery_status = {
                "status": "online" if workers else "no_workers",
                "workers": workers,
            }
        except Exception as exc:
            celery_status = {"status": "offline", "workers": [], "error": str(exc)}

    # 4. Ollama
    ollama_status = OllamaProvider().check_health()

    # 5. Gemini
    gemini_status = GeminiProvider().check_health()

    # 6. YouTube Data API v3
    youtube_status = YouTubeDataProvider().check_health()

    # 7. Google Lyria
    lyria_status = LyriaMusicProvider().check_health()

    # 8. Google Veo & Image Gen
    veo_status = VeoVideoProvider().check_health()
    image_status = GeminiImageProvider().check_health()
    youtube_oauth_status = YouTubeOAuthManager().get_connection_status()
    youtube_analytics_status = YouTubeAnalyticsProvider().check_health()

    return Response(
        {
            "database": db_status,
            "redis": redis_status,
            "celery": celery_status,
            "ollama": ollama_status,
            "gemini": gemini_status,
            "youtube": youtube_status,
            "youtube_oauth": youtube_oauth_status,
            "youtube_analytics": youtube_analytics_status,
            "lyria": lyria_status,
            "veo": veo_status,
            "image_gen": image_status,
        }
    )


@api_view(["GET"])
def youtube_connection_status(request):
    return Response(YouTubeOAuthManager().get_connection_status())


@api_view(["POST"])
def youtube_connect(request):
    try:
        return Response(YouTubeOAuthManager().create_authorization_url())
    except (ProviderUnavailableError, ProviderError) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
def youtube_oauth_callback(request):
    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    if not code or not state:
        return Response({"detail": "Missing code or state parameter."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        return Response(YouTubeOAuthManager().exchange_code(code=code, state=state))
    except (ProviderUnavailableError, ProviderError) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
def youtube_disconnect(request):
    return Response(YouTubeOAuthManager().disconnect())


def _parse_date_range(request) -> tuple[date, date]:
    end_str = request.query_params.get("end_date") or (request.data.get("end_date") if isinstance(request.data, dict) else None)
    start_str = request.query_params.get("start_date") or (request.data.get("start_date") if isinstance(request.data, dict) else None)
    end_d = date.fromisoformat(end_str) if end_str else timezone.now().date()
    start_d = date.fromisoformat(start_str) if start_str else (end_d - timedelta(days=30))
    return start_d, end_d


@api_view(["GET"])
def analytics_overview(request):
    start_d, end_d = _parse_date_range(request)
    qs = DailyAnalyticsRecord.objects.filter(
        youtube_video__isnull=True, record_date__gte=start_d, record_date__lte=end_d
    )
    agg = qs.aggregate(
        total_views=Sum("views"),
        total_watch_time_minutes=Sum("watch_time_minutes"),
        total_likes=Sum("likes"),
        total_comments=Sum("comments"),
        total_shares=Sum("shares"),
        subscribers_gained=Sum("subscribers_gained"),
        subscribers_lost=Sum("subscribers_lost"),
    )
    avg_dur_vals = [r.average_view_duration_seconds for r in qs if r.average_view_duration_seconds is not None]
    avg_pct_vals = [r.average_view_percentage for r in qs if r.average_view_percentage is not None]

    return Response(
        {
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "record_count": qs.count(),
            "integration": YouTubeAnalyticsProvider().check_health(),
            "metrics": {
                **agg,
                "average_view_duration_seconds": round(sum(avg_dur_vals) / len(avg_dur_vals), 2) if avg_dur_vals else None,
                "average_view_percentage": round(sum(avg_pct_vals) / len(avg_pct_vals), 2) if avg_pct_vals else None,
            },
        }
    )


@api_view(["GET"])
def analytics_channel(request):
    start_d, end_d = _parse_date_range(request)
    qs = DailyAnalyticsRecord.objects.filter(
        youtube_video__isnull=True, record_date__gte=start_d, record_date__lte=end_d
    ).order_by("record_date")
    return Response({"records": DailyAnalyticsRecordSerializer(qs, many=True).data})


@api_view(["GET"])
def analytics_videos(request):
    fmt = request.query_params.get("format")
    lang = request.query_params.get("language")
    videos_qs = YouTubeVideo.objects.select_related("project").all()
    if fmt:
        videos_qs = videos_qs.filter(content_format=fmt)
    if lang:
        videos_qs = videos_qs.filter(project__language__iexact=lang)

    rows = []
    for v in videos_qs:
        snap = v.video_analytics_snapshots.first()
        prof = getattr(v, "performance_profile", None)
        rows.append(
            {
                "id": v.pk,
                "youtube_video_id": v.youtube_video_id,
                "youtube_url": v.youtube_url,
                "title": v.title,
                "language": v.project.language,
                "content_format": v.content_format,
                "classification_confidence": v.classification_confidence,
                "published_at": v.published_at,
                "latest_snapshot": VideoAnalyticsSnapshotSerializer(snap).data if snap else None,
                "performance_profile": ContentPerformanceProfileSerializer(prof).data if prof else None,
            }
        )
    return Response({"videos": rows})


@api_view(["GET"])
def analytics_trends(request):
    start_d, end_d = _parse_date_range(request)
    qs = DailyAnalyticsRecord.objects.filter(
        youtube_video__isnull=True, record_date__gte=start_d, record_date__lte=end_d
    ).order_by("record_date")
    series = [
        {
            "date": r.record_date.isoformat(),
            "views": r.views,
            "watch_time_minutes": r.watch_time_minutes,
            "subscribers_gained": r.subscribers_gained,
            "likes": r.likes,
            "comments": r.comments,
        }
        for r in qs
    ]
    return Response({"trends": series})


@api_view(["GET"])
def analytics_content_comparison(request):
    profiles = ContentPerformanceProfile.objects.select_related("youtube_video", "youtube_video__project").all()
    by_format = {}
    by_language = {}
    for p in profiles:
        snap = p.youtube_video.video_analytics_snapshots.first()
        views = snap.views if snap else None
        by_format.setdefault(p.content_format, []).append(views)
        by_language.setdefault(p.language or "Unknown", []).append(views)

    def _summarize(group_map):
        out = {}
        for k, vals in group_map.items():
            non_null = [v for v in vals if v is not None]
            out[k] = {
                "video_count": len(vals),
                "total_views": sum(non_null) if non_null else None,
                "avg_views": round(sum(non_null) / len(non_null), 1) if non_null else None,
            }
        return out

    return Response({"by_format": _summarize(by_format), "by_language": _summarize(by_language)})


@api_view(["GET"])
def analytics_insights(request):
    qs = AnalyticsInsight.objects.all()[:50]
    return Response({"insights": AnalyticsInsightSerializer(qs, many=True).data})


@api_view(["GET"])
def analytics_recommendations(request):
    feedback = SystemSetting.objects.filter(key="analytics_feedback_context").first()
    insights = AnalyticsInsight.objects.all()[:20]
    return Response(
        {
            "advisory_feedback": feedback.value if feedback else {},
            "recommendations": AnalyticsInsightSerializer(insights, many=True).data,
        }
    )


@api_view(["GET"])
def analytics_sync_status(request):
    last_ok = AnalyticsSyncJob.objects.filter(status=ExecutionStatus.COMPLETED).first()
    latest = AnalyticsSyncJob.objects.first()
    return Response(
        {
            "integration": YouTubeAnalyticsProvider().check_health(),
            "last_successful_sync_at": last_ok.completed_at if last_ok else None,
            "latest_job": AnalyticsSyncJobSerializer(latest).data if latest else None,
        }
    )


@api_view(["GET"])
def analytics_sync_history(request):
    jobs = AnalyticsSyncJob.objects.all()[:25]
    return Response({"history": AnalyticsSyncJobSerializer(jobs, many=True).data})


@api_view(["POST"])
def analytics_sync(request):
    try:
        start_d, end_d = _parse_date_range(request)
    except ValueError as exc:
        return Response({"detail": f"Invalid date format: {exc}"}, status=status.HTTP_400_BAD_REQUEST)
    job = sync_analytics_data(provider=YouTubeAnalyticsProvider(), start_date=start_d, end_date=end_d)
    code = status.HTTP_200_OK if job.status == ExecutionStatus.COMPLETED else status.HTTP_400_BAD_REQUEST
    return Response(AnalyticsSyncJobSerializer(job).data, status=code)


@api_view(["POST"])
def analytics_generate_insights(request):
    project = ProductionProject.objects.first()
    if not project:
        return Response({"detail": "No ProductionProject available."}, status=status.HTTP_400_BAD_REQUEST)
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(project=project, stage=PipelineState.ANALYTICS_MONITORING)
    )
    return Response({"success": res.success, "output": res.output_payload})


@api_view(["POST"])
def analytics_generate_recommendations(request):
    return analytics_generate_insights(request._request)
