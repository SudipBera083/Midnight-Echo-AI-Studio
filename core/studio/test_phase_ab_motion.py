import io
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from agents.motion_renderer import (
    ImageMotionRenderer,
    SUPPORTED_MOTION_EFFECTS,
    SUPPORTED_TRANSITIONS,
    build_single_shot_cmd,
    build_xfade_combine_cmd,
    build_zoompan_filter,
    calculate_sequence_duration,
)
from studio.models import (
    AgentExecution,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    SceneVisualShot,
    VideoScene,
    VideoStoryboard,
)
from studio.storage import get_project_artifact_path
from studio.tasks import render_scene_motion_task


def _make_png_bytes(width: int = 640, height: int = 360, color: tuple[int, int, int] = (30, 40, 80)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return buf.getvalue()


class PhaseABMotionPipelineTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="pab_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="pab_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.media_tmp = Path(self.tmpdir.name) / "media"
        self.media_tmp.mkdir(parents=True, exist_ok=True)

        self.project = ProductionProject.objects.create(
            title="Motion Test Project",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        self.other_project = ProductionProject.objects.create(
            title="Other Motion Project",
            language="English",
            owner=self.regular_user,
        )
        lv = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="Hindi", content="[Verse 1]\nTest", is_approved=True
        )
        mg = MusicGeneration.objects.create(
            project=self.project, lyrics_version=lv, version_number=1, status=ExecutionStatus.COMPLETED, is_approved=True
        )
        sb = VideoStoryboard.objects.create(project=self.project, music_generation=mg)
        self.scene = VideoScene.objects.create(
            storyboard=sb,
            scene_number=1,
            scene_title="Dawn Ghat",
            start_time_seconds=0.0,
            end_time_seconds=10.0,
            visual_description="Dawn at Saryu",
            video_prompt="Dawn",
            status=ExecutionStatus.PENDING,
        )

        other_lv = LyricsVersion.objects.create(
            project=self.other_project, version_number=1, language="English", content="Other", is_approved=True
        )
        other_mg = MusicGeneration.objects.create(
            project=self.other_project, lyrics_version=other_lv, version_number=1, status=ExecutionStatus.COMPLETED, is_approved=True
        )
        other_sb = VideoStoryboard.objects.create(project=self.other_project, music_generation=other_mg)
        self.other_scene = VideoScene.objects.create(
            storyboard=other_sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=5.0,
            visual_description="Other",
            video_prompt="Other",
        )

    def test_import_shot_permissions_validation_duplicates_and_storage(self):
        with override_settings(MEDIA_ROOT=self.media_tmp):
            url = f"/api/v1/projects/{self.project.pk}/scenes/{self.scene.pk}/import-shot/"
            png_data = _make_png_bytes(640, 360)

            # 401 unauthenticated
            self.client.force_authenticate(user=None)
            res_401 = self.client.post(
                url, {"file": SimpleUploadedFile("s1.png", png_data, content_type="image/png")}
            )
            self.assertEqual(res_401.status_code, status.HTTP_401_UNAUTHORIZED)

            # 403 non-operator
            self.client.force_authenticate(user=self.regular_user)
            res_403 = self.client.post(
                url, {"file": SimpleUploadedFile("s1.png", png_data, content_type="image/png")}
            )
            self.assertEqual(res_403.status_code, status.HTTP_403_FORBIDDEN)

            self.client.force_authenticate(user=self.operator)

            # Cross-project scene -> 404
            res_cross = self.client.post(
                f"/api/v1/projects/{self.project.pk}/scenes/{self.other_scene.pk}/import-shot/",
                {"file": SimpleUploadedFile("s1.png", png_data, content_type="image/png")},
            )
            self.assertEqual(res_cross.status_code, status.HTTP_404_NOT_FOUND)

            # Invalid extension -> 400
            res_ext = self.client.post(
                url, {"file": SimpleUploadedFile("bad.txt", b"not image", content_type="text/plain")}
            )
            self.assertEqual(res_ext.status_code, status.HTTP_400_BAD_REQUEST)

            # Corrupt image bytes -> 400
            res_corrupt = self.client.post(
                url, {"file": SimpleUploadedFile("bad.png", b"NOT_A_PNG", content_type="image/png")}
            )
            self.assertEqual(res_corrupt.status_code, status.HTTP_400_BAD_REQUEST)

            # Below minimum dimensions -> 400
            tiny = _make_png_bytes(100, 100)
            res_tiny = self.client.post(
                url, {"file": SimpleUploadedFile("tiny.png", tiny, content_type="image/png")}
            )
            self.assertEqual(res_tiny.status_code, status.HTTP_400_BAD_REQUEST)

            # Invalid motion preset -> 400
            res_bad_motion = self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("s1.png", png_data, content_type="image/png"),
                    "motion_effect": "spin_wildly",
                },
            )
            self.assertEqual(res_bad_motion.status_code, status.HTTP_400_BAD_REQUEST)

            # Valid import #1 (auto shot_number=1)
            res1 = self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("shot1.png", png_data, content_type="image/png"),
                    "duration_seconds": "4.0",
                    "motion_effect": "zoom_in",
                    "transition_type": "fade",
                    "transition_duration": "0.5",
                    "prompt_text": "Dawn ghats",
                },
            )
            self.assertEqual(res1.status_code, status.HTTP_201_CREATED)
            self.assertEqual(res1.data["shot_number"], 1)
            self.assertEqual(res1.data["width"], 640)
            self.assertEqual(res1.data["height"], 360)
            self.assertEqual(res1.data["file_size_bytes"], len(png_data))
            self.assertFalse(res1.data["is_approved"])
            self.assertIn("scene_images", res1.data["image_path"])
            self.assertTrue(Path(res1.data["image_path"]).is_file())

            # Duplicate shot_number -> 409
            res_dup = self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("shot1_dup.png", png_data, content_type="image/png"),
                    "shot_number": "1",
                },
            )
            self.assertEqual(res_dup.status_code, status.HTTP_409_CONFLICT)

            # Valid import #2 (auto shot_number=2)
            res2 = self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("shot2.webp", png_data, content_type="image/webp"),
                    "duration_seconds": "3.5",
                    "motion_effect": "pan_right",
                    "transition_type": "cut",
                },
            )
            self.assertEqual(res2.status_code, status.HTTP_201_CREATED)
            self.assertEqual(res2.data["shot_number"], 2)

            # DB constraint check: positive duration
            with self.assertRaises(IntegrityError):
                SceneVisualShot.objects.create(
                    video_scene=self.scene,
                    shot_number=99,
                    image_path=res1.data["image_path"],
                    duration_seconds=0.0,
                )

            # Non-overwriting storage helper
            existing_path = Path(res1.data["image_path"])
            alt_path = get_project_artifact_path("scene_images", self.project.production_id, existing_path.name)
            self.assertNotEqual(alt_path, existing_path)

    def test_motion_filter_command_builders_and_duration_calculations(self):
        for preset in SUPPORTED_MOTION_EFFECTS:
            vf = build_zoompan_filter(preset, 3.0)
            self.assertIn("scale=3840:2160", vf)
            self.assertIn("d=90:s=1920x1080:fps=30", vf)

        with self.assertRaises(ValueError):
            build_zoompan_filter("invalid_motion", 3.0)

        cmd = build_single_shot_cmd(
            "ffmpeg",
            "/tmp/in.png",
            "/tmp/out.mp4",
            motion_effect="zoom_out",
            duration_seconds=2.5,
        )
        self.assertIn("-an", cmd)
        self.assertIn("libx264", cmd)
        self.assertIn("yuv420p", cmd)

        # Transition duration calculations
        shots = [
            {"duration_seconds": 4.0, "transition_type": "fade", "transition_duration": 0.5},
            {"duration_seconds": 4.0, "transition_type": "dissolve", "transition_duration": 1.0},
            {"duration_seconds": 3.0, "transition_type": "cut", "transition_duration": 0.5},
        ]
        # Overlaps: min(0.5, 1.6, 1.6)=0.5 + min(1.0, 1.6, 1.2)=1.0 -> 11.0 - 1.5 = 9.5
        self.assertEqual(calculate_sequence_duration(shots), 9.5)

        xfade_cmd = build_xfade_combine_cmd(
            "ffmpeg",
            [
                {"clip_path": "/tmp/1.mp4", "duration_seconds": 4.0, "transition_type": "fade", "transition_duration": 0.5},
                {"clip_path": "/tmp/2.mp4", "duration_seconds": 4.0, "transition_type": "cut", "transition_duration": 0.0},
            ],
            "/tmp/combined.mp4",
        )
        self.assertIn("xfade=transition=fade:duration=0.5:offset=3.5", " ".join(xfade_cmd))
        self.assertIn("-an", xfade_cmd)

    def test_render_motion_endpoint_dispatch_and_celery_failure_handling(self):
        url = f"/api/v1/projects/{self.project.pk}/scenes/{self.scene.pk}/render-motion/"

        # Unauthenticated -> 401
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_401_UNAUTHORIZED)

        # Non-operator -> 403
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)

        # No shots -> 400
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_400_BAD_REQUEST)

        # Add shot pointing to missing file -> dispatch returns 202, task fails cleanly
        shot = SceneVisualShot.objects.create(
            video_scene=self.scene,
            shot_number=1,
            image_path=str(self.media_tmp / "missing_img.png"),
            duration_seconds=2.0,
            motion_effect="zoom_in",
        )

        with patch("studio.tasks.render_scene_motion_task.delay") as mock_delay:
            mock_delay.return_value = MagicMock(id="celery-task-123")
            res_disp = self.client.post(url, {}, format="json")
        self.assertEqual(res_disp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(res_disp.data["task_id"], "celery-task-123")
        exec_id = res_disp.data["execution_id"]

        # Execute Celery task synchronously to verify failure tracking
        task_res = render_scene_motion_task.run(self.project.pk, self.scene.pk, execution_id=exec_id)
        self.assertEqual(task_res["status"], ExecutionStatus.FAILED)
        self.assertIn("missing on disk", task_res["error_message"])
        ex = AgentExecution.objects.get(pk=exec_id)
        self.assertEqual(ex.status, ExecutionStatus.FAILED)

        # GET status endpoint returns execution status
        res_get = self.client.get(f"{url}?execution_id={exec_id}")
        self.assertEqual(res_get.status_code, status.HTTP_200_OK)
        self.assertEqual(res_get.data["status"], ExecutionStatus.FAILED)
        shot.delete()

    def test_render_motion_preserves_existing_scene_file_and_validates_with_ffprobe(self):
        with override_settings(MEDIA_ROOT=self.media_tmp):
            img_path = self.media_tmp / "scene_images" / str(self.project.production_id) / "s1.png"
            img_path.parent.mkdir(parents=True, exist_ok=True)
            img_path.write_bytes(_make_png_bytes(640, 360))

            existing_video = self.media_tmp / "existing_scene.mp4"
            existing_video.write_bytes(b"ORIGINAL_SCENE_BYTES")
            self.scene.scene_file_path = str(existing_video)
            self.scene.save(update_fields=["scene_file_path"])

            shot1 = SceneVisualShot.objects.create(
                video_scene=self.scene,
                shot_number=1,
                image_path=str(img_path),
                duration_seconds=1.5,
                motion_effect="zoom_in",
                transition_type="fade",
                transition_duration=0.5,
            )
            shot2 = SceneVisualShot.objects.create(
                video_scene=self.scene,
                shot_number=2,
                image_path=str(img_path),
                duration_seconds=1.5,
                motion_effect="pan_left",
                transition_type="cut",
                transition_duration=0.0,
            )

            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                res = ImageMotionRenderer().render_scene_shots(
                    self.project, self.scene, [shot1, shot2], replace_scene_file=True
                )
                self.assertTrue(res["validation"]["passed"])
                self.assertEqual(res["resolution"], "1920x1080")
                self.assertEqual(res["codec"], "h264")
                self.assertFalse(res["audio_present"])
                self.assertAlmostEqual(res["duration_seconds"], 2.5, delta=0.1)
                self.assertFalse(res["scene_file_updated"])
            else:
                # Host without ffmpeg: verify probe/render contract with mocked subprocess + probe_video_file
                def _fake_run(cmd, **kwargs):
                    Path(cmd[-1]).write_bytes(b"RENDERED_MP4")
                    return MagicMock(returncode=0, stderr="")

                with patch("agents.motion_renderer.shutil.which", return_value="ffmpeg"), patch(
                    "agents.motion_renderer.subprocess.run", side_effect=_fake_run
                ), patch(
                    "agents.motion_renderer.probe_video_file",
                    return_value={
                        "codec": "h264",
                        "resolution": "1920x1080",
                        "frame_rate": 30.0,
                        "duration_seconds": 2.5,
                        "audio_present": False,
                    },
                ):
                    res = ImageMotionRenderer().render_scene_shots(
                        self.project, self.scene, [shot1, shot2], replace_scene_file=True
                    )
                self.assertTrue(res["validation"]["passed"])
                self.assertEqual(res["duration_seconds"], 2.5)
                self.assertFalse(res["scene_file_updated"])

            # Existing scene_file_path and approval must never be overwritten
            self.scene.refresh_from_db()
            self.assertEqual(self.scene.scene_file_path, str(existing_video))
            self.assertEqual(existing_video.read_bytes(), b"ORIGINAL_SCENE_BYTES")
            self.assertFalse(self.scene.is_approved)
