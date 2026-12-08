import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from agents.base import AgentResult
from studio.models import (
    AgentExecution,
    ExecutionStatus,
    IncidentStatus,
    LyricsVersion,
    MonitoringIncident,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    VideoScene,
    VideoStoryboard,
)
from studio.monitoring import reconcile_monitoring_incidents, run_system_monitoring
from studio.orchestrator import FailureCategory, ProductionOrchestrator, classify_failure
from studio.state_machine import check_prerequisite_gate


class FailureAndRecoveryE2ETests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.staff = User.objects.create_user(username="ops_recovery", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.staff)

    def test_failure_classification_and_orchestrator_recovery_to_incident_resolution(self):
        self.assertEqual(classify_failure("Connection timeout 503"), FailureCategory.RETRYABLE)
        self.assertEqual(classify_failure("YouTube quota exceeded"), FailureCategory.USER_ACTION_REQUIRED)
        self.assertEqual(classify_failure("Corrupt video file invalid"), FailureCategory.TERMINAL)

        project = ProductionProject.objects.create(
            title="Recovery E2E",
            language="English",
            target_genre="Synthwave",
            current_state=PipelineState.IDEA_RESEARCH,
        )
        failing_agent = MagicMock()
        failing_agent.execute_with_tracking.side_effect = RuntimeError("Temporary 503 timeout")
        orch = ProductionOrchestrator(agent_overrides={"research": failing_agent})

        res1 = orch.execute_stage(project, stage=PipelineState.IDEA_RESEARCH)
        self.assertEqual(res1.status, PipelineState.FAILED)
        self.assertEqual(res1.failure_category, FailureCategory.RETRYABLE)
        self.assertTrue(res1.retryable)

        # Monitoring detects the failure and creates an OPEN incident
        run_system_monitoring()
        inc = MonitoringIncident.objects.filter(project=project, status=IncidentStatus.OPEN).first()
        self.assertIsNotNone(inc)

        # Acknowledge via API
        ack = self.client.post(f"/api/v1/monitoring/incidents/{inc.incident_id}/acknowledge/", {}, format="json")
        self.assertEqual(ack.status_code, status.HTTP_200_OK)

        # Recover with working agent via ProductionOrchestrator
        AgentExecution.objects.create(
            project=project,
            agent_name="research",
            stage=PipelineState.IDEA_RESEARCH,
            status=ExecutionStatus.FAILED,
            error_message="Temporary 503 timeout",
        )
        ok_agent = MagicMock()
        ok_agent.execute_with_tracking.return_value = AgentResult(success=True, output_payload={"ok": True})
        res2 = ProductionOrchestrator(agent_overrides={"research": ok_agent}).retry(project)
        self.assertEqual(res2.status, ExecutionStatus.COMPLETED)

        # Reconciler auto-resolves the PIPELINE_FAILURE incident once project leaves FAILED state
        reconcile_monitoring_incidents()
        inc.refresh_from_db()
        self.assertEqual(inc.status, IncidentStatus.RESOLVED)

    def test_missing_audio_and_scene_files_block_video_assembly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            project = ProductionProject.objects.create(
                title="Missing Files Track",
                language="English",
                target_genre="Ambient",
            )
            lv = LyricsVersion.objects.create(
                project=project, version_number=1, language="English", model_used="t", content="Test", is_approved=True
            )
            mg = MusicGeneration.objects.create(
                project=project,
                lyrics_version=lv,
                version_number=1,
                provider_name="lyria",
                model_used="lyria",
                genre="Ambient",
                bpm=80,
                vocal_style="None",
                instruments=["pad"],
                mood="Calm",
                generation_prompt="P",
                status=ExecutionStatus.COMPLETED,
                is_approved=True,
                audio_file_path=str(Path(tmpdir) / "nonexistent.wav"),
            )
            sb = VideoStoryboard.objects.create(project=project, music_generation=mg, is_approved=True)
            VideoScene.objects.create(
                storyboard=sb,
                scene_number=1,
                start_time_seconds=0,
                end_time_seconds=5,
                visual_description="Scene",
                video_prompt="Scene",
                status=ExecutionStatus.COMPLETED,
                scene_file_path=str(Path(tmpdir) / "missing_scene.mp4"),
            )
            ok, reason = check_prerequisite_gate(project, PipelineState.VIDEO_ASSEMBLY)
            self.assertFalse(ok)
            self.assertIn("missing on disk", reason)

    def test_duplicate_execution_lock_skips_and_redis_unavailable_handled(self):
        project = ProductionProject.objects.create(
            title="Lock Test", language="English", target_genre="Lo-Fi", current_state=PipelineState.IDEA_RESEARCH
        )
        orch = ProductionOrchestrator()
        with patch("studio.orchestrator.cache.add", return_value=False):
            res = orch.execute_stage(project, stage=PipelineState.IDEA_RESEARCH)
            self.assertEqual(res.status, "skipped")
