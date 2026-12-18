from datetime import datetime, timedelta, timezone as dt_timezone
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from agents.base import AgentContext
from agents.publishing import (
    PublishingAgent,
    prepare_publishing_upload,
    validate_publishing_readiness,
)
from ai_providers.base import ProviderError, ProviderUnavailableError
from ai_providers.youtube_oauth import (
    STATE_SETTING_KEY,
    YOUTUBE_OAUTH_SCOPES,
    YouTubeOAuthManager,
    save_encrypted_tokens,
)
from studio.models import (
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    PublishingJob,
    SEOData,
    SystemSetting,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
)
from studio.security import redact_sensitive_text


class Phase94YouTubeOAuthSecurityTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="yt_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="yt_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.secrets_file = Path(self.tmpdir.name) / "client_secret.json"
        self.secrets_file.write_text('{"web":{"client_id":"cid"}}', encoding="utf-8")

    def test_missing_oauth_credentials_returns_unconfigured(self):
        with override_settings(YOUTUBE_OAUTH_CLIENT_SECRETS_FILE=""):
            mgr = YouTubeOAuthManager()
            readiness = mgr.get_readiness_status()
            self.assertEqual(readiness["oauth_status"], "UNCONFIGURED")
            self.assertFalse(readiness["connected"])
            self.assertFalse(readiness["upload_capable"])
            self.assertIn("YOUTUBE_OAUTH_CLIENT_SECRETS_FILE", readiness["missing_requirements"])

            with self.assertRaises(ProviderUnavailableError):
                mgr.create_authorization_url()

    def test_invalid_and_expired_oauth_state_and_callback_rejected(self):
        mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_file))
        SystemSetting.objects.update_or_create(
            key=STATE_SETTING_KEY,
            defaults={
                "value": {
                    "state": "expected_state_123",
                    "created_at": datetime.now(dt_timezone.utc).isoformat(),
                }
            },
        )
        with self.assertRaises(ProviderError):
            mgr.exchange_code(code="auth_code", state="wrong_state")
        with self.assertRaises(ProviderError):
            mgr.exchange_code(code="", state="expected_state_123")

        # Expired state (> 600s)
        old_ts = (datetime.now(dt_timezone.utc) - timedelta(seconds=700)).isoformat()
        SystemSetting.objects.update_or_create(
            key=STATE_SETTING_KEY,
            defaults={"value": {"state": "expired_state", "created_at": old_ts}},
        )
        with self.assertRaises(ProviderError):
            mgr.exchange_code(code="auth_code", state="expired_state")

        # Legacy global OAuth callback endpoint is intentionally disabled (HTTP 501)
        self.client.force_authenticate(user=self.operator)
        res = self.client.get("/api/v1/youtube/oauth-callback/")
        self.assertEqual(res.status_code, status.HTTP_501_NOT_IMPLEMENTED)
        res_err = self.client.get("/api/v1/youtube/oauth-callback/?error=access_denied")
        self.assertEqual(res_err.status_code, status.HTTP_501_NOT_IMPLEMENTED)

        # Missing created_at in pending state is rejected
        SystemSetting.objects.update_or_create(
            key=STATE_SETTING_KEY,
            defaults={"value": {"state": "no_ts_state"}},
        )
        with self.assertRaises(ProviderError):
            mgr.exchange_code(code="auth_code", state="no_ts_state")

    def test_token_redaction_and_readiness_never_expose_secrets(self):
        raw = "Error with ya29.a0AfH6SMFakeAccessToken12345 and 1//0gFakeRefreshToken12345 client_secret=supersecret"
        redacted = redact_sensitive_text(raw)
        self.assertNotIn("ya29.a0AfH6SMFakeAccessToken12345", redacted)
        self.assertNotIn("1//0gFakeRefreshToken12345", redacted)
        self.assertNotIn("supersecret", redacted)

        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus

        # Legacy global token storage must fail closed
        with self.assertRaises(ProviderUnavailableError):
            save_encrypted_tokens({"token": "ya29.a0AfH6SMFakeAccessToken12345"})

        channel = YouTubeChannelConnection.objects.create(
            owner=self.operator,
            channel_id="UC_P94_REDACT",
            channel_title="Midnight Echo Test Channel",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        from cryptography.fernet import Fernet
        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
            REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True,
        ):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_file))
            mgr.store_channel_tokens(
                channel,
                access_token="ya29.a0AfH6SMFakeAccessToken12345",
                refresh_token="1//0gFakeRefreshToken12345",
                scopes=YOUTUBE_OAUTH_SCOPES,
                expires_at=datetime.now(dt_timezone.utc) + timedelta(hours=1),
            )
            self.client.force_authenticate(user=self.operator)
            with override_settings(YOUTUBE_OAUTH_CLIENT_SECRETS_FILE=str(self.secrets_file)):
                res = self.client.get("/api/v1/youtube/readiness/")
                self.assertEqual(res.status_code, status.HTTP_200_OK)
                data = res.json()
                self.assertEqual(data["oauth_status"], "DISCONNECTED")
                body_text = str(data)
                self.assertNotIn("ya29.", body_text)
                self.assertNotIn("1//0g", body_text)

                ch_res = self.client.get("/api/v1/youtube/channels/")
                self.assertEqual(ch_res.status_code, status.HTTP_200_OK)
                ch_text = str(ch_res.json())
                self.assertNotIn("ya29.", ch_text)
                self.assertNotIn("1//0g", ch_text)

                # SystemSettingViewSet must not expose encrypted tokens or pending OAuth state
                settings_res = self.client.get("/api/v1/system-settings/")
                self.assertEqual(settings_res.status_code, status.HTTP_200_OK)
                settings_text = str(settings_res.json())
                self.assertNotIn("youtube_oauth_credentials_encrypted", settings_text)
                self.assertNotIn("youtube_oauth_pending_state", settings_text)

    def test_token_expiry_detection_and_refresh_failure(self):
        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus

        past = datetime.now(dt_timezone.utc) - timedelta(hours=2)
        channel = YouTubeChannelConnection.objects.create(
            owner=self.operator,
            channel_id="UC_P94_EXP",
            channel_title="Expired Channel",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        from cryptography.fernet import Fernet
        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
            REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True,
        ):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_file))
            mgr.store_channel_tokens(
                channel,
                access_token="ya29.expired",
                refresh_token="",
                scopes=YOUTUBE_OAUTH_SCOPES,
                expires_at=past,
            )
            self.assertEqual(mgr.get_readiness_status(channel_conn=channel)["oauth_status"], "EXPIRED")
            with self.assertRaises(ProviderUnavailableError):
                mgr.get_channel_credentials(channel, acting_user=self.operator)

            # With refresh_token, refresh failure raises redacted ProviderError
            mgr.store_channel_tokens(
                channel,
                access_token="ya29.expired",
                refresh_token="1//0gRefreshSecretToken999",
                scopes=YOUTUBE_OAUTH_SCOPES,
                expires_at=past,
            )
            with patch(
                "ai_providers.youtube_oauth.Credentials.refresh",
                side_effect=RuntimeError("refresh failed for 1//0gRefreshSecretToken999"),
            ):
                with self.assertRaises(ProviderError) as ctx:
                    mgr.get_channel_credentials(channel, acting_user=self.operator)
                self.assertNotIn("1//0gRefreshSecretToken999", str(ctx.exception))

    def test_youtube_endpoints_enforce_operator_rbac(self):
        for method, url in (
            ("get", "/api/v1/youtube/readiness/"),
            ("get", "/api/v1/youtube/connection-status/"),
            ("post", "/api/v1/youtube/connect/"),
            ("post", "/api/v1/youtube/disconnect/"),
        ):
            self.client.force_authenticate(user=None)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_401_UNAUTHORIZED)
            self.client.force_authenticate(user=self.regular_user)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_403_FORBIDDEN)


class Phase94PublishingReadinessAndUploadTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="pub_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="pub_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.tmp = Path(self.tmpdir.name)

        self.video_path = self.tmp / "master.mp4"
        self.video_path.write_bytes(b"FAKE_MP4_BYTES")
        self.thumb_path = self.tmp / "thumb.png"
        Image.new("RGB", (1280, 720), color=(20, 20, 40)).save(self.thumb_path)

        self.project = ProductionProject.objects.create(
            title="YT Ready Track", language="English", owner=self.regular_user
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="CHORUS\nEcho", is_approved=True
        )
        self.music = MusicGeneration.objects.create(
            project=self.project, lyrics_version=self.lyrics, version_number=1, genre="Ambient", is_approved=True
        )
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.music)
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            music_generation=self.music,
            output_file_path=str(self.video_path),
            is_approved=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            file_path=str(self.thumb_path),
            validation_passed=True,
            is_approved=True,
        )
        self.seo = SEOData.objects.create(
            project=self.project,
            youtube_title="Midnight Echo - Official Audio",
            description="A relaxing ambient track for late-night focus and study sessions.",
            tags=["ambient", "lofi", "study"],
            validation_passed=True,
            is_approved=True,
        )
        self.job = PublishingJob.objects.create(
            project=self.project,
            video_generation=self.vg,
            thumbnail=self.thumb,
            seo_data=self.seo,
            visibility="private",
            is_approved=False,
            idempotency_key=f"pub-{self.project.production_id}-1",
        )

    def test_validation_catches_invalid_video_thumbnail_and_metadata(self):
        ok_res = validate_publishing_readiness(self.job)
        self.assertTrue(ok_res["ready"])

        # Invalid video format + missing file
        bad_vid = self.tmp / "bad.txt"
        bad_vid.write_text("not video", encoding="utf-8")
        self.vg.output_file_path = str(bad_vid)
        self.vg.save(update_fields=["output_file_path"])
        res_vid = validate_publishing_readiness(self.job)
        self.assertFalse(res_vid["ready"])
        self.assertTrue(any("Unsupported video format" in e for e in res_vid["errors"]))

        # Restore video, test invalid thumbnail dimensions (< 640x360)
        self.vg.output_file_path = str(self.video_path)
        self.vg.save(update_fields=["output_file_path"])
        small_thumb = self.tmp / "small.png"
        Image.new("RGB", (320, 180)).save(small_thumb)
        self.thumb.file_path = str(small_thumb)
        self.thumb.save(update_fields=["file_path"])
        res_thumb = validate_publishing_readiness(self.job)
        self.assertFalse(res_thumb["ready"])
        self.assertTrue(any("dimensions" in e for e in res_thumb["errors"]))

        # Restore thumbnail, test invalid metadata (title, category) & past schedule
        self.thumb.file_path = str(self.thumb_path)
        self.thumb.save(update_fields=["file_path"])
        self.seo.youtube_title = "x" * 105
        self.seo.category = "UnknownInvalidCategory"
        self.seo.save(update_fields=["youtube_title", "category"])
        self.job.scheduled_for = timezone.now() - timedelta(minutes=5)
        self.job.save(update_fields=["scheduled_for"])
        res_meta = validate_publishing_readiness(self.job)
        self.assertFalse(res_meta["ready"])
        self.assertTrue(any("title" in e.lower() for e in res_meta["errors"]))
        self.assertTrue(any("category" in e.lower() for e in res_meta["errors"]))
        self.assertTrue(any("future" in e.lower() for e in res_meta["errors"]))

    def test_project_owner_non_operator_blocked_from_publishing_endpoints(self):
        # Even though regular_user owns self.project, operator-only publishing actions are 403
        for method, url in (
            ("get", f"/api/v1/publishing-jobs/{self.job.pk}/readiness/"),
            ("post", f"/api/v1/publishing-jobs/{self.job.pk}/prepare/"),
            ("post", f"/api/v1/publishing-jobs/{self.job.pk}/retry/"),
            ("post", f"/api/v1/projects/{self.project.pk}/approve-publishing/"),
            ("post", f"/api/v1/projects/{self.project.pk}/publish/"),
        ):
            self.client.force_authenticate(user=None)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_401_UNAUTHORIZED)
            self.client.force_authenticate(user=self.regular_user)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_403_FORBIDDEN)

    def test_upload_preparation_and_no_automatic_publishing(self):
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(
            self.client.post(f"/api/v1/publishing-jobs/{self.job.pk}/prepare/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.force_authenticate(user=self.operator)
        prep_res = self.client.post(f"/api/v1/publishing-jobs/{self.job.pk}/prepare/")
        self.assertEqual(prep_res.status_code, status.HTTP_200_OK)
        self.assertTrue(prep_res.json()["prepared"])
        self.job.refresh_from_db()
        # Preparation must never auto-approve or auto-publish
        self.assertFalse(self.job.is_approved)
        self.assertEqual(self.job.provider_metadata["upload_preparation"]["status"], "prepared")

        # PublishingAgent refuses to upload without explicit approval
        agent_res = PublishingAgent(publisher=MagicMock()).execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": self.job.pk})
        )
        self.assertFalse(agent_res.success)
        self.assertIn("explicitly approved", agent_res.error_message)

    def test_interrupted_upload_retry_recovery_and_idempotency(self):
        self.job.is_approved = True
        self.job.save(update_fields=["is_approved"])

        # First attempt fails cleanly after capturing resumable URI and records structured error + audit
        def _fail_after_uri(*args, **kwargs):
            cb = kwargs.get("resumable_uri_callback")
            if cb:
                cb("https://www.googleapis.com/upload/youtube/v3/videos?upload_id=resumable_123")
            raise ProviderUnavailableError("Network dropped mid-upload")

        mock_pub = MagicMock()
        mock_pub.upload_video.side_effect = _fail_after_uri
        agent = PublishingAgent(publisher=mock_pub)

        res_fail = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": self.job.pk})
        )
        self.assertFalse(res_fail.success)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, ExecutionStatus.FAILED)
        self.assertEqual(self.job.upload_attempts, 1)
        self.assertEqual(
            self.job.resumable_upload_uri,
            "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=resumable_123",
        )
        self.assertTrue(self.job.provider_metadata["last_error"]["retryable"])
        self.assertEqual(self.job.provider_metadata["last_error"]["error_code"], "YOUTUBE_UNAVAILABLE")

        # Retry succeeds, records YouTubeVideo, clears resumable_upload_uri, and logs resumed_from_uri=True
        mock_pub.upload_video.side_effect = None
        mock_pub.upload_video.return_value = {
            "youtube_video_id": "yt_abc123",
            "youtube_url": "https://www.youtube.com/watch?v=yt_abc123",
            "status": {"uploadStatus": "uploaded"},
        }
        res_ok = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": self.job.pk})
        )
        self.assertTrue(res_ok.success)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, ExecutionStatus.COMPLETED)
        self.assertEqual(self.job.upload_attempts, 2)
        self.assertEqual(self.job.resumable_upload_uri, "")
        audit_events = self.job.provider_metadata["upload_audit"]
        self.assertEqual(audit_events[-1]["event"], "upload_completed")
        self.assertTrue(audit_events[-1]["resumed_from_uri"])

        # Re-running again is idempotent and does NOT call upload_video a third time
        res_idem = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": self.job.pk})
        )
        self.assertTrue(res_idem.success)
        self.assertTrue(res_idem.output_payload.get("idempotent_replay"))
        self.assertEqual(mock_pub.upload_video.call_count, 2)
