import io
import math
import struct
import tempfile
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from agents.base import AgentResult
from agents.phase3 import AudioValidationAgent, build_ffmpeg_audio_normalize_cmd
from agents.publishing import PublishingAgent, prepare_publishing_upload, validate_publishing_readiness
from agents.video_assembly import build_ffmpeg_mux_cmd, build_ffmpeg_normalize_cmd
from ai_providers.base import ProviderUnavailableError
from ai_providers.registry import record_provider_usage, select_provider
from studio.models import (
    AgentExecution,
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ProviderConfiguration,
    PublishingJob,
    ResearchReport,
    SEOData,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    VideoValidation,
    YouTubeVideo,
)
from studio.orchestrator import FailureCategory, ProductionOrchestrator
from studio.tasks import recover_interrupted_executions, run_project_pipeline_task


def _write_test_wav(path: Path, duration_sec: float = 1.0, sample_rate: int = 44100) -> None:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(12000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))


class Phase95E2EPipelineTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="p95_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="p95_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.tmp = Path(self.tmpdir.name)

    def test_complete_pipeline_orchestration_with_human_approval_gates_and_no_auto_publish(self):
        project = ProductionProject.objects.create(
            title="Midnight Echo E2E",
            language="English",
            target_genre="Ambient Lo-Fi",
            creative_brief="Late night calm ambient synth track",
            owner=self.regular_user,
        )

        # Prepare mocked stage agents that create valid DB artifacts without any external API calls
        def _mk_agent(fn):
            m = MagicMock()
            m.execute_with_tracking.side_effect = fn
            return m

        wav_path = self.tmp / "master.wav"
        _write_test_wav(wav_path, duration_sec=1.0)
        mp4_path = self.tmp / "final.mp4"
        mp4_path.write_bytes(b"FAKE_MP4_DATA")
        thumb_path = self.tmp / "thumb.png"
        Image.new("RGB", (1280, 720), color=(15, 25, 45)).save(thumb_path)

        def _research(ctx):
            rep = ResearchReport.objects.create(project=project, summary="ambient lofi trends", status="completed")
            return AgentResult(success=True, output_payload={"report_id": rep.pk})

        def _ideas(ctx):
            idea = SongIdea.objects.create(
                project=project,
                song_title="Midnight Echoes",
                language="English",
                genre="Ambient Lo-Fi",
                emotional_theme="Calm nostalgia",
                target_audience="Study listeners",
                storyline="Dreamy synth",
                mood="Calm",
                musical_direction="Warm pads",
                originality_assessment="Original",
                is_selected=False,
            )
            return AgentResult(success=True, output_payload={"song_idea_ids": [idea.pk]})

        def _lyrics(ctx):
            lv = LyricsVersion.objects.create(
                project=project, version_number=1, language="English", content="VERSE\nMidnight echo", is_approved=False
            )
            return AgentResult(success=True, output_payload={"lyrics_version_id": lv.pk})

        def _lyrics_val(ctx):
            lv = project.lyrics_versions.first()
            from studio.models import LyricsValidation

            LyricsValidation.objects.create(lyrics_version=lv, passed=True, overall_score=92.0)
            return AgentResult(success=True, output_payload={"passed": True, "score": 92.0}, validation_score=92.0)

        def _music(ctx):
            lv = project.lyrics_versions.filter(is_approved=True).first()
            mg = MusicGeneration.objects.create(
                project=project,
                lyrics_version=lv,
                version_number=1,
                genre="Ambient Lo-Fi",
                audio_file_path=str(wav_path),
                status=ExecutionStatus.COMPLETED,
                is_approved=False,
            )
            return AgentResult(success=True, output_payload={"music_generation_id": mg.pk})

        def _storyboard(ctx):
            mg = project.music_generations.filter(is_approved=True).first()
            sb = VideoStoryboard.objects.create(project=project, music_generation=mg, is_approved=True)
            from studio.models import VideoScene

            scene_file = self.tmp / "scene1.mp4"
            scene_file.write_bytes(b"FAKE_SCENE")
            VideoScene.objects.create(
                storyboard=sb,
                scene_number=1,
                start_time_seconds=0.0,
                end_time_seconds=5.0,
                video_prompt="Night skyline",
                scene_file_path=str(scene_file),
                status=ExecutionStatus.COMPLETED,
            )
            return AgentResult(success=True, output_payload={"storyboard_id": sb.pk})

        def _video_gen(ctx):
            return AgentResult(success=True, output_payload={"scenes_completed": 1})

        def _video_asm(ctx):
            sb = project.storyboards.first()
            vg = VideoGeneration.objects.create(
                project=project,
                storyboard=sb,
                music_generation=sb.music_generation,
                output_file_path=str(mp4_path),
                status=ExecutionStatus.COMPLETED,
                is_approved=False,
            )
            return AgentResult(success=True, output_payload={"video_generation_id": vg.pk})

        def _video_val(ctx):
            vg = project.video_generations.first()
            VideoValidation.objects.create(video_generation=vg, file_integrity_ok=True, passed=True)
            return AgentResult(success=True, output_payload={"passed": True})

        def _thumb(ctx):
            th = Thumbnail.objects.create(
                project=project,
                file_path=str(thumb_path),
                status=ExecutionStatus.COMPLETED,
                validation_passed=True,
                is_selected=True,
            )
            return AgentResult(success=True, output_payload={"created_thumbnail_ids": [th.pk]})

        def _thumb_val(ctx):
            return AgentResult(success=True, output_payload={"passed": True})

        def _seo(ctx):
            seo = SEOData.objects.create(
                project=project,
                youtube_title="Midnight Echo - Ambient Lo-Fi",
                description="Late night ambient music for deep focus.",
                tags=["ambient", "lofi"],
                category="Music",
                validation_passed=True,
                is_approved=True,
            )
            return AgentResult(success=True, output_payload={"seo_id": seo.pk})

        mock_pub = MagicMock()
        mock_pub.upload_video.return_value = {
            "youtube_video_id": "yt_mock_95",
            "youtube_url": "https://www.youtube.com/watch?v=yt_mock_95",
            "status": {"uploadStatus": "uploaded"},
        }

        orch = ProductionOrchestrator(
            agent_overrides={
                "research": _mk_agent(_research),
                "creative_director": _mk_agent(_ideas),
                "lyrics_writer": _mk_agent(_lyrics),
                "lyrics_critic": _mk_agent(_lyrics_val),
                "music_production": _mk_agent(_music),
                "audio_validation": AudioValidationAgent(),
                "video_director": _mk_agent(_storyboard),
                "video_production": _mk_agent(_video_gen),
                "video_assembly": _mk_agent(_video_asm),
                "video_validation": _mk_agent(_video_val),
                "thumbnail": _mk_agent(_thumb),
                "thumbnail_validation": _mk_agent(_thumb_val),
                "seo": _mk_agent(_seo),
                "publishing": PublishingAgent(publisher=mock_pub),
            }
        )

        # 1. Run until Idea Validation gate (no SongIdea selected yet)
        run1 = orch.run_until_gate(project)
        self.assertEqual(run1["current_state"], PipelineState.WAITING_FOR_USER)
        self.assertEqual(project.song_ideas.count(), 1)
        self.assertEqual(project.lyrics_versions.count(), 0)

        # Human selects SongIdea & resumes
        idea = project.song_ideas.first()
        idea.is_selected = True
        idea.save(update_fields=["is_selected"])
        orch.resume(project)

        # 2. Run until Music Generation gate (Lyrics generated & validated, but NOT approved)
        run2 = orch.run_until_gate(project)
        self.assertEqual(run2["current_state"], PipelineState.WAITING_FOR_USER)
        self.assertFalse(project.lyrics_versions.first().is_approved)
        self.assertEqual(project.music_generations.count(), 0)

        # Human approves lyrics & resumes
        lv = project.lyrics_versions.first()
        lv.is_approved = True
        lv.save(update_fields=["is_approved"])
        orch.resume(project)

        # 3. Run until Video Storyboard gate (Music generated & validated via real WAV analyzer, NOT approved)
        run3 = orch.run_until_gate(project)
        self.assertEqual(run3["current_state"], PipelineState.WAITING_FOR_USER)
        self.assertTrue(AudioValidation.objects.filter(music_generation__project=project, passed=True).exists())
        self.assertFalse(project.music_generations.first().is_approved)

        # Human approves music & resumes
        mg = project.music_generations.first()
        mg.is_approved = True
        mg.save(update_fields=["is_approved"])
        orch.resume(project)

        # 4. Run until Thumbnail gate (Video assembled & validated, NOT approved)
        run4 = orch.run_until_gate(project)
        self.assertEqual(run4["current_state"], PipelineState.WAITING_FOR_USER)
        self.assertFalse(project.video_generations.first().is_approved)

        # Human approves final video & resumes
        vg = project.video_generations.first()
        vg.is_approved = True
        vg.save(update_fields=["is_approved"])
        orch.resume(project)

        # 5. Run until Final Approval gate (Thumbnail + SEO ready, NO PublishingJob approved -> NO auto-publish)
        run5 = orch.run_until_gate(project)
        self.assertEqual(run5["current_state"], PipelineState.WAITING_FOR_USER)
        self.assertEqual(YouTubeVideo.objects.filter(project=project).count(), 0)
        self.assertEqual(mock_pub.upload_video.call_count, 0)

        # 6. Validate readiness + prepare upload (still does NOT auto-approve or auto-publish)
        job = PublishingJob.objects.create(
            project=project,
            video_generation=vg,
            thumbnail=project.thumbnails.first(),
            seo_data=project.seo_entries.first(),
            visibility="private",
            is_approved=False,
            idempotency_key=f"p95-{project.pk}",
        )
        readiness = validate_publishing_readiness(job)
        self.assertTrue(readiness["ready"])
        prep = prepare_publishing_upload(job, actor=self.operator.username)
        self.assertTrue(prep["prepared"])
        job.refresh_from_db()
        self.assertFalse(job.is_approved)

        # 7. Explicit human approval -> YouTube upload completes
        job.is_approved = True
        job.save(update_fields=["is_approved"])
        project.final_approved = True
        project.save(update_fields=["final_approved"])
        orch.resume(project)
        res_upload = orch.execute_stage(project, stage=PipelineState.YOUTUBE_UPLOAD, payload={"publishing_job_id": job.pk})
        self.assertEqual(res_upload.status, ExecutionStatus.COMPLETED)
        self.assertEqual(YouTubeVideo.objects.filter(project=project).count(), 1)

        # Verify rich per-stage status tracking
        status_report = orch.get_pipeline_status(project)
        self.assertEqual(len(status_report["stages"]), 18)
        yt_stage = next(s for s in status_report["stages"] if s["stage"] == PipelineState.YOUTUBE_UPLOAD)
        self.assertEqual(yt_stage["status"], ExecutionStatus.COMPLETED)
        self.assertEqual(yt_stage["progress"], 100)
        self.assertGreaterEqual(yt_stage["attempt_count"], 1)
        self.assertTrue(yt_stage["started_at"])
        self.assertTrue(yt_stage["completed_at"])
        self.assertTrue(len(yt_stage["audit_history"]) >= 1)

    def test_stage_failure_retry_idempotency_and_worker_restart_recovery(self):
        project = ProductionProject.objects.create(title="Recovery Track", language="English")

        # 1. Retryable failure -> FAILED -> retry -> COMPLETED
        fail_agent = MagicMock()
        fail_agent.execute_with_tracking.return_value = AgentResult(
            success=False, error_message="Connection timeout from upstream"
        )
        orch_fail = ProductionOrchestrator(agent_overrides={"research": fail_agent}, max_retries=3)
        res_fail = orch_fail.execute_stage(project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res_fail.status, PipelineState.FAILED)
        self.assertEqual(res_fail.failure_category, FailureCategory.RETRYABLE)
        self.assertTrue(res_fail.retryable)

        AgentExecution.objects.create(
            project=project,
            agent_name="YouTubeResearchAgent",
            stage=PipelineState.IDEA_RESEARCH,
            status=ExecutionStatus.FAILED,
            error_message="Connection timeout from upstream",
        )

        def _ok_research(ctx):
            rep = ResearchReport.objects.create(project=project, summary="ambient", status="completed")
            return AgentResult(success=True, output_payload={"report_id": rep.pk})

        ok_agent = MagicMock()
        ok_agent.execute_with_tracking.side_effect = _ok_research
        orch_ok = ProductionOrchestrator(agent_overrides={"research": ok_agent}, max_retries=3)
        res_retry = orch_ok.retry(project)
        self.assertEqual(res_retry.status, ExecutionStatus.COMPLETED)

        # 2. Idempotency: re-running IDEA_RESEARCH reuses existing completed ResearchReport without calling agent again
        res_idem = orch_ok.execute_stage(project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res_idem.status, ExecutionStatus.COMPLETED)
        self.assertTrue(res_idem.output_artifact.get("reused"))
        self.assertEqual(ok_agent.execute_with_tracking.call_count, 1)

        # 3. Worker restart recovery: orphaned RUNNING execution is marked FAILED & project can safely resume
        orphaned = AgentExecution.objects.create(
            project=project,
            agent_name="CreativeDirectorAgent",
            stage=PipelineState.IDEA_GENERATION,
            status=ExecutionStatus.RUNNING,
        )
        project.current_state = PipelineState.IDEA_GENERATION
        project.save(update_fields=["current_state"])

        rec = recover_interrupted_executions(project=project)
        self.assertEqual(rec["count"], 1)
        orphaned.refresh_from_db()
        project.refresh_from_db()
        self.assertEqual(orphaned.status, ExecutionStatus.FAILED)
        self.assertEqual(project.current_state, PipelineState.FAILED)
        self.assertEqual(project.previous_state, PipelineState.IDEA_GENERATION)

        # 4. Duplicate Celery lock protection
        lock_key = f"midnight_echo:lock:pipeline:project:{project.pk}"
        cache.set(lock_key, "active_worker", timeout=60)
        locked_res = run_project_pipeline_task.apply(args=[project.pk]).get()
        self.assertEqual(locked_res["status"], "skipped")
        cache.delete(lock_key)

    def test_provider_selection_blocks_paid_providers_and_records_usage(self):
        with override_settings(
            OLLAMA_BASE_URL="http://localhost:11434",
            GEMINI_API_KEY="AIzaFakeKey12345678901234567890",
            LYRIA_ENABLED=False,
            VEO_ENABLED=False,
            IMAGE_GEN_ENABLED=False,
        ):
            with patch("ai_providers.ollama_provider.OllamaProvider.check_health", return_value={"status": "online", "model_available": True}):
                chosen = select_provider("llm", allow_paid=False)
                self.assertEqual(chosen["provider_id"], "ollama")
                self.assertTrue(chosen["zero_cost_only"])

            with self.assertRaises(ProviderUnavailableError):
                select_provider("music", allow_paid=False)

        record_provider_usage("ollama", tokens_used=250, estimated_cost_usd=0.0)
        cfg = ProviderConfiguration.objects.get(name="ollama")
        self.assertGreaterEqual(cfg.usage_today, 250)
        self.assertEqual(float(cfg.estimated_cost_usd), 0.0)

    def test_ffmpeg_command_builders_and_command_center_rbac(self):
        norm_audio = build_ffmpeg_audio_normalize_cmd("ffmpeg", "/in.wav", "/out.wav")
        self.assertIn("loudnorm=I=-14.0:TP=-1.5:LRA=11.0", norm_audio)

        norm_vid = build_ffmpeg_normalize_cmd("ffmpeg", "/scene.mp4", "/norm.mp4", width=1920, height=1080)
        self.assertIn("libx264", norm_vid)

        mux_vid = build_ffmpeg_mux_cmd("ffmpeg", "/concat.txt", "/audio.wav", "/final.mp4")
        self.assertIn("-shortest", mux_vid)

        project = ProductionProject.objects.create(title="CC RBAC Project", owner=self.regular_user)
        for url in (
            "/api/v1/command-center/summary/",
            f"/api/v1/command-center/projects/{project.pk}/pipeline-status/",
        ):
            self.client.force_authenticate(user=None)
            self.assertEqual(self.client.get(url).status_code, status.HTTP_401_UNAUTHORIZED)
            self.client.force_authenticate(user=self.regular_user)
            self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN)
            self.client.force_authenticate(user=self.operator)
            res = self.client.get(url)
            self.assertEqual(res.status_code, status.HTTP_200_OK)

        summary = self.client.get("/api/v1/command-center/summary/").json()
        self.assertIn("provider_readiness", summary)
        self.assertIn("ai_usage", summary)
        self.assertIn("youtube_readiness", summary)
        self.assertFalse(summary["provider_readiness"]["paid_execution_enabled_by_default"])
        self.assertTrue(summary["provider_readiness"]["google_ai_pro_manual_workspace"]["enabled"])
        self.assertFalse(summary["provider_readiness"]["google_ai_pro_manual_workspace"]["requires_gemini_api_key"])

    def test_gemini_creative_workspace_prompts_copy_history_and_manual_import_rbac(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from studio.gemini_workspace import GEMINI_MANUAL_SOURCE, GEMINI_PROMPT_TYPES

        project = ProductionProject.objects.create(
            title="Raat Ki Baat",
            language="Hindi",
            target_genre="Indie Lo-Fi",
            creative_brief="Soft midnight acoustic rain song in Hindi.",
            owner=self.regular_user,
        )

        # RBAC: unauthenticated 401, non-operator owner 403
        for method, url in (
            ("get", f"/api/v1/projects/{project.pk}/gemini-workspace/"),
            ("post", f"/api/v1/projects/{project.pk}/gemini-workspace/generate-prompt/"),
            ("post", f"/api/v1/projects/{project.pk}/gemini-workspace/mark-copied/"),
            ("post", f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/"),
        ):
            self.client.force_authenticate(user=None)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_401_UNAUTHORIZED)
            self.client.force_authenticate(user=self.regular_user)
            self.assertEqual(getattr(self.client, method)(url).status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)

        # Generate self-contained prompts for all 7 types with zero placeholders
        generated_ids = []
        for pt in GEMINI_PROMPT_TYPES:
            res = self.client.post(
                f"/api/v1/projects/{project.pk}/gemini-workspace/generate-prompt/",
                {"prompt_type": pt["id"], "language": "Hindi"},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_201_CREATED)
            body = res.json()
            self.assertIn("Raat Ki Baat", body["prompt_text"])
            self.assertNotIn("[INSERT", body["prompt_text"])
            self.assertNotIn("{{", body["prompt_text"])
            generated_ids.append(body["id"])

        # Copy tracking
        copy_res = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/mark-copied/",
            {"prompt_id": generated_ids[0]},
            format="json",
        )
        self.assertEqual(copy_res.status_code, status.HTTP_200_OK)
        self.assertEqual(copy_res.json()["copied_count"], 1)

        # Manual import: lyrics (text), audio (WAV), artwork (PNG) -> all unapproved & tagged gemini_manual_import
        lyr_res = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "lyrics", "text_content": "[Verse 1]\nRaat ki baatein", "prompt_id": generated_ids[1]},
            format="json",
        )
        self.assertEqual(lyr_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(lyr_res.json()["source"], GEMINI_MANUAL_SOURCE)
        self.assertFalse(project.lyrics_versions.first().is_approved)

        wav_path = self.tmp / "gemini_import.wav"
        _write_test_wav(wav_path, duration_sec=1.0)
        wav_upload = SimpleUploadedFile("gemini_import.wav", wav_path.read_bytes(), content_type="audio/wav")
        aud_res = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "audio", "file": wav_upload, "prompt_id": generated_ids[3]},
        )
        self.assertEqual(aud_res.status_code, status.HTTP_201_CREATED)
        self.assertTrue(aud_res.json()["validation_passed"])
        mg = project.music_generations.first()
        self.assertEqual(mg.provider_name, GEMINI_MANUAL_SOURCE)
        self.assertFalse(mg.is_approved)

        img_buf = io.BytesIO()
        Image.new("RGB", (1280, 720), color=(30, 20, 60)).save(img_buf, format="PNG")
        art_upload = SimpleUploadedFile("gemini_art.png", img_buf.getvalue(), content_type="image/png")
        art_res = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "artwork", "file": art_upload, "prompt_id": generated_ids[4]},
        )
        self.assertEqual(art_res.status_code, status.HTTP_201_CREATED)
        self.assertTrue(art_res.json()["validation_passed"])
        th = project.thumbnails.first()
        self.assertEqual(th.concept_name, GEMINI_MANUAL_SOURCE)
        self.assertFalse(th.is_approved)
        self.assertFalse(th.is_selected)

        # Workspace history reflects all prompts and imported assets
        ws_res = self.client.get(f"/api/v1/projects/{project.pk}/gemini-workspace/").json()
        self.assertEqual(len(ws_res["prompts"]), 7)
        self.assertEqual(len(ws_res["imported_assets"]), 3)

    def test_placeholder_lyrics_cannot_be_approved_or_used_downstream(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from agents.phase3 import is_placeholder_lyrics, verify_lyrics_prerequisite
        from studio.models import LyricsValidation
        from studio.state_machine import check_prerequisite_gate

        project = ProductionProject.objects.create(title="Audio Before Lyrics", language="English")
        wav_path = self.tmp / "inst.wav"
        _write_test_wav(wav_path, duration_sec=1.0)
        wav_upload = SimpleUploadedFile("inst.wav", wav_path.read_bytes(), content_type="audio/wav")

        self.client.force_authenticate(user=self.operator)
        res = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "audio", "file": wav_upload},
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        placeholder_lv = project.lyrics_versions.first()
        self.assertIsNotNone(placeholder_lv)
        self.assertTrue(is_placeholder_lyrics(placeholder_lv))
        self.assertFalse(placeholder_lv.is_approved)

        # Cannot be approved via API even with force=true
        app_res = self.client.post(
            f"/api/v1/lyrics-versions/{placeholder_lv.pk}/approve/",
            {"force": True},
            format="json",
        )
        self.assertEqual(app_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Even if marked is_approved=True + validated in DB, downstream gates reject placeholder lyrics
        placeholder_lv.is_approved = True
        placeholder_lv.save(update_fields=["is_approved"])
        LyricsValidation.objects.create(lyrics_version=placeholder_lv, passed=True, overall_score=95.0)
        ok_music, err_music = verify_lyrics_prerequisite(project, placeholder_lv)
        self.assertIsNone(ok_music)
        self.assertIn("Placeholder", err_music)
        gate_ok, gate_err = check_prerequisite_gate(project, PipelineState.MUSIC_GENERATION)
        self.assertFalse(gate_ok)
        self.assertIn("non-placeholder", gate_err)

    def test_approving_real_lyrics_relinks_placeholder_music_generation_and_unblocks_publishing(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from agents.phase3 import is_placeholder_lyrics

        # Primary project: audio imported before lyrics -> placeholder LyricsVersion auto-created
        project = ProductionProject.objects.create(
            title="Audio First Relink",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        wav_path = self.tmp / "song.wav"
        _write_test_wav(wav_path, duration_sec=1.0)
        wav_upload = SimpleUploadedFile("song.wav", wav_path.read_bytes(), content_type="audio/wav")

        self.client.force_authenticate(user=self.operator)
        res_audio = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "audio", "file": wav_upload},
        )
        self.assertEqual(res_audio.status_code, status.HTTP_201_CREATED)

        mg_placeholder = project.music_generations.get(pk=res_audio.data["object_id"])
        placeholder_lv = mg_placeholder.lyrics_version
        self.assertTrue(is_placeholder_lyrics(placeholder_lv))
        self.assertFalse(placeholder_lv.is_approved)

        # Negative: existing genuine lyrics & its MusicGeneration on same project must not be altered
        genuine_lv = LyricsVersion.objects.create(
            project=project,
            version_number=2,
            language="Hindi",
            model_used="google_ai_pro_manual",
            content="Genuine existing lyrics",
            is_approved=False,
        )
        mg_genuine = MusicGeneration.objects.create(
            project=project,
            lyrics_version=genuine_lv,
            version_number=2,
            provider_name="gemini_manual_import",
            audio_file_path=str(wav_path),
            status=ExecutionStatus.COMPLETED,
            is_approved=False,
        )

        # Negative: another project with its own placeholder MusicGeneration must remain untouched
        other_project = ProductionProject.objects.create(
            title="Other Project Placeholder",
            language="Hindi",
            owner=self.operator,
        )
        other_ph = LyricsVersion.objects.create(
            project=other_project,
            version_number=1,
            language="Hindi",
            model_used="placeholder_pending_lyrics",
            content="Instrumental / Pending Lyrics (Placeholder - not valid for lyrics approval)",
            structured_sections={"is_placeholder": True},
            is_approved=False,
        )
        other_mg = MusicGeneration.objects.create(
            project=other_project,
            lyrics_version=other_ph,
            version_number=1,
            provider_name="gemini_manual_import",
            audio_file_path=str(wav_path),
            status=ExecutionStatus.COMPLETED,
            is_approved=False,
        )

        # Import new real lyrics via Gemini manual-import workflow
        res_lyrics = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {
                "asset_type": "lyrics",
                "text_content": "[Verse 1]\nराम राम बोल मन रे",
            },
        )
        self.assertEqual(res_lyrics.status_code, status.HTTP_201_CREATED)
        real_lv = LyricsVersion.objects.get(pk=res_lyrics.data["object_id"])
        self.assertFalse(real_lv.is_approved)
        self.assertFalse(is_placeholder_lyrics(real_lv))

        # Negative: unapproved real lyrics must NOT trigger relinking
        mg_placeholder.refresh_from_db()
        self.assertEqual(mg_placeholder.lyrics_version_id, placeholder_lv.pk)

        # Negative: placeholder lyrics cannot be approved even with force=true
        res_ph_app = self.client.post(
            f"/api/v1/lyrics-versions/{placeholder_lv.pk}/approve/",
            {"force": True},
            format="json",
        )
        self.assertEqual(res_ph_app.status_code, status.HTTP_400_BAD_REQUEST)
        mg_placeholder.refresh_from_db()
        self.assertEqual(mg_placeholder.lyrics_version_id, placeholder_lv.pk)

        # Approve real lyrics -> relinks only placeholder-linked same-project MusicGeneration
        res_approve = self.client.post(
            f"/api/v1/lyrics-versions/{real_lv.pk}/approve/",
            {"force": True},
            format="json",
        )
        self.assertEqual(res_approve.status_code, status.HTTP_200_OK)

        real_lv.refresh_from_db()
        placeholder_lv.refresh_from_db()
        genuine_lv.refresh_from_db()
        mg_placeholder.refresh_from_db()
        mg_genuine.refresh_from_db()
        other_mg.refresh_from_db()

        self.assertTrue(real_lv.is_approved)
        self.assertFalse(placeholder_lv.is_approved)
        self.assertFalse(genuine_lv.is_approved)
        self.assertEqual(mg_placeholder.lyrics_version_id, real_lv.pk)
        self.assertEqual(mg_genuine.lyrics_version_id, genuine_lv.pk)
        self.assertEqual(other_mg.lyrics_version_id, other_ph.pk)

        # Publishing readiness must no longer reject because of placeholder lyrics
        mp4_path = self.tmp / "final.mp4"
        mp4_path.write_bytes(b"FAKE_MP4")
        thumb_path = self.tmp / "thumb.png"
        Image.new("RGB", (1280, 720), color=(10, 20, 40)).save(thumb_path)
        sb = VideoStoryboard.objects.create(project=project, music_generation=mg_placeholder, is_approved=True)
        vg = VideoGeneration.objects.create(
            project=project,
            storyboard=sb,
            music_generation=mg_placeholder,
            version_number=1,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(mp4_path),
            is_approved=True,
        )
        thumb = Thumbnail.objects.create(
            project=project,
            version_number=1,
            concept_name="cover",
            width=1280,
            height=720,
            file_size_bytes=thumb_path.stat().st_size,
            mime_type="image/png",
            file_path=str(thumb_path),
            status=ExecutionStatus.COMPLETED,
            validation_passed=True,
            is_selected=True,
            is_approved=True,
        )
        seo = SEOData.objects.create(
            project=project,
            youtube_title="Ram Ram Bol Man Re",
            description="Original Hindi devotional song celebrating Lord Rama.",
            tags=["hindi", "devotional", "rama"],
            category="Music",
            language="Hindi",
            validation_passed=True,
            is_approved=True,
        )
        job = PublishingJob.objects.create(
            project=project,
            video_generation=vg,
            thumbnail=thumb,
            seo_data=seo,
            visibility="private",
            is_approved=False,
        )
        readiness = validate_publishing_readiness(job)
        self.assertTrue(readiness["ready"], f"Unexpected readiness errors: {readiness['errors']}")
        self.assertFalse(any("Placeholder" in e for e in readiness["errors"]))

    def test_gemini_prompt_external_generation_status_tracking(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        project = ProductionProject.objects.create(
            title="Gemini Status Test",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        other_project = ProductionProject.objects.create(
            title="Other Project",
            language="English",
            owner=self.regular_user,
        )
        url = f"/api/v1/projects/{project.pk}/gemini-workspace/update-prompt-status/"

        # Backward compatibility: legacy prompt entry without new fields
        project.metadata = {
            "gemini_workspace": {
                "prompts": [
                    {
                        "id": "legacy123456",
                        "prompt_type": "song_concept",
                        "language": "Hindi",
                        "prompt_text": "Legacy prompt",
                        "source": "gemini_workspace_prompt",
                        "created_at": "2026-01-01T00:00:00+00:00",
                        "created_by": "op",
                        "copied_count": 0,
                        "last_copied_at": None,
                    }
                ],
                "imported_assets": [],
            }
        }
        project.save(update_fields=["metadata"])

        # Unauthenticated -> 401
        self.client.force_authenticate(user=None)
        res_unauth = self.client.post(
            url, {"prompt_id": "legacy123456", "generation_status": "pending"}, format="json"
        )
        self.assertEqual(res_unauth.status_code, status.HTTP_401_UNAUTHORIZED)

        # Non-operator -> 403
        self.client.force_authenticate(user=self.regular_user)
        res_forbid = self.client.post(
            url, {"prompt_id": "legacy123456", "generation_status": "pending"}, format="json"
        )
        self.assertEqual(res_forbid.status_code, status.HTTP_403_FORBIDDEN)

        # Operator checks backward-compatible defaults
        self.client.force_authenticate(user=self.operator)
        res_ws = self.client.get(f"/api/v1/projects/{project.pk}/gemini-workspace/")
        self.assertEqual(res_ws.status_code, status.HTTP_200_OK)
        legacy = [p for p in res_ws.data["prompts"] if p["id"] == "legacy123456"][0]
        self.assertEqual(legacy["generation_status"], "idle")
        self.assertEqual(legacy["status_note"], "")
        self.assertIsNone(legacy["status_updated_at"])

        # Generate a fresh video_scenes prompt
        res_gen = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/generate-prompt/",
            {"prompt_type": "video_scenes", "language": "Hindi"},
            format="json",
        )
        self.assertEqual(res_gen.status_code, status.HTTP_201_CREATED)
        pid = res_gen.data["id"]
        self.assertEqual(res_gen.data["generation_status"], "idle")
        self.assertEqual(res_gen.data["status_note"], "")
        self.assertIsNone(res_gen.data["status_updated_at"])

        # Invalid status -> 400
        res_bad = self.client.post(
            url, {"prompt_id": pid, "generation_status": "bogus_status"}, format="json"
        )
        self.assertEqual(res_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Prompt not found / wrong project -> 404
        res_missing = self.client.post(
            url, {"prompt_id": "doesnotexist", "generation_status": "failed"}, format="json"
        )
        self.assertEqual(res_missing.status_code, status.HTTP_404_NOT_FOUND)
        res_cross = self.client.post(
            f"/api/v1/projects/{other_project.pk}/gemini-workspace/update-prompt-status/",
            {"prompt_id": pid, "generation_status": "failed"},
            format="json",
        )
        self.assertEqual(res_cross.status_code, status.HTTP_404_NOT_FOUND)

        # Valid transitions: pending -> cancelled -> timed_out -> failed -> pending
        for st in ("pending", "cancelled", "timed_out", "failed", "pending"):
            r_st = self.client.post(
                url,
                {"prompt_id": pid, "generation_status": st, "status_note": f"Operator set {st}"},
                format="json",
            )
            self.assertEqual(r_st.status_code, status.HTTP_200_OK)
            self.assertEqual(r_st.data["generation_status"], st)
            self.assertEqual(r_st.data["status_note"], f"Operator set {st}")
            self.assertIsNotNone(r_st.data["status_updated_at"])

        # Command Center exposes latest external generation status without changing current_state
        res_cc = self.client.get("/api/v1/command-center/projects/")
        self.assertEqual(res_cc.status_code, status.HTTP_200_OK)
        cc_item = [item for item in res_cc.data["results"] if item["id"] == project.pk][0]
        self.assertEqual(cc_item["current_state"], PipelineState.IDEA_RESEARCH)
        self.assertEqual(cc_item["external_generation_status"]["prompt_id"], pid)
        self.assertEqual(cc_item["external_generation_status"]["generation_status"], "pending")

        # Failed import must NOT mark prompt completed
        bad_vid = SimpleUploadedFile("bad.exe", b"not a video", content_type="application/octet-stream")
        res_bad_imp = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "video", "prompt_id": pid, "file": bad_vid},
        )
        self.assertEqual(res_bad_imp.status_code, status.HTTP_400_BAD_REQUEST)
        res_ws_after_fail = self.client.get(f"/api/v1/projects/{project.pk}/gemini-workspace/")
        pr_after_fail = [p for p in res_ws_after_fail.data["prompts"] if p["id"] == pid][0]
        self.assertEqual(pr_after_fail["generation_status"], "pending")

        # Successful video import WITH prompt_id marks prompt completed automatically
        lv = LyricsVersion.objects.create(
            project=project, version_number=1, language="Hindi", content="[Verse 1]\nTest", is_approved=True
        )
        MusicGeneration.objects.create(
            project=project,
            lyrics_version=lv,
            version_number=1,
            provider_name="gemini_manual_import",
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        good_vid = SimpleUploadedFile("final.mp4", b"FAKE_MP4_CONTENT", content_type="video/mp4")
        res_good_imp = self.client.post(
            f"/api/v1/projects/{project.pk}/gemini-workspace/import-asset/",
            {"asset_type": "video", "prompt_id": pid, "file": good_vid, "notes": "Rendered externally"},
        )
        self.assertEqual(res_good_imp.status_code, status.HTTP_201_CREATED)
        res_ws_after_ok = self.client.get(f"/api/v1/projects/{project.pk}/gemini-workspace/")
        pr_after_ok = [p for p in res_ws_after_ok.data["prompts"] if p["id"] == pid][0]
        self.assertEqual(pr_after_ok["generation_status"], "completed")
        self.assertEqual(pr_after_ok["status_note"], "Rendered externally")
        self.assertIsNotNone(pr_after_ok["status_updated_at"])

        # Project current_state remains untouched
        project.refresh_from_db()
        self.assertEqual(project.current_state, PipelineState.IDEA_RESEARCH)

    def test_register_video_generation_as_scene_validations_and_duration_warning(self):
        project = ProductionProject.objects.create(
            title="Register Scene Test",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        other_project = ProductionProject.objects.create(
            title="Other Scene Project",
            language="English",
            owner=self.regular_user,
        )
        lv = LyricsVersion.objects.create(
            project=project, version_number=1, language="Hindi", content="[Verse 1]\nTest", is_approved=True
        )
        mg = MusicGeneration.objects.create(
            project=project,
            lyrics_version=lv,
            version_number=1,
            provider_name="gemini_manual_import",
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        AudioValidation.objects.create(
            music_generation=mg, duration_seconds=25.0, sample_rate=44100, channels=2, passed=True
        )
        sb = VideoStoryboard.objects.create(project=project, music_generation=mg, is_approved=False)

        other_lv = LyricsVersion.objects.create(
            project=other_project, version_number=1, language="English", content="Other", is_approved=True
        )
        other_mg = MusicGeneration.objects.create(
            project=other_project, lyrics_version=other_lv, version_number=1, status=ExecutionStatus.COMPLETED, is_approved=True
        )
        other_sb = VideoStoryboard.objects.create(project=other_project, music_generation=other_mg, is_approved=False)

        clip1 = self.tmp / "clip1.mp4"
        clip1.write_bytes(b"FAKE_CLIP_1")
        clip2 = self.tmp / "clip2.mp4"
        clip2.write_bytes(b"FAKE_CLIP_2")

        vg1 = VideoGeneration.objects.create(
            project=project,
            storyboard=sb,
            music_generation=mg,
            version_number=1,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(clip1),
            is_approved=False,
        )
        vg2 = VideoGeneration.objects.create(
            project=project,
            storyboard=sb,
            music_generation=mg,
            version_number=2,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(clip2),
            is_approved=False,
        )
        other_vg = VideoGeneration.objects.create(
            project=other_project,
            storyboard=other_sb,
            music_generation=other_mg,
            version_number=1,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(clip1),
            is_approved=False,
        )

        url = f"/api/v1/projects/{project.pk}/video-generations/{vg1.pk}/register-scene/"

        # 401 unauthenticated
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_401_UNAUTHORIZED)

        # 403 non-operator
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)

        # Cross-project VideoGeneration -> 404
        res_cross_vg = self.client.post(
            f"/api/v1/projects/{project.pk}/video-generations/{other_vg.pk}/register-scene/",
            {},
            format="json",
        )
        self.assertEqual(res_cross_vg.status_code, status.HTTP_404_NOT_FOUND)

        # Cross-project storyboard -> 400
        res_cross_sb = self.client.post(url, {"storyboard_id": other_sb.pk}, format="json")
        self.assertEqual(res_cross_sb.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing validation -> 400
        res_no_val = self.client.post(url, {}, format="json")
        self.assertEqual(res_no_val.status_code, status.HTTP_400_BAD_REQUEST)

        # Failed validation -> 400
        val_fail = VideoValidation.objects.create(
            video_generation=vg1, passed=False, overall_score=40.0, resolution="1280x720", duration_seconds=10.0
        )
        res_fail_val = self.client.post(url, {}, format="json")
        self.assertEqual(res_fail_val.status_code, status.HTTP_400_BAD_REQUEST)

        # Add latest passing validation for vg1 and vg2
        val_pass = VideoValidation.objects.create(
            video_generation=vg1, passed=True, overall_score=100.0, resolution="1280x720", duration_seconds=10.0
        )
        VideoValidation.objects.create(
            video_generation=vg2, passed=True, overall_score=100.0, resolution="1280x720", duration_seconds=16.0
        )

        # Missing media file -> 400
        vg_missing = VideoGeneration.objects.create(
            project=project,
            storyboard=sb,
            music_generation=mg,
            version_number=3,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(self.tmp / "nonexistent.mp4"),
            is_approved=False,
        )
        VideoValidation.objects.create(video_generation=vg_missing, passed=True, overall_score=100.0)
        res_missing_file = self.client.post(
            f"/api/v1/projects/{project.pk}/video-generations/{vg_missing.pk}/register-scene/",
            {},
            format="json",
        )
        self.assertEqual(res_missing_file.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing storyboard on project -> 400
        sb_less_proj = ProductionProject.objects.create(title="No SB", owner=self.operator)
        sb_less_lv = LyricsVersion.objects.create(
            project=sb_less_proj, version_number=1, language="English", content="x", is_approved=True
        )
        sb_less_mg = MusicGeneration.objects.create(
            project=sb_less_proj, lyrics_version=sb_less_lv, version_number=1, status=ExecutionStatus.COMPLETED, is_approved=True
        )
        sb_less_other = VideoStoryboard.objects.create(project=other_project, music_generation=other_mg)
        vg_no_sb = VideoGeneration.objects.create(
            project=sb_less_proj,
            storyboard=sb_less_other,
            music_generation=sb_less_mg,
            version_number=1,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(clip1),
            is_approved=False,
        )
        VideoValidation.objects.create(video_generation=vg_no_sb, passed=True, overall_score=100.0)
        res_no_sb = self.client.post(
            f"/api/v1/projects/{sb_less_proj.pk}/video-generations/{vg_no_sb.pk}/register-scene/",
            {},
            format="json",
        )
        self.assertEqual(res_no_sb.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid FFprobe duration (0.0) -> 400
        with patch("agents.video_assembly.probe_video_file", return_value={"duration_seconds": 0.0}):
            res_zero = self.client.post(url, {}, format="json")
        self.assertEqual(res_zero.status_code, status.HTTP_400_BAD_REQUEST)

        # Successful registration #1 (auto scene_number=1; ignores client-supplied duration_seconds=999)
        with patch("agents.video_assembly.probe_video_file", return_value={"duration_seconds": 10.027}):
            res1 = self.client.post(
                url,
                {"scene_title": "Intro Scene", "duration_seconds": 999.0},
                format="json",
            )
        self.assertEqual(res1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res1.data["scene_number"], 1)
        self.assertEqual(res1.data["start_time_seconds"], 0.0)
        self.assertEqual(res1.data["end_time_seconds"], 10.027)
        self.assertEqual(res1.data["duration_seconds"], 10.027)
        self.assertEqual(res1.data["source_video_generation_id"], vg1.pk)
        self.assertEqual(res1.data["total_registered_scene_duration"], 10.027)
        self.assertEqual(res1.data["music_duration_seconds"], 25.0)
        self.assertEqual(res1.data["remaining_video_duration_seconds"], 14.973)
        self.assertTrue(res1.data["duration_warning"])

        # Duplicate scene_number -> 409
        with patch("agents.video_assembly.probe_video_file", return_value={"duration_seconds": 10.027}):
            res_dup = self.client.post(url, {"scene_number": 1}, format="json")
        self.assertEqual(res_dup.status_code, status.HTTP_409_CONFLICT)

        # Successful registration #2 (auto scene_number=2; covers music duration -> duration_warning=False)
        with patch("agents.video_assembly.probe_video_file", return_value={"duration_seconds": 16.0}):
            res2 = self.client.post(
                f"/api/v1/projects/{project.pk}/video-generations/{vg2.pk}/register-scene/",
                {"scene_title": "Second Scene"},
                format="json",
            )
        self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res2.data["scene_number"], 2)
        self.assertEqual(res2.data["start_time_seconds"], 10.027)
        self.assertEqual(res2.data["end_time_seconds"], 26.027)
        self.assertEqual(res2.data["total_registered_scene_duration"], 26.027)
        self.assertEqual(res2.data["remaining_video_duration_seconds"], 0.0)
        self.assertFalse(res2.data["duration_warning"])

        # Ordering & preservation of VideoGeneration / VideoValidation records
        scene_nums = list(sb.scenes.order_by("scene_number").values_list("scene_number", flat=True))
        self.assertEqual(scene_nums, [1, 2])
        vg1.refresh_from_db()
        vg2.refresh_from_db()
        self.assertFalse(vg1.is_approved)
        self.assertFalse(vg2.is_approved)
        self.assertEqual(vg1.validations.count(), 2)
        self.assertTrue(VideoValidation.objects.filter(pk=val_fail.pk).exists())
        self.assertTrue(VideoValidation.objects.filter(pk=val_pass.pk).exists())
