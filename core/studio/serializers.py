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
    class Meta:
        model = DesktopAutomationJob
        fields = "__all__"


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
