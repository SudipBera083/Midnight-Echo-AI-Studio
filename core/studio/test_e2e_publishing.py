import tempfile
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from agents.base import AgentContext
from agents.publishing import PublishingAgent
from ai_providers.youtube_oauth import (
    YouTubeOAuthManager,
    delete_encrypted_tokens,
    load_encrypted_tokens,
    save_encrypted_tokens,
)
from studio.models import (
    ExecutionStatus,
    PipelineState,
    ProductionProject,
    PublishingJob,
    SEOData,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    VideoValidation,
    YouTubeVideo,
)


class YouTubePublishingSafetyE2ETests(TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.media_root = Path(self.tmpdir.name)
        self.video_path = self.media_root / "final.mp4"
        self.thumb_path = self.media_root / "thumb.png"
        self.video_path.write_bytes(b"FAKE_MP4_STREAM")
        self.thumb_path.write_bytes(b"FAKE_PNG_BYTES")

        self.project = ProductionProject.objects.create(
            title="Publishing Safety Track",
            language="English",
            target_genre="Synthwave",
            manual_final_approval_required=True,
            final_approved=False,
        )
        sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self._make_music(),
            is_approved=True,
        )
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=sb,
            output_file_path=str(self.video_path),
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        VideoValidation.objects.create(video_generation=self.vg, file_integrity_ok=True, passed=True)
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            prompt="Neon",
            file_path=str(self.thumb_path),
            status=ExecutionStatus.COMPLETED,
            validation_passed=True,
            is_selected=True,
        )
        self.seo = SEOData.objects.create(
            project=self.project,
            youtube_title="Publishing Safety Track",
            description="Description",
            tags=["synthwave"],
            validation_passed=True,
            is_approved=True,
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_music(self):
        from studio.models import LyricsVersion, MusicGeneration

        lv = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", model_used="t", content="Lyrics", is_approved=True
        )
        return MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=lv,
            version_number=1,
            provider_name="lyria",
            model_used="lyria",
            genre="Synthwave",
            bpm=96,
            vocal_style="Warm",
            instruments=["synth"],
            mood="Dreamy",
            generation_prompt="P",
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )

    def test_oauth_token_encryption_and_scope_validation(self):
        from django.contrib.auth.models import User
        from django.test import override_settings
        from ai_providers.base import ProviderUnavailableError
        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus

        token_payload = {
            "token": "ya29.secret-token",
            "refresh_token": "1//refresh-secret",
            "scopes": ["https://www.googleapis.com/auth/youtube.upload"],
        }
        # Legacy global SystemSetting token storage must fail closed
        with self.assertRaises(ProviderUnavailableError):
            save_encrypted_tokens(token_payload)

        owner = User.objects.create_user(username="e2e_yt_owner", password="pw")
        channel = YouTubeChannelConnection.objects.create(
            owner=owner,
            channel_id="UC_E2E_SEC",
            channel_title="E2E Test Channel",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        from cryptography.fernet import Fernet
        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
            REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True,
        ):
            mgr = YouTubeOAuthManager()
            mgr.store_channel_tokens(
                channel,
                access_token="ya29.secret-token",
                refresh_token="1//refresh-secret",
                scopes=["https://www.googleapis.com/auth/youtube.upload"],
            )
            channel.refresh_from_db()
            self.assertNotIn("ya29.secret-token", channel.encrypted_access_token)
            self.assertNotIn("1//refresh-secret", channel.encrypted_refresh_token)
            loaded = mgr.load_channel_tokens(channel, acting_user=owner)
            self.assertEqual(loaded["access_token"], "ya29.secret-token")
            self.assertEqual(loaded["refresh_token"], "1//refresh-secret")
            self.assertFalse(mgr.get_connection_status(channel_conn=channel)["analytics_authorized"])

    def test_unapproved_publishing_blocked_and_duplicate_upload_prevented(self):
        job = PublishingJob.objects.create(
            project=self.project,
            video_generation=self.vg,
            thumbnail=self.thumb,
            seo_data=self.seo,
            visibility="private",
            is_approved=False,
            idempotency_key="pub-safe-1",
        )
        res = PublishingAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": job.pk})
        )
        self.assertFalse(res.success)
        self.assertEqual(YouTubeVideo.objects.filter(project=self.project).count(), 0)

        # Even if job is marked COMPLETED with youtube_video, re-running does not create duplicate YouTubeVideo
        yt = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="yt-dup-1",
            title="Publishing Safety Track",
            visibility="private",
        )
        job.youtube_video = yt
        job.is_approved = True
        job.approved_at = timezone.now()
        job.status = ExecutionStatus.COMPLETED
        job.save()
        self.project.final_approved = True
        self.project.save(update_fields=["final_approved"])

        res2 = PublishingAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.YOUTUBE_UPLOAD, input_payload={"publishing_job_id": job.pk})
        )
        self.assertTrue(res2.success)
        self.assertEqual(YouTubeVideo.objects.filter(project=self.project).count(), 1)
