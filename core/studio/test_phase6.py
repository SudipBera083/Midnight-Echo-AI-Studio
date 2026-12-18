from datetime import date, timedelta
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from googleapiclient.errors import HttpError
from rest_framework.test import APIClient

from agents.base import AgentContext
from agents.phase6 import (
    AnalyticsAgent,
    classify_youtube_video,
    compute_performance_profile,
    sync_analytics_data,
)
from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from ai_providers.youtube_oauth import (
    YOUTUBE_ANALYTICS_SCOPE,
    YouTubeOAuthManager,
    load_encrypted_tokens,
    save_encrypted_tokens,
)
from studio.models import (
    AnalyticsInsight,
    ContentPerformanceProfile,
    DailyAnalyticsRecord,
    ExecutionStatus,
    PipelineState,
    ProductionProject,
    SystemSetting,
    VideoAnalyticsSnapshot,
    YouTubeVideo,
)
from studio.tasks import generate_analytics_insights_task, sync_channel_analytics_task


class Phase6OAuthAndAnalyticsProviderTests(TestCase):
    def test_oauth_scope_upgrade_preserves_existing_refresh_token(self):
        from django.contrib.auth.models import User
        from django.test import override_settings
        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus, YouTubeOAuthState

        owner = User.objects.create_user(username="p6_oauth_owner", password="pw")
        channel = YouTubeChannelConnection.objects.create(
            owner=owner,
            channel_id="UC_P6_SCOPE",
            channel_title="Midnight Echo",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        from cryptography.fernet import Fernet
        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
            REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True,
        ):
            mgr = YouTubeOAuthManager(client_secrets_file="dummy.json")
            mgr.store_channel_tokens(
                channel,
                access_token="old_access",
                refresh_token="preserved_refresh_token_123",
                scopes=["https://www.googleapis.com/auth/youtube.upload"],
            )
            self.assertFalse(mgr.get_connection_status(channel_conn=channel)["analytics_authorized"])

            import hashlib
            YouTubeOAuthState.objects.create(
                state_hash=hashlib.sha256(b"st_ok").hexdigest(),
                user=owner,
                channel_connection=channel,
                expires_at=timezone.now() + timedelta(minutes=10),
            )
            with patch("ai_providers.youtube_oauth.Path.exists", return_value=True), patch(
                "ai_providers.youtube_oauth.Flow.from_client_secrets_file"
            ) as mock_flow_cls:
                mock_flow = MagicMock()
                mock_flow.credentials = MagicMock(
                    token="new_access",
                    refresh_token=None,  # Google omits refresh_token on re-consent
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id="cid",
                    client_secret="csec",
                    scopes=[YOUTUBE_ANALYTICS_SCOPE],
                    expiry=None,
                )
                mock_flow_cls.return_value = mock_flow
                res = mgr.exchange_channel_code(user=owner, channel_conn=channel, code="auth_code", state="st_ok")
                self.assertTrue(res["connected"])
                channel.refresh_from_db()
                self.assertTrue(mgr.get_connection_status(channel_conn=channel)["analytics_authorized"])
                tokens = mgr.load_channel_tokens(channel, acting_user=owner)
                self.assertEqual(tokens["refresh_token"], "preserved_refresh_token_123")

    def test_analytics_provider_permission_required_and_error_classification(self):
        mock_mgr = MagicMock(spec=YouTubeOAuthManager)
        mock_mgr.get_connection_status.return_value = {
            "connected": True,
            "client_secrets_configured": True,
            "analytics_authorized": False,
            "channel_title": "Midnight Echo",
        }
        provider = YouTubeAnalyticsProvider(oauth_manager=mock_mgr)
        res = provider.get_channel_daily_report("2026-11-01", "2026-11-30")
        self.assertEqual(res["integration_status"], "permission_required")

        # Upgrade scope and test quota / unsupported metrics
        mock_mgr.get_connection_status.return_value = {
            "connected": True,
            "client_secrets_configured": True,
            "analytics_authorized": True,
            "channel_title": "Midnight Echo",
        }
        mock_mgr.get_credentials.return_value = MagicMock()
        with patch("ai_providers.youtube_analytics.build") as mock_build:
            mock_svc = MagicMock()
            mock_build.return_value = mock_svc

            resp_429 = MagicMock(status=429)
            mock_svc.reports.return_value.query.return_value.execute.side_effect = HttpError(
                resp_429, b"Quota exceeded"
            )
            q_res = provider.get_channel_daily_report("2026-11-01", "2026-11-30")
            self.assertEqual(q_res["integration_status"], "quota_exceeded")

            # Empty report
            mock_svc.reports.return_value.query.return_value.execute.side_effect = None
            mock_svc.reports.return_value.query.return_value.execute.return_value = {
                "columnHeaders": [{"name": "day"}, {"name": "views"}],
                "rows": [],
            }
            empty_res = provider.get_channel_daily_report("2026-11-01", "2026-11-30")
            self.assertEqual(empty_res["integration_status"], "connected")
            self.assertEqual(empty_res["rows"], [])


class Phase6SyncClassificationScoringAndAgentTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Monsoon Echo", language="Hindi", target_genre="Lo-Fi"
        )
        self.yt_long = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="yt_long_1",
            title="Monsoon Echo Official Video",
            duration_seconds=210.0,
            aspect_ratio="16:9",
            published_at=timezone.now() - timedelta(days=10),
        )
        self.yt_short = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="yt_short_1",
            title="Monsoon Echo #Shorts",
            duration_seconds=45.0,
            aspect_ratio="9:16",
            published_at=timezone.now() - timedelta(days=2),
        )
        self.yt_vertical_unknown = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="yt_vert_unknown",
            title="Vertical Film",
            duration_seconds=None,
            aspect_ratio="9:16",
        )

    def test_shorts_vs_long_form_classification_does_not_assume_vertical_is_short(self):
        fmt_l, _, _ = classify_youtube_video(self.yt_long)
        fmt_s, _, _ = classify_youtube_video(self.yt_short)
        fmt_u, conf_u, _ = classify_youtube_video(self.yt_vertical_unknown)
        self.assertEqual(fmt_l, "long_form")
        self.assertEqual(fmt_s, "shorts")
        self.assertEqual(fmt_u, "other")
        self.assertLess(conf_u, 0.5)

    def test_sync_persists_null_for_missing_metrics_and_prevents_duplicates(self):
        mock_provider = MagicMock(spec=YouTubeAnalyticsProvider)
        mock_provider.get_channel_daily_report.return_value = {
            "integration_status": "connected",
            "rows": [
                {
                    "day": "2026-12-01",
                    "views": 500,
                    "engaged_views": None,  # Unavailable metric stays NULL
                    "watch_time_minutes": 1200.5,
                    "average_view_duration_seconds": 144.0,
                    "average_view_percentage": 68.5,
                    "likes": 45,
                    "comments": 6,
                    "shares": None,
                    "subscribers_gained": 4,
                    "subscribers_lost": 1,
                }
            ],
        }
        mock_provider.get_video_performance_report.return_value = {
            "integration_status": "connected",
            "rows": [
                {
                    "video": "yt_long_1",
                    "views": 400,
                    "watch_time_minutes": 1000.0,
                    "average_view_duration_seconds": 150.0,
                    "average_view_percentage": 71.0,
                    "likes": 40,
                    "comments": 5,
                    "shares": None,
                    "subscribers_gained": 3,
                    "subscribers_lost": 0,
                },
                {
                    "video": "yt_short_1",
                    "views": 100,
                    "watch_time_minutes": 50.0,
                    "average_view_duration_seconds": 30.0,
                    "average_view_percentage": 66.0,
                    "likes": 5,
                    "comments": 1,
                    "shares": None,
                    "subscribers_gained": 1,
                    "subscribers_lost": 0,
                },
            ],
        }

        s = date(2026, 12, 1)
        e = date(2026, 12, 7)
        job1 = sync_analytics_data(mock_provider, s, e)
        job2 = sync_analytics_data(mock_provider, s, e)
        self.assertEqual(job1.status, ExecutionStatus.COMPLETED)
        self.assertEqual(job2.status, ExecutionStatus.COMPLETED)
        self.assertEqual(DailyAnalyticsRecord.objects.count(), 1)
        self.assertEqual(VideoAnalyticsSnapshot.objects.count(), 2)
        rec = DailyAnalyticsRecord.objects.first()
        self.assertIsNone(rec.engaged_views)
        self.assertIsNone(rec.shares)

        # Performance scoring & AnalyticsAgent
        profile = compute_performance_profile(self.yt_long)
        self.assertTrue(profile.is_estimated)
        self.assertIsNotNone(profile.reach_score)
        self.assertIsNotNone(profile.engagement_score)

        res = AnalyticsAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.ANALYTICS_MONITORING)
        )
        self.assertTrue(res.success)
        self.assertGreater(AnalyticsInsight.objects.count(), 0)
        self.assertTrue(SystemSetting.objects.filter(key="analytics_feedback_context").exists())


class Phase6CeleryAndAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p6_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(title="Echoes", language="English")

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_sync_and_insights_tasks_eager(self):
        sync_res = sync_channel_analytics_task.delay().get()
        self.assertEqual(sync_res["status"], ExecutionStatus.FAILED)  # Unconfigured OAuth
        ins_res = generate_analytics_insights_task.delay(self.project.pk).get()
        self.assertTrue(ins_res["success"])

    def test_analytics_rest_endpoints(self):
        for ep in (
            "/api/v1/analytics/overview/",
            "/api/v1/analytics/channel/",
            "/api/v1/analytics/videos/",
            "/api/v1/analytics/trends/",
            "/api/v1/analytics/content-comparison/",
            "/api/v1/analytics/insights/",
            "/api/v1/analytics/recommendations/",
            "/api/v1/analytics/sync-status/",
            "/api/v1/analytics/sync-history/",
        ):
            resp = self.client.get(ep)
            self.assertEqual(resp.status_code, 200, f"Failed on {ep}")
