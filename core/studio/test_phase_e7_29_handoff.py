import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from studio.desktop_jobs import (
    complete_desktop_job_from_approved_generation,
    handoff_approved_audio_to_video_storyboard,
)
from studio.models import (
    AudioValidation,
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
)
from studio.state_machine import can_transition


class PhaseE729HandoffAndCompletionTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.operator = User.objects.create_user(username="e729_op", password="pw", is_staff=True)
        self.regular_user = User.objects.create_user(username="e729_user", password="pw", is_staff=False)
        self.project = ProductionProject.objects.create(title="E7.29 Handoff Project", owner=self.operator)
        self.other_project = ProductionProject.objects.create(title="E7.29 Other Project", owner=self.operator)
        self.other_lv = LyricsVersion.objects.create(
            project=self.other_project,
            version_number=1,
            language="English",
            content="Other Lyrics",
            is_approved=True,
        )
        self.other_job = DesktopAutomationJob.objects.create(
            project=self.other_project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
        )

        self._tmp = tempfile.TemporaryDirectory()
        self.audio_file = Path(self._tmp.name) / "v2_master.mp3"
        self.audio_file.write_bytes(b"ID3-valid-audio-bytes" * 32)

        self.lv = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Approved Dawn Lyrics",
            is_approved=True,
        )
        self.mg1 = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=1,
            genre="Ambient Acoustic",
            bpm=76,
            generation_prompt="V1 prompt",
            status=ExecutionStatus.COMPLETED,
            is_selected=False,
            is_approved=False,
        )
        self.mg2 = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=2,
            genre="Ambient Acoustic",
            bpm=76,
            generation_prompt="V2 prompt",
            status=ExecutionStatus.PENDING,
            audio_file_path=str(self.audio_file),
            is_selected=True,
            is_approved=True,
        )
        self.val = AudioValidation.objects.create(
            music_generation=self.mg2,
            file_integrity_ok=True,
            duration_seconds=162.35,
            sample_rate=44100,
            channels=2,
            overall_score=100.0,
            passed=True,
        )
        self.job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            retrieved_lyrics="Approved Dawn Lyrics",
            retrieved_prompt="V1 prompt",
            action_log=[{"step": "initial", "message": "Prior history"}],
        )
        self.client = APIClient()

    def tearDown(self):
        self._tmp.cleanup()

    def test_global_state_machine_still_blocks_arbitrary_jump_without_handoff_flag(self):
        allowed, _reason = can_transition(self.project, PipelineState.VIDEO_STORYBOARD)
        self.assertFalse(allowed)

    def test_valid_handoff_idempotency_and_job_completion_without_duplication(self):
        handoff_url = f"/api/v1/projects/{self.project.pk}/audio-handoff/"
        complete_url = f"/api/v1/desktop-jobs/{self.job.pk}/complete-with-approved/"

        # Unauthorized / forbidden checks
        self.assertEqual(
            self.client.post(handoff_url, {"music_generation_id": self.mg2.pk}, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(
            self.client.post(handoff_url, {"music_generation_id": self.mg2.pk}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(complete_url, {"music_generation_id": self.mg2.pk}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.force_authenticate(user=self.operator)
        mg_count_before = MusicGeneration.objects.filter(project=self.project).count()

        # Valid handoff
        res_h = self.client.post(handoff_url, {"music_generation_id": self.mg2.pk}, format="json")
        self.assertEqual(res_h.status_code, status.HTTP_200_OK)
        self.assertEqual(res_h.data["current_state"], PipelineState.VIDEO_STORYBOARD)
        self.assertFalse(res_h.data["idempotent"])
        self.assertEqual(res_h.data["handoff"]["actor"], "e729_op")
        self.assertEqual(res_h.data["handoff"]["source_state"], PipelineState.IDEA_RESEARCH)
        self.assertEqual(res_h.data["handoff"]["destination_state"], PipelineState.VIDEO_STORYBOARD)
        self.assertEqual(res_h.data["handoff"]["lyrics_version_id"], self.lv.pk)
        self.assertEqual(res_h.data["handoff"]["music_generation_id"], self.mg2.pk)

        # Idempotent duplicate handoff
        res_h2 = self.client.post(handoff_url, {"music_generation_id": self.mg2.pk}, format="json")
        self.assertEqual(res_h2.status_code, status.HTTP_200_OK)
        self.assertTrue(res_h2.data["idempotent"])

        # Different generation handoff rejected
        res_h_diff = self.client.post(handoff_url, {"music_generation_id": self.mg1.pk}, format="json")
        self.assertEqual(res_h_diff.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid non-duplicating job completion
        res_c = self.client.post(complete_url, {"music_generation_id": self.mg2.pk}, format="json")
        self.assertEqual(res_c.status_code, status.HTTP_200_OK, msg=getattr(res_c, "data", ""))
        self.assertFalse(res_c.data["idempotent"])
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, DesktopJobStatus.COMPLETED)
        self.assertEqual(self.job.imported_asset_id, str(self.mg2.pk))
        self.assertEqual(self.job.input_payload.get("completed_by"), "e729_op")
        self.assertEqual(len(self.job.action_log), 2)
        self.assertEqual(self.job.action_log[0]["step"], "initial")

        # Never created a duplicate MusicGeneration
        self.assertEqual(MusicGeneration.objects.filter(project=self.project).count(), mg_count_before)

        # Idempotent duplicate job completion
        res_c2 = self.client.post(complete_url, {"music_generation_id": self.mg2.pk}, format="json")
        self.assertEqual(res_c2.status_code, status.HTTP_200_OK)
        self.assertTrue(res_c2.data["idempotent"])

        # Conflicting completion with different generation rejected
        res_c_diff = self.client.post(complete_url, {"music_generation_id": self.mg1.pk}, format="json")
        self.assertEqual(res_c_diff.status_code, status.HTTP_400_BAD_REQUEST)

        # Protected resources untouched
        self.mg1.refresh_from_db()
        self.assertFalse(self.mg1.is_approved)
        self.assertEqual(self.other_project.current_state, PipelineState.IDEA_RESEARCH)

    def test_handoff_and_completion_validation_guards_and_rollback(self):
        # Missing approved lyrics
        self.lv.is_approved = False
        self.lv.save(update_fields=["is_approved"])
        with self.assertRaisesRegex(ValueError, "approved LyricsVersion"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.lv.is_approved = True
        self.lv.save(update_fields=["is_approved"])

        # Unselected generation
        self.mg2.is_selected = False
        self.mg2.save(update_fields=["is_selected"])
        with self.assertRaisesRegex(ValueError, "selected"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.mg2.is_selected = True
        self.mg2.save(update_fields=["is_selected"])

        # Unapproved generation
        self.mg2.is_approved = False
        self.mg2.save(update_fields=["is_approved"])
        with self.assertRaisesRegex(ValueError, "approved"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.mg2.is_approved = True
        self.mg2.save(update_fields=["is_approved"])

        # Failed AudioValidation
        self.val.passed = False
        self.val.save(update_fields=["passed"])
        with self.assertRaisesRegex(ValueError, "AudioValidation"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.val.passed = True
        self.val.save(update_fields=["passed"])

        # Wrong project association
        with self.assertRaisesRegex(ValueError, "does not belong"):
            handoff_approved_audio_to_video_storyboard(self.other_project.pk, generation_id=self.mg2.pk, actor="op")
        with self.assertRaises(LookupError):
            complete_desktop_job_from_approved_generation(self.job.pk, generation_id=self.mg2.pk + 9999, actor="op")
        mg_other = MusicGeneration.objects.create(
            project=self.other_project,
            lyrics_version=self.lv,
            version_number=1,
            genre="Ambient Acoustic",
            bpm=76,
            is_selected=True,
            is_approved=True,
        )
        with self.assertRaisesRegex(ValueError, "does not belong"):
            complete_desktop_job_from_approved_generation(self.job.pk, generation_id=mg_other.pk, actor="op")

        # Missing audio file on disk
        self.mg2.audio_file_path = "/nonexistent/missing.mp3"
        self.mg2.save(update_fields=["audio_file_path"])
        with self.assertRaisesRegex(ValueError, "does not exist"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.mg2.audio_file_path = str(self.audio_file)
        self.mg2.save(update_fields=["audio_file_path"])

        # Invalid source state
        self.project.current_state = PipelineState.LYRICS_GENERATION
        self.project.save(update_fields=["current_state"])
        with self.assertRaisesRegex(ValueError, "IDEA_RESEARCH"):
            handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.project.current_state = PipelineState.IDEA_RESEARCH
        self.project.save(update_fields=["current_state"])

        # Transaction rollback if metadata save fails after transition
        with patch.object(ProductionProject, "save", side_effect=RuntimeError("simulated DB failure")):
            with self.assertRaises(RuntimeError):
                handoff_approved_audio_to_video_storyboard(self.project.pk, generation_id=self.mg2.pk, actor="op")
        self.project.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.IDEA_RESEARCH)
