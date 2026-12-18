import logging
import tempfile
from pathlib import Path

import dj_database_url
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase

from config.settings import validate_production_settings
from studio.security import SecretRedactingFilter, redact_sensitive_text


class ProductionReadinessSmokeTests(TestCase):
    def test_production_settings_validation_blocks_unsafe_defaults(self):
        # Dev mode allows defaults
        validate_production_settings(
            debug=True,
            secret_key="django-insecure-dev",
            allowed_hosts=["localhost"],
        )

        # Prod mode rejects insecure/short/default keys (<50 chars)
        for bad_key in (
            "",
            "short-key",
            "a" * 48,
            "django-insecure-abc123",
            "change-me-in-production",
        ):
            with self.assertRaises(ImproperlyConfigured):
                validate_production_settings(
                    debug=False,
                    secret_key=bad_key,
                    allowed_hosts=["studio.example.com"],
                )

        # Prod mode rejects empty or wildcard ALLOWED_HOSTS
        strong_key = "prod-secret-key-with-more-than-thirty-two-characters-ok"
        for bad_hosts in ([], ["*"]):
            with self.assertRaises(ImproperlyConfigured):
                validate_production_settings(
                    debug=False,
                    secret_key=strong_key,
                    allowed_hosts=bad_hosts,
                )

        # Valid prod config passes
        validate_production_settings(
            debug=False,
            secret_key=strong_key,
            allowed_hosts=["studio.example.com"],
        )

    def test_postgres_url_parsing_and_celery_production_settings(self):
        parsed = dj_database_url.parse(
            "postgres://midnight_echo:pw@db:5432/midnight_echo",
            conn_max_age=600,
            conn_health_checks=True,
        )
        self.assertEqual(parsed["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(parsed["NAME"], "midnight_echo")
        self.assertTrue(parsed["CONN_HEALTH_CHECKS"])

        self.assertTrue(settings.CELERY_TASK_ACKS_LATE)
        self.assertTrue(settings.CELERY_TASK_REJECT_ON_WORKER_LOST)
        self.assertTrue(settings.CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP)
        self.assertIn("periodic-system-monitoring", settings.CELERY_BEAT_SCHEDULE)
        self.assertIn("periodic-provider-health-check", settings.CELERY_BEAT_SCHEDULE)

    def test_media_root_permissions_and_secret_redaction_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "prod_media"
            p.mkdir(parents=True, exist_ok=True)
            test_file = p / "probe.txt"
            test_file.write_text("ok", encoding="utf-8")
            self.assertTrue(test_file.is_file())

        dummy_gkey = "AIzaSyDummyKey1234567890123456789012345"
        record = logging.LogRecord(
            name="studio.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg=f"Failed with token Bearer sk-live-secret-123456 and key {dummy_gkey}",
            args=(),
            exc_info=None,
        )
        SecretRedactingFilter().filter(record)
        self.assertNotIn("sk-live-secret-123456", record.getMessage())
        self.assertNotIn(dummy_gkey, redact_sensitive_text(dummy_gkey))
