from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from agents.release_studio import generate_and_validate_release_thumbnail
from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    ReleasePackageStatus,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeReleasePackage,
)


class _StubImageProvider:
    def check_health(self):
        return {"status": "configured", "message": "stub ok"}

    def generate_image(self, prompt: str, dest_path: str, aspect_ratio: str = "16:9") -> str:
        path = Path(dest_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Create a high-contrast 1280x720 image so ThumbnailValidationAgent passes readability
        img = Image.new("RGB", (1280, 720), (18, 24, 48))
        for x in range(0, 1280, 2):
            for y in range(240, 480, 4):
                img.putpixel((x, y), (240, 195, 95))
        img.save(path, format="PNG")
        return str(path)


class ReleaseStudioPhaseE743Tests(APITestCase):
    def setUp(self):
        self.operator = User.objects.create_user(
            username="studio_op", password="pw", is_staff=True
        )
        self.viewer = User.objects.create_user(
            username="regular_user", password="pw", is_staff=False
        )
        self.project = ProductionProject.objects.create(
            pk=18,
            owner=self.viewer,
            title="Echoes of Dawn",
            language="English",
            target_genre="Cinematic Atmospheric",
            creative_brief="A quiet journey from pre-dawn stillness to golden sunrise.",
            current_state=PipelineState.VIDEO_GENERATION,
        )
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Echoes of Dawn",
            language="English",
            genre="Cinematic Atmospheric",
            emotional_theme="Reflection to Inner Transformation",
            mood="Reflective, Hopeful, Serene",
            is_selected=True,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            song_idea=self.idea,
            version_number=1,
            language="English",
            content="[Verse 1]\nSoft mist rises on the river...",
            is_approved=True,
        )
        self.mg = MusicGeneration.objects.create(
            pk=14,
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            duration_seconds=180.0,
            audio_file_path="media/projects/18/audio/echoes_v1.wav",
            is_approved=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.av = AudioValidation.objects.create(
            pk=11,
            music_generation=self.mg,
            passed=True,
            overall_score=92.0,
        )
        self.sb = VideoStoryboard.objects.create(
            pk=9,
            project=self.project,
            music_generation=self.mg,
            version_number=1,
            visual_style="Dawn riverside journey",
            is_approved=True,
        )
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            version_number=3,
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )

    def _create_assembly_file(self, media_root: str, filename: str) -> Path:
        p = Path(media_root) / "projects" / "18" / "assembly" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"FAKE_MP4_MASTER_BYTES")
        return p

    def test_release_creation_project18_and_duplicate_prevention(self):
        with self.settings(MEDIA_ROOT=str(Path("tmp_test_media_p18").resolve())):
            media_root = str(Path("tmp_test_media_p18").resolve())
            v3_path = self._create_assembly_file(media_root, "echoes_final_v3.mp4")
            try:
                self.client.force_authenticate(user=self.operator)
                resp = self.client.post("/api/v1/projects/18/release/")
                self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
                data = resp.json()
                self.assertEqual(data["project"], 18)
                self.assertEqual(data["music_generation"], 14)
                self.assertEqual(data["audio_validation"], 11)
                self.assertEqual(data["storyboard"], 9)
                self.assertEqual(data["video_master_label"], "V3 Clean Master")
                self.assertEqual(data["status"], ReleasePackageStatus.DRAFT)
                self.assertEqual(len(data["versions"]), 1)

                # Duplicate creation must be prevented
                dup = self.client.post("/api/v1/projects/18/release/")
                self.assertEqual(dup.status_code, status.HTTP_409_CONFLICT)

                # When V4 candidate becomes available, refresh-assets upgrades to V4
                self._create_assembly_file(media_root, "echoes_final_v4.mp4")
                ref = self.client.post("/api/v1/projects/18/release/refresh-assets/")
                self.assertEqual(ref.status_code, status.HTTP_200_OK)
                self.assertEqual(ref.json()["video_master_label"], "V4 Clean Master")
                self.assertEqual(len(ref.json()["versions"]), 2)
            finally:
                import shutil

                shutil.rmtree(v3_path.parents[3], ignore_errors=True)

    def test_missing_assets_block_approval_and_publish(self):
        empty_proj = ProductionProject.objects.create(
            owner=self.viewer,
            title="Incomplete Song",
            language="English",
            target_genre="Ambient",
        )
        self.client.force_authenticate(user=self.operator)
        resp = self.client.post(f"/api/v1/projects/{empty_proj.pk}/release/")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertLess(data["readiness_score"], 100.0)
        self.assertGreater(len(data["missing_requirements"]), 0)

        # Approval blocked due to missing requirements
        appr = self.client.post(
            f"/api/v1/projects/{empty_proj.pk}/release/status/",
            {"status": "approved"},
            format="json",
        )
        self.assertEqual(appr.status_code, status.HTTP_400_BAD_REQUEST)

    def test_creative_engine_versions_thumbnail_disclosure_and_approval_safety(self):
        tmp_media = str(Path("tmp_test_media_e743").resolve())
        with override_settings(MEDIA_ROOT=tmp_media):
            self._create_assembly_file(tmp_media, "echoes_final_v3.mp4")
            try:
                self.client.force_authenticate(user=self.operator)
                self.client.post("/api/v1/projects/18/release/")

                # Generate creative metadata (zero-cost deterministic fallback)
                with patch("agents.release_studio._try_zero_cost_llm", return_value=None):
                    gen = self.client.post(
                        "/api/v1/projects/18/release/generate-creative/",
                        {"prefer_llm": False},
                        format="json",
                    )
                self.assertEqual(gen.status_code, status.HTTP_200_OK)
                gdata = gen.json()
                self.assertTrue(gdata["youtube_title"])
                self.assertGreaterEqual(len(gdata["title_options"]), 3)
                self.assertTrue(any(opt.get("recommended") for opt in gdata["title_options"]))
                self.assertTrue(gdata["shorts_title"])
                self.assertTrue(gdata["community_post"])
                self.assertTrue(gdata["pinned_comment"])
                self.assertEqual(len(gdata["versions"]), 2)

                # Manual metadata edit creates v3 while preserving v1 and v2
                edit = self.client.patch(
                    "/api/v1/projects/18/release/metadata/",
                    {"youtube_title": "Echoes of Dawn — Official Sunrise Video"},
                    format="json",
                )
                self.assertEqual(edit.status_code, status.HTTP_200_OK)
                self.assertEqual(len(edit.json()["versions"]), 3)

                # Generate & validate 1280x720 thumbnail using stubbed GeminiImageProvider
                pkg = YouTubeReleasePackage.objects.get(project_id=18)
                th_res = generate_and_validate_release_thumbnail(
                    pkg,
                    actor="studio_op",
                    concept_name="Golden Sunrise",
                    image_provider=_StubImageProvider(),
                )
                self.assertTrue(th_res["success"])
                thumb = Thumbnail.objects.get(pk=th_res["thumbnail_id"])
                self.assertEqual((thumb.width, thumb.height), (1280, 720))
                self.assertEqual(thumb.aspect_ratio, "16:9")
                self.assertTrue(thumb.validation_passed)

                # Confirm AI disclosure
                disc = self.client.post(
                    "/api/v1/projects/18/release/disclosure/",
                    {"confirmed": True, "ai_disclosure_required": True},
                    format="json",
                )
                self.assertEqual(disc.status_code, status.HTTP_200_OK)
                self.assertTrue(disc.json()["ai_disclosure_confirmed"])
                self.assertEqual(disc.json()["readiness_score"], 100.0)

                # Direct transition to published via /status/ is forbidden
                bad_pub = self.client.post(
                    "/api/v1/projects/18/release/status/",
                    {"status": "published"},
                    format="json",
                )
                self.assertEqual(bad_pub.status_code, status.HTTP_403_FORBIDDEN)

                # Non-operator cannot approve or authorize publish
                self.client.force_authenticate(user=self.viewer)
                non_op_appr = self.client.post(
                    "/api/v1/projects/18/release/status/",
                    {"status": "approved"},
                    format="json",
                )
                self.assertEqual(non_op_appr.status_code, status.HTTP_403_FORBIDDEN)
                non_op_pub = self.client.post("/api/v1/projects/18/release/authorize-publish/")
                self.assertEqual(non_op_pub.status_code, status.HTTP_403_FORBIDDEN)

                # Operator cannot authorize publish before human approval
                self.client.force_authenticate(user=self.operator)
                pre_pub = self.client.post("/api/v1/projects/18/release/authorize-publish/")
                self.assertEqual(pre_pub.status_code, status.HTTP_400_BAD_REQUEST)

                # Operator approves, then authorizes publish separately
                appr = self.client.post(
                    "/api/v1/projects/18/release/status/",
                    {"status": "approved", "notes": "Verified all masters and disclosure."},
                    format="json",
                )
                self.assertEqual(appr.status_code, status.HTTP_200_OK)
                self.assertEqual(appr.json()["approved_by"], "studio_op")

                auth_pub = self.client.post("/api/v1/projects/18/release/authorize-publish/")
                self.assertEqual(auth_pub.status_code, status.HTTP_200_OK)
                self.assertEqual(auth_pub.json()["status"], ReleasePackageStatus.PUBLISH_AUTHORIZED)
                self.assertEqual(auth_pub.json()["published_authorized_by"], "studio_op")
                self.assertGreaterEqual(len(auth_pub.json()["audit_logs"]), 5)
            finally:
                import shutil

                shutil.rmtree(tmp_media, ignore_errors=True)
