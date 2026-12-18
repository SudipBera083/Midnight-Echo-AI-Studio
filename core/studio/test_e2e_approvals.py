from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    SEOData,
    SongIdea,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    VideoValidation,
)
from studio.state_machine import check_prerequisite_gate


class HumanApprovalWorkflowE2ETests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.non_staff = User.objects.create_user(username="regular", password="pw", is_staff=False)
        self.staff = User.objects.create_user(username="approver", password="pw", is_staff=True)
        self.project = ProductionProject.objects.create(
            title="Approval Gate Track",
            language="English",
            target_genre="Lo-Fi",
            owner=self.non_staff,
        )
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Approval Track",
            language="English",
            genre="Lo-Fi",
            emotional_theme="Calm",
            target_audience="All",
            storyline="Rain",
            mood="Chill",
            musical_direction="Keys",
            opportunity_score=90,
            rank=1,
            is_selected=True,
        )

    def test_full_approval_lifecycle_and_gate_enforcement(self):
        # 1. Lyrics approval gate
        lv = LyricsVersion.objects.create(
            project=self.project,
            song_idea=self.idea,
            version_number=1,
            language="English",
            model_used="test",
            content="INTRO\nRain",
            is_approved=False,
        )
        LyricsValidation.objects.create(lyrics_version=lv, critic_model="test", overall_score=90.0, passed=True)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.MUSIC_GENERATION)
        self.assertFalse(ok)

        self.client.force_authenticate(user=self.staff)
        res = self.client.post(f"/api/v1/lyrics-versions/{lv.pk}/approve/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        lv.refresh_from_db()
        self.assertTrue(lv.is_approved)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.MUSIC_GENERATION)
        self.assertTrue(ok)

        # 2. Music approval gate & force=True non-staff rejection
        mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=lv,
            version_number=1,
            provider_name="lyria",
            model_used="lyria",
            genre="Lo-Fi",
            bpm=80,
            vocal_style="Soft",
            instruments=["piano"],
            mood="Chill",
            generation_prompt="Rain",
            status=ExecutionStatus.COMPLETED,
        )
        # Missing AudioValidation blocks approval even with force=True for non-staff
        self.client.force_authenticate(user=self.non_staff)
        blocked = self.client.post(f"/api/v1/music-generations/{mg.pk}/approve/", {"force": True}, format="json")
        self.assertEqual(blocked.status_code, status.HTTP_403_FORBIDDEN)
        mg.refresh_from_db()
        self.assertFalse(mg.is_approved)

        # Adding AudioValidation allows approval and preserves actor/timestamp
        AudioValidation.objects.create(music_generation=mg, file_integrity_ok=True, duration_seconds=60.0, overall_score=92.0, passed=True)
        self.client.force_authenticate(user=self.staff)
        approved_mg = self.client.post(f"/api/v1/music-generations/{mg.pk}/approve/", {}, format="json")
        self.assertEqual(approved_mg.status_code, status.HTTP_200_OK)
        mg.refresh_from_db()
        self.assertTrue(mg.is_approved)
        self.assertEqual(mg.approved_by, "approver")
        self.assertIsNotNone(mg.approved_at)

        # 3. Video approval gate
        sb = VideoStoryboard.objects.create(project=self.project, music_generation=mg, is_approved=True)
        vg = VideoGeneration.objects.create(project=self.project, storyboard=sb, music_generation=mg, status=ExecutionStatus.COMPLETED)
        VideoValidation.objects.create(video_generation=vg, file_integrity_ok=True, overall_score=91.0, passed=True)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.THUMBNAIL_GENERATION)
        self.assertFalse(ok)

        res_vg = self.client.post(f"/api/v1/video-generations/{vg.pk}/approve/")
        self.assertEqual(res_vg.status_code, status.HTTP_200_OK)
        vg.refresh_from_db()
        self.assertTrue(vg.is_approved)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.THUMBNAIL_GENERATION)
        self.assertTrue(ok)

        # 4. Thumbnail selection + SEO validation/approval + Final approval gate
        th = Thumbnail.objects.create(project=self.project, prompt="Cover", status=ExecutionStatus.COMPLETED, validation_passed=True)
        seo = SEOData.objects.create(
            project=self.project,
            youtube_title="Approval Track Official Audio",
            description="Official music video and lyrics for Approval Track on Midnight Echo AI Studio.",
            tags=["lofi", "music", "ambient", "chill", "study"],
            hashtags=["#lofi", "#music"],
        )
        self.client.post(f"/api/v1/thumbnails/{th.pk}/select/")
        val_seo = self.client.post(f"/api/v1/seo-data/{seo.pk}/validate/")
        self.assertEqual(val_seo.status_code, status.HTTP_200_OK)
        app_seo = self.client.post(f"/api/v1/seo-data/{seo.pk}/approve/")
        self.assertEqual(app_seo.status_code, status.HTTP_200_OK)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.YOUTUBE_UPLOAD)
        self.assertFalse(ok)  # Still blocked until final_approved + approved PublishingJob

        pub_res = self.client.post(
            f"/api/v1/projects/{self.project.pk}/approve-publishing/",
            {"visibility": "private"},
            format="json",
        )
        self.assertEqual(pub_res.status_code, status.HTTP_200_OK)
        self.project.refresh_from_db()
        self.assertTrue(self.project.final_approved)
        ok, _ = check_prerequisite_gate(self.project, PipelineState.YOUTUBE_UPLOAD)
        self.assertTrue(ok)
