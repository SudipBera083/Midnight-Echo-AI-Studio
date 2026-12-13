import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase


class Phase92DjangoTLSSettingsTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tls_op", password="pw", is_staff=True
        )

    def test_current_test_defaults_keep_local_http_safe(self):
        # Local/test default has SECURE_SSL_REDIRECT=False and SECURE_HSTS_SECONDS=0
        self.assertIn(r"^api/v1/healthz/$", settings.SECURE_REDIRECT_EXEMPT)
        self.assertEqual(settings.SESSION_COOKIE_HTTPONLY, True)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, "Lax")
        self.assertEqual(settings.SECURE_REFERRER_POLICY, "strict-origin-when-cross-origin")
        self.assertEqual(settings.X_FRAME_OPTIONS, "DENY")

    def test_ssl_redirect_exempts_healthz_and_respects_forwarded_proto(self):
        with override_settings(
            SECURE_SSL_REDIRECT=True,
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
            SECURE_REDIRECT_EXEMPT=[r"^api/v1/healthz/$"],
        ):
            # Internal healthcheck over HTTP must NOT redirect (prevents healthcheck/redirect loops)
            hz = self.client.get("/api/v1/healthz/")
            self.assertEqual(hz.status_code, status.HTTP_200_OK)

            # Plain HTTP request without X-Forwarded-Proto redirects to HTTPS
            http_res = self.client.get("/api/v1/auth/me/")
            self.assertEqual(http_res.status_code, status.HTTP_301_MOVED_PERMANENTLY)
            self.assertTrue(http_res["Location"].startswith("https://"))

            # Request behind Nginx with X-Forwarded-Proto: https does NOT loop
            https_res = self.client.get("/api/v1/auth/me/", HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(https_res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cookie_security_flags_for_https_and_http_staging(self):
        # Local HTTP staging: cookies must NOT set Secure
        with override_settings(SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False):
            res_http = self.client.post(
                "/api/v1/auth/login/",
                {"username": "tls_op", "password": "pw"},
                format="json",
            )
            self.assertEqual(res_http.status_code, status.HTTP_200_OK)
            self.assertFalse(res_http.cookies["sessionid"]["secure"])
            self.assertTrue(res_http.cookies["sessionid"]["httponly"])

        # Production HTTPS: sessionid and csrftoken must set Secure
        with override_settings(
            SESSION_COOKIE_SECURE=True,
            CSRF_COOKIE_SECURE=True,
            SECURE_SSL_REDIRECT=True,
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        ):
            res_https = self.client.post(
                "/api/v1/auth/login/",
                {"username": "tls_op", "password": "pw"},
                format="json",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(res_https.status_code, status.HTTP_200_OK)
            self.assertTrue(res_https.cookies["sessionid"]["secure"])
            self.assertTrue(res_https.cookies["sessionid"]["httponly"])
            if "csrftoken" in res_https.cookies:
                self.assertTrue(res_https.cookies["csrftoken"]["secure"])


class Phase92NginxTLSConfigTests(APITestCase):
    def test_production_nginx_tls_config_hardening(self):
        repo_root = Path(settings.BASE_DIR).parent
        prod_conf = (repo_root / "frontend" / "nginx.prod.tls.conf").read_text(encoding="utf-8")

        # HTTP -> HTTPS redirect on port 80
        self.assertIn("listen 80;", prod_conf)
        self.assertIn("return 301 https://$host$request_uri;", prod_conf)

        # TLS 1.2 and 1.3 only
        self.assertIn("listen 443 ssl;", prod_conf)
        self.assertIn("http2 on;", prod_conf)
        ssl_proto_match = re.search(r"^\s*ssl_protocols\s+([^;]+);", prod_conf, re.MULTILINE)
        self.assertIsNotNone(ssl_proto_match)
        self.assertEqual(ssl_proto_match.group(1).strip(), "TLSv1.2 TLSv1.3")

        # Security headers & CSP
        for header in (
            "Strict-Transport-Security",
            "X-Frame-Options",
            "X-Content-Type-Options",
            "Referrer-Policy",
            "Permissions-Policy",
            "Content-Security-Policy",
        ):
            self.assertIn(header, prod_conf)

        # Private media and proxy headers preserved
        self.assertRegex(prod_conf, re.compile(r"location\s+/media/\s*\{\s*return\s+403;", re.MULTILINE))
        self.assertRegex(prod_conf, re.compile(r"location\s+/_internal_media/\s*\{[^}]*\binternal\s*;", re.DOTALL))
        self.assertIn("proxy_set_header X-Forwarded-Proto $scheme;", prod_conf)

    def test_staging_nginx_remains_http_only(self):
        repo_root = Path(settings.BASE_DIR).parent
        staging_conf = (repo_root / "frontend" / "nginx.staging.conf").read_text(encoding="utf-8")
        self.assertIn("listen 80;", staging_conf)
        self.assertNotIn("ssl_certificate", staging_conf)
        self.assertNotIn("Strict-Transport-Security", staging_conf)
