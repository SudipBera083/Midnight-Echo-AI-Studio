from pathlib import Path
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from agents.base import AgentContext
from agents.phase4 import (
    SongAnalysisAgent,
    VideoCreativeDirectorAgent,
    VideoDirectorAgent,
    VideoProductionAgent,
)
from agents.video_assembly import VideoAssemblyAgent, VideoValidationAgent
from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.veo_provider import VeoVideoProvider
from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
)
from studio.storage import get_project_artifact_path
from studio.tasks import generate_storyboard_task


class VeoProviderTests(TestCase):
    def test_veo_disabled_raises_unavailable(self):
        provider = VeoVideoProvider(enabled=False)
        with self.assertRaises(ProviderUnavailableError):
            provider.generate_scene({"prompt": "Neon rain"}, "media/test_scene.mp4")

    def test_veo_vertex_missing_project_raises_unavailable(self):
        provider = VeoVideoProvider(enabled=True, auth_mode="vertex_ai", project_id="")
        with self.assertRaises(ProviderUnavailableError):
            provider.generate_scene({"prompt": "Neon rain"}, "media/test_scene.mp4")

    @patch("ai_providers.veo_provider.genai.Client")
    def test_veo_async_polling_and_video_persistence(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client

        vid_obj = MagicMock(mime_type="video/mp4", video_bytes=b"FAKE_MP4_STREAM_DATA")
        op_pending = MagicMock(name="op_1", done=False)
        op_done = MagicMock(name="op_1", done=True, error=None, response=MagicMock(generated_videos=[MagicMock(video=vid_obj)]))
        mock_client.models.generate_videos.return_value = op_pending
        mock_client.operations.get.return_value = op_done

        provider = VeoVideoProvider(
            enabled=True,
            model="veo-3.1-fast-generate-001",
            auth_mode="api_key",
            api_key="test-veo-key",
            poll_interval=0,
        )
        dest = Path("media/test_veo_unit/scene.mp4")
        if dest.exists():
            dest.unlink()
        try:
            res = provider.generate_scene(
                {"prompt": "Rainy neon alley", "aspect_ratio": "16:9", "duration_seconds": 8},
                str(dest),
            )
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["mime_type"], "video/mp4")
            self.assertTrue(dest.exists())
            mock_client.operations.get.assert_called_once()
        finally:
            if dest.exists():
                dest.unlink()
            if dest.parent.exists():
                dest.parent.rmdir()

    @patch("ai_providers.veo_provider.genai.Client")
    def test_veo_quota_and_safety_error_handling(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        provider = VeoVideoProvider(enabled=True, auth_mode="api_key", api_key="k", max_retries=0)

        err_429 = Exception("Quota exceeded")
        err_429.code = 429
        mock_client.models.generate_videos.side_effect = err_429
        with self.assertRaises(ProviderQuotaError):
            provider.generate_scene({"prompt": "Test"}, "media/q.mp4")

        mock_client.models.generate_videos.side_effect = Exception("Safety policy blocked")
        with self.assertRaises(ProviderError):
            provider.generate_scene({"prompt": "Test"}, "media/s.mp4")


class StoryboardAndSceneGenerationTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Midnight Echoes",
            language="Hindi",
            target_genre="Indie",
            current_state=PipelineState.VIDEO_STORYBOARD,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="Hindi",
            content="INTRO\nRaat\n\nCHORUS\nGoonj",
            structured_sections={"INTRO": "Raat", "CHORUS": "Goonj"},
            is_approved=True,
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=90.0, passed=True)
        self.music = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            genre="Indie",
            duration_seconds=20.0,
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        AudioValidation.objects.create(music_generation=self.music, overall_score=95.0, passed=True)

    def test_video_requires_approved_music(self):
        self.music.is_approved = False
        self.music.save()
        res = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.VIDEO_STORYBOARD)
        )
        self.assertFalse(res.success)

    @override_settings(GEMINI_API_KEY="", IMAGE_GEN_ENABLED=False)
    def test_storyboard_covers_full_audio_duration_and_reports_unconfigured_images(self):
        res = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.VIDEO_STORYBOARD)
        )
        self.assertTrue(res.success)
        sb = VideoStoryboard.objects.get(pk=res.output_payload["storyboard_id"])
        scenes = list(sb.scenes.order_by("scene_number"))
        self.assertEqual(len(scenes), 3)  # 8s + 8s + 4s = 20s
        self.assertEqual(scenes[0].start_time_seconds, 0.0)
        self.assertEqual(scenes[-1].end_time_seconds, 20.0)
        self.assertEqual(sb.reference_assets[0]["status"], "disabled")

    @override_settings(GEMINI_API_KEY="", IMAGE_GEN_ENABLED=False)
    def test_scene_level_regeneration_preserves_completed_scenes(self):
        sb_res = VideoDirectorAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.VIDEO_STORYBOARD)
        )
        sb = VideoStoryboard.objects.get(pk=sb_res.output_payload["storyboard_id"])
        scenes = list(sb.scenes.order_by("scene_number"))

        mock_veo = MagicMock()
        mock_veo.model = "veo-3.1-fast-generate-001"

        def fake_gen_scene(spec, dest):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"MP4_BYTES")
            return {"file_path": dest, "request_id": "op_ok", "model": "veo-3.1-fast-generate-001"}

        mock_veo.generate_scene.side_effect = [
            {"file_path": "media/s1.mp4", "request_id": "op1", "model": "veo-3.1-fast-generate-001"},
            ProviderError("Transient scene 2 failure"),
            {"file_path": "media/s3.mp4", "request_id": "op3", "model": "veo-3.1-fast-generate-001"},
        ]
        # Ensure s1 & s3 exist
        Path("media/s1.mp4").parent.mkdir(parents=True, exist_ok=True)
        Path("media/s1.mp4").write_bytes(b"S1")
        Path("media/s3.mp4").write_bytes(b"S3")

        agent = VideoProductionAgent(veo_provider=mock_veo)
        res = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.VIDEO_GENERATION, input_payload={"storyboard_id": sb.pk})
        )
        self.assertFalse(res.success)
        scenes[0].refresh_from_db()
        scenes[1].refresh_from_db()
        scenes[2].refresh_from_db()
        self.assertEqual(scenes[0].status, ExecutionStatus.COMPLETED)
        self.assertEqual(scenes[1].status, ExecutionStatus.FAILED)
        self.assertEqual(scenes[2].status, ExecutionStatus.COMPLETED)

        # Retry ONLY scene 2
        mock_veo.generate_scene.side_effect = fake_gen_scene
        res_retry = agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.VIDEO_GENERATION,
                input_payload={"storyboard_id": sb.pk, "scene_id": scenes[1].pk},
            )
        )
        self.assertTrue(res_retry.success)
        self.assertEqual(mock_veo.generate_scene.call_count, 4)  # 3 initial + 1 retry only


class VideoAssemblyValidationAndAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p4_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(
            title="Dawn Horizon",
            language="English",
            current_state=PipelineState.VIDEO_VALIDATION,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="CHORUS\nDawn", is_approved=True
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=90.0, passed=True)
        self.music = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            genre="Ambient",
            duration_seconds=8.0,
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        AudioValidation.objects.create(music_generation=self.music, overall_score=95.0, passed=True)
        self.sb = VideoStoryboard.objects.create(
            project=self.project, music_generation=self.music, total_duration_seconds=8.0
        )
        self.scene = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=8.0,
            visual_description="Sunrise",
            video_prompt="Sunrise over ocean",
            status=ExecutionStatus.COMPLETED,
        )

    @patch("agents.video_assembly.shutil.which", return_value=None)
    def test_assembly_without_ffmpeg_fails_explicitly_without_fake_video(self, _mock_which):
        scene_file = Path("media/test_scene_no_ffmpeg.mp4")
        scene_file.parent.mkdir(parents=True, exist_ok=True)
        scene_file.write_bytes(b"SCENE_BYTES")
        audio_file = Path("media/test_audio_no_ffmpeg.wav")
        audio_file.write_bytes(b"AUDIO_BYTES")
        self.scene.scene_file_path = str(scene_file)
        self.scene.save()
        self.music.audio_file_path = str(audio_file)
        self.music.save()

        res = VideoAssemblyAgent().execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.VIDEO_ASSEMBLY, input_payload={"storyboard_id": self.sb.pk})
        )
        self.assertFalse(res.success)
        self.assertIn("ffmpeg", res.error_message.lower())

    @patch("agents.video_assembly.probe_video_file")
    def test_video_validation_and_approval_gate(self, mock_probe):
        vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            music_generation=self.music,
            version_number=1,
            status=ExecutionStatus.COMPLETED,
        )
        out_path = get_project_artifact_path("final_videos", self.project.production_id, "master_v1.mp4")
        out_path.write_bytes(b"MOCK_VALID_MP4")
        vg.output_file_path = str(out_path)
        vg.save()

        # Cannot approve before validation
        r_block = self.client.post(f"/api/v1/video-generations/{vg.pk}/approve/")
        self.assertEqual(r_block.status_code, 400)

        mock_probe.return_value = {
            "codec": "h264",
            "container": "mov,mp4",
            "resolution": "1920x1080",
            "width": 1920,
            "height": 1080,
            "frame_rate": 30.0,
            "duration_seconds": 8.0,
            "audio_present": True,
            "black_frames_detected": False,
            "frozen_frames_detected": False,
        }
        val_resp = self.client.post(f"/api/v1/video-generations/{vg.pk}/validate/")
        self.assertEqual(val_resp.status_code, 200)
        self.assertTrue(val_resp.data["output"]["passed"])

        app_resp = self.client.post(f"/api/v1/video-generations/{vg.pk}/approve/")
        self.assertEqual(app_resp.status_code, 200)
        self.project.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.THUMBNAIL_GENERATION)

        # Protected stream endpoint works
        stream_resp = self.client.get(f"/api/v1/video-generations/{vg.pk}/stream/")
        self.assertEqual(stream_resp.status_code, 200)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, GEMINI_API_KEY="", IMAGE_GEN_ENABLED=False)
    def test_celery_generate_storyboard_task_eager(self):
        res = generate_storyboard_task.delay(self.project.pk).get()
        self.assertTrue(res["success"])
