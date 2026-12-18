from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from agents.base import AgentContext
from agents.phase5 import SEOAgent, ThumbnailAgent, ThumbnailValidationAgent, validate_seo_data
from agents.publishing import PublishingAgent, convert_schedule_to_utc
from ai_providers.base import ProviderError
from ai_providers.youtube_oauth import (
    TOKEN_SETTING_KEY,
    YouTubeOAuthManager,
    YouTubePublisher,
    load_encrypted_tokens,
    save_encrypted_tokens,
)
from studio.models import (
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    PublishingJob,
    SEOData,
    SongIdea,
    SystemSetting,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeVideo,
)
from studio.storage import get_project_artifact_path
from studio.tasks import publish_youtube_task


def _create_png(path: Path, size=(1280, 720)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color=(30, 20, 60))
    # Add high-contrast stripe so contrast stddev passes
    for x in range(0, size[0] // 2):
        for y in range(0, size[1] // 2):
            im.putpixel((x, y), (220, 200, 255))
    im.save(path, format="PNG")
    return path


class ThumbnailAndSEOTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Midnight Echo", language="Hindi", target_genre="Lo-Fi"
        )
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Midnight Echo",
            language="Hindi",
            genre="Lo-Fi",
            emotional_theme="Nostalgia",
            target_audience="Night listeners",
            storyline="Rainy drive",
            mood="Calm",
            musical_direction="Piano",
            originality_assessment="Original",
            opportunity_score=90.0,
            is_selected=True,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="Hindi", content="CHORUS\nEcho", is_approved=True
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=90.0, passed=True)
        self.music = MusicGeneration.objects.create(
            project=self.project, lyrics_version=self.lyrics, version_number=1, genre="Lo-Fi", is_approved=True
        )
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.music)
        self.vg = VideoGeneration.objects.create(
            project=self.project, storyboard=self.sb, status=ExecutionStatus.COMPLETED, is_approved=True
        )

    def test_thumbnail_agent_unconfigured_returns_explicit_status(self):
        mock_img = MagicMock()
        mock_img.check_health.return_value = {"status": "disabled", "message": "Disabled"}
        res = ThumbnailAgent(image_provider=mock_img).execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.THUMBNAIL_GENERATION)
        )
        self.assertFalse(res.success)
        self.assertEqual(res.output_payload["integration_status"], "disabled")

    def test_thumbnail_generation_and_pillow_validation(self):
        mock_img = MagicMock()
        mock_img.check_health.return_value = {"status": "configured"}

        def fake_gen(prompt, dest, aspect_ratio="16:9"):
            return str(_create_png(Path(dest), size=(1280, 720)))

        mock_img.generate_image.side_effect = fake_gen
        res = ThumbnailAgent(image_provider=mock_img).execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.THUMBNAIL_GENERATION)
        )
        self.assertTrue(res.success)
        self.assertEqual(self.project.thumbnails.count(), 2)

        thumb = self.project.thumbnails.first()
        val_res = ThumbnailValidationAgent().execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.THUMBNAIL_GENERATION,
                input_payload={"thumbnail_id": thumb.pk},
            )
        )
        self.assertTrue(val_res.output_payload["passed"])

        # Undersized image fails validation
        small_path = get_project_artifact_path("thumbnails", self.project.production_id, "small.png", version=99)
        _create_png(small_path, size=(640, 360))
        bad_thumb = Thumbnail.objects.create(
            project=self.project, version_number=99, prompt="Bad", file_path=str(small_path)
        )
        bad_val = ThumbnailValidationAgent().execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.THUMBNAIL_GENERATION,
                input_payload={"thumbnail_id": bad_thumb.pk},
            )
        )
        self.assertFalse(bad_val.output_payload["passed"])

    def test_seo_generation_and_validation(self):
        mock_gemini = MagicMock()
        mock_gemini.generate_json.return_value = {
            "youtube_title": "Midnight Echo | Hindi Lo-Fi Original",
            "alternative_titles": ["Echo in the Rain", "Midnight Lo-Fi", "Raat Ki Goonj"],
            "description": "An original Midnight Echo AI Studio Hindi Lo-Fi production about late-night memories in the rain.",
            "short_description": "Hindi Lo-Fi original.",
            "hashtags": ["#MidnightEcho", "#HindiLofi", "#OriginalMusic"],
            "tags": ["hindi lofi", "midnight echo", "original hindi song", "chill beats"],
            "search_keywords": ["hindi lofi"],
            "target_audience": "Late-night listeners",
            "category": "Music",
            "language": "Hindi",
            "suggested_playlist": "Midnight Echo Originals",
            "pinned_comment": "Which verse resonated with you most?",
            "community_post": "New Hindi Lo-Fi track out now!",
            "shorts_caption": "Midnight rain vibes",
            "thumbnail_text": "MIDNIGHT ECHO",
        }
        res = SEOAgent(gemini_provider=mock_gemini).execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.SEO_GENERATION)
        )
        self.assertTrue(res.success)
        self.assertTrue(res.output_payload["validation"]["passed"])

        # Empty description fails validation
        seo = SEOData.objects.get(pk=res.output_payload["seo_id"])
        seo.description = "Too short"
        seo.save()
        bad_report = validate_seo_data(seo)
        self.assertFalse(bad_report["passed"])


class YouTubeOAuthAndPublishingTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p5_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(
            title="Starlight", language="English", current_state=PipelineState.FINAL_APPROVAL
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="CHORUS\nStars", is_approved=True
        )
        self.music = MusicGeneration.objects.create(
            project=self.project, lyrics_version=self.lyrics, version_number=1, genre="Synthwave", is_approved=True
        )
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.music)
        vid_path = get_project_artifact_path("final_videos", self.project.production_id, "master.mp4", version=1)
        vid_path.write_bytes(b"FAKE_MP4_FOR_UPLOAD_TEST")
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            output_file_path=str(vid_path),
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        thumb_path = _create_png(
            get_project_artifact_path("thumbnails", self.project.production_id, "thumb.png", version=1)
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            version_number=1,
            prompt="Cinematic",
            file_path=str(thumb_path),
            validation_passed=True,
            is_selected=True,
            is_approved=True,
        )
        self.seo = SEOData.objects.create(
            project=self.project,
            youtube_title="Starlight — Original Synthwave",
            description="Original Midnight Echo AI Studio synthwave track produced for late-night drives.",
            tags=["synthwave", "midnight echo"],
            hashtags=["#Synthwave"],
            suggested_playlist="Midnight Echo Synthwave",
            validation_passed=True,
            is_approved=True,
        )

    def test_encrypted_oauth_token_storage_and_state_validation(self):
        from django.contrib.auth.models import User
        from django.test import override_settings
        from ai_providers.base import ProviderUnavailableError
        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus

        # Legacy global SystemSetting token storage must fail closed
        with self.assertRaises(ProviderUnavailableError):
            save_encrypted_tokens(
                {"token": "ya29.secret_access_token", "refresh_token": "1//secret_refresh", "channel_title": "Midnight Echo"}
            )

        owner = User.objects.create_user(username="p5_yt_owner", password="pw")
        channel = YouTubeChannelConnection.objects.create(
            owner=owner,
            channel_id="UC_P5_SEC",
            channel_title="Midnight Echo",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        from cryptography.fernet import Fernet
        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
            REQUIRE_DEDICATED_YOUTUBE_ENCRYPTION_KEY=True,
        ):
            mgr = YouTubeOAuthManager(client_secrets_file="")
            mgr.store_channel_tokens(
                channel,
                access_token="ya29.secret_access_token",
                refresh_token="1//secret_refresh",
                scopes=["https://www.googleapis.com/auth/youtube.upload"],
            )
            channel.refresh_from_db()
            self.assertNotIn("ya29.secret_access_token", channel.encrypted_access_token)
            loaded = mgr.load_channel_tokens(channel, acting_user=owner)
            self.assertEqual(loaded["access_token"], "ya29.secret_access_token")

            status_data = mgr.get_connection_status(channel_conn=channel)
            self.assertTrue(status_data["connected"])
            self.assertNotIn("token", status_data)
            self.assertNotIn("access_token", status_data)

            # Invalid/legacy state rejected
            with self.assertRaises(ProviderError):
                mgr.exchange_code(code="abc", state="bad-state")

    def test_timezone_conversion_and_future_validation(self):
        future_local = (datetime.now(dt_timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT18:30:00")
        utc_dt = convert_schedule_to_utc(future_local, "Asia/Kolkata")
        self.assertEqual(utc_dt.tzinfo, dt_timezone.utc)

        past_local = "2020-01-01T10:00:00"
        with self.assertRaises(ValueError):
            convert_schedule_to_utc(past_local, "UTC")

    def test_publishing_approval_gate_resumable_upload_and_duplicate_prevention(self):
        # Approve publishing via REST API (defaults to private)
        app_resp = self.client.post(
            f"/api/v1/projects/{self.project.pk}/approve-publishing/",
            {},
            format="json",
        )
        self.assertEqual(app_resp.status_code, 200)
        self.assertEqual(app_resp.data["visibility"], "private")
        job = PublishingJob.objects.get(pk=app_resp.data["id"])

        # YouTubePublisher without a bound channel connection must fail closed
        from ai_providers.base import ProviderUnavailableError
        with self.assertRaises(ProviderUnavailableError):
            YouTubePublisher(channel_conn=None)._service()

        mock_publisher = MagicMock()
        mock_publisher.upload_video.return_value = {
            "youtube_video_id": "yt_vid_999",
            "youtube_url": "https://www.youtube.com/watch?v=yt_vid_999",
            "status": {"uploadStatus": "uploaded"},
        }
        agent = PublishingAgent(publisher=mock_publisher)
        res1 = agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": job.pk},
            )
        )
        self.assertTrue(res1.success)
        self.assertEqual(res1.output_payload["youtube_video_id"], "yt_vid_999")
        mock_publisher.upload_thumbnail.assert_called_once()
        mock_publisher.ensure_playlist_and_assign.assert_called_once()

        # Duplicate upload prevention
        res2 = agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.YOUTUBE_UPLOAD,
                input_payload={"publishing_job_id": job.pk},
            )
        )
        self.assertTrue(res2.output_payload.get("idempotent_replay"))
        self.assertEqual(mock_publisher.upload_video.call_count, 1)
        self.assertEqual(YouTubeVideo.objects.count(), 1)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_publish_task_blocks_unapproved_job(self):
        job = PublishingJob.objects.create(
            project=self.project,
            video_generation=self.vg,
            thumbnail=self.thumb,
            seo_data=self.seo,
            visibility="private",
            idempotency_key="unapproved-job",
            is_approved=False,
        )
        res = publish_youtube_task.delay(self.project.pk, job.pk).get()
        self.assertFalse(res["success"])
        self.assertIn("approved", res["error_message"].lower())
