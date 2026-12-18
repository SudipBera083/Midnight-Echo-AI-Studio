import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from django.test import TestCase, override_settings
from django.utils import timezone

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
from studio.monitoring import compute_reliability_metrics
from studio.orchestrator import ProductionOrchestrator
from studio.state_machine import ORDERED_PIPELINE_STAGES, get_next_stage


def _agent_fn(fn):
    agent = MagicMock()

    def _tracked(ctx):
        now = timezone.now()
        result = fn(ctx)
        AgentExecution.objects.create(
            project=ctx.project,
            agent_name=fn.__name__,
            stage=ctx.stage,
            status=ExecutionStatus.COMPLETED if result.success else ExecutionStatus.FAILED,
            started_at=now,
            completed_at=timezone.now(),
        )
        return result

    agent.execute_with_tracking.side_effect = _tracked
    return agent


class Full18StagePipelineE2ETests(TestCase):
    def test_complete_18_stage_autonomous_pipeline_with_human_approval_gates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            media_root = Path(tmpdir)
            audio_file = media_root / "audio" / "track.wav"
            scene_file = media_root / "video" / "scene1.mp4"
            final_video_file = media_root / "video" / "final.mp4"
            thumb_file = media_root / "thumb" / "thumb1.png"
            for f in (audio_file, scene_file, final_video_file, thumb_file):
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"SIMULATED_MEDIA_BYTES")

            with override_settings(MEDIA_ROOT=str(media_root)):
                project = ProductionProject.objects.create(
                    title="E2E Midnight Horizon",
                    language="English",
                    target_genre="Synthwave",
                )

                # Deterministic fake agents that persist real DB artifacts (marked simulated)
                def do_research(ctx):
                    rep = ResearchReport.objects.create(
                        project=project, status="completed", summary="Simulated research"
                    )
                    return AgentResult(success=True, output_payload={"report_id": rep.pk, "simulated": True})

                def do_ideas(ctx):
                    idea = SongIdea.objects.create(
                        project=project,
                        song_title="Midnight Horizon",
                        language="English",
                        genre="Synthwave",
                        emotional_theme="Hope",
                        target_audience="Night listeners",
                        storyline="Neon skyline",
                        mood="Dreamy",
                        musical_direction="Analog synth",
                        opportunity_score=94,
                        rank=1,
                        is_selected=True,
                    )
                    return AgentResult(success=True, output_payload={"idea_id": idea.pk, "simulated": True})

                def do_lyrics_writer(ctx):
                    lv = LyricsVersion.objects.create(
                        project=project,
                        song_idea=project.song_ideas.first(),
                        version_number=1,
                        language="English",
                        model_used="simulated-llm",
                        content="INTRO\nNeon horizon",
                        is_approved=False,
                    )
                    return AgentResult(success=True, output_payload={"lyrics_version_id": lv.pk, "simulated": True})

                def do_lyrics_critic(ctx):
                    lv = project.lyrics_versions.first()
                    LyricsValidation.objects.create(
                        lyrics_version=lv,
                        critic_model="simulated-critic",
                        overall_score=92.0,
                        passed=True,
                        feedback="Strong imagery",
                    )
                    return AgentResult(success=True, output_payload={"score": 92.0, "passed": True})

                def do_music(ctx):
                    mg = MusicGeneration.objects.create(
                        project=project,
                        lyrics_version=project.lyrics_versions.filter(is_approved=True).first(),
                        version_number=1,
                        provider_name="simulated_lyria",
                        model_used="simulated",
                        genre="Synthwave",
                        bpm=96,
                        vocal_style="Warm",
                        instruments=["synth"],
                        mood="Dreamy",
                        generation_prompt="Prompt",
                        status=ExecutionStatus.COMPLETED,
                        audio_file_path=str(audio_file),
                    )
                    return AgentResult(success=True, output_payload={"music_id": mg.pk, "simulated": True})

                def do_audio_val(ctx):
                    mg = project.music_generations.first()
                    AudioValidation.objects.create(
                        music_generation=mg,
                        file_integrity_ok=True,
                        duration_seconds=180.0,
                        overall_score=96.0,
                        passed=True,
                    )
                    return AgentResult(success=True, output_payload={"passed": True})

                def do_storyboard(ctx):
                    sb = VideoStoryboard.objects.create(
                        project=project,
                        music_generation=project.music_generations.filter(is_approved=True).first(),
                        visual_style="Cyberpunk",
                        is_approved=True,
                    )
                    VideoScene.objects.create(
                        storyboard=sb,
                        scene_number=1,
                        start_time_seconds=0,
                        end_time_seconds=10,
                        visual_description="Neon street",
                        video_prompt="Neon street",
                        status=ExecutionStatus.PENDING,
                    )
                    return AgentResult(success=True, output_payload={"storyboard_id": sb.pk})

                def do_video_scenes(ctx):
                    scene = project.storyboards.first().scenes.first()
                    scene.status = ExecutionStatus.COMPLETED
                    scene.scene_file_path = str(scene_file)
                    scene.save(update_fields=["status", "scene_file_path"])
                    return AgentResult(success=True, output_payload={"scene_id": scene.pk, "simulated": True})

                def do_assembly(ctx):
                    vg = VideoGeneration.objects.create(
                        project=project,
                        storyboard=project.storyboards.first(),
                        music_generation=project.music_generations.filter(is_approved=True).first(),
                        output_file_path=str(final_video_file),
                        status=ExecutionStatus.COMPLETED,
                    )
                    return AgentResult(success=True, output_payload={"video_id": vg.pk, "simulated": True})

                def do_video_val(ctx):
                    vg = project.video_generations.first()
                    VideoValidation.objects.create(
                        video_generation=vg,
                        file_integrity_ok=True,
                        overall_score=95.0,
                        passed=True,
                    )
                    return AgentResult(success=True, output_payload={"passed": True})

                def do_thumbnail(ctx):
                    th = Thumbnail.objects.create(
                        project=project,
                        prompt="Neon horizon",
                        file_path=str(thumb_file),
                        status=ExecutionStatus.COMPLETED,
                        validation_passed=True,
                        is_selected=True,
                        is_approved=True,
                    )
                    return AgentResult(success=True, output_payload={"created_thumbnail_ids": [th.pk]})

                def do_thumb_val(ctx):
                    return AgentResult(success=True, output_payload={"passed": True})

                def do_seo(ctx):
                    seo = SEOData.objects.create(
                        project=project,
                        youtube_title="Midnight Horizon (Synthwave)",
                        description="Simulated SEO",
                        tags=["synthwave"],
                        validation_passed=True,
                        is_approved=True,
                    )
                    return AgentResult(success=True, output_payload={"seo_id": seo.pk})

                def do_publishing(ctx):
                    yt = YouTubeVideo.objects.create(
                        project=project,
                        youtube_video_id="sim-yt-001",
                        title="Midnight Horizon (Synthwave)",
                        visibility="private",
                        processing_status="succeeded",
                        published_at=timezone.now(),
                    )
                    job = project.publishing_jobs.first()
                    job.youtube_video = yt
                    job.status = ExecutionStatus.COMPLETED
                    job.save(update_fields=["youtube_video", "status"])
                    return AgentResult(success=True, output_payload={"youtube_video_id": yt.youtube_video_id, "simulated": True})

                def do_analytics(ctx):
                    return AgentResult(success=True, output_payload={"insights_generated": 1, "simulated": True})

                orch = ProductionOrchestrator(
                    agent_overrides={
                        "research": _agent_fn(do_research),
                        "creative_director": _agent_fn(do_ideas),
                        "lyrics_writer": _agent_fn(do_lyrics_writer),
                        "lyrics_critic": _agent_fn(do_lyrics_critic),
                        "music_production": _agent_fn(do_music),
                        "audio_validation": _agent_fn(do_audio_val),
                        "video_director": _agent_fn(do_storyboard),
                        "video_production": _agent_fn(do_video_scenes),
                        "video_assembly": _agent_fn(do_assembly),
                        "video_validation": _agent_fn(do_video_val),
                        "thumbnail": _agent_fn(do_thumbnail),
                        "thumbnail_validation": _agent_fn(do_thumb_val),
                        "seo": _agent_fn(do_seo),
                        "publishing": _agent_fn(do_publishing),
                        "analytics": _agent_fn(do_analytics),
                    }
                )

                self.assertEqual(len(ORDERED_PIPELINE_STAGES), 18)

                # Walk 1 -> 5: IDEA_RESEARCH through LYRICS_VALIDATION
                for expected_stage in ORDERED_PIPELINE_STAGES[:4]:
                    project.refresh_from_db()
                    self.assertEqual(project.current_state, expected_stage)
                    res = orch.advance_pipeline(project)
                    self.assertEqual(res.status, ExecutionStatus.COMPLETED)

                project.refresh_from_db()
                self.assertEqual(project.current_state, ORDERED_PIPELINE_STAGES[4])
                res = orch.advance_pipeline(project)
                self.assertEqual(res.status, PipelineState.WAITING_FOR_USER)

                # Gate after LYRICS_VALIDATION -> MUSIC_GENERATION blocks until lyrics approved
                project.refresh_from_db()
                self.assertEqual(project.current_state, PipelineState.WAITING_FOR_USER)

                # Human approves lyrics -> transition to MUSIC_GENERATION
                lv = project.lyrics_versions.first()
                lv.is_approved = True
                lv.save(update_fields=["is_approved"])
                project.current_state = PipelineState.MUSIC_GENERATION
                project.save(update_fields=["current_state"])

                # 6 -> 7: MUSIC_GENERATION -> AUDIO_VALIDATION -> gate
                project.refresh_from_db()
                self.assertEqual(project.current_state, ORDERED_PIPELINE_STAGES[5])
                res = orch.advance_pipeline(project)
                self.assertEqual(res.status, ExecutionStatus.COMPLETED)

                project.refresh_from_db()
                self.assertEqual(project.current_state, ORDERED_PIPELINE_STAGES[6])
                res = orch.advance_pipeline(project)
                self.assertEqual(res.status, PipelineState.WAITING_FOR_USER)

                project.refresh_from_db()
                self.assertEqual(project.current_state, PipelineState.WAITING_FOR_USER)

                # Human approves music -> VIDEO_STORYBOARD
                mg = project.music_generations.first()
                mg.is_approved = True
                mg.save(update_fields=["is_approved"])
                project.current_state = PipelineState.VIDEO_STORYBOARD
                project.save(update_fields=["current_state"])

                # 8 -> 11: VIDEO_STORYBOARD -> VIDEO_GENERATION -> VIDEO_ASSEMBLY -> VIDEO_VALIDATION -> gate
                for expected_stage in ORDERED_PIPELINE_STAGES[7:10]:
                    project.refresh_from_db()
                    self.assertEqual(project.current_state, expected_stage)
                    res = orch.advance_pipeline(project)
                    self.assertEqual(res.status, ExecutionStatus.COMPLETED)

                project.refresh_from_db()
                self.assertEqual(project.current_state, ORDERED_PIPELINE_STAGES[10])
                res = orch.advance_pipeline(project)
                self.assertEqual(res.status, PipelineState.WAITING_FOR_USER)

                project.refresh_from_db()
                self.assertEqual(project.current_state, PipelineState.WAITING_FOR_USER)

                # Human approves video -> THUMBNAIL_GENERATION
                vg = project.video_generations.first()
                vg.is_approved = True
                vg.save(update_fields=["is_approved"])
                project.current_state = PipelineState.THUMBNAIL_GENERATION
                project.save(update_fields=["current_state"])

                # 12 -> 14: THUMBNAIL_GENERATION -> SEO_GENERATION -> FINAL_APPROVAL -> gate
                for expected_stage in ORDERED_PIPELINE_STAGES[11:13]:
                    project.refresh_from_db()
                    self.assertEqual(project.current_state, expected_stage)
                    res = orch.advance_pipeline(project)
                    self.assertEqual(res.status, ExecutionStatus.COMPLETED)

                project.refresh_from_db()
                self.assertEqual(project.current_state, ORDERED_PIPELINE_STAGES[13])
                res = orch.advance_pipeline(project)
                self.assertEqual(res.status, PipelineState.WAITING_FOR_USER)

                project.refresh_from_db()
                self.assertEqual(project.current_state, PipelineState.WAITING_FOR_USER)

                # Human grants final approval & creates approved PublishingJob -> YOUTUBE_UPLOAD
                PublishingJob.objects.create(
                    project=project,
                    video_generation=vg,
                    thumbnail=project.thumbnails.first(),
                    seo_data=project.seo_entries.first(),
                    visibility="private",
                    is_approved=True,
                    approved_by="ops_admin",
                    approved_at=timezone.now(),
                    idempotency_key="e2e-pub-1",
                )
                project.final_approved = True
                project.final_approved_at = timezone.now()
                project.current_state = PipelineState.YOUTUBE_UPLOAD
                project.save(update_fields=["final_approved", "final_approved_at", "current_state"])

                # 15 -> 18: YOUTUBE_UPLOAD -> YOUTUBE_SCHEDULING -> PUBLISHED -> ANALYTICS_MONITORING
                for expected_stage in ORDERED_PIPELINE_STAGES[14:]:
                    project.refresh_from_db()
                    self.assertEqual(project.current_state, expected_stage)
                    res = orch.advance_pipeline(project)
                    self.assertEqual(res.status, ExecutionStatus.COMPLETED)

                project.refresh_from_db()
                self.assertEqual(project.current_state, PipelineState.ANALYTICS_MONITORING)
                self.assertIsNone(get_next_stage(project.current_state))

                # Verify execution logs & reliability metrics
                self.assertGreaterEqual(AgentExecution.objects.filter(project=project).count(), 14)
                rel = compute_reliability_metrics()
                self.assertEqual(rel["failed_executions"], 0)
                self.assertEqual(rel["success_rate_percent"], 100.0)
