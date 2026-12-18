from rest_framework import serializers

from .models import (
    AgentExecution,
    AnalyticsInsight,
    AnalyticsSnapshot,
    AnalyticsSyncJob,
    AudioValidation,
    ContentPerformanceProfile,
    DailyAnalyticsRecord,
    DesktopAutomationJob,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    ProviderConfiguration,
    ProviderHealthCheck,
    PublishingJob,
    ResearchReport,
    SEOData,
    SceneVisualShot,
    SongIdea,
    SystemSetting,
    Thumbnail,
    VideoAnalyticsSnapshot,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
    YouTubeChannelConnection,
    YouTubeReleaseAuditLog,
    YouTubeReleasePackage,
    YouTubeReleaseVersion,
    YouTubeVideo,
)


class ProductionProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductionProject
        fields = "__all__"
        read_only_fields = ("production_id", "owner", "created_at", "updated_at")


class ResearchReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = ResearchReport
        fields = "__all__"


class SongIdeaSerializer(serializers.ModelSerializer):
    class Meta:
        model = SongIdea
        fields = "__all__"


class LyricsVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LyricsVersion
        fields = "__all__"


class LyricsValidationSerializer(serializers.ModelSerializer):
    class Meta:
        model = LyricsValidation
        fields = "__all__"


class MusicGenerationSerializer(serializers.ModelSerializer):
    class Meta:
        model = MusicGeneration
        fields = "__all__"


class AudioValidationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AudioValidation
        fields = "__all__"


class VideoSceneSerializer(serializers.ModelSerializer):
    class Meta:
        model = VideoScene
        fields = "__all__"


class SceneVisualShotSerializer(serializers.ModelSerializer):
    class Meta:
        model = SceneVisualShot
        fields = "__all__"


class DesktopAutomationJobSerializer(serializers.ModelSerializer):
    active_music_generation = serializers.SerializerMethodField()

    class Meta:
        model = DesktopAutomationJob
        fields = "__all__"

    def get_active_music_generation(self, obj: DesktopAutomationJob):
        from .models import MusicGeneration

        payload = obj.input_payload if isinstance(obj.input_payload, dict) else {}
        active_ver = payload.get("active_prompt_version")
        if active_ver is None:
            return None
        try:
            active_ver_int = int(active_ver)
        except (TypeError, ValueError):
            return None

        revisions = payload.get("prompt_revisions") or []
        mg_id = None
        for rev in revisions:
            if isinstance(rev, dict) and rev.get("version") == active_ver_int:
                mg_id = rev.get("music_generation_id")
                break

        mg = None
        if mg_id is not None:
            mg = MusicGeneration.objects.filter(pk=mg_id).first()
        if mg is None:
            mg = (
                MusicGeneration.objects.filter(project_id=obj.project_id, version_number=active_ver_int)
                .order_by("-id")
                .first()
            )
        if mg is None:
            return None
        meta = mg.provider_metadata if isinstance(mg.provider_metadata, dict) else {}
        return {
            "id": mg.pk,
            "project": mg.project_id,
            "lyrics_version": mg.lyrics_version_id,
            "version_number": mg.version_number,
            "status": mg.status,
            "generation_prompt": mg.generation_prompt,
            "desktop_job_id": meta.get("desktop_job_id"),
        }


class VideoStoryboardSerializer(serializers.ModelSerializer):
    scenes = VideoSceneSerializer(many=True, read_only=True)

    class Meta:
        model = VideoStoryboard
        fields = "__all__"


class VideoGenerationSerializer(serializers.ModelSerializer):
    class Meta:
        model = VideoGeneration
        fields = "__all__"


class VideoValidationSerializer(serializers.ModelSerializer):
    class Meta:
        model = VideoValidation
        fields = "__all__"


class ThumbnailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Thumbnail
        fields = "__all__"


class SEODataSerializer(serializers.ModelSerializer):
    class Meta:
        model = SEOData
        fields = "__all__"


class YouTubeVideoSerializer(serializers.ModelSerializer):
    class Meta:
        model = YouTubeVideo
        fields = "__all__"


class PublishingJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = PublishingJob
        fields = "__all__"


class AnalyticsSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnalyticsSnapshot
        fields = "__all__"


class VideoAnalyticsSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = VideoAnalyticsSnapshot
        fields = "__all__"


class DailyAnalyticsRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyAnalyticsRecord
        fields = "__all__"


class AnalyticsSyncJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnalyticsSyncJob
        fields = "__all__"


class AnalyticsInsightSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnalyticsInsight
        fields = "__all__"


class ContentPerformanceProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentPerformanceProfile
        fields = "__all__"


class AgentExecutionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentExecution
        fields = "__all__"


class ProviderConfigurationSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProviderConfiguration
        fields = "__all__"


class ProviderHealthCheckSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProviderHealthCheck
        fields = "__all__"


class SystemSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SystemSetting
        fields = "__all__"


class YouTubeReleaseVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = YouTubeReleaseVersion
        fields = "__all__"


class YouTubeReleaseAuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = YouTubeReleaseAuditLog
        fields = "__all__"


class YouTubeReleasePackageSerializer(serializers.ModelSerializer):
    versions = YouTubeReleaseVersionSerializer(many=True, read_only=True)
    audit_logs = YouTubeReleaseAuditLogSerializer(many=True, read_only=True)
    audio_master = serializers.SerializerMethodField()
    selected_thumbnail_detail = serializers.SerializerMethodField()
    publication_evidence = serializers.SerializerMethodField()

    class Meta:
        model = YouTubeReleasePackage
        fields = "__all__"

    def get_audio_master(self, obj: YouTubeReleasePackage) -> dict | None:
        mg = obj.music_generation
        if not mg:
            return None
        av = obj.audio_validation
        return {
            "id": mg.pk,
            "version_number": mg.version_number,
            "duration_seconds": mg.duration_seconds,
            "is_approved": mg.is_approved,
            "file_path": mg.audio_file_path,
            "validation_id": av.pk if av else None,
            "validation_passed": av.passed if av else False,
        }

    def get_selected_thumbnail_detail(self, obj: YouTubeReleasePackage) -> dict | None:
        th = obj.selected_thumbnail
        if not th:
            return None
        return {
            "id": th.pk,
            "version_number": th.version_number,
            "concept_name": th.concept_name,
            "overlay_text": th.overlay_text,
            "width": th.width,
            "height": th.height,
            "aspect_ratio": th.aspect_ratio,
            "file_size_bytes": th.file_size_bytes,
            "validation_passed": th.validation_passed,
            "validation_notes": th.validation_notes,
            "media_url": f"/api/v1/projects/{obj.project_id}/release/thumbnails/{th.pk}/media/",
        }

    def get_publication_evidence(self, obj: YouTubeReleasePackage) -> dict:
        from agents.release_studio import resolve_publication_evidence

        return resolve_publication_evidence(obj)


class YouTubeChannelConnectionSerializer(serializers.ModelSerializer):
    token_expired = serializers.SerializerMethodField()
    has_refresh_token = serializers.SerializerMethodField()

    class Meta:
        model = YouTubeChannelConnection
        fields = [
            "id",
            "owner",
            "channel_id",
            "channel_title",
            "channel_handle",
            "status",
            "scopes",
            "token_expires_at",
            "token_expired",
            "has_refresh_token",
            "encryption_key_version",
            "last_verified_at",
            "disconnected_at",
            "revoked_at",
            "connected_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_token_expired(self, obj: YouTubeChannelConnection) -> bool:
        from django.utils import timezone

        return bool(obj.token_expires_at and obj.token_expires_at <= timezone.now())

    def get_has_refresh_token(self, obj: YouTubeChannelConnection) -> bool:
        return bool(obj.encrypted_refresh_token)
