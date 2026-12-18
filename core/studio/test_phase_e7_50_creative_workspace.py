from __future__ import annotations

from pathlib import Path
import shutil

from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ReleasePackageStatus,
    Thumbnail,
    VideoScene,
    VideoStoryboard,
    YouTubeReleasePackage,
)


class CreativeWorkspacePhaseE750Tests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="cw_owner", password="pw", is_staff=False)
        self.other = User.objects.create_user(username="cw_other", password="pw", is_staff=False)
        self.project = ProductionProject.objects.create(
            owner=self.owner,
            title="Creative Workspace Test",
            language="English",
            target_genre="Ambient Acoustic",
            creative_brief="Sunrise journey",
            current_state=PipelineState.VIDEO_STORYBOARD,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="[Verse 1]\nMist over the water",
            is_approved=True,
        )
        self.mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            duration_seconds=162.35,
            is_approved=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=1,
            is_approved=True,
        )
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            scene_title="Dawn Mist",
            start_time_seconds=0.0,
            end_time_seconds=12.0,
            visual_description="Misty river at pre-dawn",
            camera_movement="Slow pan",
        )
        VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=2,
            scene_title="Water's Edge",
            start_time_seconds=12.0,
            end_time_seconds=24.0,
            visual_description="Protagonist from behind",
            camera_movement="Static",
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            version_number=1,
            concept_name="Sunrise",
            aspect_ratio="16:9",
            width=1280,
            height=720,
            validation_passed=True,
            is_selected=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            music_generation=self.mg,
            storyboard=self.sb,
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.APPROVED,
            youtube_title="Creative Workspace Test",
            description="Description text",
            tags=["ambient", "sunrise", "music"],
            hashtags=["#Ambient"],
            pinned_comment="Welcome",
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
        )

    def test_waveform_caching_permissions_and_workspace_scenes(self):
        tmp_media = Path("tmp_test_media_e750").resolve()
        try:
            audio_file = tmp_media / "projects" / str(self.project.pk) / "music" / "track.mp3"
            audio_file.parent.mkdir(parents=True, exist_ok=True)
            audio_file.write_bytes(b"\xff\xfb\x90\x00" * 500)
            self.mg.audio_file_path = str(audio_file)
            self.mg.save(update_fields=["audio_file_path"])

            asm = tmp_media / "projects" / str(self.project.pk) / "assembly"
            asm.mkdir(parents=True, exist_ok=True)
            (asm / "proj_final_v2.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 50)
            (asm / "proj_final_v3.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x02" * 50)

            with override_settings(MEDIA_ROOT=str(tmp_media)):
                # Unauthorized user blocked
                self.client.force_authenticate(user=self.other)
                forb = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/waveform/")
                self.assertEqual(forb.status_code, status.HTTP_403_FORBIDDEN)

                # Owner fetches waveform -> computed then cached
                self.client.force_authenticate(user=self.owner)
                w1 = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/waveform/")
                self.assertEqual(w1.status_code, status.HTTP_200_OK)
                self.assertEqual(w1.json()["bins"], 120)
                self.assertFalse(w1.json()["cached"])

                w2 = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/waveform/")
                self.assertEqual(w2.status_code, status.HTTP_200_OK)
                self.assertTrue(w2.json()["cached"])

                # Workspace returns scenes, V2+V3 masters, lyrics content, and release preview data
                ws = self.client.get(f"/api/v1/projects/{self.project.pk}/workspace/")
                self.assertEqual(ws.status_code, status.HTTP_200_OK)
                data = ws.json()
                self.assertEqual(data["video"]["scene_count"], 2)
                self.assertEqual(data["video"]["scenes"][0]["scene_title"], "Dawn Mist")
                self.assertEqual([m["variant"] for m in data["video"]["masters"]], ["v3", "v2"])
                self.assertIn("Mist over the water", data["creative"]["lyrics_versions"][0]["content"])
                self.assertEqual(data["release"]["status"], ReleasePackageStatus.APPROVED)
                self.assertEqual(data["release"]["pinned_comment"], "Welcome")
        finally:
            shutil.rmtree(tmp_media, ignore_errors=True)

    def test_waveform_missing_audio_returns_404(self):
        self.client.force_authenticate(user=self.owner)
        resp = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/waveform/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
