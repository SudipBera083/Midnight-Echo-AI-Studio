from unittest.mock import MagicMock
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from agents.base import AgentResult
from studio.models import (
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    PublishingJob,
    ResearchReport,
    SEOData,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
    YouTubeVideo,
)
from studio.orchestrator import ProductionOrchestrator
from studio.storage import get_project_artifact_path
from studio.tasks import orchestrate_project_stage_task


def _make_mock_agent(success: bool = True, output: dict | None = None, error: str = ""):
    agent = MagicMock()
    agent.execute_with_tracking.return_value = AgentResult(
        success=success,
        output_payload=output or {},
        error_message=error,
    )
    return agent


class OrchestratorProgressionAndGatesTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Phase 7 Symphony", language="English", target_genre="Ambient"
        )

    def test_stage_result_contract_and_idempotent_artifact_reuse(self):
        rep = ResearchReport.objects.create(project=self.project, status="completed", summary="Done")
        mock_research = _make_mock_agent(True, {"report_id": rep.pk})
        orch = ProductionOrchestrator(agent_overrides={"research": mock_research})

        res = orch.advance_pipeline(self.project)
        payload = res.to_dict()
        for key in (
            "status",
            "production_project_id",
            "stage",
            "execution_id",
            "output_artifact",
            "error",
            "started_at",
            "completed_at",
        ):
            self.assertIn(key, payload)
        self.assertEqual(res.status, ExecutionStatus.COMPLETED)
        self.assertTrue(res.output_artifact.get("reused"))
        mock_research.execute_with_tracking.assert_not_called()
        self.project.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.IDEA_GENERATION)

    def test_approval_gates_block_downstream_execution(self):
        # IDEA_VALIDATION requires selected SongIdea
        self.project.current_state = PipelineState.IDEA_VALIDATION
        self.project.save()
        orch = ProductionOrchestrator()
        res = orch.advance_pipeline(self.project)
        self.assertEqual(res.status, PipelineState.WAITING_FOR_USER)
        self.assertTrue(res.user_action_required)

        # MUSIC_GENERATION requires approved LyricsVersion >= 85
        self.project.current_state = PipelineState.MUSIC_GENERATION
        self.project.save()
        res_music = orch.execute_stage(self.project, stage=PipelineState.MUSIC_GENERATION)
        self.assertEqual(res_music.status, PipelineState.WAITING_FOR_USER)

        # YOUTUBE_UPLOAD requires approved video, thumbnail, seo, publishing job
        self.project.current_state = PipelineState.YOUTUBE_UPLOAD
        self.project.save()
        res_pub = orch.execute_stage(self.project, stage=PipelineState.YOUTUBE_UPLOAD)
        self.assertEqual(res_pub.status, PipelineState.WAITING_FOR_USER)

    def test_pause_resume_retry_cancel_and_duplicate_upload_prevention(self):
        orch = ProductionOrchestrator()
        paused = orch.pause(self.project)
        self.assertEqual(paused.current_state, PipelineState.PAUSED)
        res_paused = orch.execute_stage(paused)
        self.assertEqual(res_paused.status, PipelineState.PAUSED)

        resumed = orch.resume(paused)
        self.assertEqual(resumed.current_state, PipelineState.IDEA_RESEARCH)

        # Duplicate upload prevention when YouTubeVideo already confirmed
        lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="CHORUS\nTest", is_approved=True
        )
        LyricsValidation.objects.create(lyrics_version=lyrics, overall_score=90.0, passed=True)
        music = MusicGeneration.objects.create(
            project=self.project, lyrics_version=lyrics, version_number=1, genre="Ambient", is_approved=True
        )
        sb = VideoStoryboard.objects.create(project=self.project, music_generation=music)
        vg = VideoGeneration.objects.create(
            project=self.project, storyboard=sb, status=ExecutionStatus.COMPLETED, is_approved=True
        )
        VideoValidation.objects.create(video_generation=vg, passed=True, overall_score=95.0)
        thumb = Thumbnail.objects.create(
            project=self.project, version_number=1, prompt="P", validation_passed=True, is_selected=True
        )
        seo = SEOData.objects.create(
            project=self.project, youtube_title="Title", description="D" * 60, tags=["t"], validation_passed=True, is_approved=True
        )
        yt_vid = YouTubeVideo.objects.create(
            project=self.project, youtube_video_id="yt_confirmed_1", title="Title"
        )
        PublishingJob.objects.create(
            project=self.project,
            video_generation=vg,
            thumbnail=thumb,
            seo_data=seo,
            youtube_video=yt_vid,
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
            idempotency_key="dup-key-1",
        )
        self.project.final_approved = True
        self.project.current_state = PipelineState.YOUTUBE_UPLOAD
        self.project.save()

        mock_pub = _make_mock_agent(True, {"youtube_video_id": "new_should_not_run"})
        orch_pub = ProductionOrchestrator(agent_overrides={"publishing": mock_pub})
        res_dup = orch_pub.execute_stage(self.project, stage=PipelineState.YOUTUBE_UPLOAD)
        self.assertEqual(res_dup.status, ExecutionStatus.COMPLETED)
        self.assertTrue(res_dup.output_artifact.get("reused"))
        mock_pub.execute_with_tracking.assert_not_called()

        cancelled = orch.cancel(self.project)
        res_can = orch.execute_stage(cancelled)
        self.assertEqual(res_can.status, PipelineState.CANCELLED)


class OrchestratorFailureRecoveryTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(title="Recovery Test", language="English")
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Recovery",
            language="English",
            genre="Indie",
            emotional_theme="Hope",
            target_audience="All",
            storyline="Story",
            mood="Calm",
            musical_direction="Piano",
            originality_assessment="Original",
            opportunity_score=88.0,
            is_selected=True,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, song_idea=self.idea, version_number=1, language="English", content="CHORUS\nRise", is_approved=True
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=91.0, passed=True)
        self.music = MusicGeneration.objects.create(
            project=self.project, lyrics_version=self.lyrics, version_number=1, genre="Indie", status=ExecutionStatus.COMPLETED, is_approved=True
        )
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.music)
        self.vg = VideoGeneration.objects.create(
            project=self.project, storyboard=self.sb, status=ExecutionStatus.COMPLETED, is_approved=True
        )

    def test_all_10_failure_recovery_scenarios(self):
        # 1. Gemini quota exceeded -> WAITING_FOR_USER, preserves prior artifacts
        self.project.current_state = PipelineState.IDEA_GENERATION
        self.project.save()
        r1 = ProductionOrchestrator(
            agent_overrides={"creative_director": _make_mock_agent(False, error="Gemini quota exhausted (429)")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r1.status, PipelineState.WAITING_FOR_USER)
        self.assertTrue(r1.user_action_required)

        # 2. Ollama unavailable -> retryable
        self.project.current_state = PipelineState.LYRICS_GENERATION
        self.project.save()
        r2 = ProductionOrchestrator(
            agent_overrides={"lyrics_writer": _make_mock_agent(False, error="Connection refused to Ollama")}
        ).execute_stage(self.project, force=True)
        self.assertTrue(r2.retryable)

        # 3. Lyria generation failure (disabled/unconfigured) -> WAITING_FOR_USER, lyrics preserved
        self.project.current_state = PipelineState.MUSIC_GENERATION
        self.project.save()
        r3 = ProductionOrchestrator(
            agent_overrides={"music_production": _make_mock_agent(False, error="LYRIA_ENABLED=false")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r3.status, PipelineState.WAITING_FOR_USER)
        self.assertTrue(self.project.lyrics_versions.filter(is_approved=True).exists())

        # 4. Audio validation failure
        self.project.current_state = PipelineState.AUDIO_VALIDATION
        self.project.save()
        r4 = ProductionOrchestrator(
            agent_overrides={"audio_validation": _make_mock_agent(False, error="Corrupt audio header")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r4.status, PipelineState.FAILED)

        # Create audio + scene files before r5 so VIDEO_GENERATION & VIDEO_ASSEMBLY gates pass
        audio_p = get_project_artifact_path("audio", self.project.production_id, "approved.wav")
        audio_p.write_bytes(b"WAV")
        self.music.audio_file_path = str(audio_p)
        self.music.save()
        scene_p = get_project_artifact_path("video_scenes", self.project.production_id, "sc1.mp4")
        scene_p.write_bytes(b"MP4")
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=8.0,
            visual_description="Scene",
            video_prompt="Prompt",
            scene_file_path=str(scene_p),
            status=ExecutionStatus.COMPLETED,
        )

        # 5. Veo generation timeout -> retryable FAILED, safe retry() succeeds
        self.project.current_state = PipelineState.VIDEO_GENERATION
        self.project.save()
        r5 = ProductionOrchestrator(
            agent_overrides={"video_production": _make_mock_agent(False, error="Veo operation timed out")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r5.status, PipelineState.FAILED)
        self.assertTrue(r5.retryable)
        self.project.refresh_from_db()
        r5_retry = ProductionOrchestrator(
            agent_overrides={"video_production": _make_mock_agent(True, {"completed_scene_ids": [1]})}
        ).retry(self.project)
        self.assertEqual(r5_retry.status, ExecutionStatus.COMPLETED)

        # 6. FFmpeg assembly failure (with valid scene + audio files so gate passes)
        self.project.current_state = PipelineState.VIDEO_ASSEMBLY
        self.project.save()
        r6 = ProductionOrchestrator(
            agent_overrides={"video_assembly": _make_mock_agent(False, error="ffmpeg binary not found")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r6.status, PipelineState.FAILED)

        # 7. Thumbnail generation unavailable
        self.project.current_state = PipelineState.THUMBNAIL_GENERATION
        self.project.save()
        r7 = ProductionOrchestrator(
            agent_overrides={"thumbnail": _make_mock_agent(False, error="ImageProvider is disabled")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r7.status, PipelineState.WAITING_FOR_USER)

        # 8 & 9. YouTube OAuth expired & upload interrupted
        VideoValidation.objects.create(video_generation=self.vg, passed=True, overall_score=90.0)
        thumb = Thumbnail.objects.create(
            project=self.project, version_number=1, prompt="P", validation_passed=True, is_selected=True
        )
        seo = SEOData.objects.create(
            project=self.project, youtube_title="Title", description="D" * 60, tags=["t"], validation_passed=True, is_approved=True
        )
        PublishingJob.objects.create(
            project=self.project,
            video_generation=self.vg,
            thumbnail=thumb,
            seo_data=seo,
            is_approved=True,
            idempotency_key="rec-pub-1",
        )
        self.project.final_approved = True
        self.project.current_state = PipelineState.YOUTUBE_UPLOAD
        self.project.save()

        r8 = ProductionOrchestrator(
            agent_overrides={"publishing": _make_mock_agent(False, error="YouTube OAuth token expired / unauthorized")}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r8.status, PipelineState.WAITING_FOR_USER)

        self.project.current_state = PipelineState.YOUTUBE_UPLOAD
        self.project.save()
        r9 = ProductionOrchestrator(
            agent_overrides={"publishing": _make_mock_agent(False, error="Connection reset during upload")}
        ).execute_stage(self.project, force=True)
        self.assertTrue(r9.retryable)

        # 10. Analytics API permission denied
        self.project.current_state = PipelineState.ANALYTICS_MONITORING
        self.project.save()
        mock_analytics_provider = MagicMock()
        mock_analytics_provider.get_channel_daily_report.return_value = {
            "integration_status": "permission_required",
            "error": "Missing yt-analytics.readonly permission",
        }
        r10 = ProductionOrchestrator(
            agent_overrides={"analytics_provider": mock_analytics_provider}
        ).execute_stage(self.project, force=True)
        self.assertEqual(r10.status, PipelineState.WAITING_FOR_USER)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_orchestrate_task_and_api_endpoint(self):
        ResearchReport.objects.create(project=self.project, status="completed", summary="Done")
        task_res = orchestrate_project_stage_task.delay(self.project.pk, advance=True).get()
        self.assertEqual(task_res["status"], ExecutionStatus.COMPLETED)
        self.project.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.IDEA_GENERATION)

        client = APIClient()
        op = get_user_model().objects.create_user(username="p7_op", password="pw", is_staff=True)
        client.force_authenticate(user=op)
        resp = client.post(
            f"/api/v1/projects/{self.project.pk}/orchestrate/",
            {"advance": False, "stage": PipelineState.IDEA_RESEARCH},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], ExecutionStatus.COMPLETED)
