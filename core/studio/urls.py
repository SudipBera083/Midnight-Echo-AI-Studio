from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import command_center_views, health_views, monitoring_views, views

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
    path("healthz/", views.healthz, name="api-healthz"),
    path("auth/login/", views.auth_login, name="api-auth-login"),
    path("auth/logout/", views.auth_logout, name="api-auth-logout"),
    path("auth/me/", views.auth_me, name="api-auth-me"),
    path("overview/", views.dashboard_overview, name="api-overview"),
    path("agents/", views.agents_registry, name="api-agents"),
    path("projects/<int:project_id>/gemini-workspace/", views.gemini_workspace_detail, name="api-gemini-ws"),
    path(
        "projects/<int:project_id>/gemini-workspace/generate-prompt/",
        views.gemini_workspace_generate_prompt,
        name="api-gemini-ws-generate",
    ),
    path(
        "projects/<int:project_id>/gemini-workspace/mark-copied/",
        views.gemini_workspace_mark_copied,
        name="api-gemini-ws-copy",
    ),
    path(
        "projects/<int:project_id>/gemini-workspace/update-prompt-status/",
        views.gemini_workspace_update_prompt_status,
        name="api-gemini-ws-status",
    ),
    path(
        "projects/<int:project_id>/gemini-workspace/import-asset/",
        views.gemini_workspace_import_asset,
        name="api-gemini-ws-import",
    ),
    path(
        "projects/<int:project_id>/video-generations/<int:vg_id>/register-scene/",
        views.register_video_generation_as_scene,
        name="api-vg-register-scene",
    ),
    path(
        "projects/<int:project_id>/scenes/<int:scene_id>/import-shot/",
        views.import_scene_visual_shot,
        name="api-scene-import-shot",
    ),
    path(
        "projects/<int:project_id>/scenes/<int:scene_id>/shots/<int:shot_id>/media/",
        views.serve_scene_shot_media,
        name="api-scene-shot-media",
    ),
    path(
        "projects/<int:project_id>/scenes/<int:scene_id>/render-motion/",
        views.render_scene_motion,
        name="api-scene-render-motion",
    ),
    path(
        "projects/<int:project_id>/scenes/<int:scene_id>/schedule-shots/",
        views.schedule_scene_shots,
        name="api-scene-schedule-shots",
    ),
    path(
        "projects/<int:project_id>/storyboards/<int:storyboard_id>/timeline/",
        views.storyboard_timeline_detail,
        name="api-storyboard-timeline",
    ),
    path(
        "projects/<int:project_id>/storyboards/<int:storyboard_id>/assemble/",
        views.assemble_storyboard_video,
        name="api-storyboard-assemble",
    ),
    path(
        "projects/<int:project_id>/desktop-jobs/",
        views.project_desktop_jobs,
        name="api-project-desktop-jobs",
    ),
    path(
        "desktop-jobs/next/",
        views.claim_next_desktop_job_view,
        name="api-desktop-jobs-next",
    ),
    path(
        "desktop-jobs/agent-status/",
        views.desktop_agent_status,
        name="api-desktop-agent-status",
    ),
    path(
        "desktop-jobs/<int:job_id>/heartbeat/",
        views.desktop_job_heartbeat,
        name="api-desktop-job-heartbeat",
    ),
    path(
        "desktop-jobs/<int:job_id>/pause-for-human/",
        views.desktop_job_pause_for_human,
        name="api-desktop-job-pause",
    ),
    path(
        "desktop-jobs/<int:job_id>/submit-feedback/",
        views.desktop_job_submit_feedback,
        name="api-desktop-job-feedback",
    ),
    path(
        "desktop-jobs/<int:job_id>/audio-info/",
        views.desktop_job_audio_info,
        name="api-desktop-job-audio-info",
    ),
    path(
        "desktop-jobs/<int:job_id>/audio-preview/",
        views.desktop_job_audio_preview,
        name="api-desktop-job-audio-preview",
    ),
    path(
        "desktop-jobs/<int:job_id>/approve-track/",
        views.desktop_job_approve_track,
        name="api-desktop-job-approve-track",
    ),
    path(
        "desktop-jobs/<int:job_id>/approve-lyrics/",
        views.desktop_job_approve_lyrics,
        name="api-desktop-job-approve-lyrics",
    ),
    path("health/", views.system_health, name="api-health"),
    path("providers/health/", health_views.providers_health_summary, name="api-providers-health"),
    path("providers/readiness/", health_views.providers_readiness_dashboard, name="api-providers-readiness"),
    path("providers/health/check/", health_views.trigger_provider_health_check, name="api-providers-health-check"),
    path("providers/health/history/", health_views.provider_health_history, name="api-providers-health-history"),
    path("providers/health/<str:provider_id>/", health_views.provider_health_detail, name="api-provider-health-detail"),
    path("system/health/", health_views.system_infrastructure_health, name="api-system-health"),
    path("command-center/summary/", command_center_views.command_center_summary, name="api-cc-summary"),
    path("command-center/projects/", command_center_views.command_center_projects, name="api-cc-projects"),
    path("command-center/approvals/", command_center_views.command_center_approvals, name="api-cc-approvals"),
    path("command-center/assets/", command_center_views.command_center_assets, name="api-cc-assets"),
    path("command-center/activity/", command_center_views.command_center_activity, name="api-cc-activity"),
    path(
        "command-center/projects/<int:project_id>/pipeline-status/",
        command_center_views.command_center_project_pipeline_status,
        name="api-cc-project-pipeline-status",
    ),
    path("monitoring/summary/", monitoring_views.monitoring_summary, name="api-monitoring-summary"),
    path("monitoring/run/", monitoring_views.monitoring_run_now, name="api-monitoring-run"),
    path("monitoring/incidents/", monitoring_views.monitoring_incidents_list, name="api-monitoring-incidents"),
    path("monitoring/incidents/<str:incident_id>/", monitoring_views.monitoring_incident_detail, name="api-monitoring-incident-detail"),
    path("monitoring/incidents/<str:incident_id>/acknowledge/", monitoring_views.monitoring_incident_acknowledge, name="api-monitoring-incident-ack"),
    path("monitoring/incidents/<str:incident_id>/resolve/", monitoring_views.monitoring_incident_resolve, name="api-monitoring-incident-resolve"),
    path("monitoring/executions/", monitoring_views.monitoring_executions_list, name="api-monitoring-executions"),
    path("monitoring/reliability/", monitoring_views.monitoring_reliability, name="api-monitoring-reliability"),
    path("monitoring/projects/<int:project_id>/", monitoring_views.monitoring_project_detail, name="api-monitoring-project-detail"),
    path("monitoring/projects/<int:project_id>/retry/", monitoring_views.monitoring_project_retry, name="api-monitoring-project-retry"),
    path("monitoring/projects/<int:project_id>/resume/", monitoring_views.monitoring_project_resume, name="api-monitoring-project-resume"),
    path("youtube/connection-status/", views.youtube_connection_status, name="api-yt-status"),
    path("youtube/readiness/", views.youtube_readiness, name="api-yt-readiness"),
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
