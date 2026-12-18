from __future__ import annotations

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ReleasePackageStatus,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeReleasePackage,
)


class ReleaseStudioCsrfTests(APITestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            username="csrf_op", password="pw", is_staff=True
        )
        self.viewer = User.objects.create_user(
            username="csrf_viewer", password="pw", is_staff=False
        )
        # Isolated test project (never Project #18)
        self.project = ProductionProject.objects.create(
            owner=self.viewer,
            title="Isolated CSRF Test Track",
            language="English",
            target_genre="Ambient",
            current_state=PipelineState.VIDEO_GENERATION,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Test lyrics",
            is_approved=True,
        )
        self.mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            duration_seconds=120.0,
            audio_file_path="media/test/audio.wav",
            is_approved=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.av = AudioValidation.objects.create(
            music_generation=self.mg, passed=True, overall_score=95.0
        )
        self.sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=1,
            is_approved=True,
        )
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            version_number=1,
            output_file_path="media/test/video.mp4",
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            version_number=1,
            concept_name="Test",
            aspect_ratio="16:9",
            width=1280,
            height=720,
            validation_passed=True,
            is_selected=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            music_generation=self.mg,
            audio_validation=self.av,
            storyboard=self.sb,
            video_generation=self.vg,
            video_master_path="media/test/video.mp4",
            video_master_label="Final Master",
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.READY_FOR_REVIEW,
            youtube_title="Isolated CSRF Test Track — Official",
            description="A" * 80,
            tags=["test", "ambient", "music"],
            hashtags=["#Test"],
            pinned_comment="Welcome",
            community_post="Preview",
            shorts_title="Test #Shorts",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
        )
        self.approve_url = f"/api/v1/projects/{self.project.pk}/release/status/"

    def _login_session(self, client: APIClient, username: str, password: str) -> str:
        csrf_resp = client.get("/api/v1/auth/csrf/")
        self.assertEqual(csrf_resp.status_code, status.HTTP_200_OK)
        self.assertIn("csrftoken", csrf_resp.cookies)
        token = csrf_resp.cookies["csrftoken"].value
        login_resp = client.post(
            "/api/v1/auth/login/",
            {"username": username, "password": password},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        # Django rotates CSRF token on login; return latest cookie token
        return client.cookies["csrftoken"].value

    def test_csrf_cookie_issued(self):
        client = APIClient(enforce_csrf_checks=True)
        resp = client.get("/api/v1/auth/csrf/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("csrftoken", resp.cookies)
        self.assertTrue(resp.json().get("csrfToken"))

    def test_missing_and_invalid_csrf_rejected(self):
        client = APIClient(enforce_csrf_checks=True)
        self._login_session(client, "csrf_op", "pw")

        # Missing CSRF token
        missing = client.post(self.approve_url, {"status": "approved"}, format="json")
        self.assertEqual(missing.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("CSRF", str(missing.json().get("detail", "")))

        # Invalid CSRF token
        invalid = client.post(
            self.approve_url,
            {"status": "approved"},
            format="json",
            HTTP_X_CSRFTOKEN="invalid-token-value",
        )
        self.assertEqual(invalid.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_and_expired_session_rejected(self):
        client = APIClient(enforce_csrf_checks=True)
        csrf_resp = client.get("/api/v1/auth/csrf/")
        token = csrf_resp.cookies["csrftoken"].value

        unauth = client.post(
            self.approve_url,
            {"status": "approved"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertIn(unauth.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Login then logout (simulate expired/terminated session)
        new_token = self._login_session(client, "csrf_op", "pw")
        client.post("/api/v1/auth/logout/", HTTP_X_CSRFTOKEN=new_token)
        expired = client.post(
            self.approve_url,
            {"status": "approved"},
            format="json",
            HTTP_X_CSRFTOKEN=new_token,
        )
        self.assertIn(expired.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_non_operator_cannot_approve_even_with_valid_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        token = self._login_session(client, "csrf_viewer", "pw")
        resp = client.post(
            self.approve_url,
            {"status": "approved"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_valid_csrf_allows_authorized_operator_approval(self):
        client = APIClient(enforce_csrf_checks=True)
        token = self._login_session(client, "csrf_op", "pw")
        resp = client.post(
            self.approve_url,
            {"status": "approved", "notes": "CSRF verified"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()["status"], ReleasePackageStatus.APPROVED)
        self.assertEqual(resp.json()["approved_by"], "csrf_op")
