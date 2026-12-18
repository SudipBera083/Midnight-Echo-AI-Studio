import hashlib
import io
import math
import struct
import tempfile
import wave
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from studio.desktop_jobs import (
    _validate_audio_file_for_registration,
    register_unapproved_music_generation_audio,
)
from studio.models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
)


def _make_wav_bytes(duration_sec: float = 0.5, sample_rate: int = 44100, amplitude: int = 12000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(amplitude * math.sin(2 * math.pi * 440.0 * i / sample_rate)) if amplitude > 0 else 0
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class PhaseE722RegisterAudioTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.operator = User.objects.create_user(username="e722_op", password="pw", is_staff=True)
        self.regular_user = User.objects.create_user(username="e722_user", password="pw", is_staff=False)
        self.project = ProductionProject.objects.create(title="E7.22 Test Project", owner=self.operator)
        self.other_project = ProductionProject.objects.create(title="Other Project", owner=self.operator)
        self.lv = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Approved Lyrics Exact",
            is_approved=True,
        )
        self.mg1 = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=1,
            genre="Ambient Acoustic",
            bpm=76,
            generation_prompt="Version 1 prompt",
            status=ExecutionStatus.COMPLETED,
            is_approved=False,
        )
        self.mg2 = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lv,
            version_number=2,
            genre="Ambient Acoustic",
            bpm=76,
            generation_prompt="Version 2 prompt",
            status=ExecutionStatus.PENDING,
            is_approved=False,
        )
        self.job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            retrieved_lyrics="Approved Lyrics Exact",
            retrieved_prompt="Version 1 prompt",
            input_payload={"active_prompt_version": 2, "lyrics_approved": True},
        )
        self.client = APIClient()

    def test_valid_mp3_v1_v2_registration_sha256_idempotency_and_isolation(self):
        mp3_v1 = b"ID3-v1-audio-bytes-" + b"\x11\x22\x33\x44" * 64
        mp3_v2 = b"ID3-v2-audio-bytes-" + b"\x55\x66\x77\x88" * 64
        sha_v1 = hashlib.sha256(mp3_v1).hexdigest()
        sha_v2 = hashlib.sha256(mp3_v2).hexdigest()

        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(MEDIA_ROOT=media_dir), patch(
                "studio.desktop_jobs._validate_audio_file_for_registration",
                return_value={"duration_seconds": 182.0, "sample_rate": 44100, "channels": 2, "mime_type": "audio/mpeg"},
            ):
                self.client.force_authenticate(user=self.operator)
                # 1-4. V1 valid MP3 registration via API
                res1 = self.client.post(
                    f"/api/v1/music-generations/{self.mg1.pk}/register-audio/",
                    {
                        "project_id": self.project.pk,
                        "file": SimpleUploadedFile("Where_the_River_Knows.mp3", mp3_v1, content_type="audio/mpeg"),
                    },
                    format="multipart",
                )
                self.assertEqual(res1.status_code, status.HTTP_200_OK)
                self.assertEqual(res1.data["generation_id"], self.mg1.pk)
                self.assertEqual(res1.data["sha256"], sha_v1)
                self.assertFalse(res1.data["is_approved"])
                self.assertFalse(res1.data["idempotent"])

                # V2 valid MP3 registration via API
                res2 = self.client.post(
                    f"/api/v1/music-generations/{self.mg2.pk}/register-audio/",
                    {
                        "project_id": self.project.pk,
                        "file": SimpleUploadedFile("Dawn_Quiet_Tide.mp3", mp3_v2, content_type="audio/mpeg"),
                    },
                    format="multipart",
                )
                self.assertEqual(res2.status_code, status.HTTP_200_OK)
                self.assertEqual(res2.data["generation_id"], self.mg2.pk)
                self.assertEqual(res2.data["sha256"], sha_v2)
                self.assertFalse(res2.data["is_approved"])

                # 11. Idempotent same-file re-registration
                res_idem = self.client.post(
                    f"/api/v1/music-generations/{self.mg1.pk}/register-audio/",
                    {
                        "project_id": self.project.pk,
                        "file": SimpleUploadedFile("Where_the_River_Knows.mp3", mp3_v1, content_type="audio/mpeg"),
                    },
                    format="multipart",
                )
                self.assertEqual(res_idem.status_code, status.HTTP_200_OK)
                self.assertTrue(res_idem.data["idempotent"])

                # 12. Different-file overwrite rejected
                res_overwrite = self.client.post(
                    f"/api/v1/music-generations/{self.mg1.pk}/register-audio/",
                    {
                        "project_id": self.project.pk,
                        "file": SimpleUploadedFile("other.mp3", b"different-bytes" * 32, content_type="audio/mpeg"),
                    },
                    format="multipart",
                )
                self.assertEqual(res_overwrite.status_code, status.HTTP_400_BAD_REQUEST)

                # 13. Cross-generation asset reuse rejected
                mg3 = MusicGeneration.objects.create(
                    project=self.project,
                    lyrics_version=self.lv,
                    version_number=3,
                    genre="Ambient Acoustic",
                    bpm=76,
                    generation_prompt="Version 3 prompt",
                    status=ExecutionStatus.PENDING,
                )
                res_reuse = self.client.post(
                    f"/api/v1/music-generations/{mg3.pk}/register-audio/",
                    {
                        "project_id": self.project.pk,
                        "file": SimpleUploadedFile("copy.mp3", mp3_v1, content_type="audio/mpeg"),
                    },
                    format="multipart",
                )
                self.assertEqual(res_reuse.status_code, status.HTTP_400_BAD_REQUEST)

        # 14-17. Approval False, Job status unchanged, Lyrics unchanged, V1/V2 isolated
        self.mg1.refresh_from_db()
        self.mg2.refresh_from_db()
        self.job.refresh_from_db()
        self.lv.refresh_from_db()
        self.assertFalse(self.mg1.is_approved)
        self.assertFalse(self.mg2.is_approved)
        self.assertNotEqual(self.mg1.audio_file_path, self.mg2.audio_file_path)
        self.assertEqual(self.job.status, DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK)
        self.assertEqual(self.job.retrieved_lyrics, "Approved Lyrics Exact")
        self.assertEqual(self.job.retrieved_prompt, "Version 1 prompt")
        self.assertEqual(self.job.input_payload.get("active_prompt_version"), 2)
        self.assertEqual(self.lv.content, "Approved Lyrics Exact")

    def test_auth_wrong_project_missing_empty_corrupted_and_silent_rejections(self):
        url = f"/api/v1/music-generations/{self.mg2.pk}/register-audio/"
        wav_ok = _make_wav_bytes(duration_sec=0.3, amplitude=10000)

        # 18. Unauthorized / forbidden operator rejection
        res_unauth = self.client.post(url, {"project_id": self.project.pk}, format="multipart")
        self.assertEqual(res_unauth.status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.regular_user)
        res_forbid = self.client.post(url, {"project_id": self.project.pk}, format="multipart")
        self.assertEqual(res_forbid.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)
        # 5. Incorrect project rejected
        res_proj = self.client.post(
            url,
            {"project_id": self.other_project.pk, "file": SimpleUploadedFile("ok.wav", wav_ok, content_type="audio/wav")},
            format="multipart",
        )
        self.assertEqual(res_proj.status_code, status.HTTP_400_BAD_REQUEST)

        # 6. Missing file rejected
        res_missing = self.client.post(url, {"project_id": self.project.pk}, format="multipart")
        self.assertEqual(res_missing.status_code, status.HTTP_400_BAD_REQUEST)
        with self.assertRaises(ValueError):
            register_unapproved_music_generation_audio(
                self.mg2.pk, project_id=self.project.pk, source_path=Path("/nonexistent/file.mp3")
            )

        # 7. Empty file rejected
        res_empty = self.client.post(
            url,
            {"project_id": self.project.pk, "file": SimpleUploadedFile("empty.mp3", b"", content_type="audio/mpeg")},
            format="multipart",
        )
        self.assertEqual(res_empty.status_code, status.HTTP_400_BAD_REQUEST)

        # 8. Corrupted audio rejected
        with tempfile.TemporaryDirectory() as tmp:
            bad_wav = Path(tmp) / "corrupt.wav"
            bad_wav.write_bytes(b"not-a-valid-wav-header")
            with self.assertRaises(ValueError):
                _validate_audio_file_for_registration(bad_wav)

            # 9. Silent audio rejected
            silent_wav = Path(tmp) / "silent.wav"
            silent_wav.write_bytes(_make_wav_bytes(duration_sec=0.3, amplitude=0))
            with self.assertRaisesRegex(ValueError, "silent"):
                _validate_audio_file_for_registration(silent_wav)
