from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from studio.models import (
    AgentExecution,
    AudioValidation,
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoScene,
    VideoStoryboard,
)


class PhaseE733StoryboardApprovalTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.operator = User.objects.create_user(username="e733_op", password="pw", is_staff=True)
        self.operator2 = User.objects.create_user(username="e733_op2", password="pw", is_staff=True)
        self.regular_user = User.objects.create_user(username="e733_user", password="pw", is_staff=False)
        self.project = ProductionProject.objects.create(
            title="E7.33 Storyboard Project",
            owner=self.regular_user,
            current_state=PipelineState.VIDEO_STORYBOARD,
        )
        self.lv = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Approved Lyrics",
            is_approved=True,
        )
        self.mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=1,
            genre="Ambient Acoustic",
            bpm=76,
            status=ExecutionStatus.PENDING,
            is_selected=True,
            is_approved=True,
        )
        self.val = AudioValidation.objects.create(
            music_generation=self.mg,
            file_integrity_ok=True,
            duration_seconds=24.0,
            sample_rate=44100,
            channels=2,
            overall_score=100.0,
            passed=True,
        )
        self.job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.COMPLETED,
        )
        self.sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=1,
            total_duration_seconds=24.0,
            is_approved=False,
        )
        self.sc1 = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=12.0,
            visual_description="Scene 1",
            video_prompt="Prompt 1",
        )
        self.sc2 = VideoScene.objects.create(
            storyboard=self.sb,
            scene_number=2,
            start_time_seconds=12.0,
            end_time_seconds=24.0,
            visual_description="Scene 2",
            video_prompt="Prompt 2",
        )
        self.client = APIClient()

    def test_storyboard_approval_auth_idempotency_and_isolation(self):
        url = f"/api/v1/video-storyboards/{self.sb.pk}/approve/"

        # 3. Unauthenticated rejected
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_401_UNAUTHORIZED)

        # 4. Non-operator owner rejected (403)
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        # Direct PATCH is_approved rejected even for operator
        self.client.force_authenticate(user=self.operator)
        res_patch = self.client.patch(
            f"/api/v1/video-storyboards/{self.sb.pk}/",
            {"is_approved": True},
            format="json",
        )
        self.assertEqual(res_patch.status_code, status.HTTP_403_FORBIDDEN)

        # 1 & 2. Successful approval with actor and timestamp
        res = self.client.post(url, {"notes": "Creative Director approved"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["is_approved"])
        self.assertEqual(res.data["approved_by"], "e733_op")
        self.assertIsNotNone(res.data["approved_at"])
        self.assertFalse(res.data["idempotent"])
        self.assertTrue(
            AgentExecution.objects.filter(project=self.project, agent_name="StoryboardApprovalAudit").exists()
        )

        # 8. Idempotent retry by same actor
        res_idem = self.client.post(url, {}, format="json")
        self.assertEqual(res_idem.status_code, status.HTTP_200_OK)
        self.assertTrue(res_idem.data["idempotent"])

        # 7. Duplicate approval by different actor rejected + second storyboard rejected
        self.client.force_authenticate(user=self.operator2)
        res_diff_actor = self.client.post(url, {}, format="json")
        self.assertEqual(res_diff_actor.status_code, status.HTTP_400_BAD_REQUEST)

        sb2 = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=2,
            total_duration_seconds=12.0,
        )
        VideoScene.objects.create(
            storyboard=sb2,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=12.0,
            visual_description="V2",
            video_prompt="V2",
        )
        res_sb2 = self.client.post(f"/api/v1/video-storyboards/{sb2.pk}/approve/", {}, format="json")
        self.assertEqual(res_sb2.status_code, status.HTTP_400_BAD_REQUEST)

        # 9. No unintended Project, Job, MG, or VideoScene changes
        self.project.refresh_from_db()
        self.job.refresh_from_db()
        self.mg.refresh_from_db()
        self.sc1.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.VIDEO_STORYBOARD)
        self.assertEqual(self.job.status, DesktopJobStatus.COMPLETED)
        self.assertTrue(self.mg.is_approved)
        self.assertFalse(self.sc1.is_approved)

    def test_invalid_empty_and_bad_timing_storyboards_rejected(self):
        self.client.force_authenticate(user=self.operator)

        # 5. Missing/invalid storyboard
        self.assertEqual(
            self.client.post("/api/v1/video-storyboards/999999/approve/", {}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # 6. Empty storyboard
        empty_sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=2,
            total_duration_seconds=0.0,
        )
        res_empty = self.client.post(f"/api/v1/video-storyboards/{empty_sb.pk}/approve/", {}, format="json")
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Gap/invalid timing storyboard
        gap_sb = VideoStoryboard.objects.create(
            project=self.project,
            music_generation=self.mg,
            version_number=3,
            total_duration_seconds=24.0,
        )
        VideoScene.objects.create(
            storyboard=gap_sb,
            scene_number=1,
            start_time_seconds=0.0,
            end_time_seconds=10.0,
            visual_description="S1",
            video_prompt="P1",
        )
        VideoScene.objects.create(
            storyboard=gap_sb,
            scene_number=2,
            start_time_seconds=12.0,
            end_time_seconds=24.0,
            visual_description="S2",
            video_prompt="P2",
        )
        res_gap = self.client.post(f"/api/v1/video-storyboards/{gap_sb.pk}/approve/", {}, format="json")
        self.assertEqual(res_gap.status_code, status.HTTP_400_BAD_REQUEST)
