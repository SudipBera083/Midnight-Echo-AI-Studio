from unittest.mock import MagicMock, patch
from django.core.cache import cache
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
import requests as req_lib
from rest_framework.test import APIClient

from studio.health_center import (
    PROVIDER_DEFINITIONS,
    check_provider_health,
    list_provider_ids,
)
from studio.models import HealthStatus, ProviderHealthCheck
from studio.tasks import run_provider_health_checks_task


class ProviderHealthCenterEngineTests(TestCase):
    def test_all_15_providers_registered(self):
        ids = list_provider_ids()
        self.assertEqual(len(ids), 15)
        for expected in (
            "ollama",
            "gemini",
            "lyria",
            "veo",
            "gemini_image",
            "youtube_data_api",
            "youtube_oauth",
            "youtube_analytics",
            "database",
            "redis",
            "celery_workers",
            "celery_beat",
            "ffmpeg",
            "ffprobe",
            "opencv",
        ):
            self.assertIn(expected, PROVIDER_DEFINITIONS)

    @override_settings(GEMINI_API_KEY="", YOUTUBE_API_KEY="", LYRIA_ENABLED=False, VEO_ENABLED=False, IMAGE_GEN_ENABLED=False)
    def test_missing_credentials_and_disabled_providers_return_not_configured(self):
        for pid in ("gemini", "youtube_data_api", "lyria", "veo", "gemini_image"):
            res = check_provider_health(pid, persist=True)
            self.assertEqual(res.status, HealthStatus.NOT_CONFIGURED, f"{pid} should be NOT_CONFIGURED")

    @override_settings(LYRIA_ENABLED=True, LYRIA_API_KEY="k", VEO_ENABLED=True, VEO_PROJECT_ID="p", IMAGE_GEN_ENABLED=True, GEMINI_API_KEY="k")
    def test_generation_providers_report_unknown_without_generating(self):
        for pid in ("lyria", "veo", "gemini_image"):
            res = check_provider_health(pid, persist=False)
            self.assertEqual(res.status, HealthStatus.UNKNOWN)

    @override_settings(GEMINI_API_KEY="AIzaSySecretKey123456789012345678")
    @patch("studio.health_center.genai.Client")
    def test_gemini_auth_error_quota_and_secret_redaction(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        err_401 = Exception("Invalid key AIzaSySecretKey123456789012345678")
        err_401.code = 401
        mock_client.models.get.side_effect = err_401
        res_auth = check_provider_health("gemini", persist=True)
        self.assertEqual(res_auth.status, HealthStatus.AUTHENTICATION_ERROR)
        self.assertNotIn("AIzaSySecretKey", res_auth.error_message)
        db_row = ProviderHealthCheck.objects.filter(provider_id="gemini").first()
        self.assertNotIn("AIzaSySecretKey", db_row.error_message)

        err_429 = Exception("Quota exceeded")
        err_429.code = 429
        mock_client.models.get.side_effect = err_429
        res_quota = check_provider_health("gemini", persist=False)
        self.assertEqual(res_quota.status, HealthStatus.QUOTA_EXHAUSTED)

    @patch("studio.health_center.requests.get")
    def test_ollama_healthy_degraded_and_timeout(self, mock_get):
        # 1. Model missing -> DEGRADED
        resp_deg = MagicMock()
        resp_deg.json.return_value = {"models": [{"name": "llama3:8b"}]}
        resp_deg.raise_for_status.return_value = None
        mock_get.return_value = resp_deg
        res_deg = check_provider_health("ollama", persist=False)
        self.assertEqual(res_deg.status, HealthStatus.DEGRADED)

        # 2. Model present -> HEALTHY
        resp_ok = MagicMock()
        resp_ok.json.return_value = {"models": [{"name": "qwen3:8b"}]}
        resp_ok.raise_for_status.return_value = None
        mock_get.return_value = resp_ok
        res_ok = check_provider_health("ollama", persist=False)
        self.assertEqual(res_ok.status, HealthStatus.HEALTHY)

        # 3. Timeout -> UNAVAILABLE
        mock_get.side_effect = req_lib.Timeout("timed out")
        res_to = check_provider_health("ollama", persist=False)
        self.assertEqual(res_to.status, HealthStatus.UNAVAILABLE)

    def test_database_healthy_and_ffmpeg_check(self):
        db_res = check_provider_health("database", persist=True)
        self.assertEqual(db_res.status, HealthStatus.HEALTHY)

        with patch("studio.health_center.shutil.which", return_value=None):
            ff_missing = check_provider_health("ffmpeg", persist=False)
            self.assertEqual(ff_missing.status, HealthStatus.UNAVAILABLE)

        with patch("studio.health_center.shutil.which", return_value="/usr/bin/ffmpeg"), patch(
            "studio.health_center.subprocess.run"
        ) as mock_run:
            mock_run.return_value = MagicMock(stdout="ffmpeg version 7.0", stderr="")
            ff_ok = check_provider_health("ffmpeg", persist=False)
            self.assertEqual(ff_ok.status, HealthStatus.HEALTHY)
            self.assertIn("7.0", ff_ok.metadata["version"])

    @patch("studio.health_center.redis_lib.Redis.from_url")
    @patch("studio.health_center.celery_app.control.inspect")
    def test_redis_and_celery_worker_checks(self, mock_inspect, mock_redis_from_url):
        mock_redis = MagicMock()
        mock_redis.ping.return_value = True
        mock_redis_from_url.return_value = mock_redis

        res_redis = check_provider_health("redis", persist=False)
        self.assertEqual(res_redis.status, HealthStatus.HEALTHY)

        # Redis online, 0 workers -> DEGRADED
        mock_inspect.return_value.ping.return_value = {}
        res_cel_deg = check_provider_health("celery_workers", persist=False)
        self.assertEqual(res_cel_deg.status, HealthStatus.DEGRADED)

        # Redis online, 1 worker -> HEALTHY
        mock_inspect.return_value.ping.return_value = {"celery@worker1": {"ok": "pong"}}
        res_cel_ok = check_provider_health("celery_workers", persist=False)
        self.assertEqual(res_cel_ok.status, HealthStatus.HEALTHY)

        # Beat: Redis online, no heartbeat yet -> UNKNOWN (must not falsely report HEALTHY)
        mock_redis.get.return_value = None
        res_beat_unknown = check_provider_health("celery_beat", persist=False)
        self.assertEqual(res_beat_unknown.status, HealthStatus.UNKNOWN)

        # Beat: Redis online, recent heartbeat -> HEALTHY
        mock_redis.get.return_value = b"2026-12-09T00:00:00+00:00"
        res_beat_ok = check_provider_health("celery_beat", persist=False)
        self.assertEqual(res_beat_ok.status, HealthStatus.HEALTHY)
        self.assertEqual(res_beat_ok.metadata["last_heartbeat"], "2026-12-09T00:00:00+00:00")

    def test_concurrent_lock_and_history_retention(self):
        lock_key = "midnight_echo:health_lock:database"
        cache.set(lock_key, "1", timeout=30)
        res_skip = check_provider_health("database", persist=False)
        self.assertTrue(res_skip.metadata.get("concurrent_skip"))
        cache.delete(lock_key)

        with override_settings(PROVIDER_HEALTH_HISTORY_RETENTION=2):
            for _ in range(4):
                check_provider_health("database", persist=True)
            self.assertEqual(ProviderHealthCheck.objects.filter(provider_id="database").count(), 2)


class ProviderHealthAPIsAndCeleryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p75_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)

    def test_health_center_rest_endpoints(self):
        # Unknown provider -> 404
        r_404 = self.client.get("/api/v1/providers/health/nonexistent_provider/")
        self.assertEqual(r_404.status_code, 404)

        r_check = self.client.post("/api/v1/providers/health/check/", {"provider_id": "database"}, format="json")
        self.assertEqual(r_check.status_code, 200)
        self.assertEqual(r_check.data["status"], HealthStatus.HEALTHY)

        r_detail = self.client.get("/api/v1/providers/health/database/")
        self.assertEqual(r_detail.status_code, 200)
        self.assertEqual(r_detail.data["provider"]["provider_id"], "database")

        r_hist = self.client.get("/api/v1/providers/health/history/?provider_id=database")
        self.assertEqual(r_hist.status_code, 200)
        self.assertGreaterEqual(len(r_hist.data["history"]), 1)

        r_sys = self.client.get("/api/v1/system/health/")
        self.assertEqual(r_sys.status_code, 200)
        self.assertIn("providers", r_sys.data)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_periodic_health_task_eager(self):
        res = run_provider_health_checks_task.delay(provider_id="database").get()
        self.assertEqual(res["status"], HealthStatus.HEALTHY)
