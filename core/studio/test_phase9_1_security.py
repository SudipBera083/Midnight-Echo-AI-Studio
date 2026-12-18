import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
)
from studio.permissions import OPERATOR_GROUP_NAME


class Phase91OperatorRBACTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="regular_user", password="pw", is_staff=False)
        self.staff_operator = User.objects.create_user(username="staff_op", password="pw", is_staff=True)
        self.group_operator = User.objects.create_user(username="group_op", password="pw", is_staff=False)
        op_group, _ = Group.objects.get_or_create(name=OPERATOR_GROUP_NAME)
        self.group_operator.groups.add(op_group)
        self.superuser = User.objects.create_superuser(
            username="super_op", email="super@example.com", password="pw"
        )
        self.project = ProductionProject.objects.create(
            title="Operator RBAC Project",
            language="English",
            owner=self.regular_user,
        )

    def _operator_endpoints(self):
        return [
            ("get", "/api/v1/overview/"),
            ("get", "/api/v1/agents/"),
            ("get", "/api/v1/health/"),
            ("get", "/api/v1/providers/health/"),
            ("post", "/api/v1/providers/health/check/"),
            ("get", "/api/v1/command-center/summary/"),
            ("get", "/api/v1/command-center/projects/"),
            ("get", "/api/v1/monitoring/summary/"),
            ("get", "/api/v1/monitoring/incidents/"),
            ("post", "/api/v1/monitoring/run/"),
            ("get", "/api/v1/provider-configs/"),
            ("get", "/api/v1/system-settings/"),
            ("get", "/api/v1/youtube/connection-status/"),
            ("post", "/api/v1/youtube/connect/"),
            ("get", "/api/v1/analytics/overview/"),
        ]

    def test_unauthenticated_operator_requests_rejected_401(self):
        self.client.force_authenticate(user=None)
        for method, url in self._operator_endpoints():
            res = getattr(self.client, method)(url, {}, format="json")
            self.assertEqual(
                res.status_code,
                status.HTTP_401_UNAUTHORIZED,
                f"Expected 401 for unauthenticated {method.upper()} {url}, got {res.status_code}",
            )

    def test_authenticated_non_operator_requests_forbidden_403(self):
        self.client.force_authenticate(user=self.regular_user)
        for method, url in self._operator_endpoints():
            res = getattr(self.client, method)(url, {}, format="json")
            self.assertEqual(
                res.status_code,
                status.HTTP_403_FORBIDDEN,
                f"Expected 403 for non-operator {method.upper()} {url}, got {res.status_code}",
            )

    def test_authorized_operator_and_superuser_access(self):
        for op_user in (self.staff_operator, self.group_operator, self.superuser):
            self.client.force_authenticate(user=op_user)
            for url in (
                "/api/v1/overview/",
                "/api/v1/agents/",
                "/api/v1/command-center/summary/",
                "/api/v1/monitoring/summary/",
                "/api/v1/provider-configs/",
                "/api/v1/system-settings/",
                "/api/v1/analytics/overview/",
            ):
                res = self.client.get(url)
                self.assertEqual(
                    res.status_code,
                    status.HTTP_200_OK,
                    f"Expected 200 for {op_user.username} GET {url}, got {res.status_code}",
                )

    def test_payload_owner_spoofing_blocked(self):
        self.client.force_authenticate(user=self.regular_user)
        res = self.client.post(
            "/api/v1/projects/",
            {
                "title": "Spoofed Owner Attempt",
                "language": "English",
                "owner": self.superuser.pk,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        created = ProductionProject.objects.get(pk=res.data["id"])
        self.assertEqual(created.owner_id, self.regular_user.pk)

    def test_auth_login_me_logout_and_healthz(self):
        self.client.force_authenticate(user=None)
        hz = self.client.get("/api/v1/healthz/")
        self.assertEqual(hz.status_code, status.HTTP_200_OK)
        self.assertEqual(hz.json()["status"], "ok")

        bad_login = self.client.post(
            "/api/v1/auth/login/",
            {"username": "staff_op", "password": "wrong"},
            format="json",
        )
        self.assertEqual(bad_login.status_code, status.HTTP_401_UNAUTHORIZED)

        ok_login = self.client.post(
            "/api/v1/auth/login/",
            {"username": "staff_op", "password": "pw"},
            format="json",
        )
        self.assertEqual(ok_login.status_code, status.HTTP_200_OK)
        self.assertTrue(ok_login.json()["is_operator"])

        me = self.client.get("/api/v1/auth/me/")
        self.assertEqual(me.status_code, status.HTTP_200_OK)
        self.assertEqual(me.json()["username"], "staff_op")

        out = self.client.post("/api/v1/auth/logout/")
        self.assertEqual(out.status_code, status.HTTP_200_OK)


class Phase91PrivateMediaAuthorizationTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.owner_a = User.objects.create_user(username="owner_a", password="pw", is_staff=False)
        self.user_b = User.objects.create_user(username="user_b", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="media_op", password="pw", is_staff=True)

        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.media_root = Path(self.tmpdir.name)
        for sub in ("audio", "final_videos", "thumbnails"):
            (self.media_root / sub).mkdir(parents=True, exist_ok=True)

        self.project_a = ProductionProject.objects.create(
            title="Private Media Project A",
            language="English",
            owner=self.owner_a,
        )
        self.lyrics_a = LyricsVersion.objects.create(
            project=self.project_a,
            version_number=1,
            language="English",
            content="CHORUS\nMidnight echo",
            is_approved=True,
        )
        self.audio_file = self.media_root / "audio" / "track_a.wav"
        self.audio_file.write_bytes(b"RIFF_AUDIO_A")
        self.music_a = MusicGeneration.objects.create(
            project=self.project_a,
            lyrics_version=self.lyrics_a,
            version_number=1,
            genre="Lo-Fi",
            audio_file_path=str(self.audio_file),
            mime_type="audio/wav",
            status=ExecutionStatus.COMPLETED,
        )

        self.sb_a = VideoStoryboard.objects.create(project=self.project_a, music_generation=self.music_a)
        self.video_file = self.media_root / "final_videos" / "video_a.mp4"
        self.video_file.write_bytes(b"MP4_VIDEO_A")
        self.video_a = VideoGeneration.objects.create(
            project=self.project_a,
            storyboard=self.sb_a,
            music_generation=self.music_a,
            output_file_path=str(self.video_file),
            status=ExecutionStatus.COMPLETED,
        )

        self.thumb_file = self.media_root / "thumbnails" / "thumb_a.png"
        self.thumb_file.write_bytes(b"PNG_THUMB_A")
        self.thumb_a = Thumbnail.objects.create(
            project=self.project_a,
            file_path=str(self.thumb_file),
            mime_type="image/png",
        )

    def _media_urls(self):
        return [
            f"/api/v1/music-generations/{self.music_a.pk}/audio/",
            f"/api/v1/video-generations/{self.video_a.pk}/stream/",
            f"/api/v1/thumbnails/{self.thumb_a.pk}/image/",
        ]

    def test_unauthenticated_private_media_rejected_401(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            self.client.force_authenticate(user=None)
            for url in self._media_urls():
                res = self.client.get(url)
                self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cross_user_private_media_access_blocked(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            self.client.force_authenticate(user=self.user_b)
            for url in self._media_urls():
                res = self.client.get(url)
                self.assertIn(
                    res.status_code,
                    (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND),
                    f"Cross-user access succeeded unexpectedly on {url}",
                )

    def test_authorized_owner_and_operator_private_media_access(self):
        with override_settings(MEDIA_ROOT=str(self.media_root), USE_X_ACCEL_REDIRECT=False):
            for user in (self.owner_a, self.operator):
                self.client.force_authenticate(user=user)
                for url in self._media_urls():
                    res = self.client.get(url)
                    self.assertEqual(res.status_code, status.HTTP_200_OK)
                    self.assertEqual(res["X-Content-Type-Options"], "nosniff")
                    # Close FileResponse handle on Windows
                    if hasattr(res, "close"):
                        res.close()

    def test_x_accel_redirect_headers_when_enabled(self):
        with override_settings(
            MEDIA_ROOT=str(self.media_root),
            USE_X_ACCEL_REDIRECT=True,
            X_ACCEL_MEDIA_PREFIX="/_internal_media/",
        ):
            self.client.force_authenticate(user=self.owner_a)
            res = self.client.get(f"/api/v1/music-generations/{self.music_a.pk}/audio/")
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(res["X-Accel-Redirect"], "/_internal_media/audio/track_a.wav")
            self.assertEqual(res["X-Content-Type-Options"], "nosniff")
            self.assertIn("no-store", res["Cache-Control"])

    def test_missing_media_and_invalid_identifiers_return_404(self):
        with override_settings(MEDIA_ROOT=str(self.media_root)):
            self.client.force_authenticate(user=self.owner_a)
            self.music_a.audio_file_path = ""
            self.music_a.save(update_fields=["audio_file_path"])
            res_missing = self.client.get(f"/api/v1/music-generations/{self.music_a.pk}/audio/")
            self.assertEqual(res_missing.status_code, status.HTTP_404_NOT_FOUND)

            for bad_url in (
                "/api/v1/music-generations/999999/audio/",
                "/api/v1/music-generations/not-an-id/audio/",
                "/api/v1/video-generations/999999/stream/",
                "/api/v1/thumbnails/invalid-id/image/",
            ):
                res_bad = self.client.get(bad_url)
                self.assertEqual(res_bad.status_code, status.HTTP_404_NOT_FOUND)

    def test_path_traversal_and_null_byte_attempts_blocked(self):
        outside_secret = self.media_root / "outside_secret.txt"
        outside_secret.write_text("TOP_SECRET", encoding="utf-8")

        with override_settings(MEDIA_ROOT=str(self.media_root)):
            self.client.force_authenticate(user=self.operator)
            for malicious_path in (
                str(self.media_root / "audio" / ".." / "outside_secret.txt"),
                str(self.media_root / "audio" / ".." / "thumbnails" / "thumb_a.png"),
                "../../etc/passwd",
                f"{self.audio_file}\x00.wav",
            ):
                self.music_a.audio_file_path = malicious_path
                self.music_a.save(update_fields=["audio_file_path"])
                res = self.client.get(f"/api/v1/music-generations/{self.music_a.pk}/audio/")
                self.assertEqual(
                    res.status_code,
                    status.HTTP_404_NOT_FOUND,
                    f"Path traversal was not blocked for: {malicious_path}",
                )

    def test_nginx_configs_block_direct_media_and_use_internal_location(self):
        repo_root = Path(settings.BASE_DIR).parent
        for conf_rel in ("frontend/nginx.staging.conf", "frontend/nginx.conf"):
            conf_text = (repo_root / conf_rel).read_text(encoding="utf-8")
            self.assertRegex(
                conf_text,
                re.compile(r"location\s+/media/\s*\{\s*return\s+403;", re.MULTILINE),
                f"{conf_rel} must deny direct /media/ access with 403",
            )
            self.assertRegex(
                conf_text,
                re.compile(r"location\s+/_internal_media/\s*\{[^}]*\binternal\s*;", re.DOTALL),
                f"{conf_rel} must mark /_internal_media/ as internal;",
            )
