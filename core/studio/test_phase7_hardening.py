from unittest.mock import MagicMock
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from agents.base import AgentResult
from studio.models import (
    AgentExecution,
    AudioValidation,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ResearchReport,
    VideoScene,
    VideoStoryboard,
)
from studio.orchestrator import FailureCategory, ProductionOrchestrator
from studio.state_machine import check_prerequisite_gate
from studio.storage import get_project_artifact_path


class VideoAssemblyGateHardeningTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(title="Gate Test", language="English")
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="CHORUS\nHi", is_approved=True
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=90.0, passed=True)
        self.audio_path = get_project_artifact_path("audio", self.project.production_id, "track.wav")
        self.audio_path.write_bytes(b"RIFF_AUDIO")
        self.music = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            genre="Indie",
            audio_file_path=str(self.audio_path),
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        AudioValidation.objects.create(music_generation=self.music, overall_score=92.0, passed=True)
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.music)

    def test_incomplete_storyboard_no_scenes_blocked(self):
        ok, reason = check_prerequisite_gate(self.project, PipelineState.VIDEO_ASSEMBLY)
        self.assertFalse(ok)
        self.assertIn("no scenes", reason.lower())

    def test_failed_scene_blocks_assembly(self):
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=8.0,
            visual_description="S1",
            video_prompt="P1",
            status=ExecutionStatus.FAILED,
        )
        ok, reason = check_prerequisite_gate(self.project, PipelineState.VIDEO_ASSEMBLY)
        self.assertFalse(ok)
        self.assertIn("incomplete", reason.lower())

    def test_missing_scene_output_file_blocks_assembly(self):
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=8.0,
            visual_description="S1",
            video_prompt="P1",
            scene_file_path="nonexistent_scene.mp4",
            status=ExecutionStatus.COMPLETED,
        )
        ok, reason = check_prerequisite_gate(self.project, PipelineState.VIDEO_ASSEMBLY)
        self.assertFalse(ok)
        self.assertIn("missing", reason.lower())

    def test_missing_approved_audio_blocks_assembly(self):
        scene_file = get_project_artifact_path("video_scenes", self.project.production_id, "s1.mp4")
        scene_file.write_bytes(b"MP4")
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=8.0,
            visual_description="S1",
            video_prompt="P1",
            scene_file_path=str(scene_file),
            status=ExecutionStatus.COMPLETED,
        )
        self.music.is_approved = False
        self.music.save()
        ok, _ = check_prerequisite_gate(self.project, PipelineState.VIDEO_ASSEMBLY)
        self.assertFalse(ok)


class FailureClassificationConcurrencyAndAPISecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p7h_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(title="Hardening Test", language="English")

    def test_terminal_failure_and_retry_exhaustion(self):
        mock_agent = MagicMock()
        mock_agent.execute_with_tracking.return_value = AgentResult(
            success=False, error_message="Corrupt audio header detected"
        )
        orch = ProductionOrchestrator(agent_overrides={"research": mock_agent}, max_retries=2)
        res = orch.execute_stage(self.project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res.failure_category, FailureCategory.TERMINAL)
        self.assertFalse(res.retryable)

        # Retry exhaustion after 2 failed AgentExecution records
        for _ in range(2):
            AgentExecution.objects.create(
                project=self.project,
                agent_name="YouTubeResearchAgent",
                stage=PipelineState.IDEA_RESEARCH,
                status=ExecutionStatus.FAILED,
            )
        self.project.refresh_from_db()
        res_exhausted = orch.retry(self.project)
        self.assertEqual(res_exhausted.failure_category, FailureCategory.TERMINAL)
        self.assertIn("exhausted", res_exhausted.error.lower())

    def test_direct_api_prerequisite_bypass_blocked(self):
        for ep in (
            f"/api/v1/projects/{self.project.pk}/generate-music/",
            f"/api/v1/projects/{self.project.pk}/generate-storyboard/",
            f"/api/v1/projects/{self.project.pk}/generate-scenes/",
            f"/api/v1/projects/{self.project.pk}/assemble-video/",
            f"/api/v1/projects/{self.project.pk}/generate-thumbnails/",
            f"/api/v1/projects/{self.project.pk}/generate-seo/",
            f"/api/v1/projects/{self.project.pk}/publish/",
        ):
            resp = self.client.post(ep, {}, format="json")
            self.assertEqual(resp.status_code, 400, f"Endpoint {ep} did not block missing prerequisites")

    def test_concurrent_stage_lock_expired_lock_and_asset_reuse(self):
        lock_key = f"midnight_echo:orchestrator:project:{self.project.pk}:stage:{PipelineState.IDEA_RESEARCH}"
        cache.set(lock_key, "other-worker", timeout=60)
        orch = ProductionOrchestrator()
        res_locked = orch.execute_stage(self.project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res_locked.status, "skipped")

        # Simulate expired/released lock + completed asset reuse
        cache.delete(lock_key)
        ResearchReport.objects.create(project=self.project, status="completed", summary="Cached")
        res_reused = orch.execute_stage(self.project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res_reused.status, ExecutionStatus.COMPLETED)
        self.assertTrue(res_reused.output_artifact.get("reused"))
        self.assertIsNone(cache.get(lock_key))
