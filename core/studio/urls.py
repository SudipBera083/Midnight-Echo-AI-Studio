from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("projects", views.ProductionProjectViewSet)
router.register("research-reports", views.ResearchReportViewSet)
router.register("song-ideas", views.SongIdeaViewSet)
router.register("lyrics-versions", views.LyricsVersionViewSet)
router.register("lyrics-validations", views.LyricsValidationViewSet)
router.register("music-generations", views.MusicGenerationViewSet)
router.register("audio-validations", views.AudioValidationViewSet)
router.register("video-storyboards", views.VideoStoryboardViewSet)
router.register("video-scenes", views.VideoSceneViewSet)
router.register("video-generations", views.VideoGenerationViewSet)
router.register("video-validations", views.VideoValidationViewSet)
router.register("thumbnails", views.ThumbnailViewSet)
router.register("seo-data", views.SEODataViewSet)
router.register("publishing-jobs", views.PublishingJobViewSet)
router.register("youtube-videos", views.YouTubeVideoViewSet)
router.register("analytics-snapshots", views.AnalyticsSnapshotViewSet)
router.register("agent-executions", views.AgentExecutionViewSet)
router.register("provider-configs", views.ProviderConfigurationViewSet)
router.register("system-settings", views.SystemSettingViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("overview/", views.dashboard_overview, name="api-overview"),
    path("agents/", views.agents_registry, name="api-agents"),
    path("health/", views.system_health, name="api-health"),
    path("youtube/connection-status/", views.youtube_connection_status, name="api-yt-status"),
    path("youtube/connect/", views.youtube_connect, name="api-yt-connect"),
    path("youtube/oauth-callback/", views.youtube_oauth_callback, name="api-yt-callback"),
    path("youtube/disconnect/", views.youtube_disconnect, name="api-yt-disconnect"),
    path("analytics/overview/", views.analytics_overview, name="api-analytics-overview"),
    path("analytics/channel/", views.analytics_channel, name="api-analytics-channel"),
    path("analytics/videos/", views.analytics_videos, name="api-analytics-videos"),
    path("analytics/trends/", views.analytics_trends, name="api-analytics-trends"),
    path("analytics/content-comparison/", views.analytics_content_comparison, name="api-analytics-comparison"),
    path("analytics/insights/", views.analytics_insights, name="api-analytics-insights"),
    path("analytics/recommendations/", views.analytics_recommendations, name="api-analytics-recommendations"),
    path("analytics/sync-status/", views.analytics_sync_status, name="api-analytics-sync-status"),
    path("analytics/sync-history/", views.analytics_sync_history, name="api-analytics-sync-history"),
    path("analytics/sync/", views.analytics_sync, name="api-analytics-sync"),
    path("analytics/generate-insights/", views.analytics_generate_insights, name="api-analytics-gen-insights"),
    path("analytics/generate-recommendations/", views.analytics_generate_recommendations, name="api-analytics-gen-recs"),
]
