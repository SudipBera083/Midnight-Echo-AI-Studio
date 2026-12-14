import math
import struct
import tempfile
import wave
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    LyricsVersion,
    MusicGeneration,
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


class PhaseE4CommandCenterTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="e4_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="e4_op", password="pw", is_staff=True)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.media_tmp = Path(self.tmpdir.name) / "media"
        self.media_tmp.mkdir(parents=True, exist_ok=True)

        self.project = ProductionProject.objects.create(
            title="Phase E4 Temp Project",
            language="Hindi",
            target_genre="Cinematic Devotional",
            owner=self.operator,
        )

    def test_rbac_on_new_command_center_endpoints(self):
        job = DesktopAutomationJob.objects.create(project=self.project)
        endpoints = [
            ("get", "/api/v1/desktop-jobs/agent-status/"),
            ("get", f"/api/v1/desktop-jobs/{job.pk}/audio-info/"),
            ("get", f"/api/v1/desktop-jobs/{job.pk}/audio-preview/"),
            ("post", f"/api/v1/desktop-jobs/{job.pk}/approve-track/"),
        ]

        self.client.force_authenticate(user=None)
        for method, url in endpoints:
            res = getattr(self.client, method)(url)
            self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.force_authenticate(user=self.regular_user)
        for method, url in endpoints:
            res = getattr(self.client, method)(url)
            self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_session_login_and_authenticated_desktop_job_polling(self):
        # Missing credentials -> 401
        self.assertEqual(self.client.get("/api/v1/desktop-jobs/next/").status_code, status.HTTP_401_UNAUTHORIZED)

        # Invalid credentials -> 401
        res_bad = self.client.post(
            "/api/v1/auth/login/",
            {"username": "e4_op", "password": "wrong-password"},
            format="json",
        )
        self.assertEqual(res_bad.status_code, status.HTTP_401_UNAUTHORIZED)

        # Valid operator session login -> 200 and authenticated polling -> 200
        res_ok = self.client.post(
            "/api/v1/auth/login/",
            {"username": "e4_op", "password": "pw"},
            format="json",
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        res_poll = self.client.get("/api/v1/desktop-jobs/next/?agent_name=windows-desktop-agent-1")
        self.assertEqual(res_poll.status_code, status.HTTP_200_OK)

    def test_pre_gemini_lyrics_approval_gate_duplicate_wrong_job_and_rejection(self):
        job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            current_step="EXTRACT_RESPONSE",
            retrieved_lyrics="[Verse 1]\nDawn river",
            retrieved_prompt="76 BPM ambient acoustic",
        )
        other_proj = ProductionProject.objects.create(title="Wrong Project", owner=self.operator)

        # Unauthenticated -> 401; non-operator -> 403
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self.client.post(f"/api/v1/desktop-jobs/{job.pk}/approve-lyrics/", {}, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(
            self.client.post(f"/api/v1/desktop-jobs/{job.pk}/approve-lyrics/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Wrong project_id -> 404; non-existent job -> 404
        self.client.force_authenticate(user=self.operator)
        self.assertEqual(
            self.client.post(
                f"/api/v1/desktop-jobs/{job.pk}/approve-lyrics/",
                {"project_id": other_proj.pk},
                format="json",
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.post("/api/v1/desktop-jobs/999999/approve-lyrics/", {}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Explicit approval transitions WAITING_FOR_HUMAN_FEEDBACK -> QUEUED for OPEN_GEMINI
        res_app = self.client.post(
            f"/api/v1/desktop-jobs/{job.pk}/approve-lyrics/",
            {"project_id": self.project.pk, "notes": "Lyrics look great"},
            format="json",
        )
        self.assertEqual(res_app.status_code, status.HTTP_200_OK)
        self.assertTrue(res_app.data["lyrics_approved"])
        self.assertEqual(res_app.data["next_stage"], "OPEN_GEMINI")
        self.assertEqual(res_app.data["job"]["status"], DesktopJobStatus.QUEUED)
        self.assertTrue(res_app.data["job"]["input_payload"]["lyrics_approved"])

        # Duplicate approval rejected -> 400
        res_dup = self.client.post(
            f"/api/v1/desktop-jobs/{job.pk}/approve-lyrics/",
            {"project_id": self.project.pk},
            format="json",
        )
        self.assertEqual(res_dup.status_code, status.HTTP_400_BAD_REQUEST)

        # Rejection/cancel preserves lyrics & prompt and never proceeds to Gemini
        job2 = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            retrieved_lyrics="Preserved rejected lyrics",
            retrieved_prompt="Preserved prompt",
        )
        res_cancel = self.client.post(
            f"/api/v1/desktop-jobs/{job2.pk}/submit-feedback/",
            {"action": "cancel", "feedback": "Lyrics rejected by operator"},
            format="json",
        )
        self.assertEqual(res_cancel.status_code, status.HTTP_200_OK)
        self.assertEqual(res_cancel.data["job"]["status"], DesktopJobStatus.CANCELLED)
        self.assertEqual(res_cancel.data["job"]["retrieved_lyrics"], "Preserved rejected lyrics")

    def test_agent_status_browser_offline_and_online_transitions(self):
        self.client.force_authenticate(user=self.operator)
        res_initial = self.client.get("/api/v1/desktop-jobs/agent-status/")
        self.assertEqual(res_initial.status_code, status.HTTP_200_OK)
        self.assertFalse(res_initial.data["online"])
        self.assertFalse(res_initial.data["browser_connected"])

        # Agent polls with browser_connected=false
        res_poll = self.client.get("/api/v1/desktop-jobs/next/?agent_name=win-e4&browser_connected=false")
        self.assertEqual(res_poll.status_code, status.HTTP_200_OK)

        res_offline_browser = self.client.get("/api/v1/desktop-jobs/agent-status/")
        self.assertTrue(res_offline_browser.data["online"])
        self.assertFalse(res_offline_browser.data["browser_connected"])
        self.assertEqual(res_offline_browser.data["browser_status"], "disconnected")

        # Agent polls with browser_connected=true
        self.client.get("/api/v1/desktop-jobs/next/?agent_name=win-e4&browser_connected=true")
        res_online_browser = self.client.get("/api/v1/desktop-jobs/agent-status/")
        self.assertTrue(res_online_browser.data["online"])
        self.assertTrue(res_online_browser.data["browser_connected"])
        self.assertEqual(res_online_browser.data["browser_status"], "connected")

    def test_full_song_job_chatgpt_persistence_audio_review_and_explicit_approval(self):
        # Pre-existing approved records must be preserved
        existing_lv = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="Hindi", content="Existing approved lyrics", is_approved=True
        )
        existing_mg = MusicGeneration.objects.create(
            project=self.project, lyrics_version=existing_lv, version_number=1, status="COMPLETED", is_approved=True
        )

        self.client.force_authenticate(user=self.operator)
        res_create = self.client.post(
            f"/api/v1/projects/{self.project.pk}/desktop-jobs/",
            {
                "job_type": DesktopJobType.FULL_SONG_LOOP,
                "input_payload": {
                    "song_title": "Echoes of Dawn",
                    "song_idea": "Morning river prayer",
                    "language": "Hindi",
                    "genre": "Devotional Ambient",
                    "emotional_identity": "Serene, uplifting",
                    "creative_instructions": "75 BPM bansuri",
                },
            },
            format="json",
        )
        self.assertEqual(res_create.status_code, status.HTTP_201_CREATED)
        job_id = res_create.data["id"]

        # Claim
        res_claim = self.client.get("/api/v1/desktop-jobs/next/?agent_name=win-e4&browser_connected=true")
        self.assertEqual(res_claim.data["job"]["id"], job_id)

        # Cannot approve without downloaded audio
        res_no_audio = self.client.post(f"/api/v1/desktop-jobs/{job_id}/approve-track/", {}, format="json")
        self.assertEqual(res_no_audio.status_code, status.HTTP_400_BAD_REQUEST)

        with override_settings(MEDIA_ROOT=self.media_tmp):
            wav_path = self.media_tmp / "downloads" / "e4_track.wav"
            wav_path.parent.mkdir(parents=True, exist_ok=True)
            _write_dummy_wav(wav_path, duration_sec=1.5)

            # Heartbeat persists ChatGPT output + downloaded file
            self.client.post(
                f"/api/v1/desktop-jobs/{job_id}/heartbeat/",
                {
                    "current_step": "DOWNLOAD_AUDIO",
                    "retrieved_lyrics": "[Verse 1]\nMorning light on the river",
                    "retrieved_prompt": "75 BPM ambient bansuri devotional",
                    "downloaded_file_path": str(wav_path),
                    "browser_connected": True,
                },
                format="json",
            )
            self.client.post(
                f"/api/v1/desktop-jobs/{job_id}/pause-for-human/",
                {"status": DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK, "reason": "Ready for review"},
                format="json",
            )

            # Audio info & preview
            res_info = self.client.get(f"/api/v1/desktop-jobs/{job_id}/audio-info/")
            self.assertEqual(res_info.status_code, status.HTTP_200_OK)
            self.assertTrue(res_info.data["exists"])
            self.assertTrue(res_info.data["valid"])
            self.assertTrue(res_info.data["validation_passed"])
            self.assertGreater(res_info.data["duration_seconds"], 1.0)

            res_preview = self.client.get(f"/api/v1/desktop-jobs/{job_id}/audio-preview/")
            self.assertEqual(res_preview.status_code, status.HTTP_200_OK)
            res_preview.close()

            # Explicit approval
            res_approve = self.client.post(
                f"/api/v1/desktop-jobs/{job_id}/approve-track/",
                {"approval_notes": "Clean mix and vocals"},
                format="json",
            )
            self.assertEqual(res_approve.status_code, status.HTTP_200_OK, res_approve.data)
            self.assertTrue(res_approve.data["ready_for_video_production"])
            self.assertFalse(res_approve.data["video_production_started"])

            new_mg = MusicGeneration.objects.get(pk=res_approve.data["music_generation_id"])
            new_lv = LyricsVersion.objects.get(pk=res_approve.data["lyrics_version_id"])
            self.assertTrue(new_mg.is_approved)
            self.assertTrue(new_lv.is_approved)

            # Existing records preserved; no video auto-started
            existing_lv.refresh_from_db()
            existing_mg.refresh_from_db()
            self.assertTrue(existing_lv.is_approved)
            self.assertTrue(existing_mg.is_approved)
            self.assertEqual(VideoGeneration.objects.filter(project=self.project).count(), 0)

    def test_revision_loops_multiple_revisions_and_duplicate_prevention(self):
        self.client.force_authenticate(user=self.operator)
        job1 = DesktopAutomationJob.objects.create(
            project=self.project,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            retrieved_lyrics="Original Lyrics",
            retrieved_prompt="Original Prompt",
        )

        # Revision #1
        res_rev1 = self.client.post(
            f"/api/v1/desktop-jobs/{job1.pk}/submit-feedback/",
            {
                "action": "revise",
                "feedback": "Add warmer sitar",
                "target_areas": ["Instrumentation", "Melody"],
            },
            format="json",
        )
        self.assertEqual(res_rev1.status_code, status.HTTP_200_OK)
        rev1 = res_rev1.data["revision_job"]
        self.assertEqual(rev1["job_type"], DesktopJobType.CHATGPT_REVISION)
        self.assertEqual(rev1["input_payload"]["target_areas"], ["Instrumentation", "Melody"])
        self.assertEqual(rev1["input_payload"]["original_prompt"], "Original Prompt")
        self.assertEqual(rev1["retrieved_lyrics"], "Original Lyrics")

        # Duplicate revision prevented while rev1 is QUEUED
        res_dup = self.client.post(
            f"/api/v1/desktop-jobs/{job1.pk}/submit-feedback/",
            {"action": "revise", "feedback": "Duplicate request"},
            format="json",
        )
        self.assertEqual(res_dup.status_code, status.HTTP_400_BAD_REQUEST)

        # Complete rev1 -> Revision #2 preserves original_prompt & increments revision_number
        rev1_obj = DesktopAutomationJob.objects.get(pk=rev1["id"])
        rev1_obj.status = DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK
        rev1_obj.retrieved_prompt = "Revised Prompt v1"
        rev1_obj.save()

        res_rev2 = self.client.post(
            f"/api/v1/desktop-jobs/{rev1_obj.pk}/submit-feedback/",
            {
                "action": "revise",
                "feedback": "Soften percussion",
                "target_areas": ["Production quality"],
            },
            format="json",
        )
        self.assertEqual(res_rev2.status_code, status.HTTP_200_OK)
        rev2 = res_rev2.data["revision_job"]
        self.assertEqual(rev2["input_payload"]["revision_number"], 2)
        self.assertEqual(rev2["input_payload"]["original_prompt"], "Original Prompt")
        self.assertEqual(rev2["input_payload"]["previous_prompt"], "Revised Prompt v1")

    def test_manual_fallback_audio_upload(self):
        self.client.force_authenticate(user=self.operator)
        with override_settings(MEDIA_ROOT=self.media_tmp):
            wav_path = self.media_tmp / "manual_fallback.wav"
            _write_dummy_wav(wav_path, duration_sec=1.0)
            job = DesktopAutomationJob.objects.create(
                project=self.project,
                status=DesktopJobStatus.WAITING_FOR_LOGIN,
                retrieved_lyrics="Fallback Lyrics",
                retrieved_prompt="Fallback Prompt",
            )
            # Resume from login
            res_resume = self.client.post(
                f"/api/v1/desktop-jobs/{job.pk}/heartbeat/",
                {"current_step": "resumed", "resume_from_login": True},
                format="json",
            )
            self.assertEqual(res_resume.status_code, status.HTTP_200_OK)
            self.assertEqual(res_resume.data["status"], DesktopJobStatus.RUNNING)

            upload = SimpleUploadedFile("manual.wav", wav_path.read_bytes(), content_type="audio/wav")
            res_up = self.client.post(
                f"/api/v1/desktop-jobs/{job.pk}/submit-feedback/",
                {"action": "approve", "project_id": self.project.pk, "file": upload},
                format="multipart",
            )
            self.assertEqual(res_up.status_code, status.HTTP_200_OK)
            self.assertEqual(len(res_up.data["imported_assets"]), 2)
