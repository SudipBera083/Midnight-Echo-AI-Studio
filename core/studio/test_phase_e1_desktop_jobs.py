import math
import struct
import tempfile
import wave
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoGeneration,
)


def _write_dummy_wav(path: Path, duration_sec: float = 1.0, sample_rate: int = 44100) -> None:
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


class PhaseE1DesktopAutomationJobTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="pe1_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="pe1_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.media_tmp = Path(self.tmpdir.name) / "media"
        self.media_tmp.mkdir(parents=True, exist_ok=True)

        self.project = ProductionProject.objects.create(
            title="Desktop Agent Test Song",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )
        self.other_project = ProductionProject.objects.create(
            title="Other Desktop Project",
            language="English",
            owner=self.regular_user,
        )

    def test_permissions_and_forbidden_credential_payloads(self):
        url = f"/api/v1/projects/{self.project.pk}/desktop-jobs/"

        # 401 unauthenticated
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.post(url, {"song_idea": "test"}, format="json").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/desktop-jobs/next/").status_code, 401)

        # 403 non-operator
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {"song_idea": "test"}, format="json").status_code, 403)
        self.assertEqual(self.client.get("/api/v1/desktop-jobs/next/").status_code, 403)

        # Reject cookies / passwords / tokens
        self.client.force_authenticate(user=self.operator)
        res_cookie = self.client.post(
            url,
            {"input_payload": {"song_idea": "test", "cookies": "session=abc"}},
            format="json",
        )
        self.assertEqual(res_cookie.status_code, status.HTTP_400_BAD_REQUEST)

        res_pw = self.client.post(
            url,
            {"input_payload": {"password": "secret"}},
            format="json",
        )
        self.assertEqual(res_pw.status_code, status.HTTP_400_BAD_REQUEST)

    def test_job_creation_atomic_claiming_duplicate_prevention_heartbeat_and_pauses(self):
        self.client.force_authenticate(user=self.operator)
        res_create = self.client.post(
            f"/api/v1/projects/{self.project.pk}/desktop-jobs/",
            {
                "job_type": DesktopJobType.FULL_SONG_LOOP,
                "input_payload": {"song_idea": "Devotional song on Lord Rama"},
                "chatgpt_project_url": "https://chatgpt.com/g/g-p-example/project",
                "gemini_url": "https://gemini.google.com/app",
            },
            format="json",
        )
        self.assertEqual(res_create.status_code, status.HTTP_201_CREATED)
        job_id = res_create.data["id"]
        self.assertEqual(res_create.data["status"], DesktopJobStatus.QUEUED)

        # Atomic claim #1 succeeds
        res_claim1 = self.client.get("/api/v1/desktop-jobs/next/?agent_name=win-agent-1")
        self.assertEqual(res_claim1.status_code, status.HTTP_200_OK)
        self.assertEqual(res_claim1.data["job"]["id"], job_id)
        self.assertEqual(res_claim1.data["job"]["status"], DesktopJobStatus.RUNNING)
        self.assertEqual(res_claim1.data["job"]["attempt_count"], 1)
        self.assertEqual(res_claim1.data["job"]["claimed_by"], "win-agent-1")

        # Duplicate claim prevention: second claim returns None
        res_claim2 = self.client.get("/api/v1/desktop-jobs/next/?agent_name=win-agent-2")
        self.assertEqual(res_claim2.status_code, status.HTTP_200_OK)
        self.assertIsNone(res_claim2.data["job"])

        # Heartbeat updates progress & redacts sensitive strings in logs
        res_hb = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/heartbeat/",
            {
                "current_step": "chatgpt_generating",
                "action_log": [{"step": "submit", "message": "Submitted idea AIzaSySecretKey1234567890"}],
                "retrieved_lyrics": "[Verse 1]\nराम नाम",
                "retrieved_prompt": "Create a 75 BPM Hindi devotional track",
            },
            format="json",
        )
        self.assertEqual(res_hb.status_code, status.HTTP_200_OK)
        self.assertEqual(res_hb.data["current_step"], "chatgpt_generating")
        self.assertNotIn("AIzaSySecretKey1234567890", str(res_hb.data["action_log"]))

        # Cross-project access check -> 404
        res_cross = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/heartbeat/",
            {"project_id": self.other_project.pk, "current_step": "x"},
            format="json",
        )
        self.assertEqual(res_cross.status_code, status.HTTP_404_NOT_FOUND)

        # Pause for login
        res_login = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/pause-for-human/",
            {"status": DesktopJobStatus.WAITING_FOR_LOGIN, "reason": "Google MFA prompt appeared."},
            format="json",
        )
        self.assertEqual(res_login.status_code, status.HTTP_200_OK)
        self.assertEqual(res_login.data["status"], DesktopJobStatus.WAITING_FOR_LOGIN)

        # Invalid transition: WAITING_FOR_LOGIN -> WAITING_FOR_HUMAN_FEEDBACK directly -> 400
        res_bad_trans = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/pause-for-human/",
            {"status": DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK},
            format="json",
        )
        self.assertEqual(res_bad_trans.status_code, status.HTTP_400_BAD_REQUEST)

        # Resume from login via heartbeat
        res_resume = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/heartbeat/",
            {"current_step": "gemini_submitting", "resume_from_login": True},
            format="json",
        )
        self.assertEqual(res_resume.status_code, status.HTTP_200_OK)
        self.assertEqual(res_resume.data["status"], DesktopJobStatus.RUNNING)

        # Pause for human feedback
        res_fb_pause = self.client.post(
            f"/api/v1/desktop-jobs/{job_id}/pause-for-human/",
            {"status": DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK, "reason": "Track ready for review."},
            format="json",
        )
        self.assertEqual(res_fb_pause.status_code, status.HTTP_200_OK)
        self.assertEqual(res_fb_pause.data["status"], DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK)

    def test_track_approval_preserves_existing_approved_assets_and_blocks_arbitrary_paths(self):
        # Pre-existing approved lyrics & music on project must remain intact
        existing_lv = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="Hindi", content="Original approved", is_approved=True
        )
        existing_mg = MusicGeneration.objects.create(
            project=self.project, lyrics_version=existing_lv, version_number=1, status="COMPLETED", is_approved=True
        )

        self.client.force_authenticate(user=self.operator)
        with override_settings(MEDIA_ROOT=self.media_tmp):
            wav_path = self.media_tmp / "downloads" / "track.wav"
            wav_path.parent.mkdir(parents=True, exist_ok=True)
            _write_dummy_wav(wav_path, duration_sec=1.0)

            job_bad = DesktopAutomationJob.objects.create(
                project=self.project,
                status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
                downloaded_file_path="/etc/passwd",
            )
            res_bad_path = self.client.post(
                f"/api/v1/desktop-jobs/{job_bad.pk}/submit-feedback/",
                {"action": "approve"},
                format="json",
            )
            self.assertEqual(res_bad_path.status_code, status.HTTP_400_BAD_REQUEST)

            job_ok = DesktopAutomationJob.objects.create(
                project=self.project,
                status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
                retrieved_lyrics="[Verse 1]\nराम राम बोल मन रे",
                retrieved_prompt="75 BPM devotional",
                downloaded_file_path=str(wav_path),
            )
            res_app = self.client.post(
                f"/api/v1/desktop-jobs/{job_ok.pk}/submit-feedback/",
                {"action": "approve", "project_id": self.project.pk},
                format="json",
            )
            self.assertEqual(res_app.status_code, status.HTTP_200_OK)
            self.assertEqual(res_app.data["job"]["status"], DesktopJobStatus.COMPLETED)
            self.assertEqual(len(res_app.data["imported_assets"]), 2)

            # New imported assets are unapproved; existing approved records preserved; no video auto-started
            new_mg = MusicGeneration.objects.get(pk=res_app.data["imported_assets"][1]["object_id"])
            self.assertFalse(new_mg.is_approved)
            self.assertTrue(new_mg.validations.filter(passed=True).exists())
            existing_lv.refresh_from_db()
            existing_mg.refresh_from_db()
            self.assertTrue(existing_lv.is_approved)
            self.assertTrue(existing_mg.is_approved)
            self.assertEqual(VideoGeneration.objects.filter(project=self.project).count(), 0)
            self.project.refresh_from_db()
            self.assertEqual(self.project.current_state, PipelineState.IDEA_RESEARCH)

    def test_revision_feedback_and_cancellation(self):
        self.client.force_authenticate(user=self.operator)
        job = DesktopAutomationJob.objects.create(
            project=self.project,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            retrieved_lyrics="Lyrics v1",
            retrieved_prompt="Prompt v1",
            chatgpt_project_url="https://chatgpt.com/g/g-p-example/project",
        )

        # Empty revision feedback -> 400
        res_empty = self.client.post(
            f"/api/v1/desktop-jobs/{job.pk}/submit-feedback/",
            {"action": "revise", "feedback": ""},
            format="json",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid revision feedback -> marks current COMPLETED & queues CHATGPT_REVISION
        res_rev = self.client.post(
            f"/api/v1/desktop-jobs/{job.pk}/submit-feedback/",
            {"action": "revise", "feedback": "Make the chorus warmer with bansuri."},
            format="json",
        )
        self.assertEqual(res_rev.status_code, status.HTTP_200_OK)
        self.assertEqual(res_rev.data["job"]["status"], DesktopJobStatus.COMPLETED)
        rev_job = res_rev.data["revision_job"]
        self.assertIsNotNone(rev_job)
        self.assertEqual(rev_job["job_type"], DesktopJobType.CHATGPT_REVISION)
        self.assertEqual(rev_job["status"], DesktopJobStatus.QUEUED)
        self.assertEqual(rev_job["input_payload"]["feedback"], "Make the chorus warmer with bansuri.")

        # Cancel queued revision job
        res_cancel = self.client.post(
            f"/api/v1/desktop-jobs/{rev_job['id']}/submit-feedback/",
            {"action": "cancel", "feedback": "Operator cancelled."},
            format="json",
        )
        self.assertEqual(res_cancel.status_code, status.HTTP_200_OK)
        self.assertEqual(res_cancel.data["job"]["status"], DesktopJobStatus.CANCELLED)

        # Terminal job cannot transition -> 400
        res_terminal = self.client.post(
            f"/api/v1/desktop-jobs/{rev_job['id']}/submit-feedback/",
            {"action": "cancel"},
            format="json",
        )
        self.assertEqual(res_terminal.status_code, status.HTTP_400_BAD_REQUEST)
