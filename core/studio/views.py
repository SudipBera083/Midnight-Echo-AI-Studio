from datetime import date, timedelta
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.db import IntegrityError, connection, transaction
from django.db.models import Max, Sum
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
import redis as redis_lib
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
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
from agents.publishing import (
    PublishingAgent,
    convert_schedule_to_utc,
    prepare_publishing_upload,
    validate_publishing_readiness,
)
from agents.video_assembly import VideoAssemblyAgent, VideoValidationAgent
from agents.registry import list_registered_agents
from ai_providers.base import ProviderError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from ai_providers.lyria_provider import LyriaMusicProvider
from ai_providers.ollama_provider import OllamaProvider
from ai_providers.veo_provider import VeoVideoProvider
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from ai_providers.youtube_oauth import STATE_SETTING_KEY, TOKEN_SETTING_KEY, YouTubeOAuthManager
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
    YouTubeChannelConnection,
    YouTubeVideo,
)
from .orchestrator import ProductionOrchestrator
from .permissions import (
    IsProjectOwnerOrOperator,
    IsStudioOperator,
    filter_queryset_for_user,
    is_operator_user,
)
from .serializers import (
    AgentExecutionSerializer,
    AnalyticsInsightSerializer,
    AnalyticsSnapshotSerializer,
    AnalyticsSyncJobSerializer,
    AudioValidationSerializer,
    ContentPerformanceProfileSerializer,
    DailyAnalyticsRecordSerializer,
    DesktopAutomationJobSerializer,
    LyricsValidationSerializer,
    LyricsVersionSerializer,
    MusicGenerationSerializer,
    ProductionProjectSerializer,
    ProviderConfigurationSerializer,
    PublishingJobSerializer,
    ResearchReportSerializer,
    SEODataSerializer,
    SceneVisualShotSerializer,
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
from .storage import ensure_media_directories, serve_protected_media


class ProductionProjectViewSet(viewsets.ModelViewSet):
    queryset = ProductionProject.objects.all()
    serializer_class = ProductionProjectSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        return filter_queryset_for_user(super().get_queryset(), self.request.user, project_lookup="")

    def perform_create(self, serializer):
        user = getattr(self.request, "user", None)
        owner = user if (user and getattr(user, "is_authenticated", False)) else None
        serializer.save(owner=owner)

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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs


class SongIdeaViewSet(viewsets.ModelViewSet):
    queryset = SongIdea.objects.all()
    serializer_class = SongIdeaSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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
        from agents.phase3 import is_placeholder_lyrics

        lyrics_version = self.get_object()
        if is_placeholder_lyrics(lyrics_version):
            return Response(
                {"detail": "Placeholder lyrics cannot be approved as genuine content."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        force = bool((request.data or {}).get("force", False)) if isinstance(request.data, dict) else False
        has_passed = lyrics_version.validations.filter(passed=True).exists()
        if not has_passed and not force:
            return Response(
                {"detail": "LyricsVersion has not passed critic validation (score >= 85). Pass force=true to override."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            project = lyrics_version.project
            project.lyrics_versions.update(is_approved=False)
            lyrics_version.is_approved = True
            lyrics_version.save(update_fields=["is_approved", "updated_at"])

            # Relink only same-project MusicGeneration records currently pointing
            # to placeholder lyrics; never touch genuine lyrics or other projects.
            placeholder_lv_ids = [
                lv.pk
                for lv in project.lyrics_versions.exclude(pk=lyrics_version.pk)
                if is_placeholder_lyrics(lv)
            ]
            if placeholder_lv_ids:
                project.music_generations.filter(
                    lyrics_version_id__in=placeholder_lv_ids
                ).update(
                    lyrics_version=lyrics_version,
                    updated_at=timezone.now(),
                )
        return Response(self.get_serializer(lyrics_version).data)


class LyricsValidationViewSet(viewsets.ModelViewSet):
    queryset = LyricsValidation.objects.all()
    serializer_class = LyricsValidationSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "lyrics_version__project")
        lyrics_id = self.request.query_params.get("lyrics_version")
        return qs.filter(lyrics_version_id=lyrics_id) if lyrics_id else qs


class MusicGenerationViewSet(viewsets.ModelViewSet):
    queryset = MusicGeneration.objects.all()
    serializer_class = MusicGenerationSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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
            if not is_operator_user(user):
                return Response(
                    {"detail": "Force approval requires an authenticated staff/operator user."},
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
        """Protected media delivery endpoint with ownership/RBAC and path-traversal validation."""
        generation = self.get_object()
        if not generation.audio_file_path:
            return Response({"detail": "No audio file attached to this generation."}, status=status.HTTP_404_NOT_FOUND)
        return serve_protected_media(
            category="audio",
            file_path=generation.audio_file_path,
            content_type=generation.mime_type or "audio/wav",
            not_found_detail="Audio file not accessible.",
        )


class AudioValidationViewSet(viewsets.ModelViewSet):
    queryset = AudioValidation.objects.all()
    serializer_class = AudioValidationSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "music_generation__project")
        gen_id = self.request.query_params.get("music_generation")
        return qs.filter(music_generation_id=gen_id) if gen_id else qs


class VideoStoryboardViewSet(viewsets.ModelViewSet):
    queryset = VideoStoryboard.objects.all()
    serializer_class = VideoStoryboardSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    def perform_update(self, serializer):
        from rest_framework.exceptions import PermissionDenied

        if "is_approved" in serializer.validated_data:
            raise PermissionDenied("Direct modification of is_approved is not permitted; use POST /approve/.")
        serializer.save()

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        from .desktop_jobs import approve_video_storyboard

        user = getattr(request, "user", None)
        if not is_operator_user(user):
            return Response(
                {"detail": "Storyboard approval requires an authenticated staff/operator user."},
                status=status.HTTP_403_FORBIDDEN,
            )
        storyboard = self.get_object()
        data = request.data if isinstance(request.data, dict) else {}
        actor = getattr(user, "username", "") or "studio_operator"
        notes = str(data.get("notes") or data.get("reason") or "")
        try:
            res = approve_video_storyboard(storyboard.pk, actor=actor, notes=notes)
        except LookupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        payload = self.get_serializer(res["storyboard"]).data
        payload["idempotent"] = res["idempotent"]
        return Response(payload, status=status.HTTP_200_OK)


class VideoSceneViewSet(viewsets.ModelViewSet):
    queryset = VideoScene.objects.all()
    serializer_class = VideoSceneSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        return filter_queryset_for_user(super().get_queryset(), self.request.user, "storyboard__project")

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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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

    @action(
        detail=True,
        methods=["post"],
        url_path="approve-publishing",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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

    @action(
        detail=True,
        methods=["post"],
        url_path="publish",
        permission_classes=[permissions.IsAuthenticated, IsStudioOperator],
    )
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
        return serve_protected_media(
            category="final_videos",
            file_path=vg.output_file_path,
            content_type="video/mp4",
            not_found_detail="Video file not accessible.",
        )


class VideoValidationViewSet(viewsets.ModelViewSet):
    queryset = VideoValidation.objects.all()
    serializer_class = VideoValidationSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "video_generation__project")
        vg_id = self.request.query_params.get("video_generation")
        return qs.filter(video_generation_id=vg_id) if vg_id else qs


class ThumbnailViewSet(viewsets.ModelViewSet):
    queryset = Thumbnail.objects.all()
    serializer_class = ThumbnailSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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
        return serve_protected_media(
            category="thumbnails",
            file_path=thumb.file_path,
            content_type=thumb.mime_type or "image/png",
            not_found_detail="Thumbnail file not accessible.",
        )


class SEODataViewSet(viewsets.ModelViewSet):
    queryset = SEOData.objects.all()
    serializer_class = SEODataSerializer
    permission_classes = [IsProjectOwnerOrOperator]

    def get_queryset(self):
        qs = filter_queryset_for_user(super().get_queryset(), self.request.user, "project")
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
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get("project")
        return qs.filter(project_id=project_id) if project_id else qs

    @action(detail=True, methods=["get"])
    def readiness(self, request, pk=None):
        job = self.get_object()
        return Response(validate_publishing_readiness(job))

    @action(detail=True, methods=["post"])
    def prepare(self, request, pk=None):
        job = self.get_object()
        actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
        result = prepare_publishing_upload(job, actor=actor)
        code = status.HTTP_200_OK if result["prepared"] else status.HTTP_400_BAD_REQUEST
        return Response(result, status=code)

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
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]


class AnalyticsSnapshotViewSet(viewsets.ModelViewSet):
    queryset = AnalyticsSnapshot.objects.all()
    serializer_class = AnalyticsSnapshotSerializer
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]


class AgentExecutionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AgentExecution.objects.all()
    serializer_class = AgentExecutionSerializer
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]


class ProviderConfigurationViewSet(viewsets.ModelViewSet):
    queryset = ProviderConfiguration.objects.all()
    serializer_class = ProviderConfigurationSerializer
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]


class SystemSettingViewSet(viewsets.ModelViewSet):
    queryset = SystemSetting.objects.all()
    serializer_class = SystemSettingSerializer
    permission_classes = [permissions.IsAuthenticated, IsStudioOperator]

    def get_queryset(self):
        return super().get_queryset().exclude(key__in=[TOKEN_SETTING_KEY, STATE_SETTING_KEY])


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def healthz(request):
    """Minimal unauthenticated liveness probe for Docker/reverse-proxy healthchecks."""
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@ensure_csrf_cookie
def auth_csrf(request):
    """Issue a CSRF cookie and return the active CSRF token for SPA requests."""
    return Response({"csrfToken": get_token(request)})


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def auth_login(request):
    """Authenticate an operator or studio user via Django session auth."""
    data = request.data if isinstance(request.data, dict) else {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    user = authenticate(request, username=username, password=password)
    if user is None or not user.is_active:
        return Response({"detail": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)
    login(request, user)
    return Response(
        {
            "id": user.pk,
            "username": user.username,
            "is_staff": user.is_staff,
            "is_superuser": user.is_superuser,
            "is_operator": is_operator_user(user),
        }
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def auth_logout(request):
    """Terminate the current authenticated session."""
    logout(request)
    return Response({"status": "logged_out"})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def auth_me(request):
    """Return the authenticated user's identity and operator role flags."""
    user = request.user
    return Response(
        {
            "id": user.pk,
            "username": user.username,
            "is_staff": user.is_staff,
            "is_superuser": user.is_superuser,
            "is_operator": is_operator_user(user),
        }
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def agents_registry(request):
    """List all 13 registered AI agents and their Phase 1 status."""
    return Response({"agents": list_registered_agents()})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def gemini_workspace_detail(request, project_id: int):
    """Return Gemini Creative Workspace prompt history and manually imported assets."""
    from .gemini_workspace import get_gemini_workspace_state

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(get_gemini_workspace_state(project))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def gemini_workspace_generate_prompt(request, project_id: int):
    """Generate a self-contained, copy-paste-ready prompt for Gemini (Google AI Pro)."""
    from .gemini_workspace import generate_gemini_prompt

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    data = request.data if isinstance(request.data, dict) else {}
    prompt_type = str(data.get("prompt_type", "")).strip()
    language = data.get("language")
    extra_instructions = str(data.get("extra_instructions", "") or "")
    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        record = generate_gemini_prompt(
            project,
            prompt_type,
            language=str(language).strip() if language else None,
            extra_instructions=extra_instructions,
            actor=actor,
        )
        return Response(record, status=status.HTTP_201_CREATED)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def gemini_workspace_mark_copied(request, project_id: int):
    """Record a prompt copy event in project prompt history."""
    from .gemini_workspace import mark_prompt_copied

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    data = request.data if isinstance(request.data, dict) else {}
    prompt_id = str(data.get("prompt_id", "")).strip()
    if not prompt_id:
        return Response({"detail": "prompt_id is required."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        return Response(mark_prompt_copied(project, prompt_id))
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def gemini_workspace_update_prompt_status(request, project_id: int):
    """Update external-generation status metadata for a saved Gemini Workspace prompt."""
    from .gemini_workspace import update_prompt_generation_status

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    data = request.data if isinstance(request.data, dict) else {}
    prompt_id = str(data.get("prompt_id", "")).strip()
    generation_status = str(data.get("generation_status", "")).strip()
    status_note = str(data.get("status_note", "") or "")
    if not prompt_id:
        return Response({"detail": "prompt_id is required."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        updated = update_prompt_generation_status(
            project,
            prompt_id,
            generation_status=generation_status,
            status_note=status_note,
        )
        return Response(updated, status=status.HTTP_200_OK)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except LookupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def import_scene_visual_shot(request, project_id: int, scene_id: int):
    """Import a still image (PNG/JPG/JPEG/WebP) as a SceneVisualShot on a project VideoScene."""
    import math
    from pathlib import Path
    import uuid
    from PIL import Image, UnidentifiedImageError
    from .models import MotionEffect, SceneVisualShot, ShotTransitionType
    from .storage import get_project_artifact_path

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

    scene = (
        VideoScene.objects.select_related("storyboard")
        .filter(pk=scene_id, storyboard__project=project)
        .first()
    )
    if not scene:
        return Response(
            {"detail": "VideoScene not found for this project."},
            status=status.HTTP_404_NOT_FOUND,
        )

    file_obj = request.FILES.get("file") if hasattr(request, "FILES") else None
    if file_obj is None:
        return Response({"detail": "An image file upload is required."}, status=status.HTTP_400_BAD_REQUEST)

    allowed_exts = {".png", ".jpg", ".jpeg", ".webp"}
    orig_name = Path(getattr(file_obj, "name", "shot.png") or "shot.png").name
    ext = Path(orig_name).suffix.lower()
    if ext not in allowed_exts:
        return Response(
            {"detail": f"Unsupported image format '{ext}'. Allowed: .png, .jpg, .jpeg, .webp."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    max_bytes = 10 * 1024 * 1024  # 10 MB
    declared_size = getattr(file_obj, "size", None)
    if declared_size is not None and declared_size > max_bytes:
        return Response(
            {"detail": f"Uploaded image exceeds maximum allowed size ({max_bytes} bytes)."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    data = request.data
    motion_effect = str(data.get("motion_effect") or MotionEffect.ZOOM_IN).strip().lower()
    if motion_effect not in MotionEffect.values:
        return Response(
            {"detail": f"Unsupported motion_effect '{motion_effect}'. Allowed: {', '.join(MotionEffect.values)}."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    transition_type = str(data.get("transition_type") or ShotTransitionType.FADE).strip().lower()
    if transition_type not in ShotTransitionType.values:
        return Response(
            {"detail": f"Unsupported transition_type '{transition_type}'. Allowed: {', '.join(ShotTransitionType.values)}."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        duration_seconds = float(data.get("duration_seconds") if data.get("duration_seconds") not in (None, "") else 5.0)
    except (TypeError, ValueError):
        return Response({"detail": "duration_seconds must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)
    if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
        return Response({"detail": "duration_seconds must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)

    default_trans_dur = 0.0 if transition_type == ShotTransitionType.CUT else 0.5
    try:
        transition_duration = float(
            data.get("transition_duration") if data.get("transition_duration") not in (None, "") else default_trans_dur
        )
    except (TypeError, ValueError):
        return Response({"detail": "transition_duration must be a non-negative number."}, status=status.HTTP_400_BAD_REQUEST)
    if not math.isfinite(transition_duration) or transition_duration < 0.0 or transition_duration >= duration_seconds:
        return Response(
            {"detail": "transition_duration must be >= 0 and less than duration_seconds."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    raw_shot_num = data.get("shot_number")
    explicit_shot_num: int | None = None
    if raw_shot_num is not None and str(raw_shot_num).strip() != "":
        if isinstance(raw_shot_num, bool):
            return Response({"detail": "shot_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            explicit_shot_num = int(raw_shot_num)
        except (TypeError, ValueError):
            return Response({"detail": "shot_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        if explicit_shot_num <= 0:
            return Response({"detail": "shot_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)

    # Read and validate image bytes before touching project storage
    raw_bytes = bytearray()
    if hasattr(file_obj, "chunks"):
        for chunk in file_obj.chunks():
            raw_bytes.extend(chunk)
            if len(raw_bytes) > max_bytes:
                return Response(
                    {"detail": f"Uploaded image exceeds maximum allowed size ({max_bytes} bytes)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
    else:
        raw_bytes.extend(file_obj.read())
        if len(raw_bytes) > max_bytes:
            return Response(
                {"detail": f"Uploaded image exceeds maximum allowed size ({max_bytes} bytes)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
    if not raw_bytes:
        return Response({"detail": "Uploaded image file is empty."}, status=status.HTTP_400_BAD_REQUEST)

    import io
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img2:
            width, height = img2.size
            img_format = (img2.format or "").upper()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        return Response({"detail": f"Invalid image file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

    if width < 320 or height < 180:
        return Response(
            {"detail": f"Image dimensions ({width}x{height}) are below minimum 320x180."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    mime_type = mime_map.get(ext, f"image/{img_format.lower()}" if img_format else "image/png")

    dest_path: Path | None = None
    try:
        with transaction.atomic():
            locked_scene = VideoScene.objects.select_for_update().get(pk=scene.pk)
            if explicit_shot_num is not None:
                if locked_scene.visual_shots.filter(shot_number=explicit_shot_num).exists():
                    return Response(
                        {"detail": f"Shot number {explicit_shot_num} already exists on VideoScene #{locked_scene.pk}."},
                        status=status.HTTP_409_CONFLICT,
                    )
                shot_number = explicit_shot_num
            else:
                max_shot = locked_scene.visual_shots.aggregate(m=Max("shot_number"))["m"] or 0
                shot_number = max_shot + 1

            dest_path = get_project_artifact_path(
                "scene_images",
                project.production_id,
                f"scene{locked_scene.scene_number}_shot{shot_number}_{uuid.uuid4().hex[:8]}_{orig_name}",
            )
            dest_path.write_bytes(bytes(raw_bytes))

            shot = SceneVisualShot.objects.create(
                video_scene=locked_scene,
                shot_number=shot_number,
                image_path=str(dest_path),
                prompt_text=str(data.get("prompt_text") or "").strip(),
                duration_seconds=round(duration_seconds, 3),
                motion_effect=motion_effect,
                transition_type=transition_type,
                transition_duration=round(transition_duration, 3),
                source=str(data.get("source") or "gemini_manual_import").strip()[:64],
                width=width,
                height=height,
                file_size_bytes=len(raw_bytes),
                mime_type=mime_type,
                is_approved=False,
            )
    except IntegrityError:
        if dest_path is not None:
            dest_path.unlink(missing_ok=True)
        return Response(
            {"detail": "Duplicate shot number conflict on this VideoScene."},
            status=status.HTTP_409_CONFLICT,
        )

    payload = SceneVisualShotSerializer(shot).data
    payload.update(
        {
            "project_id": project.pk,
            "storyboard_id": scene.storyboard_id,
            "requires_approval": True,
        }
    )
    return Response(payload, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def serve_scene_shot_media(request, project_id: int, scene_id: int, shot_id: int):
    """Serve a protected SceneVisualShot image file safely."""
    from .models import SceneVisualShot

    shot = (
        SceneVisualShot.objects.select_related("video_scene__storyboard__project")
        .filter(
            pk=shot_id,
            video_scene_id=scene_id,
            video_scene__storyboard__project_id=project_id,
        )
        .first()
    )
    if not shot:
        return Response({"detail": "Shot not found."}, status=status.HTTP_404_NOT_FOUND)
    return serve_protected_media(
        category="scene_images",
        file_path=shot.image_path,
        content_type=shot.mime_type or "image/png",
        not_found_detail="Shot image file not accessible.",
    )


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def render_scene_motion(request, project_id: int, scene_id: int):
    """Dispatch or inspect async Celery FFmpeg motion rendering for a VideoScene's shots."""
    from .tasks import render_scene_motion_task

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

    scene = (
        VideoScene.objects.select_related("storyboard")
        .filter(pk=scene_id, storyboard__project=project)
        .first()
    )
    if not scene:
        return Response(
            {"detail": "VideoScene not found for this project."},
            status=status.HTTP_404_NOT_FOUND,
        )

    if request.method == "GET":
        exec_id = request.query_params.get("execution_id")
        qs = AgentExecution.objects.filter(project=project, agent_name="ImageMotionRenderer").order_by("-created_at", "-id")
        ex = qs.filter(pk=exec_id).first() if exec_id else qs.first()
        if not ex:
            return Response({"status": "NOT_STARTED", "scene_id": scene.pk})
        return Response(
            {
                "execution_id": ex.pk,
                "status": ex.status,
                "celery_task_id": ex.celery_task_id,
                "output": ex.output_payload,
                "error_message": ex.error_message,
                "started_at": ex.started_at.isoformat() if ex.started_at else None,
                "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
            }
        )

    shots = list(scene.visual_shots.order_by("shot_number"))
    if not shots:
        return Response(
            {"detail": f"VideoScene #{scene.pk} has no SceneVisualShot records to render."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    data = request.data if isinstance(request.data, dict) else {}
    replace_scene_file = bool(data.get("replace_scene_file", False))
    execution = AgentExecution.objects.create(
        project=project,
        agent_name="ImageMotionRenderer",
        stage=PipelineState.VIDEO_GENERATION,
        status=ExecutionStatus.PENDING,
        input_payload={"scene_id": scene.pk, "replace_scene_file": replace_scene_file},
    )
    task = render_scene_motion_task.delay(
        project.pk,
        scene.pk,
        execution_id=execution.pk,
        replace_scene_file=replace_scene_file,
    )
    execution.celery_task_id = str(getattr(task, "id", "") or "")
    execution.save(update_fields=["celery_task_id", "updated_at"])

    return Response(
        {
            "task_id": execution.celery_task_id,
            "execution_id": execution.pk,
            "status": execution.status,
            "project_id": project.pk,
            "scene_id": scene.pk,
            "shot_count": len(shots),
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def storyboard_timeline_detail(request, project_id: int, storyboard_id: int):
    """Return read-only timeline coverage, missing duration, gaps, and assembly readiness for a storyboard."""
    from agents.timeline_planner import plan_storyboard_timeline

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    storyboard = VideoStoryboard.objects.filter(pk=storyboard_id, project=project).first()
    if not storyboard:
        return Response({"detail": "VideoStoryboard not found for this project."}, status=status.HTTP_404_NOT_FOUND)
    probe_files = str(request.query_params.get("probe_files", "true")).lower() not in ("0", "false", "no")
    return Response(plan_storyboard_timeline(storyboard, probe_files=probe_files))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def schedule_scene_shots(request, project_id: int, scene_id: int):
    """Distribute target_duration_seconds across a scene's SceneVisualShots accounting for xfade overlaps."""
    from agents.timeline_planner import distribute_shot_durations

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    scene = (
        VideoScene.objects.select_related("storyboard")
        .filter(pk=scene_id, storyboard__project=project)
        .first()
    )
    if not scene:
        return Response({"detail": "VideoScene not found for this project."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    try:
        target_dur = float(data.get("target_duration_seconds") or 0.0)
    except (TypeError, ValueError):
        return Response({"detail": "target_duration_seconds must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)

    existing_shots = list(scene.visual_shots.order_by("shot_number"))
    shot_specs = data.get("shots")
    if shot_specs is None:
        if not existing_shots:
            return Response(
                {"detail": "Scene has no SceneVisualShot records and no shots payload was provided."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        shot_specs = [
            {
                "shot_number": s.shot_number,
                "weight": 1.0,
                "transition_type": s.transition_type,
                "transition_duration": s.transition_duration,
            }
            for s in existing_shots
        ]

    try:
        plan = distribute_shot_durations(target_dur, shot_specs)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    apply_updates = bool(data.get("apply", False))
    if apply_updates and existing_shots:
        by_num = {s.shot_number: s for s in existing_shots}
        with transaction.atomic():
            for item in plan["shots"]:
                shot_obj = by_num.get(item["shot_number"])
                if shot_obj:
                    shot_obj.duration_seconds = item["duration_seconds"]
                    shot_obj.transition_type = item["transition_type"]
                    shot_obj.transition_duration = item["transition_duration"]
                    shot_obj.save(
                        update_fields=["duration_seconds", "transition_type", "transition_duration", "updated_at"]
                    )

    plan["applied"] = bool(apply_updates and existing_shots)
    plan["scene_id"] = scene.pk
    return Response(plan, status=status.HTTP_200_OK)


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def assemble_storyboard_video(request, project_id: int, storyboard_id: int):
    """Validate storyboard timeline coverage and dispatch async final video assembly via Celery."""
    from agents.timeline_planner import plan_storyboard_timeline
    from .tasks import assemble_storyboard_video_task

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    storyboard = VideoStoryboard.objects.filter(pk=storyboard_id, project=project).first()
    if not storyboard:
        return Response({"detail": "VideoStoryboard not found for this project."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        exec_id = request.query_params.get("execution_id")
        qs = AgentExecution.objects.filter(
            project=project, agent_name="VideoAssemblyAgent", stage=PipelineState.VIDEO_ASSEMBLY
        ).order_by("-created_at", "-id")
        ex = qs.filter(pk=exec_id).first() if exec_id else qs.first()
        if not ex:
            return Response({"status": "NOT_STARTED", "storyboard_id": storyboard.pk})
        return Response(
            {
                "execution_id": ex.pk,
                "status": ex.status,
                "celery_task_id": ex.celery_task_id,
                "output": ex.output_payload,
                "error_message": ex.error_message,
                "started_at": ex.started_at.isoformat() if ex.started_at else None,
                "completed_at": ex.completed_at.isoformat() if ex.completed_at else None,
            }
        )

    data = request.data if isinstance(request.data, dict) else {}
    preview_only = bool(data.get("preview_only", False))
    normalize_audio = bool(data.get("normalize_audio", True))
    aspect_ratio = str(data.get("aspect_ratio") or storyboard.aspect_ratio or "16:9").strip()
    if aspect_ratio not in ("16:9", "9:16"):
        return Response({"detail": "aspect_ratio must be '16:9' or '9:16'."}, status=status.HTTP_400_BAD_REQUEST)

    timeline = plan_storyboard_timeline(storyboard, probe_files=True)
    if not timeline["audio_approved"]:
        return Response(
            {"detail": "Approved MusicGeneration is required before storyboard assembly.", "timeline": timeline},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if timeline["scene_count"] == 0:
        return Response(
            {"detail": "Storyboard has no registered VideoScene records.", "timeline": timeline},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if timeline["missing_files"]:
        return Response(
            {"detail": f"Missing scene video files for scenes: {timeline['missing_files']}.", "timeline": timeline},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if timeline["invalid_durations"]:
        return Response(
            {"detail": f"Invalid or unreadable media duration for scenes: {timeline['invalid_durations']}.", "timeline": timeline},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not preview_only and not timeline["assembly_ready"]:
        return Response(
            {
                "detail": (
                    f"Timeline is incomplete for final assembly (registered={timeline['registered_video_duration_seconds']}s, "
                    f"target_audio={timeline['target_audio_duration_seconds']}s, missing={timeline['missing_duration_seconds']}s). "
                    "Pass preview_only=true to render a partial preview."
                ),
                "timeline": timeline,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    execution = AgentExecution.objects.create(
        project=project,
        agent_name="VideoAssemblyAgent",
        stage=PipelineState.VIDEO_ASSEMBLY,
        status=ExecutionStatus.PENDING,
        input_payload={
            "storyboard_id": storyboard.pk,
            "aspect_ratio": aspect_ratio,
            "normalize_audio": normalize_audio,
            "preview_only": preview_only,
        },
    )
    task = assemble_storyboard_video_task.delay(
        project.pk,
        storyboard.pk,
        execution_id=execution.pk,
        aspect_ratio=aspect_ratio,
        normalize_audio=normalize_audio,
        preview_only=preview_only,
    )
    execution.celery_task_id = str(getattr(task, "id", "") or "")
    execution.save(update_fields=["celery_task_id", "updated_at"])

    return Response(
        {
            "task_id": execution.celery_task_id,
            "execution_id": execution.pk,
            "status": execution.status,
            "project_id": project.pk,
            "storyboard_id": storyboard.pk,
            "preview_only": preview_only,
            "normalize_audio": normalize_audio,
            "timeline": timeline,
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def project_desktop_jobs(request, project_id: int):
    """List or create DesktopAutomationJob records for a ProductionProject."""
    from .desktop_jobs import create_desktop_job
    from .models import DesktopAutomationJob, DesktopJobType

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        jobs = DesktopAutomationJob.objects.filter(project=project).order_by("-created_at")
        return Response(DesktopAutomationJobSerializer(jobs, many=True).data)

    data = request.data if isinstance(request.data, dict) else {}
    job_type = str(data.get("job_type") or DesktopJobType.FULL_SONG_LOOP).strip()
    raw_payload = data.get("input_payload")
    if raw_payload is None:
        raw_payload = {
            k: v
            for k, v in data.items()
            if k not in ("job_type", "chatgpt_project_url", "gemini_url")
        }
    try:
        job = create_desktop_job(
            project,
            job_type=job_type,
            input_payload=raw_payload,
            chatgpt_project_url=str(data.get("chatgpt_project_url") or ""),
            gemini_url=str(data.get("gemini_url") or ""),
        )
        return Response(DesktopAutomationJobSerializer(job).data, status=status.HTTP_201_CREATED)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def claim_next_desktop_job_view(request):
    """Atomically claim the next QUEUED DesktopAutomationJob."""
    from .desktop_jobs import claim_next_desktop_job, record_agent_status

    agent_name = str(
        request.query_params.get("agent_name")
        or getattr(getattr(request, "user", None), "username", "")
        or "windows_desktop_agent"
    )
    raw_bc = request.query_params.get("browser_connected")
    browser_connected: bool | None = None
    if raw_bc is not None:
        browser_connected = str(raw_bc).strip().lower() in ("1", "true", "yes")

    job = claim_next_desktop_job(agent_name=agent_name)
    record_agent_status(
        agent_name=agent_name,
        browser_connected=browser_connected,
        current_job_id=job.pk if job else None,
        current_step=job.current_step if job else "idle",
    )
    if job is None:
        return Response({"job": None}, status=status.HTTP_200_OK)
    return Response({"job": DesktopAutomationJobSerializer(job).data}, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_heartbeat(request, job_id: int):
    """Update progress, current step, and sanitized action logs for a running DesktopAutomationJob."""
    from .desktop_jobs import record_agent_status, update_desktop_job_heartbeat
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    req_proj = data.get("project_id")
    if req_proj is not None and int(req_proj) != job.project_id:
        return Response({"detail": "Job does not belong to the specified project."}, status=status.HTTP_404_NOT_FOUND)

    try:
        updated = update_desktop_job_heartbeat(
            job,
            current_step=str(data.get("current_step") or ""),
            action_entries=data.get("action_log"),
            screenshot_paths=data.get("screenshot_paths"),
            retrieved_lyrics=data.get("retrieved_lyrics"),
            retrieved_prompt=data.get("retrieved_prompt"),
            downloaded_file_path=data.get("downloaded_file_path"),
            resume_from_login=bool(data.get("resume_from_login", False)),
        )
        raw_bc = data.get("browser_connected")
        record_agent_status(
            agent_name=updated.claimed_by or "windows_desktop_agent",
            browser_connected=bool(raw_bc) if raw_bc is not None else None,
            current_job_id=updated.pk,
            current_step=updated.current_step,
        )
        return Response(DesktopAutomationJobSerializer(updated).data, status=status.HTTP_200_OK)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_pause_for_human(request, job_id: int):
    """Pause a DesktopAutomationJob for WAITING_FOR_LOGIN or WAITING_FOR_HUMAN_FEEDBACK."""
    from .desktop_jobs import pause_desktop_job_for_human, record_agent_status
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    req_proj = data.get("project_id")
    if req_proj is not None and int(req_proj) != job.project_id:
        return Response({"detail": "Job does not belong to the specified project."}, status=status.HTTP_404_NOT_FOUND)

    try:
        updated = pause_desktop_job_for_human(
            job,
            target_status=str(data.get("status") or "").strip(),
            reason=str(data.get("reason") or ""),
            downloaded_file_path=data.get("downloaded_file_path"),
            retrieved_lyrics=data.get("retrieved_lyrics"),
            retrieved_prompt=data.get("retrieved_prompt"),
        )
        raw_bc = data.get("browser_connected")
        record_agent_status(
            agent_name=updated.claimed_by or "windows_desktop_agent",
            browser_connected=bool(raw_bc) if raw_bc is not None else None,
            current_job_id=updated.pk,
            current_step=updated.current_step,
        )
        return Response(DesktopAutomationJobSerializer(updated).data, status=status.HTTP_200_OK)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_submit_feedback(request, job_id: int):
    """Submit track approval, music revision feedback, or job cancellation for a DesktopAutomationJob."""
    from .desktop_jobs import submit_desktop_job_feedback
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data
    req_proj = data.get("project_id")
    if req_proj is not None and str(req_proj).strip() != "":
        try:
            if int(req_proj) != job.project_id:
                return Response(
                    {"detail": "Job does not belong to the specified project."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        except (TypeError, ValueError):
            return Response({"detail": "Invalid project_id."}, status=status.HTTP_400_BAD_REQUEST)

    uploaded_file = request.FILES.get("file") if hasattr(request, "FILES") else None
    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    raw_targets = data.get("target_areas")
    target_areas = raw_targets if isinstance(raw_targets, list) else None
    try:
        res = submit_desktop_job_feedback(
            job,
            action=str(data.get("action") or ""),
            feedback=str(data.get("feedback") or ""),
            target_areas=target_areas,
            uploaded_file=uploaded_file,
            actor=actor,
        )
        return Response(
            {
                "job": DesktopAutomationJobSerializer(res["job"]).data,
                "revision_job": DesktopAutomationJobSerializer(res["revision_job"]).data
                if res["revision_job"]
                else None,
                "imported_assets": res["imported_assets"],
            },
            status=status.HTTP_200_OK,
        )
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_agent_status(request):
    """Return Windows Desktop Agent online/offline status, browser connection state, and active job."""
    from .desktop_jobs import get_agent_status
    from .models import DesktopAutomationJob

    info = get_agent_status()
    active_job_data = None
    if info.get("current_job_id"):
        active_job = DesktopAutomationJob.objects.filter(pk=info["current_job_id"]).first()
        if active_job:
            active_job_data = DesktopAutomationJobSerializer(active_job).data
    info["active_job"] = active_job_data
    return Response(info, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_audio_info(request, job_id: int):
    """Inspect downloaded audio file details and validation status for a DesktopAutomationJob."""
    from .desktop_jobs import inspect_desktop_job_audio
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(inspect_desktop_job_audio(job), status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_audio_preview(request, job_id: int):
    """Stream the downloaded audio file for a DesktopAutomationJob for operator review."""
    import mimetypes
    from django.http import FileResponse
    from .desktop_jobs import validate_safe_audio_download_path
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)
    try:
        safe_path = validate_safe_audio_download_path(job.downloaded_file_path)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    mime_type = mimetypes.guess_type(safe_path.name)[0] or "audio/mpeg"
    return FileResponse(open(safe_path, "rb"), content_type=mime_type, filename=safe_path.name)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_approve_track(request, job_id: int):
    """Explicitly approve and register the downloaded audio & lyrics for downstream video production."""
    from .desktop_jobs import explicit_approve_desktop_job_track
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    uploaded_file = request.FILES.get("file") if hasattr(request, "FILES") else None
    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        res = explicit_approve_desktop_job_track(
            job,
            actor=actor,
            approval_notes=str(data.get("approval_notes") or ""),
            uploaded_file=uploaded_file,
            allow_force=bool(data.get("allow_force", False)),
        )
        return Response(
            {
                "job": DesktopAutomationJobSerializer(res["job"]).data,
                "music_generation_id": res["music_generation_id"],
                "lyrics_version_id": res["lyrics_version_id"],
                "validation_passed": res["validation_passed"],
                "ready_for_video_production": res["ready_for_video_production"],
                "video_production_started": res["video_production_started"],
                "imported_assets": res["imported_assets"],
            },
            status=status.HTTP_200_OK,
        )
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_approve_lyrics(request, job_id: int):
    """Explicitly approve persisted lyrics & Gemini prompt to resume a FULL_SONG_LOOP job at Gemini."""
    from .desktop_jobs import approve_desktop_job_lyrics
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    req_proj = data.get("project_id")
    if req_proj is not None and str(req_proj).strip() != "":
        try:
            if int(req_proj) != job.project_id:
                return Response(
                    {"detail": "Job does not belong to the specified project."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        except (TypeError, ValueError):
            return Response({"detail": "Invalid project_id."}, status=status.HTTP_400_BAD_REQUEST)

    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        updated = approve_desktop_job_lyrics(
            job,
            actor=actor,
            notes=str(data.get("notes") or ""),
        )
        return Response(
            {
                "job": DesktopAutomationJobSerializer(updated).data,
                "lyrics_approved": True,
                "next_stage": "OPEN_GEMINI",
            },
            status=status.HTTP_200_OK,
        )
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_recover_chatgpt_output(request, job_id: int):
    """Persist recovered original ChatGPT outputs onto an existing waiting FULL_SONG_LOOP job."""
    from .desktop_jobs import recover_chatgpt_output_for_waiting_job
    from .models import DesktopAutomationJob

    job = DesktopAutomationJob.objects.select_related("project").filter(pk=job_id).first()
    if not job:
        return Response({"detail": "DesktopAutomationJob not found."}, status=status.HTTP_404_NOT_FOUND)

    data = request.data if isinstance(request.data, dict) else {}
    actor = getattr(getattr(request, "user", None), "username", "") or ""
    try:
        expected_project_id = int(data.get("expected_project_id"))
    except (TypeError, ValueError):
        return Response({"detail": "Valid expected_project_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        updated = recover_chatgpt_output_for_waiting_job(
            job,
            expected_uuid=str(data.get("expected_uuid") or ""),
            expected_project_id=expected_project_id,
            retrieved_lyrics=str(data.get("retrieved_lyrics") or ""),
            retrieved_prompt=str(data.get("retrieved_prompt") or ""),
            conversation_id=str(data.get("conversation_id") or ""),
            actor=actor,
            reason=str(data.get("reason") or ""),
        )
        return Response({"job": DesktopAutomationJobSerializer(updated).data}, status=status.HTTP_200_OK)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def music_generation_register_audio(request, generation_id: int):
    """Attach a validated, unapproved audio file upload to an existing MusicGeneration record."""
    from .desktop_jobs import register_unapproved_music_generation_audio

    data = request.data if hasattr(request, "data") else {}
    try:
        project_id = int(data.get("project_id"))
    except (TypeError, ValueError):
        return Response({"detail": "Valid project_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    uploaded_file = request.FILES.get("file") if hasattr(request, "FILES") else None
    if uploaded_file is None:
        return Response({"detail": "An audio file upload ('file') is required."}, status=status.HTTP_400_BAD_REQUEST)

    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        res = register_unapproved_music_generation_audio(
            generation_id,
            project_id=project_id,
            uploaded_file=uploaded_file,
            actor=actor,
        )
    except LookupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    gen = res["generation"]
    return Response(
        {
            "generation_id": gen.pk,
            "project_id": gen.project_id,
            "version_number": gen.version_number,
            "audio_file_path": gen.audio_file_path,
            "original_filename": res["original_filename"],
            "sha256": res["sha256"],
            "file_size_bytes": gen.file_size_bytes,
            "duration_seconds": gen.duration_seconds,
            "sample_rate": gen.sample_rate,
            "channels": gen.channels,
            "is_approved": gen.is_approved,
            "status": gen.status,
            "idempotent": res["idempotent"],
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def project_audio_to_video_handoff(request, project_id: int):
    """Transition a FULL_SONG_LOOP project from IDEA_RESEARCH to VIDEO_STORYBOARD after audio approval."""
    from .desktop_jobs import handoff_approved_audio_to_video_storyboard

    data = request.data if isinstance(request.data, dict) else {}
    try:
        generation_id = int(data.get("music_generation_id"))
    except (TypeError, ValueError):
        return Response({"detail": "Valid music_generation_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        res = handoff_approved_audio_to_video_storyboard(
            project_id,
            generation_id=generation_id,
            actor=actor,
        )
    except LookupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    proj = res["project"]
    return Response(
        {
            "project_id": proj.pk,
            "current_state": proj.current_state,
            "handoff": res["handoff"],
            "idempotent": res["idempotent"],
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def desktop_job_complete_with_approved(request, job_id: int):
    """Complete a FULL_SONG_LOOP DesktopAutomationJob using an already-approved MusicGeneration."""
    from .desktop_jobs import complete_desktop_job_from_approved_generation

    data = request.data if isinstance(request.data, dict) else {}
    try:
        generation_id = int(data.get("music_generation_id"))
    except (TypeError, ValueError):
        return Response({"detail": "Valid music_generation_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        res = complete_desktop_job_from_approved_generation(
            job_id,
            generation_id=generation_id,
            actor=actor,
        )
    except LookupError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    return Response(
        {
            "job": DesktopAutomationJobSerializer(res["job"]).data,
            "music_generation_id": res["music_generation"].pk,
            "idempotent": res["idempotent"],
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def register_video_generation_as_scene(request, project_id: int, vg_id: int):
    """Register a validated, imported VideoGeneration as a VideoScene on a project storyboard."""
    from pathlib import Path
    import math
    from agents.video_assembly import probe_video_file

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)

    vg = VideoGeneration.objects.filter(pk=vg_id, project=project).first()
    if not vg:
        return Response(
            {"detail": "VideoGeneration not found for this project."},
            status=status.HTTP_404_NOT_FOUND,
        )

    data = request.data if isinstance(request.data, dict) else {}
    raw_sb_id = data.get("storyboard_id")
    if raw_sb_id is not None and str(raw_sb_id).strip() != "":
        try:
            sb_id = int(raw_sb_id)
        except (TypeError, ValueError):
            return Response({"detail": "storyboard_id must be a valid integer."}, status=status.HTTP_400_BAD_REQUEST)
        storyboard = VideoStoryboard.objects.filter(pk=sb_id, project=project).first()
        if not storyboard:
            return Response(
                {"detail": "VideoStoryboard not found for this project."},
                status=status.HTTP_400_BAD_REQUEST,
            )
    else:
        storyboard = (
            vg.storyboard
            if vg.storyboard_id and vg.storyboard.project_id == project.pk
            else project.storyboards.first()
        )
        if not storyboard:
            return Response(
                {"detail": "No VideoStoryboard found for this project."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    latest_val = vg.validations.order_by("-created_at", "-id").first()
    if not latest_val or not latest_val.passed:
        return Response(
            {"detail": "Latest VideoValidation must pass before registering as a VideoScene."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    media_path_str = (vg.output_file_path or "").strip()
    media_path = Path(media_path_str) if media_path_str else None
    if not media_path or not media_path.is_file():
        return Response(
            {"detail": "VideoGeneration media file is missing on disk."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        probed = probe_video_file(media_path)
        raw_dur = float(probed.get("duration_seconds") or 0.0)
    except Exception as exc:
        return Response(
            {"detail": f"FFprobe media inspection failed: {exc}"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not math.isfinite(raw_dur) or raw_dur <= 0.0:
        return Response(
            {"detail": "Probed video duration must be a positive finite number."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    duration_seconds = round(raw_dur, 3)

    raw_scene_num = data.get("scene_number")
    explicit_scene_num: int | None = None
    if raw_scene_num is not None and str(raw_scene_num).strip() != "":
        if isinstance(raw_scene_num, bool):
            return Response({"detail": "scene_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            explicit_scene_num = int(raw_scene_num)
        except (TypeError, ValueError):
            return Response({"detail": "scene_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        if explicit_scene_num <= 0:
            return Response({"detail": "scene_number must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)

    raw_start = data.get("start_time_seconds")
    explicit_start: float | None = None
    if raw_start is not None and str(raw_start).strip() != "":
        try:
            explicit_start = float(raw_start)
        except (TypeError, ValueError):
            return Response({"detail": "start_time_seconds must be a non-negative number."}, status=status.HTTP_400_BAD_REQUEST)
        if not math.isfinite(explicit_start) or explicit_start < 0.0:
            return Response({"detail": "start_time_seconds must be a non-negative number."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        with transaction.atomic():
            locked_sb = VideoStoryboard.objects.select_for_update().get(pk=storyboard.pk)
            existing_scenes = list(locked_sb.scenes.order_by("scene_number"))

            if explicit_scene_num is not None:
                if any(s.scene_number == explicit_scene_num for s in existing_scenes):
                    return Response(
                        {"detail": f"Scene number {explicit_scene_num} already exists on storyboard #{locked_sb.pk}."},
                        status=status.HTTP_409_CONFLICT,
                    )
                scene_number = explicit_scene_num
            else:
                max_num = max((s.scene_number for s in existing_scenes), default=0)
                scene_number = max_num + 1

            prior_total = sum(
                max(0.0, float(s.end_time_seconds) - float(s.start_time_seconds))
                for s in existing_scenes
            )
            start_time = round(explicit_start if explicit_start is not None else prior_total, 3)
            end_time = round(start_time + duration_seconds, 3)

            scene = VideoScene.objects.create(
                storyboard=locked_sb,
                scene_number=scene_number,
                scene_title=str(data.get("scene_title") or f"Scene {scene_number}").strip()[:200],
                start_time_seconds=start_time,
                end_time_seconds=end_time,
                visual_description=str(
                    data.get("visual_description")
                    or f"Manually imported video clip from VideoGeneration #{vg.pk}."
                ).strip(),
                video_prompt=str(
                    data.get("video_prompt")
                    or vg.approval_notes
                    or f"Imported from gemini_manual_import (VideoGeneration #{vg.pk})."
                ).strip(),
                model_used="gemini_manual_import",
                scene_file_path=str(media_path),
                status=ExecutionStatus.COMPLETED,
                is_approved=False,
            )

            all_scenes = list(locked_sb.scenes.order_by("scene_number"))
            total_registered_scene_duration = round(
                sum(max(0.0, float(s.end_time_seconds) - float(s.start_time_seconds)) for s in all_scenes),
                3,
            )
    except IntegrityError:
        return Response(
            {"detail": "Duplicate scene number conflict on this storyboard."},
            status=status.HTTP_409_CONFLICT,
        )

    mg = storyboard.music_generation
    music_duration_seconds: float | None = None
    if mg is not None:
        audio_val = mg.validations.filter(passed=True).order_by("-created_at", "-id").first()
        raw_music_dur = (
            getattr(audio_val, "duration_seconds", None)
            if audio_val and getattr(audio_val, "duration_seconds", None)
            else getattr(mg, "duration_seconds", None)
        )
        if raw_music_dur is not None and float(raw_music_dur) > 0:
            music_duration_seconds = round(float(raw_music_dur), 3)

    remaining_video_duration_seconds = (
        round(max(0.0, music_duration_seconds - total_registered_scene_duration), 3)
        if music_duration_seconds is not None
        else None
    )
    duration_warning = bool(
        music_duration_seconds is not None
        and total_registered_scene_duration < music_duration_seconds
    )

    payload = VideoSceneSerializer(scene).data
    payload.update(
        {
            "duration_seconds": duration_seconds,
            "source_video_generation_id": vg.pk,
            "total_registered_scene_duration": total_registered_scene_duration,
            "music_duration_seconds": music_duration_seconds,
            "remaining_video_duration_seconds": remaining_video_duration_seconds,
            "duration_warning": duration_warning,
        }
    )
    return Response(payload, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def gemini_workspace_import_asset(request, project_id: int):
    """Import operator-generated Gemini files or text into a production project (unapproved by default)."""
    from .gemini_workspace import import_gemini_asset

    project = ProductionProject.objects.filter(pk=project_id).first()
    if not project:
        return Response({"detail": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
    data = request.data
    asset_type = str(data.get("asset_type", "")).strip()
    file_obj = request.FILES.get("file") if hasattr(request, "FILES") else None
    text_content = str(data.get("text_content", "") or "")
    title = str(data.get("title", "") or "")
    notes = str(data.get("notes", "") or "")
    prompt_id = str(data.get("prompt_id", "") or "")
    actor = getattr(getattr(request, "user", None), "username", "") or "studio_operator"
    try:
        record = import_gemini_asset(
            project,
            asset_type=asset_type,
            file_obj=file_obj,
            text_content=text_content,
            title=title,
            notes=notes,
            prompt_id=prompt_id,
            actor=actor,
        )
        return Response(record, status=status.HTTP_201_CREATED)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def youtube_connection_status(request):
    return Response(YouTubeOAuthManager().get_connection_status())


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def youtube_readiness(request):
    """Return secret-free YouTube OAuth and channel upload readiness."""
    return Response(YouTubeOAuthManager().get_readiness_status())


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def youtube_connect(request):
    """Legacy global OAuth initiation is disabled; real OAuth remains gated."""
    if not getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False):
        return Response(
            {"detail": "YouTube OAuth initiation is disabled (YOUTUBE_PUBLISHING_ENABLED=False)."},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )
    channel_id = (request.data or {}).get("channel_connection_id") if isinstance(request.data, dict) else None
    if not channel_id:
        return Response(
            {"detail": "channel_connection_id is required; global OAuth flow is disabled."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    channel_conn = get_object_or_404(YouTubeChannelConnection, pk=channel_id)
    try:
        return Response(
            YouTubeOAuthManager().create_channel_authorization_url(
                user=request.user,
                channel_conn=channel_conn,
                session_key=getattr(request.session, "session_key", "") or "",
            )
        )
    except (ProviderUnavailableError, ProviderError) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def youtube_oauth_callback(request):
    """Channel-specific OAuth callback; rejects global/unauthenticated/replayed callbacks."""
    if not getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False):
        return Response(
            {"detail": "YouTube OAuth callback is disabled (YOUTUBE_PUBLISHING_ENABLED=False)."},
            status=status.HTTP_501_NOT_IMPLEMENTED,
        )
    oauth_error = request.query_params.get("error", "")
    if oauth_error:
        return Response({"detail": f"OAuth authorization rejected: {oauth_error}"}, status=status.HTTP_400_BAD_REQUEST)
    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    channel_id = request.query_params.get("channel_connection_id", "")
    if not code or not state or not str(channel_id).isdigit():
        return Response({"detail": "Missing code, state, or channel_connection_id."}, status=status.HTTP_400_BAD_REQUEST)
    channel_conn = get_object_or_404(YouTubeChannelConnection, pk=int(channel_id))
    try:
        return Response(
            YouTubeOAuthManager().exchange_channel_code(
                user=request.user,
                channel_conn=channel_conn,
                code=code,
                state=state,
                session_key=getattr(request.session, "session_key", "") or "",
            )
        )
    except (ProviderUnavailableError, ProviderError) as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def youtube_disconnect(request):
    return Response(YouTubeOAuthManager().disconnect())


def _parse_date_range(request) -> tuple[date, date]:
    end_str = request.query_params.get("end_date") or (request.data.get("end_date") if isinstance(request.data, dict) else None)
    start_str = request.query_params.get("start_date") or (request.data.get("start_date") if isinstance(request.data, dict) else None)
    end_d = date.fromisoformat(end_str) if end_str else timezone.now().date()
    start_d = date.fromisoformat(start_str) if start_str else (end_d - timedelta(days=30))
    return start_d, end_d


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_channel(request):
    start_d, end_d = _parse_date_range(request)
    qs = DailyAnalyticsRecord.objects.filter(
        youtube_video__isnull=True, record_date__gte=start_d, record_date__lte=end_d
    ).order_by("record_date")
    return Response({"records": DailyAnalyticsRecordSerializer(qs, many=True).data})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_insights(request):
    qs = AnalyticsInsight.objects.all()[:50]
    return Response({"insights": AnalyticsInsightSerializer(qs, many=True).data})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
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
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_sync_history(request):
    jobs = AnalyticsSyncJob.objects.all()[:25]
    return Response({"history": AnalyticsSyncJobSerializer(jobs, many=True).data})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_sync(request):
    try:
        start_d, end_d = _parse_date_range(request)
    except ValueError as exc:
        return Response({"detail": f"Invalid date format: {exc}"}, status=status.HTTP_400_BAD_REQUEST)
    job = sync_analytics_data(provider=YouTubeAnalyticsProvider(), start_date=start_d, end_date=end_d)
    code = status.HTTP_200_OK if job.status == ExecutionStatus.COMPLETED else status.HTTP_400_BAD_REQUEST
    return Response(AnalyticsSyncJobSerializer(job).data, status=code)


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_generate_insights(request):
    project = ProductionProject.objects.first()
    if not project:
        return Response({"detail": "No ProductionProject available."}, status=status.HTTP_400_BAD_REQUEST)
    res = AnalyticsAgent().execute_with_tracking(
        AgentContext(project=project, stage=PipelineState.ANALYTICS_MONITORING)
    )
    return Response({"success": res.success, "output": res.output_payload})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated, IsStudioOperator])
def analytics_generate_recommendations(request):
    return analytics_generate_insights(request._request)
