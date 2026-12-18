import math
import shutil
import struct
import tempfile
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from agents.timeline_planner import distribute_shot_durations, plan_storyboard_timeline
from agents.video_assembly import build_ffmpeg_mux_cmd
from studio.models import (
    AgentExecution,
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    SceneVisualShot,
    VideoGeneration,
    VideoScene,
    VideoStoryboard,
)
from studio.tasks import assemble_storyboard_video_task


def _write_wav(path: Path, duration_sec: float = 4.0, sample_rate: int = 44100) -> None:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(10000 * math.sin(2 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))


class PhaseCTimelineAndAssemblyTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="pc_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="pc_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.media_tmp = Path(self.tmpdir.name) / "media"
        self.media_tmp.mkdir(parents=True, exist_ok=True)

        self.project = ProductionProject.objects.create(
            title="Phase C Timeline Project",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        self.lv = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="Hindi", content="[Verse 1]\nTest", is_approved=True
        )
        self.wav_path = self.media_tmp / "audio.wav"
        _write_wav(self.wav_path, duration_sec=6.0)
        self.mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=1,
            audio_file_path=str(self.wav_path),
            duration_seconds=6.0,
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        AudioValidation.objects.create(
            music_generation=self.mg, duration_seconds=6.0, sample_rate=44100, channels=2, passed=True
        )
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.mg)

    def test_shot_duration_distribution_accounts_for_xfade_overlaps_and_rejects_invalid(self):
        plan = distribute_shot_durations(
            10.0,
            [
                {"shot_number": 1, "weight": 1.0, "transition_type": "fade", "transition_duration": 0.5},
                {"shot_number": 2, "weight": 1.0, "transition_type": "dissolve", "transition_duration": 1.0},
                {"shot_number": 3, "weight": 1.0, "transition_type": "cut", "transition_duration": 0.5},
            ],
        )
        self.assertEqual(plan["target_duration_seconds"], 10.0)
        self.assertEqual(plan["effective_duration_seconds"], 10.0)
        self.assertEqual(plan["shot_count"], 3)
        self.assertEqual(plan["shots"][2]["transition_duration"], 0.0)

        with self.assertRaises(ValueError):
            distribute_shot_durations(0.0, [{"weight": 1.0}])
        with self.assertRaises(ValueError):
            distribute_shot_durations(10.0, [{"weight": -1.0}])
        with self.assertRaises(ValueError):
            distribute_shot_durations(10.0, [{"transition_duration": -0.5}])

    def test_schedule_shots_endpoint_and_permissions(self):
        sc = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            scene_title="Scene 1",
            start_time_seconds=0.0,
            end_time_seconds=6.0,
            visual_description="Test",
            video_prompt="Test",
        )
        SceneVisualShot.objects.create(
            video_scene=sc, shot_number=1, image_path="/tmp/a.png", duration_seconds=2.0, transition_type="fade", transition_duration=0.5
        )
        SceneVisualShot.objects.create(
            video_scene=sc, shot_number=2, image_path="/tmp/b.png", duration_seconds=2.0, transition_type="cut", transition_duration=0.0
        )
        url = f"/api/v1/projects/{self.project.pk}/scenes/{sc.pk}/schedule-shots/"

        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(url, {"target_duration_seconds": 6.0}, format="json").status_code, 401)
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {"target_duration_seconds": 6.0}, format="json").status_code, 403)

        self.client.force_authenticate(user=self.operator)
        res = self.client.post(url, {"target_duration_seconds": 6.0, "apply": True}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["applied"])
        self.assertEqual(res.data["effective_duration_seconds"], 6.0)
        s1 = sc.visual_shots.get(shot_number=1)
        s2 = sc.visual_shots.get(shot_number=2)
        self.assertAlmostEqual(s1.duration_seconds + s2.duration_seconds - 0.5, 6.0, places=3)

    def test_timeline_completeness_missing_file_invalid_duration_and_assembly_gates(self):
        clip1 = self.media_tmp / "c1.mp4"
        clip1.write_bytes(b"CLIP1")
        sc1 = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            scene_title="S1",
            start_time_seconds=0.0,
            end_time_seconds=3.0,
            visual_description="S1",
            video_prompt="S1",
            scene_file_path=str(clip1),
            status=ExecutionStatus.COMPLETED,
        )
        # Missing file on scene 2
        sc2 = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=2,
            scene_title="S2",
            start_time_seconds=3.0,
            end_time_seconds=6.0,
            visual_description="S2",
            video_prompt="S2",
            scene_file_path=str(self.media_tmp / "missing.mp4"),
            status=ExecutionStatus.COMPLETED,
        )

        self.client.force_authenticate(user=self.operator)
        assemble_url = f"/api/v1/projects/{self.project.pk}/storyboards/{self.sb.pk}/assemble/"

        with patch("agents.timeline_planner.probe_video_file", return_value={"duration_seconds": 3.0}):
            res_missing = self.client.post(assemble_url, {}, format="json")
        self.assertEqual(res_missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Missing scene video files", res_missing.data["detail"])

        # Add clip2 but probe returns 0.0 (invalid duration)
        clip2 = self.media_tmp / "c2.mp4"
        clip2.write_bytes(b"CLIP2")
        sc2.scene_file_path = str(clip2)
        sc2.save(update_fields=["scene_file_path"])

        with patch("agents.timeline_planner.probe_video_file", side_effect=[{"duration_seconds": 3.0}, {"duration_seconds": 0.0}]):
            res_invalid = self.client.post(assemble_url, {}, format="json")
        self.assertEqual(res_invalid.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Invalid or unreadable", res_invalid.data["detail"])

        # Incomplete timeline (only 3.0s vs 6.0s audio) -> rejected unless preview_only=True
        sc2.delete()
        with patch("agents.timeline_planner.probe_video_file", return_value={"duration_seconds": 3.0}):
            res_tl = self.client.get(f"/api/v1/projects/{self.project.pk}/storyboards/{self.sb.pk}/timeline/")
            self.assertEqual(res_tl.status_code, status.HTTP_200_OK)
            self.assertFalse(res_tl.data["is_complete"])
            self.assertEqual(res_tl.data["missing_duration_seconds"], 3.0)

            res_incomplete = self.client.post(assemble_url, {}, format="json")
            self.assertEqual(res_incomplete.status_code, status.HTTP_400_BAD_REQUEST)

            with patch("studio.tasks.assemble_storyboard_video_task.delay") as mock_delay:
                mock_delay.return_value = MagicMock(id="preview-task-1")
                res_preview = self.client.post(assemble_url, {"preview_only": True}, format="json")
            self.assertEqual(res_preview.status_code, status.HTTP_202_ACCEPTED)
            self.assertTrue(res_preview.data["preview_only"])

    def test_complete_timeline_synthetic_assembly_loudnorm_and_failure_tracking(self):
        # Verify mux command builder supports loudnorm and omits -shortest when requested
        cmd_no_short = build_ffmpeg_mux_cmd(
            "ffmpeg", "/tmp/c.txt", "/tmp/a.mp3", "/tmp/out.mp4", normalize_audio=True, use_shortest=False
        )
        self.assertIn("loudnorm=I=-14.0:TP=-1.5:LRA=11.0", cmd_no_short)
        self.assertNotIn("-shortest", cmd_no_short)

        clip1 = self.media_tmp / "c1.mp4"
        clip1.write_bytes(b"CLIP1")
        clip2 = self.media_tmp / "c2.mp4"
        clip2.write_bytes(b"CLIP2")
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=3.0,
            visual_description="S1",
            video_prompt="S1",
            scene_file_path=str(clip1),
            status=ExecutionStatus.COMPLETED,
        )
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=2,
            start_time_seconds=3.0,
            end_time_seconds=6.0,
            visual_description="S2",
            video_prompt="S2",
            scene_file_path=str(clip2),
            status=ExecutionStatus.COMPLETED,
        )

        self.client.force_authenticate(user=self.operator)
        assemble_url = f"/api/v1/projects/{self.project.pk}/storyboards/{self.sb.pk}/assemble/"

        with patch("agents.timeline_planner.probe_video_file", return_value={"duration_seconds": 3.0}), patch(
            "studio.tasks.assemble_storyboard_video_task.delay"
        ) as mock_delay:
            mock_delay.return_value = MagicMock(id="assemble-task-1")
            res_disp = self.client.post(assemble_url, {"normalize_audio": True}, format="json")
        self.assertEqual(res_disp.status_code, status.HTTP_202_ACCEPTED)
        self.assertTrue(res_disp.data["timeline"]["is_complete"])
        self.assertTrue(res_disp.data["timeline"]["assembly_ready"])
        exec_id = res_disp.data["execution_id"]

        # Task failure handling when ffmpeg fails
        with override_settings(MEDIA_ROOT=self.media_tmp), patch(
            "agents.timeline_planner.probe_video_file", return_value={"duration_seconds": 3.0}
        ), patch("agents.video_assembly.shutil.which", return_value="ffmpeg"), patch(
            "agents.video_assembly.subprocess.run", return_value=MagicMock(returncode=1, stderr="mux error")
        ):
            fail_res = assemble_storyboard_video_task.run(self.project.pk, self.sb.pk, execution_id=exec_id)
        self.assertEqual(fail_res["status"], ExecutionStatus.FAILED)
        self.assertEqual(AgentExecution.objects.get(pk=exec_id).status, ExecutionStatus.FAILED)

        # Successful synthetic assembly + VideoValidationAgent without auto-approving
        def _fake_run(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"FINAL_MP4")
            return MagicMock(returncode=0, stderr="")

        with override_settings(MEDIA_ROOT=self.media_tmp), patch(
            "agents.timeline_planner.probe_video_file", return_value={"duration_seconds": 3.0}
        ), patch("agents.video_assembly.shutil.which", return_value="ffmpeg"), patch(
            "agents.video_assembly.subprocess.run", side_effect=_fake_run
        ), patch(
            "agents.video_assembly.probe_video_file",
            return_value={
                "codec": "h264",
                "resolution": "1920x1080",
                "frame_rate": 30.0,
                "duration_seconds": 6.0,
                "audio_present": True,
                "audio_synced": True,
                "black_frames_detected": False,
                "frozen_frames_detected": False,
            },
        ):
            ok_res = assemble_storyboard_video_task.run(
                self.project.pk, self.sb.pk, execution_id=exec_id, normalize_audio=True, preview_only=False
            )
        self.assertEqual(ok_res["status"], ExecutionStatus.COMPLETED)
        vg = VideoGeneration.objects.get(pk=ok_res["video_generation_id"])
        self.assertFalse(vg.is_approved)
        self.assertEqual(vg.status, ExecutionStatus.COMPLETED)
        self.assertTrue(vg.validations.filter(passed=True).exists())

    def test_video_validation_rejects_silent_ending_and_audio_coverage_mismatch(self):
        from agents.base import AgentContext
        from agents.video_assembly import VideoValidationAgent
        from studio.models import PipelineState

        mp4 = self.media_tmp / "mismatch.mp4"
        mp4.write_bytes(b"MP4_BYTES")
        vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            music_generation=self.mg,
            version_number=2,
            status=ExecutionStatus.COMPLETED,
            output_file_path=str(mp4),
            is_approved=False,
        )

        # Silent ending: video 4.0s vs audio 3.0s -> critical error, passed=False
        with override_settings(MEDIA_ROOT=self.media_tmp), patch(
            "agents.video_assembly.probe_video_file",
            return_value={
                "codec": "h264",
                "resolution": "1920x1080",
                "frame_rate": 30.0,
                "duration_seconds": 4.0,
                "video_duration_seconds": 4.0,
                "audio_duration_seconds": 3.0,
                "audio_video_diff_seconds": 1.0,
                "audio_present": True,
                "black_frames_detected": False,
                "frozen_frames_detected": False,
            },
        ):
            res_fail = VideoValidationAgent().execute_with_tracking(
                AgentContext(
                    project=self.project,
                    stage=PipelineState.VIDEO_VALIDATION,
                    input_payload={"video_generation_id": vg.pk},
                )
            )
            self.assertFalse(res_fail.output_payload["passed"])
            self.assertTrue(
                any("Unintended silent ending" in e for e in res_fail.output_payload["critical_errors"])
            )
            self.assertTrue(
                any("does not cover full approved audio" in e for e in res_fail.output_payload["critical_errors"])
            )

            # Preview/override allows mismatch with warning instead of critical error
            res_preview = VideoValidationAgent().execute_with_tracking(
                AgentContext(
                    project=self.project,
                    stage=PipelineState.VIDEO_VALIDATION,
                    input_payload={"video_generation_id": vg.pk, "allow_audio_mismatch": True},
                )
            )
            self.assertTrue(res_preview.output_payload["passed"])
            self.assertTrue(len(res_preview.output_payload["warnings"]) >= 1)
