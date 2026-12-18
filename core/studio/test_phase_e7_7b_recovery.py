import threading

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import OperationalError, connection, connections
from django.test import TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient

from studio.desktop_jobs import recover_chatgpt_output_for_waiting_job
from studio.models import (
    DesktopAutomationJob,
    DesktopJobStatus,
    DesktopJobType,
    ProductionProject,
)


class PhaseE77BRecoveryTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.regular_user = User.objects.create_user(username="e77b_user", password="pw", is_staff=False)
        self.operator = User.objects.create_user(username="e77b_op", password="pw", is_staff=True)
        self.project = ProductionProject.objects.create(
            title="E7.7B Recovery Test Project",
            language="English",
            owner=self.operator,
        )
        self.other_project = ProductionProject.objects.create(
            title="Other Project",
            language="English",
            owner=self.operator,
        )
        self.job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
            current_step="waiting_for_human_feedback",
        )
        self.client = APIClient()

    def _valid_kwargs(self, job=None):
        target = job or self.job
        return {
            "expected_uuid": str(target.job_uuid),
            "expected_project_id": target.project_id,
            "retrieved_lyrics": "[Verse 1]\nRecovered Dawn Lyrics",
            "retrieved_prompt": "76 BPM ambient acoustic prompt",
            "conversation_id": "6b20011d-6380-83ee-8f44-2ec81586f3da",
            "actor": "e77b_op",
            "reason": "Recover original ChatGPT output",
        }

    def test_1_and_12_successful_atomic_persistence_and_approval_state_unchanged(self):
        # RBAC: 401 unauthenticated, 403 non-operator
        url = f"/api/v1/desktop-jobs/{self.job.pk}/recover-chatgpt-output/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.post(url, {}, format="json").status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.operator)
        res = self.client.post(url, self._valid_kwargs(), format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        self.job.refresh_from_db()
        self.assertEqual(self.job.retrieved_lyrics, "[Verse 1]\nRecovered Dawn Lyrics")
        self.assertEqual(self.job.retrieved_prompt, "76 BPM ambient acoustic prompt")
        self.assertEqual(self.job.status, DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK)
        self.assertFalse(bool(self.job.input_payload.get("lyrics_approved")))
        self.assertEqual(self.job.input_payload["recovery_source"], "original ChatGPT conversation")
        self.assertEqual(
            self.job.input_payload["recovery_conversation_id"],
            "6b20011d-6380-83ee-8f44-2ec81586f3da",
        )
        self.assertEqual(self.job.input_payload["recovery_actor"], "e77b_op")
        self.assertTrue(self.job.input_payload["recovery_timestamp"])

    def test_2_wrong_job_uuid_rejected(self):
        kw = self._valid_kwargs()
        kw["expected_uuid"] = "00000000-0000-0000-0000-000000000000"
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **kw)

    def test_3_wrong_project_rejected(self):
        kw = self._valid_kwargs()
        kw["expected_project_id"] = self.other_project.pk
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **kw)

    def test_4_wrong_workflow_rejected(self):
        bad_job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.CHATGPT_REVISION,
            status=DesktopJobStatus.WAITING_FOR_HUMAN_FEEDBACK,
        )
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(bad_job, **self._valid_kwargs(bad_job))

    def test_5_incorrect_status_rejected(self):
        bad_job = DesktopAutomationJob.objects.create(
            project=self.project,
            job_type=DesktopJobType.FULL_SONG_LOOP,
            status=DesktopJobStatus.QUEUED,
        )
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(bad_job, **self._valid_kwargs(bad_job))

    def test_6_existing_lyrics_rejected(self):
        self.job.retrieved_lyrics = "Existing lyrics"
        self.job.save(update_fields=["retrieved_lyrics"])
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())

    def test_7_existing_prompt_rejected(self):
        self.job.retrieved_prompt = "Existing prompt"
        self.job.save(update_fields=["retrieved_prompt"])
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())

    def test_8_and_9_empty_lyrics_or_prompt_rejected(self):
        kw_no_lyr = self._valid_kwargs()
        kw_no_lyr["retrieved_lyrics"] = "   "
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **kw_no_lyr)

        kw_no_prm = self._valid_kwargs()
        kw_no_prm["retrieved_prompt"] = ""
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **kw_no_prm)

    def test_10_duplicate_recovery_rejected(self):
        recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())

    def test_11_concurrent_recovery_attempts_serialized(self):
        successes = 0
        failures = 0
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        expected_errors = (ValueError, OperationalError) if connection.vendor == "sqlite" else (ValueError,)

        def _worker():
            nonlocal successes, failures
            barrier.wait()
            try:
                recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())
                with lock:
                    successes += 1
            except expected_errors:
                with lock:
                    failures += 1
            finally:
                connections.close_all()

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        self.assertEqual(successes, 1)
        self.assertEqual(failures, 1)

        self.job.refresh_from_db()
        self.assertEqual(self.job.retrieved_lyrics, self._valid_kwargs()["retrieved_lyrics"])
        self.assertEqual(self.job.retrieved_prompt, self._valid_kwargs()["retrieved_prompt"])
        self.assertEqual(len(self.job.action_log), 1)
        with self.assertRaises(ValueError):
            recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())

    def test_13_register_prompt_revision_preserves_v1_and_exposes_active_mg(self):
        from studio.desktop_jobs import register_prompt_revision_for_job
        from studio.serializers import DesktopAutomationJobSerializer

        recover_chatgpt_output_for_waiting_job(self.job, **self._valid_kwargs())
        self.job.refresh_from_db()

        res = register_prompt_revision_for_job(
            self.job,
            revised_prompt="Version 2 cinematic ambient prompt",
            actor="e7_op",
            v1_audio_path="/app/media/Where_the_River_Knows.mp3",
            v1_audio_metadata={"file_size_bytes": 4381294, "duration_seconds": 182.0},
        )
        lv = res["lyrics_version"]
        mg1 = res["v1_music_generation"]
        mg2 = res["revised_music_generation"]

        self.assertTrue(lv.is_approved)
        self.assertEqual(mg1.version_number, 1)
        self.assertFalse(mg1.is_approved)
        self.assertEqual(mg2.version_number, 2)
        self.assertFalse(mg2.is_approved)
        self.assertEqual(mg2.generation_prompt, "Version 2 cinematic ambient prompt")

        self.job.refresh_from_db()
        self.assertEqual(self.job.retrieved_prompt, "76 BPM ambient acoustic prompt")
        serialized = DesktopAutomationJobSerializer(self.job).data
        self.assertEqual(serialized["active_music_generation"]["id"], mg2.pk)
        self.assertEqual(serialized["active_music_generation"]["version_number"], 2)
        self.assertEqual(serialized["active_music_generation"]["generation_prompt"], "Version 2 cinematic ambient prompt")
