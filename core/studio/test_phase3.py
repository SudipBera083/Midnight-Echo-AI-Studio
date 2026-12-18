import base64
import math
from pathlib import Path
import struct
from unittest.mock import MagicMock, patch
import wave
from django.contrib.auth.models import User
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from agents.base import AgentContext
from agents.phase3 import (
    MUSIC_DIRECTION_KEYS,
    AudioValidationAgent,
    MusicProductionAgent,
    build_lyria_prompt,
    get_generation_dir,
)
from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.lyria_provider import LyriaMusicProvider
from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    SongIdea,
)
from studio.state_machine import PrerequisiteGateError, transition_project
from studio.tasks import generate_music_task, validate_audio_task


def _make_wav_bytes(
    sample_rate: int = 16000,
    duration_sec: float = 1.0,
    channels: int = 2,
    amplitude: float = 0.4,
    frequency: float = 440.0,
) -> bytes:
    """Generate a synthetic PCM 16-bit WAV byte payload."""
    import io

    n_frames = int(sample_rate * duration_sec)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(max(-1.0, min(1.0, amplitude * math.sin(2 * math.pi * frequency * i / sample_rate))) * 32767)
            for _ in range(channels):
                frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class LyriaProviderTests(TestCase):
    def test_lyria_disabled_raises_unavailable(self):
        provider = LyriaMusicProvider(enabled=False)
        with self.assertRaises(ProviderUnavailableError):
            provider.generate_music({"prompt": "Test", "destination_dir": "tmp"})

    def test_lyria_missing_api_key_raises_unavailable(self):
        provider = LyriaMusicProvider(enabled=True, auth_mode="api_key", api_key="")
        with self.assertRaises(ProviderUnavailableError):
            provider.generate_music({"prompt": "Test", "destination_dir": "tmp"})

    @patch("ai_providers.lyria_provider.genai.Client")
    def test_lyria_request_construction_and_base64_decode(self, mock_client_cls):
        wav_bytes = _make_wav_bytes(duration_sec=1.0)
        b64 = base64.b64encode(wav_bytes).decode("ascii")

        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        mock_output = MagicMock(type="audio", mime_type="audio/wav", data=b64)
        mock_client.interactions.create.return_value = MagicMock(
            id="int_123", status="completed", outputs=[mock_output]
        )

        provider = LyriaMusicProvider(
            enabled=True, model="lyria-3-pro-preview", auth_mode="api_key", api_key="test-key"
        )
        dest_dir = Path("media/test_lyria_unit")
        if (dest_dir / "original.wav").exists():
            (dest_dir / "original.wav").unlink()
        try:
            res = provider.generate_music({"prompt": "Sing in Hindi", "destination_dir": str(dest_dir)})
            self.assertEqual(res["request_id"], "int_123")
            self.assertEqual(res["mime_type"], "audio/wav")
            self.assertTrue(Path(res["file_path"]).exists())
            mock_client.interactions.create.assert_called_once()
            _, kwargs = mock_client.interactions.create.call_args
            self.assertFalse(kwargs["store"])
            self.assertEqual(kwargs["response_modalities"], ["AUDIO"])
            self.assertEqual(kwargs["model"], "lyria-3-pro-preview")
        finally:
            if (dest_dir / "original.wav").exists():
                (dest_dir / "original.wav").unlink()
            if dest_dir.exists():
                dest_dir.rmdir()

    @patch("ai_providers.lyria_provider.genai.Client")
    def test_lyria_quota_auth_mime_and_retry_handling(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client_cls.return_value = mock_client
        provider = LyriaMusicProvider(enabled=True, auth_mode="api_key", api_key="test-key", max_retries=1)

        # Quota 429
        err_429 = Exception("Quota exceeded")
        err_429.code = 429
        mock_client.interactions.create.side_effect = err_429
        with self.assertRaises(ProviderQuotaError):
            provider.generate_music({"prompt": "P", "destination_dir": "media/x"})
        self.assertEqual(mock_client.interactions.create.call_count, 1)

        # Auth 401
        mock_client.interactions.create.reset_mock()
        err_401 = Exception("Unauthorized")
        err_401.code = 401
        mock_client.interactions.create.side_effect = err_401
        with self.assertRaises(ProviderError):
            provider.generate_music({"prompt": "P", "destination_dir": "media/x"})

        # Retry on TimeoutError then fail
        mock_client.interactions.create.reset_mock()
        mock_client.interactions.create.side_effect = TimeoutError("Timed out")
        with self.assertRaises(ProviderError):
            provider.generate_music({"prompt": "P", "destination_dir": "media/x"})
        self.assertEqual(mock_client.interactions.create.call_count, 2)

        # Invalid MIME type
        mock_client.interactions.create.reset_mock()
        mock_client.interactions.create.side_effect = None
        mock_client.interactions.create.return_value = MagicMock(
            id="int_bad",
            status="completed",
            outputs=[MagicMock(type="audio", mime_type="text/plain", data=base64.b64encode(b"bad").decode())],
        )
        with self.assertRaises(ProviderError):
            provider.generate_music({"prompt": "P", "destination_dir": "media/x"})


class MusicProductionAndAudioValidationTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Midnight Monsoon", language="Hindi", target_genre="Lo-Fi", current_state=PipelineState.LYRICS_VALIDATION
        )
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Midnight Monsoon",
            language="Hindi",
            genre="Lo-Fi",
            emotional_theme="Nostalgia",
            target_audience="Night listeners",
            storyline="Rain on windowpane",
            mood="Calm",
            musical_direction="Soft Rhodes + rain",
            originality_assessment="Original",
            opportunity_score=90.0,
            is_selected=True,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            song_idea=self.idea,
            version_number=1,
            language="Hindi",
            content="INTRO\nBaarish ki boondein\n\nCHORUS\nRaat ke saaye mein",
            structured_sections={"INTRO": "Baarish ki boondein", "CHORUS": "Raat ke saaye mein"},
            is_approved=True,
        )
        self.validation = LyricsValidation.objects.create(
            lyrics_version=self.lyrics, overall_score=88.0, passed=True
        )

    def test_prerequisite_blocks_unapproved_or_low_score_lyrics(self):
        self.validation.overall_score = 79.0
        self.validation.passed = False
        self.validation.save()
        agent = MusicProductionAgent()
        res = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.MUSIC_GENERATION)
        )
        self.assertFalse(res.success)
        self.assertIn("85", res.error_message)

    def test_prompt_preserves_original_lyrics_verbatim(self):
        direction = {k: "val" for k in MUSIC_DIRECTION_KEYS}
        prompt = build_lyria_prompt(self.lyrics, direction)
        self.assertIn("Baarish ki boondein", prompt)
        self.assertIn("Raat ke saaye mein", prompt)
        self.assertIn("Preserve the original language (Hindi)", prompt)

    @override_settings(GEMINI_API_KEY="")
    def test_music_generation_versions_idempotency_and_direction_persistence(self):
        wav_bytes = _make_wav_bytes(duration_sec=1.5)
        b64 = base64.b64encode(wav_bytes).decode("ascii")

        with patch("ai_providers.lyria_provider.genai.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client_cls.return_value = mock_client
            mock_client.interactions.create.return_value = MagicMock(
                id="req_v1",
                status="completed",
                outputs=[MagicMock(type="audio", mime_type="audio/wav", data=b64)],
            )
            provider = LyriaMusicProvider(enabled=True, auth_mode="api_key", api_key="k")
            agent = MusicProductionAgent(lyria_provider=provider)

            r1 = agent.execute_with_tracking(
                AgentContext(
                    project=self.project,
                    stage=PipelineState.MUSIC_GENERATION,
                    input_payload={"idempotency_key": "idem-1"},
                )
            )
            self.assertTrue(r1.success)
            # Replay with same idempotency key does not create duplicate
            r_dup = agent.execute_with_tracking(
                AgentContext(
                    project=self.project,
                    stage=PipelineState.MUSIC_GENERATION,
                    input_payload={"idempotency_key": "idem-1"},
                )
            )
            self.assertTrue(r_dup.output_payload.get("idempotent_replay"))
            self.assertEqual(self.project.music_generations.count(), 1)

            # Second version without same idempotency key creates v2
            r2 = agent.execute_with_tracking(
                AgentContext(
                    project=self.project,
                    stage=PipelineState.MUSIC_GENERATION,
                    input_payload={"idempotency_key": "idem-2"},
                )
            )
            self.assertTrue(r2.success)
            self.assertEqual(self.project.music_generations.count(), 2)
            gen1 = MusicGeneration.objects.get(pk=r1.output_payload["music_generation_id"])
            self.assertTrue(all(k in gen1.music_direction for k in MUSIC_DIRECTION_KEYS))

    def test_audio_validation_clean_corrupt_silence_and_clipping(self):
        # 1. Clean WAV
        gen_clean = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            genre="Lo-Fi",
            target_duration_seconds=2,
            status=ExecutionStatus.COMPLETED,
        )
        gdir = get_generation_dir(self.project, gen_clean)
        clean_path = gdir / "original.wav"
        clean_path.write_bytes(_make_wav_bytes(duration_sec=2.0, amplitude=0.4))
        gen_clean.audio_file_path = str(clean_path)
        gen_clean.save()

        val_agent = AudioValidationAgent()
        res_clean = val_agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.AUDIO_VALIDATION,
                input_payload={"music_generation_id": gen_clean.pk},
            )
        )
        self.assertTrue(res_clean.output_payload["passed"])
        self.assertEqual(res_clean.output_payload["lyric_verification_status"], "unavailable")

        # 2. Digital silence WAV
        gen_silent = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=2,
            genre="Lo-Fi",
            target_duration_seconds=1,
            status=ExecutionStatus.COMPLETED,
        )
        silent_path = get_generation_dir(self.project, gen_silent) / "original.wav"
        silent_path.write_bytes(_make_wav_bytes(duration_sec=1.0, amplitude=0.0))
        gen_silent.audio_file_path = str(silent_path)
        gen_silent.save()
        res_silent = val_agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.AUDIO_VALIDATION,
                input_payload={"music_generation_id": gen_silent.pk},
            )
        )
        self.assertFalse(res_silent.output_payload["passed"])

        # 3. Clipping WAV (amplitude 1.0)
        gen_clip = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=3,
            genre="Lo-Fi",
            target_duration_seconds=1,
            status=ExecutionStatus.COMPLETED,
        )
        clip_path = get_generation_dir(self.project, gen_clip) / "original.wav"
        clip_path.write_bytes(_make_wav_bytes(duration_sec=1.0, amplitude=1.0, frequency=100.0))
        gen_clip.audio_file_path = str(clip_path)
        gen_clip.save()
        res_clip = val_agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.AUDIO_VALIDATION,
                input_payload={"music_generation_id": gen_clip.pk},
            )
        )
        val_clip = AudioValidation.objects.get(pk=res_clip.output_payload["validation_id"])
        self.assertTrue(val_clip.clipping_detected)
        self.assertFalse(val_clip.passed)

        # 4. Corrupt WAV
        gen_corrupt = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=4,
            genre="Lo-Fi",
            status=ExecutionStatus.COMPLETED,
        )
        corrupt_path = get_generation_dir(self.project, gen_corrupt) / "original.wav"
        corrupt_path.write_bytes(b"NOT_A_REAL_WAV_HEADER")
        gen_corrupt.audio_file_path = str(corrupt_path)
        gen_corrupt.save()
        res_corrupt = val_agent.execute_with_tracking(
            AgentContext(
                project=self.project,
                stage=PipelineState.AUDIO_VALIDATION,
                input_payload={"music_generation_id": gen_corrupt.pk},
            )
        )
        self.assertFalse(res_corrupt.output_payload["passed"])
        self.assertTrue(len(res_corrupt.output_payload["critical_errors"]) > 0)


class Phase3APIAndCeleryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p3_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(
            title="Skyline Echo",
            language="English",
            target_genre="Synthwave",
            current_state=PipelineState.AUDIO_VALIDATION,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="INTRO\nNeon lights\nCHORUS\nMidnight echo",
            is_approved=True,
        )
        LyricsValidation.objects.create(lyrics_version=self.lyrics, overall_score=90.0, passed=True)
        self.gen = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            genre="Synthwave",
            target_duration_seconds=2,
            status=ExecutionStatus.COMPLETED,
            mime_type="audio/wav",
        )
        wav_path = get_generation_dir(self.project, self.gen) / "original.wav"
        wav_path.write_bytes(_make_wav_bytes(duration_sec=2.0, amplitude=0.4))
        self.gen.audio_file_path = str(wav_path)
        self.gen.save()

    def test_approval_gate_blocks_without_validation_and_force_requires_staff(self):
        # Blocked without validation
        r_block = self.client.post(f"/api/v1/music-generations/{self.gen.pk}/approve/")
        self.assertEqual(r_block.status_code, 400)

        # Force blocked for non-staff user
        non_staff = User.objects.create_user(username="p3_non_staff", password="pw", is_staff=False)
        self.project.owner = non_staff
        self.project.save(update_fields=["owner"])
        self.client.force_authenticate(user=non_staff)
        r_forbid = self.client.post(
            f"/api/v1/music-generations/{self.gen.pk}/approve/",
            {"force": True, "reason": "Override"},
            format="json",
        )
        self.assertEqual(r_forbid.status_code, 403)

        # Force allowed for staff user with reason
        staff = User.objects.create_user(username="staffop", password="pw", is_staff=True)
        self.client.force_authenticate(user=staff)
        r_force = self.client.post(
            f"/api/v1/music-generations/{self.gen.pk}/approve/",
            {"force": True, "reason": "Operator override"},
            format="json",
        )
        self.assertEqual(r_force.status_code, 200)
        self.assertTrue(r_force.data["force_approved"])

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_validate_and_approve_advances_to_video_storyboard(self):
        val_res = validate_audio_task.delay(self.gen.pk).get()
        self.assertTrue(val_res["success"])
        self.assertTrue(val_res["output"]["passed"])

        app_res = self.client.post(f"/api/v1/music-generations/{self.gen.pk}/approve/")
        self.assertEqual(app_res.status_code, 200)
        self.project.refresh_from_db()
        self.assertEqual(self.project.current_state, PipelineState.VIDEO_STORYBOARD)

        # Audio stream endpoint works
        stream_res = self.client.get(f"/api/v1/music-generations/{self.gen.pk}/audio/")
        self.assertEqual(stream_res.status_code, 200)

        # Comparison endpoint works
        comp_res = self.client.get(f"/api/v1/projects/{self.project.pk}/audio-comparison/")
        self.assertEqual(comp_res.status_code, 200)
        self.assertEqual(len(comp_res.data["versions"]), 1)

    def test_path_traversal_blocked_on_audio_stream(self):
        self.gen.audio_file_path = "C:/Windows/System32/drivers/etc/hosts"
        self.gen.save()
        res = self.client.get(f"/api/v1/music-generations/{self.gen.pk}/audio/")
        self.assertEqual(res.status_code, 404)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, LYRIA_ENABLED=False, GEMINI_API_KEY="")
    def test_celery_generate_music_task_eager_reports_disabled_explicitly(self):
        res = generate_music_task.delay(self.project.pk, {"idempotency_key": "celery-disabled"}).get()
        self.assertFalse(res["success"])
        self.assertIn("LYRIA_ENABLED=false", res["error_message"])
