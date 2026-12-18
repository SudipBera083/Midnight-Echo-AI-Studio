from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    AgentExecution,
    ExecutionStatus,
    HealthStatus,
    IncidentSeverity,
    IncidentStatus,
    IncidentType,
    MonitoringAlert,
    MonitoringIncident,
    PipelineState,
    ProductionProject,
    ProviderHealthCheck,
)
from studio.monitoring import (
    acknowledge_incident,
    compute_reliability_metrics,
    detect_stuck_stages,
    record_incident,
    reconcile_monitoring_incidents,
    resolve_incident,
    run_system_monitoring,
)
from studio.monitoring_tasks import (
    detect_stuck_pipeline_stages_task,
    reconcile_monitoring_incidents_task,
    run_system_monitoring_task,
)


class MonitoringEngineTests(APITestCase):
    def test_healthy_paused_waiting_completed_and_missing_timestamp_exclusions(self):
        now = timezone.now()
        old_start = now - timedelta(seconds=2000)

        p_healthy = ProductionProject.objects.create(
            title="Healthy", language="English", target_genre="Ambient", current_state=PipelineState.IDEA_RESEARCH
        )
        p_paused = ProductionProject.objects.create(
            title="Paused", language="English", target_genre="Ambient", current_state=PipelineState.PAUSED
        )
        p_waiting = ProductionProject.objects.create(
            title="Waiting", language="English", target_genre="Ambient", current_state=PipelineState.WAITING_FOR_USER
        )

        # Recent running execution (within threshold) -> not stuck
        AgentExecution.objects.create(
            project=p_healthy,
            agent_name="research",
            stage=PipelineState.IDEA_RESEARCH,
            status=ExecutionStatus.RUNNING,
            started_at=now - timedelta(seconds=10),
        )
        # Missing started_at -> insufficient evidence, not flagged stuck
        AgentExecution.objects.create(
            project=p_healthy,
            agent_name="research",
            stage=PipelineState.IDEA_RESEARCH,
            status=ExecutionStatus.RUNNING,
            started_at=None,
        )
        # Paused & Waiting projects -> excluded even with old started_at
        AgentExecution.objects.create(
            project=p_paused,
            agent_name="music",
            stage=PipelineState.MUSIC_GENERATION,
            status=ExecutionStatus.RUNNING,
            started_at=old_start,
        )
        AgentExecution.objects.create(
            project=p_waiting,
            agent_name="lyrics",
            stage=PipelineState.LYRICS_VALIDATION,
            status=ExecutionStatus.RUNNING,
            started_at=old_start,
        )
        # Completed execution -> excluded
        AgentExecution.objects.create(
            project=p_healthy,
            agent_name="idea",
            stage=PipelineState.IDEA_GENERATION,
            status=ExecutionStatus.COMPLETED,
            started_at=old_start,
            completed_at=now - timedelta(seconds=1900),
        )

        stuck = detect_stuck_stages(now=now)
        self.assertEqual(stuck, [])
        self.assertEqual(MonitoringIncident.objects.count(), 0)

    @override_settings(MONITORING_STAGE_TIMEOUTS={PipelineState.IDEA_RESEARCH: 30})
    def test_stuck_running_stage_with_configurable_timeout_and_unknown_provider(self):
        now = timezone.now()
        p = ProductionProject.objects.create(
            title="Stuck Track", language="English", target_genre="Synthwave", current_state=PipelineState.IDEA_RESEARCH
        )
        AgentExecution.objects.create(
            project=p,
            agent_name="research",
            stage=PipelineState.IDEA_RESEARCH,
            status=ExecutionStatus.RUNNING,
            started_at=now - timedelta(seconds=45),
        )
        ProviderHealthCheck.objects.create(
            provider_id="celery_worker",
            provider_name="Celery Worker",
            category="infrastructure",
            status=HealthStatus.UNKNOWN,
            check_type="LIVE",
        )

        report = run_system_monitoring()
        self.assertEqual(report["stuck_stages_detected"], 1)
        # UNKNOWN provider must NOT generate a degradation incident
        self.assertEqual(
            MonitoringIncident.objects.filter(incident_type=IncidentType.WORKER_UNAVAILABLE).count(),
            0,
        )
        self.assertEqual(
            MonitoringIncident.objects.filter(incident_type=IncidentType.STAGE_TIMEOUT, project=p).count(),
            1,
        )


class IncidentManagementTests(APITestCase):
    def test_dedup_ack_resolve_reopen_redaction_and_concurrency(self):
        p = ProductionProject.objects.create(
            title="Incident Track", language="English", target_genre="Lo-Fi", current_state=PipelineState.FAILED
        )
        inc1, created1 = record_incident(
            incident_type=IncidentType.TASK_FAILURE,
            severity=IncidentSeverity.ERROR,
            title="Failed stage",
            sanitized_error="Bearer sk-secret-999 failed",
            project=p,
            stage=PipelineState.MUSIC_GENERATION,
            qualifier="music",
        )
        self.assertTrue(created1)
        self.assertNotIn("sk-secret-999", inc1.sanitized_error)
        self.assertEqual(MonitoringAlert.objects.filter(incident=inc1, status="RECORDED").count(), 1)

        # Duplicate occurrence increments count instead of creating new row
        inc2, created2 = record_incident(
            incident_type=IncidentType.TASK_FAILURE,
            severity=IncidentSeverity.ERROR,
            title="Failed stage",
            project=p,
            stage=PipelineState.MUSIC_GENERATION,
            qualifier="music",
        )
        self.assertFalse(created2)
        self.assertEqual(inc1.pk, inc2.pk)
        self.assertEqual(inc2.occurrence_count, 2)

        # Alert cooldown suppresses immediate storm
        self.assertEqual(MonitoringAlert.objects.filter(incident=inc1).count(), 1)

        acknowledge_incident(inc2, actor="admin", notes="Investigating")
        inc2.refresh_from_db()
        self.assertEqual(inc2.status, IncidentStatus.ACKNOWLEDGED)

        resolve_incident(inc2, actor="admin", notes="Fixed")
        inc2.refresh_from_db()
        self.assertEqual(inc2.status, IncidentStatus.RESOLVED)

        # Re-occurring after RESOLVED creates a fresh incident while preserving history
        inc3, created3 = record_incident(
            incident_type=IncidentType.TASK_FAILURE,
            severity=IncidentSeverity.ERROR,
            title="Failed stage again",
            project=p,
            stage=PipelineState.MUSIC_GENERATION,
            qualifier="music",
        )
        self.assertTrue(created3)
        self.assertNotEqual(inc3.pk, inc2.pk)
        self.assertEqual(MonitoringIncident.objects.count(), 2)

        # Simulate IntegrityError race on create
        with patch.object(MonitoringIncident.objects, "create", side_effect=IntegrityError("race")):
            inc4, created4 = record_incident(
                incident_type=IncidentType.TASK_FAILURE,
                severity=IncidentSeverity.ERROR,
                title="Race",
                project=p,
                stage=PipelineState.MUSIC_GENERATION,
                qualifier="music",
            )
            self.assertFalse(created4)
            self.assertEqual(inc4.pk, inc3.pk)


class CeleryMonitoringTasksTests(APITestCase):
    def test_monitoring_tasks_locking_redis_unavailable_and_failure_handling(self):
        with patch("studio.monitoring.cache.add", return_value=False):
            res = run_system_monitoring_task.apply().result
            self.assertEqual(res["status"], "skipped")

        with patch("studio.monitoring.cache.add", side_effect=ConnectionError("Redis down")):
            res = detect_stuck_pipeline_stages_task.apply().result
            self.assertEqual(res["status"], "ok")

        with patch("studio.monitoring_tasks.run_system_monitoring", side_effect=RuntimeError("boom sk-123")):
            res = run_system_monitoring_task.apply().result
            self.assertEqual(res["status"], "failed")
            self.assertIn("boom", res["error"])

        rec_res = reconcile_monitoring_incidents_task.apply().result
        self.assertEqual(rec_res["status"], "ok")


class RecoveryAndMonitoringAPITests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.staff_user = User.objects.create_user(
            username="ops_admin", password="secret-pass-123", is_staff=True
        )
        self.client.force_authenticate(user=self.staff_user)

    def test_safe_retry_exhaustion_approval_preservation_and_apis(self):
        p = ProductionProject.objects.create(
            title="Recovery Track",
            language="English",
            target_genre="Synthwave",
            current_state=PipelineState.FAILED,
            previous_state=PipelineState.MUSIC_GENERATION,
        )
        # Exhaust retries (3 failed executions)
        for _ in range(3):
            AgentExecution.objects.create(
                project=p,
                agent_name="music_production",
                stage=PipelineState.MUSIC_GENERATION,
                status=ExecutionStatus.FAILED,
                error_message="Provider timeout",
            )

        retry_res = self.client.post(f"/api/v1/monitoring/projects/{p.pk}/retry/", {}, format="json")
        self.assertEqual(retry_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(retry_res.json()["success"])
        self.assertIn("Maximum retry limit", retry_res.json()["result"]["error"])

        # Paused project cannot be retried, only resumed
        p_paused = ProductionProject.objects.create(
            title="Paused Track",
            language="English",
            target_genre="Lo-Fi",
            current_state=PipelineState.PAUSED,
            previous_state=PipelineState.IDEA_RESEARCH,
        )
        bad_retry = self.client.post(f"/api/v1/monitoring/projects/{p_paused.pk}/retry/", {}, format="json")
        self.assertEqual(bad_retry.status_code, status.HTTP_400_BAD_REQUEST)
        good_resume = self.client.post(f"/api/v1/monitoring/projects/{p_paused.pk}/resume/", {}, format="json")
        self.assertEqual(good_resume.status_code, status.HTTP_200_OK)
        self.assertEqual(good_resume.json()["current_state"], PipelineState.IDEA_RESEARCH)

        # Monitoring endpoints: summary, reliability, incidents filtering & 404
        run_system_monitoring()
        summary = self.client.get("/api/v1/monitoring/summary/")
        self.assertEqual(summary.status_code, status.HTTP_200_OK)
        self.assertIn("overall_status", summary.json())

        rel = self.client.get("/api/v1/monitoring/reliability/")
        self.assertEqual(rel.status_code, status.HTTP_200_OK)
        self.assertEqual(rel.json()["failed_executions"], 3)

        incs = self.client.get("/api/v1/monitoring/incidents/?status=OPEN&page_size=5")
        self.assertEqual(incs.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(incs.json()["total"], 1)
        first_id = incs.json()["results"][0]["incident_id"]

        ack = self.client.post(f"/api/v1/monitoring/incidents/{first_id}/acknowledge/", {"notes": "Ack"}, format="json")
        self.assertEqual(ack.status_code, status.HTTP_200_OK)
        self.assertEqual(ack.json()["status"], IncidentStatus.ACKNOWLEDGED)

        resv = self.client.post(f"/api/v1/monitoring/incidents/{first_id}/resolve/", {"notes": "Done"}, format="json")
        self.assertEqual(resv.status_code, status.HTTP_200_OK)
        self.assertEqual(resv.json()["status"], IncidentStatus.RESOLVED)

        missing = self.client.get("/api/v1/monitoring/incidents/not-a-valid-id/")
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)


class MonitoringSecurityTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.regular_user = User.objects.create_user(
            username="viewer_user", password="viewer-pass-123", is_staff=False
        )
        self.staff_user = User.objects.create_user(
            username="ops_staff", password="staff-pass-123", is_staff=True
        )
        self.failed_project = ProductionProject.objects.create(
            title="Locked Failed Track",
            language="English",
            target_genre="Synthwave",
            current_state=PipelineState.FAILED,
            previous_state=PipelineState.IDEA_RESEARCH,
        )
        self.paused_project = ProductionProject.objects.create(
            title="Locked Paused Track",
            language="English",
            target_genre="Ambient",
            current_state=PipelineState.PAUSED,
            previous_state=PipelineState.IDEA_RESEARCH,
        )
        self.incident, _ = record_incident(
            incident_type=IncidentType.PIPELINE_FAILURE,
            severity=IncidentSeverity.ERROR,
            title="Pipeline failed",
            project=self.failed_project,
            stage=PipelineState.IDEA_RESEARCH,
            qualifier="sec",
        )

    def _state_changing_endpoints(self):
        return [
            ("/api/v1/monitoring/run/", {}),
            (f"/api/v1/monitoring/incidents/{self.incident.incident_id}/acknowledge/", {"notes": "ack"}),
            (f"/api/v1/monitoring/incidents/{self.incident.incident_id}/resolve/", {"notes": "res"}),
            (f"/api/v1/monitoring/projects/{self.failed_project.pk}/retry/", {}),
            (f"/api/v1/monitoring/projects/{self.paused_project.pk}/resume/", {}),
        ]

    def test_unauthenticated_requests_rejected_on_all_state_changing_endpoints(self):
        self.client.force_authenticate(user=None)
        for url, payload in self._state_changing_endpoints():
            res = self.client.post(url, payload, format="json")
            self.assertIn(
                res.status_code,
                (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN),
                f"Expected 401/403 for unauthenticated POST {url}, got {res.status_code}",
            )
        self.incident.refresh_from_db()
        self.paused_project.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.OPEN)
        self.assertEqual(self.paused_project.current_state, PipelineState.PAUSED)

    def test_authenticated_non_staff_user_forbidden_on_all_state_changing_endpoints(self):
        self.client.force_authenticate(user=self.regular_user)
        for url, payload in self._state_changing_endpoints():
            res = self.client.post(url, payload, format="json")
            self.assertEqual(
                res.status_code,
                status.HTTP_403_FORBIDDEN,
                f"Expected 403 for non-staff POST {url}, got {res.status_code}",
            )
        self.incident.refresh_from_db()
        self.paused_project.refresh_from_db()
        self.assertEqual(self.incident.status, IncidentStatus.OPEN)
        self.assertEqual(self.paused_project.current_state, PipelineState.PAUSED)

    def test_authenticated_staff_records_actor_and_cannot_bypass_orchestrator_gates(self):
        self.client.force_authenticate(user=self.staff_user)

        run_res = self.client.post("/api/v1/monitoring/run/", {}, format="json")
        self.assertEqual(run_res.status_code, status.HTTP_200_OK)
        self.assertEqual(run_res.json()["actor"], "ops_staff")

        ack_res = self.client.post(
            f"/api/v1/monitoring/incidents/{self.incident.incident_id}/acknowledge/",
            {"notes": "Staff ack"},
            format="json",
        )
        self.assertEqual(ack_res.status_code, status.HTTP_200_OK)
        self.assertEqual(ack_res.json()["acknowledged_by"], "ops_staff")

        resv_res = self.client.post(
            f"/api/v1/monitoring/incidents/{self.incident.incident_id}/resolve/",
            {"notes": "Staff resolve"},
            format="json",
        )
        self.assertEqual(resv_res.status_code, status.HTTP_200_OK)
        self.assertEqual(resv_res.json()["resolved_by"], "ops_staff")

        resume_res = self.client.post(
            f"/api/v1/monitoring/projects/{self.paused_project.pk}/resume/",
            {},
            format="json",
        )
        self.assertEqual(resume_res.status_code, status.HTTP_200_OK)
        self.assertEqual(resume_res.json()["actor"], "ops_staff")

        # Staff still cannot bypass orchestrator prerequisite gates on WAITING_FOR_USER project
        waiting_proj = ProductionProject.objects.create(
            title="Gate Locked Track",
            language="English",
            target_genre="Synthwave",
            current_state=PipelineState.WAITING_FOR_USER,
            previous_state=PipelineState.VIDEO_ASSEMBLY,
        )
        gate_retry = self.client.post(
            f"/api/v1/monitoring/projects/{waiting_proj.pk}/retry/",
            {"payload": {"force": True}},
            format="json",
        )
        self.assertEqual(gate_retry.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(gate_retry.json()["success"])
