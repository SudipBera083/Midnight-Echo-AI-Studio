from unittest.mock import MagicMock, patch
import requests
from django.test import TestCase, override_settings

from studio.health_center import check_provider_health, run_all_health_checks
from studio.models import HealthStatus, ProviderHealthCheck


class ProviderAndInfrastructureE2ETests(TestCase):
    @override_settings(
        GEMINI_API_KEY="",
        YOUTUBE_API_KEY="",
        GOOGLE_OAUTH_CLIENT_ID="",
        GOOGLE_OAUTH_CLIENT_SECRET="",
        ENABLE_LYRIA_GENERATION=False,
        ENABLE_VEO_GENERATION=False,
        ENABLE_IMAGE_GENERATION=False,
    )
    def test_unconfigured_providers_and_live_database_health(self):
        db_res = check_provider_health("database", persist=True)
        self.assertEqual(db_res.status, HealthStatus.HEALTHY)
        self.assertEqual(db_res.check_type, "LIVE")

        gemini_res = check_provider_health("gemini", persist=True)
        self.assertEqual(gemini_res.status, HealthStatus.NOT_CONFIGURED)

        lyria_res = check_provider_health("lyria", persist=True)
        self.assertEqual(lyria_res.status, HealthStatus.NOT_CONFIGURED)

        veo_res = check_provider_health("veo", persist=True)
        self.assertEqual(veo_res.status, HealthStatus.NOT_CONFIGURED)

        yt_res = check_provider_health("youtube_data_api", persist=True)
        self.assertEqual(yt_res.status, HealthStatus.NOT_CONFIGURED)

    def test_ollama_missing_model_and_redis_unavailable_and_ffmpeg_checks(self):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"models": [{"name": "llama3:latest"}]}
        mock_resp.raise_for_status.return_value = None

        with patch("studio.health_center.requests.get", return_value=mock_resp):
            ollama_res = check_provider_health("ollama", persist=True)
            self.assertEqual(ollama_res.status, HealthStatus.DEGRADED)
            self.assertIn("not installed", ollama_res.error_message)

        with patch("studio.health_center.redis_lib.from_url", side_effect=requests.ConnectionError("Connection refused")):
            redis_res = check_provider_health("redis", persist=True)
            self.assertEqual(redis_res.status, HealthStatus.UNAVAILABLE)

        with patch("studio.health_center.shutil.which", return_value=None):
            ffmpeg_res = check_provider_health("ffmpeg", persist=True)
            self.assertEqual(ffmpeg_res.status, HealthStatus.UNAVAILABLE)

    def test_run_all_health_checks_returns_complete_provider_inventory(self):
        with patch("studio.health_center.requests.get", side_effect=requests.ConnectionError("offline")), \
             patch("studio.health_center.redis_lib.from_url", side_effect=OSError("offline")), \
             patch("studio.health_center.celery_app.control.inspect", side_effect=OSError("offline")):
            summary = run_all_health_checks(persist=True)
        self.assertGreaterEqual(summary["summary"]["total"], 10)
        self.assertGreaterEqual(ProviderHealthCheck.objects.count(), 10)
