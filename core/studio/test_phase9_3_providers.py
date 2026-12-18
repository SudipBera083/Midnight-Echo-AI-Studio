from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import override_settings
import requests
from rest_framework import status
from rest_framework.test import APITestCase

from ai_providers.base import (
    ProviderError,
    ProviderQuotaError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.image_provider import GeminiImageProvider
from ai_providers.lyria_provider import LyriaMusicProvider
from ai_providers.ollama_provider import OllamaProvider
from ai_providers.registry import (
    get_llm_provider,
    get_provider_capabilities,
    get_provider_instance,
    record_provider_usage,
    select_provider,
)
from ai_providers.veo_provider import VeoVideoProvider
from studio.models import ProviderConfiguration


class Phase93ProviderReadinessTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="p93_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="p93_op", password="pw", is_staff=True)

    def test_provider_registry_and_capability_discovery(self):
        all_caps = get_provider_capabilities()
        ids = {c["provider_id"] for c in all_caps}
        self.assertEqual(ids, {"ollama", "gemini", "lyria", "veo", "gemini_image"})

        llm_caps = get_provider_capabilities(category="llm")
        self.assertEqual({c["provider_id"] for c in llm_caps}, {"ollama", "gemini"})

        self.assertIsInstance(get_llm_provider("ollama"), OllamaProvider)
        self.assertIsInstance(get_llm_provider("gemini"), GeminiProvider)
        self.assertIsInstance(get_provider_instance("lyria"), LyriaMusicProvider)
        self.assertIsInstance(get_provider_instance("veo"), VeoVideoProvider)
        self.assertIsInstance(get_provider_instance("gemini_image"), GeminiImageProvider)
        with self.assertRaises(ValueError):
            get_llm_provider("unknown_llm")

    def test_paid_providers_disabled_by_default_and_blocked_by_zero_cost_policy(self):
        with override_settings(
            LYRIA_ENABLED=False,
            VEO_ENABLED=False,
            IMAGE_GEN_ENABLED=False,
            GEMINI_API_KEY="AIzaDummyKeyForTest1234567890123456",
        ):
            self.assertEqual(LyriaMusicProvider().check_health()["status"], "disabled")
            self.assertEqual(VeoVideoProvider().check_health()["status"], "disabled")
            self.assertEqual(GeminiImageProvider().check_health()["status"], "disabled")

            with self.assertRaises(ProviderUnavailableError):
                LyriaMusicProvider().generate_music({"prompt": "Ambient", "destination_dir": "media/audio"})
            with self.assertRaises(ProviderUnavailableError):
                VeoVideoProvider().generate_scene({"prompt": "Night sky"}, "media/scene.mp4")
            with self.assertRaises(ProviderUnavailableError):
                GeminiImageProvider().generate_image("Moon", "media/thumb.png")

        # Even if enabled, zero-cost-first select_provider(..., allow_paid=False) blocks paid providers
        with override_settings(LYRIA_ENABLED=True, LYRIA_API_KEY="AIzaDummyKeyForTest1234567890123456"):
            with self.assertRaises(ProviderUnavailableError):
                select_provider("music", allow_paid=False)

    def test_zero_cost_first_selection_prefers_local_then_free_tier(self):
        with patch("ai_providers.registry._is_provider_ready") as mock_ready:
            mock_ready.side_effect = lambda pid: (
                (True, {"status": "online", "model_available": True})
                if pid == "ollama"
                else (True, {"status": "configured"})
            )
            chosen = select_provider("llm", allow_paid=False)
            self.assertEqual(chosen["provider_id"], "ollama")

            # When ollama is offline, falls back to free-tier gemini (never paid)
            mock_ready.side_effect = lambda pid: (
                (False, {"status": "offline"})
                if pid == "ollama"
                else (True, {"status": "configured"})
            )
            chosen_fb = select_provider("llm", allow_paid=False)
            self.assertEqual(chosen_fb["provider_id"], "gemini")

    def test_missing_credentials_and_unavailable_provider(self):
        with override_settings(GEMINI_API_KEY=""):
            gp = GeminiProvider()
            health = gp.check_health()
            self.assertEqual(health["status"], "unconfigured")
            self.assertFalse(health["api_key_present"])
            with self.assertRaises(ProviderUnavailableError) as ctx:
                gp.generate("Hello")
            self.assertEqual(ctx.exception.code, "missing_credentials")
            self.assertEqual(ctx.exception.to_dict()["provider"], "gemini")

        with patch("ai_providers.ollama_provider.requests.post", side_effect=requests.ConnectionError("refused")):
            op = OllamaProvider(max_retries=0)
            with self.assertRaises(ProviderUnavailableError) as ctx:
                op.generate("Hello")
            self.assertEqual(ctx.exception.code, "connection_error")

    def test_gemini_rate_limit_retry_timeout_and_structured_errors(self):
        with override_settings(GEMINI_API_KEY="AIzaSecretTestKey12345678901234567890"):
            mock_client = MagicMock()

            # 1. Rate limit 429 -> ProviderQuotaError with redacted message
            exc_429 = RuntimeError("429 quota exceeded for AIzaSecretTestKey12345678901234567890")
            exc_429.code = 429
            mock_client.models.generate_content.side_effect = exc_429
            with patch("ai_providers.gemini_provider.genai.Client", return_value=mock_client):
                with self.assertRaises(ProviderQuotaError) as qctx:
                    GeminiProvider(max_retries=0).generate("Test")
                err_dict = qctx.exception.to_dict()
                self.assertEqual(err_dict["http_status"], 429)
                self.assertNotIn("AIzaSecretTestKey", err_dict["message"])

            # 2. Transient 503 -> retries with backoff and succeeds
            exc_503 = RuntimeError("Service unavailable")
            exc_503.code = 503
            ok_resp = SimpleNamespace(
                text="Generated lyrics",
                usage_metadata=SimpleNamespace(total_token_count=42),
            )
            mock_client.models.generate_content.side_effect = [exc_503, ok_resp]
            with (
                patch("ai_providers.gemini_provider.genai.Client", return_value=mock_client),
                patch("ai_providers.gemini_provider.time.sleep") as mock_sleep,
            ):
                res = GeminiProvider(max_retries=1).generate("Test")
                self.assertEqual(res.text, "Generated lyrics")
                self.assertEqual(res.tokens_used, 42)
                mock_sleep.assert_called_once_with(1)

            # 3. Timeout -> ProviderTimeoutError
            mock_client.models.generate_content.side_effect = TimeoutError("timed out")
            with (
                patch("ai_providers.gemini_provider.genai.Client", return_value=mock_client),
                patch("ai_providers.gemini_provider.time.sleep"),
            ):
                with self.assertRaises(ProviderTimeoutError) as tctx:
                    GeminiProvider(timeout_seconds=5, max_retries=1).generate("Test")
                self.assertEqual(tctx.exception.http_status, 504)

    def test_ollama_timeout_and_usage_tracking(self):
        with (
            patch("ai_providers.ollama_provider.requests.post", side_effect=requests.Timeout("timed out")),
            patch("ai_providers.ollama_provider.time.sleep"),
        ):
            with self.assertRaises(ProviderTimeoutError):
                OllamaProvider(timeout_seconds=2, max_retries=1).generate("Hello")

        record_provider_usage("gemini", tokens_used=120, requests_count=1, estimated_cost_usd=0.0)
        cfg = ProviderConfiguration.objects.get(name="gemini")
        self.assertEqual(cfg.usage_today, 120)
        self.assertEqual(float(cfg.estimated_cost_usd), 0.0)

        err = ProviderError("bad input", code="bad_input", provider="gemini", retryable=False, http_status=400)
        self.assertEqual(err.to_dict()["code"], "bad_input")

    def test_provider_readiness_dashboard_endpoint_rbac_and_no_secrets(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get("/api/v1/providers/readiness/").status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.get("/api/v1/providers/readiness/").status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)
        with override_settings(GEMINI_API_KEY="AIzaShouldNeverLeak123456789012345678"):
            res = self.client.get("/api/v1/providers/readiness/")
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            data = res.json()
            self.assertTrue(data["zero_cost_first"])
            self.assertFalse(data["paid_execution_enabled_by_default"])
            self.assertNotIn("AIzaShouldNeverLeak", str(data))
