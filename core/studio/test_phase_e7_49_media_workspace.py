from __future__ import annotations

from pathlib import Path
import shutil

from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoStoryboard,
)


class MediaWorkspacePhaseE749Tests(APITestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            username="media_op", password="pw", is_staff=True
        )
        self.owner = User.objects.create_user(
            username="media_owner", password="pw", is_staff=False
        )
        self.other = User.objects.create_user(
            username="media_other", password="pw", is_staff=False
        )
        self.project = ProductionProject.objects.create(
            owner=self.owner,
            title="Workspace Media Test",
            language="English",
            target_genre="Ambient",
            current_state=PipelineState.VIDEO_STORYBOARD,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Lyrics body",
            is_approved=True,
        )
        self.sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=MusicGeneration.objects.create(
                project=self.project,
                lyrics_version=self.lyrics,
                version_number=1,
                duration_seconds=162.35,
                audio_file_path="",
                is_approved=True,
                status=ExecutionStatus.COMPLETED,
            ),
            version_number=1,
            is_approved=True,
        )
        self.mg = self.sb.music_generation
        self.av = AudioValidation.objects.create(
            music_generation=self.mg, passed=True, overall_score=100.0
        )

    def test_media_streaming_range_permissions_and_workspace(self):
        tmp_media = Path("tmp_test_media_e749").resolve()
        try:
            audio_file = tmp_media / "projects" / str(self.project.pk) / "music" / "dawn_tide.mp3"
            audio_file.parent.mkdir(parents=True, exist_ok=True)
            audio_file.write_bytes(b"ID3" + b"\x00" * 100)
            self.mg.audio_file_path = str(audio_file)
            self.mg.save(update_fields=["audio_file_path"])

            v3_file = tmp_media / "projects" / str(self.project.pk) / "assembly" / "proj_final_v3.mp4"
            v3_file.parent.mkdir(parents=True, exist_ok=True)
            v3_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 100)

            with override_settings(MEDIA_ROOT=str(tmp_media), USE_X_ACCEL_REDIRECT=False):
                # Unauthenticated rejected
                unauth = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/stream/")
                self.assertIn(unauth.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

                # Non-owner non-operator rejected
                self.client.force_authenticate(user=self.other)
                forb = self.client.get(f"/api/v1/media/audio/{self.mg.pk}/stream/")
                self.assertEqual(forb.status_code, status.HTTP_403_FORBIDDEN)

                # Owner can stream with HTTP Range (206 Partial Content)
                self.client.force_authenticate(user=self.owner)
                ranged_audio = self.client.get(
                    f"/api/v1/media/audio/{self.mg.pk}/stream/",
                    HTTP_RANGE="bytes=0-9",
                )
                self.assertEqual(ranged_audio.status_code, status.HTTP_206_PARTIAL_CONTENT)
                self.assertTrue(ranged_audio["Content-Range"].startswith("bytes 0-9/"))
                self.assertEqual(ranged_audio["Accept-Ranges"], "bytes")

                # Video V3 Range streaming
                ranged_video = self.client.get(
                    f"/api/v1/media/video/{self.project.pk}/v3/stream/",
                    HTTP_RANGE="bytes=0-15",
                )
                self.assertEqual(ranged_video.status_code, status.HTTP_206_PARTIAL_CONTENT)

                # Missing V4 returns 404
                missing_v4 = self.client.get(f"/api/v1/media/video/{self.project.pk}/v4/stream/")
                self.assertEqual(missing_v4.status_code, status.HTTP_404_NOT_FOUND)

                # Path traversal / invalid variant blocked
                bad_var = self.client.get(f"/api/v1/media/video/{self.project.pk}/..%2fsecrets/stream/")
                self.assertEqual(bad_var.status_code, status.HTTP_404_NOT_FOUND)

                # Media library returns real assets without raw filesystem paths
                lib = self.client.get("/api/v1/media/library/")
                self.assertEqual(lib.status_code, status.HTTP_200_OK)
                items = lib.json()["items"]
                self.assertEqual(len(items), 2)
                raw_json = str(items)
                self.assertNotIn("tmp_test_media_e749", raw_json)

                # Project workspace detail returns Creative, Music, Video, Release
                ws = self.client.get(f"/api/v1/projects/{self.project.pk}/workspace/")
                self.assertEqual(ws.status_code, status.HTTP_200_OK)
                wdata = ws.json()
                self.assertEqual(len(wdata["music"]["generations"]), 1)
                self.assertEqual(len(wdata["video"]["masters"]), 1)
                self.assertEqual(wdata["video"]["masters"][0]["variant"], "v3")
        finally:
            shutil.rmtree(tmp_media, ignore_errors=True)
