import tempfile
from pathlib import Path

from django.db import connection
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    AgentExecution,
    AudioValidation,
    DailyAnalyticsRecord,
    ExecutionStatus,
    HealthStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ProviderHealthCheck,
    PublishingJob,
    SEOData,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
    VideoValidation,
    YouTubeVideo,
)


class CommandCenterAPITests(APITestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_user(username="p76_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)

    def test_empty_database_returns_zero_counts_and_null_analytics(self):
        summary_res = self.client.get("/api/v1/command-center/summary/")
        self.assertEqual(summary_res.status_code, status.HTTP_200_OK)
        data = summary_res.json()

        exec_data = data["executive"]
        self.assertEqual(exec_data["total_projects"], 0)
        self.assertEqual(exec_data["active_projects"], 0)
        self.assertEqual(exec_data["completed_projects"], 0)
        self.assertEqual(exec_data["failed_projects"], 0)
        self.assertEqual(exec_data["waiting_for_user_projects"], 0)
        self.assertEqual(exec_data["published_videos"], 0)
        self.assertEqual(exec_data["songs_generated"], 0)
        self.assertEqual(exec_data["videos_generated"], 0)
        self.assertEqual(exec_data["thumbnails_generated"], 0)

        # Unavailable analytics must be null (never fabricated 0)
        metrics = data["analytics"]["metrics"]
        self.assertIsNone(metrics["views"])
        self.assertIsNone(metrics["watch_time_minutes"])
        self.assertIsNone(metrics["subscribers_gained"])
        self.assertIsNone(metrics["likes"])
        self.assertIsNone(metrics["comments"])
        self.assertIsNone(data["analytics"]["last_successful_sync_at"])

        projects_res = self.client.get("/api/v1/command-center/projects/")
        self.assertEqual(projects_res.status_code, status.HTTP_200_OK)
        self.assertEqual(projects_res.json()["total"], 0)
        self.assertEqual(projects_res.json()["results"], [])

        approvals_res = self.client.get("/api/v1/command-center/approvals/")
        self.assertEqual(approvals_res.status_code, status.HTTP_200_OK)
        self.assertEqual(approvals_res.json()["total_pending"], 0)

        assets_res = self.client.get("/api/v1/command-center/assets/")
        self.assertEqual(assets_res.status_code, status.HTTP_200_OK)
        self.assertEqual(assets_res.json()["assets"], [])

        activity_res = self.client.get("/api/v1/command-center/activity/")
        self.assertEqual(activity_res.status_code, status.HTTP_200_OK)
        self.assertEqual(activity_res.json()["activity"], [])

    def test_populated_command_center_metrics_approvals_assets_and_health(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            media_root = Path(tmpdir)
            audio_rel = "audio/1/track.wav"
            audio_abs = media_root / audio_rel
            audio_abs.parent.mkdir(parents=True, exist_ok=True)
            audio_abs.write_bytes(b"RIFF....WAVEfmt ")

            with override_settings(MEDIA_ROOT=str(media_root)):
                p1 = ProductionProject.objects.create(
                    title="Neon Monsoon",
                    language="English",
                    target_genre="Synthwave",
                    current_state=PipelineState.WAITING_FOR_USER,
                    previous_state=PipelineState.LYRICS_VALIDATION,
                )
                p2 = ProductionProject.objects.create(
                    title="Midnight Echoes",
                    language="Hindi",
                    target_genre="Lo-Fi",
                    current_state=PipelineState.PUBLISHED,
                )

                idea1 = SongIdea.objects.create(
                    project=p1,
                    song_title="Neon Monsoon",
                    language="English",
                    genre="Synthwave",
                    emotional_theme="Nostalgia",
                    target_audience="Night drivers",
                    storyline="Rain on neon streets",
                    mood="Dreamy",
                    musical_direction="Analog pads",
                    opportunity_score=91,
                    rank=1,
                    is_selected=True,
                )
                lyrics1 = LyricsVersion.objects.create(
                    project=p1,
                    song_idea=idea1,
                    version_number=1,
                    language="English",
                    model_used="qwen3:8b",
                    content="Neon rain",
                    is_approved=False,
                )
                music1 = MusicGeneration.objects.create(
                    project=p1,
                    lyrics_version=lyrics1,
                    version_number=1,
                    provider_name="lyria",
                    model_used="lyria-3-pro-preview",
                    genre="Synthwave",
                    bpm=96,
                    vocal_style="Warm",
                    instruments=["synth"],
                    mood="Dreamy",
                    generation_prompt="Prompt",
                    status="COMPLETED",
                    audio_file_path=str(audio_abs),
                )
                AudioValidation.objects.create(
                    music_generation=music1,
                    file_integrity_ok=True,
                    duration_seconds=180.0,
                    overall_score=95,
                    passed=True,
                )
                storyboard = VideoStoryboard.objects.create(
                    project=p1,
                    music_generation=music1,
                    visual_style="Cyberpunk rain",
                    is_approved=False,
                )
                VideoScene.objects.create(
                    storyboard=storyboard,
                    scene_number=1,
                    start_time_seconds=0,
                    end_time_seconds=10,
                    visual_description="Neon street",
                    video_prompt="Neon street",
                    status="COMPLETED",
                )
                video1 = VideoGeneration.objects.create(
                    project=p1,
                    storyboard=storyboard,
                    music_generation=music1,
                    output_file_path=str(media_root / "missing_video.mp4"),
                    status="COMPLETED",
                )
                VideoValidation.objects.create(
                    video_generation=video1,
                    file_integrity_ok=True,
                    overall_score=92,
                    passed=True,
                )
                thumb1 = Thumbnail.objects.create(
                    project=p1,
                    prompt="Neon thumbnail",
                    file_path=str(media_root / "missing_thumb.png"),
                    status="COMPLETED",
                    validation_passed=True,
                    is_selected=False,
                )
                seo1 = SEOData.objects.create(
                    project=p1,
                    youtube_title="Neon Monsoon Official",
                    description="Synthwave track",
                    tags=["synthwave"],
                    is_approved=False,
                )
                PublishingJob.objects.create(
                    project=p1,
                    video_generation=video1,
                    thumbnail=thumb1,
                    seo_data=seo1,
                    status="PENDING",
                    is_approved=False,
                    idempotency_key="pub-test-1",
                )
                from django.utils import timezone
                yt_vid = YouTubeVideo.objects.create(
                    project=p2,
                    youtube_video_id="yt12345",
                    title="Midnight Echoes Lo-Fi",
                    visibility="public",
                    processing_status="succeeded",
                    published_at=timezone.now(),
                )
                DailyAnalyticsRecord.objects.create(
                    youtube_video=None,
                    record_date="2026-12-01",
                    views=1500,
                    watch_time_minutes=2550.0,
                    subscribers_gained=18,
                    likes=120,
                    comments=14,
                )

                AgentExecution.objects.create(
                    project=p1,
                    agent_name="music_producer",
                    stage=PipelineState.MUSIC_GENERATION,
                    status=ExecutionStatus.FAILED,
                    error_message="Bearer sk-secret-token-12345 failed",
                )
                ProviderHealthCheck.objects.create(
                    provider_id="database",
                    provider_name="Database",
                    category="infrastructure",
                    status=HealthStatus.HEALTHY,
                    check_type="LIVE",
                )
                ProviderHealthCheck.objects.create(
                    provider_id="ollama",
                    provider_name="Ollama",
                    category="local_ai",
                    status=HealthStatus.UNAVAILABLE,
                    check_type="LIVE",
                )

                summary = self.client.get("/api/v1/command-center/summary/").json()
                self.assertEqual(summary["executive"]["total_projects"], 2)
                self.assertEqual(summary["executive"]["waiting_for_user_projects"], 1)
                self.assertEqual(summary["executive"]["completed_projects"], 1)
                self.assertEqual(summary["executive"]["published_videos"], 1)
                self.assertEqual(summary["executive"]["songs_generated"], 1)
                self.assertEqual(summary["executive"]["videos_generated"], 1)
                self.assertEqual(summary["executive"]["thumbnails_generated"], 1)

                self.assertEqual(summary["analytics"]["metrics"]["views"], 1500)
                self.assertEqual(summary["analytics"]["metrics"]["watch_time_minutes"], 2550.0)
                self.assertEqual(summary["provider_health"]["healthy"], 1)
                self.assertEqual(summary["provider_health"]["unavailable"], 1)

                # Search and filter projects
                filtered = self.client.get(
                    f"/api/v1/command-center/projects/?search=Neon&status={PipelineState.WAITING_FOR_USER}"
                ).json()
                self.assertEqual(filtered["total"], 1)
                self.assertEqual(filtered["results"][0]["title"], "Neon Monsoon")

                # Approvals
                approvals = self.client.get("/api/v1/command-center/approvals/").json()
                self.assertEqual(len(approvals["lyrics_awaiting_approval"]), 1)
                self.assertEqual(len(approvals["music_awaiting_approval"]), 1)
                self.assertEqual(len(approvals["video_awaiting_approval"]), 1)
                self.assertEqual(len(approvals["thumbnails_awaiting_selection"]), 1)
                self.assertEqual(len(approvals["seo_awaiting_approval"]), 1)
                self.assertEqual(len(approvals["publishing_awaiting_approval"]), 1)
                self.assertEqual(len(approvals["projects_waiting_for_user"]), 1)

                # Assets availability check on disk
                assets = self.client.get("/api/v1/command-center/assets/").json()["assets"]
                by_type = {a["asset_type"]: a for a in assets}
                self.assertTrue(by_type["audio"]["file_available"])
                self.assertFalse(by_type["final_video"]["file_available"])
                self.assertFalse(by_type["thumbnail"]["file_available"])

                # Activity secret redaction
                activity = self.client.get("/api/v1/command-center/activity/").json()["activity"]
                self.assertGreaterEqual(len(activity), 1)
                self.assertNotIn("sk-secret-token-12345", str(activity))

    def test_command_center_query_efficiency(self):
        for i in range(6):
            ProductionProject.objects.create(
                title=f"Project {i}",
                language="English",
                target_genre="Ambient",
            )
        with CaptureQueriesContext(connection) as ctx:
            res = self.client.get("/api/v1/command-center/projects/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.json()["total"], 6)
        self.assertLessEqual(len(ctx), 15)
