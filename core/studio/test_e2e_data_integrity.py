from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from studio.models import (
    DailyAnalyticsRecord,
    IncidentSeverity,
    IncidentStatus,
    IncidentType,
    LyricsVersion,
    MonitoringIncident,
    ProductionProject,
    SongIdea,
)
from studio.monitoring import record_incident, resolve_incident


class DatabaseAndDataIntegrityE2ETests(APITestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_user(
            username="integrity_op", password="pw", is_staff=True
        )
        self.client.force_authenticate(user=self.operator)

    def test_unique_constraints_versioning_null_analytics_and_rollback(self):
        project = ProductionProject.objects.create(
            title="Integrity Track", language="English", target_genre="Ambient"
        )
        idea = SongIdea.objects.create(
            project=project,
            song_title="Integrity",
            language="English",
            genre="Ambient",
            emotional_theme="Calm",
            target_audience="All",
            storyline="Sky",
            mood="Calm",
            musical_direction="Pads",
            opportunity_score=88,
            rank=1,
        )
        v1 = LyricsVersion.objects.create(
            project=project, song_idea=idea, version_number=1, language="English", model_used="t", content="V1"
        )
        v2 = LyricsVersion.objects.create(
            project=project, song_idea=idea, version_number=2, language="English", model_used="t", content="V2"
        )
        self.assertEqual(v1.project_id, project.pk)
        self.assertEqual(v2.version_number, 2)

        # Duplicate active incident fingerprint blocked by DB constraint
        inc, _ = record_incident(
            incident_type=IncidentType.TASK_FAILURE,
            severity=IncidentSeverity.WARNING,
            title="Test",
            project=project,
            stage="IDEA_RESEARCH",
            qualifier="q1",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MonitoringIncident.objects.create(
                    fingerprint=inc.fingerprint,
                    incident_type=IncidentType.TASK_FAILURE,
                    severity=IncidentSeverity.WARNING,
                    status=IncidentStatus.OPEN,
                    title="Dup",
                )

        # Incident history preserved on resolve
        resolve_incident(inc, actor="admin", notes="Resolved")
        self.assertEqual(MonitoringIncident.objects.filter(pk=inc.pk).count(), 1)

        # Null analytics preserved (never converted to 0)
        DailyAnalyticsRecord.objects.create(youtube_video=None, record_date="2026-12-01", views=None)
        summary = self.client.get("/api/v1/command-center/summary/")
        self.assertEqual(summary.status_code, status.HTTP_200_OK)
        self.assertIsNone(summary.json()["analytics"]["metrics"]["views"])

    def test_pagination_bounds_enforced_on_monitoring_and_command_center(self):
        for i in range(15):
            ProductionProject.objects.create(title=f"Bulk {i}", language="English", target_genre="Lo-Fi")
        res = self.client.get("/api/v1/command-center/projects/?page_size=5&page=2")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.json()["total"], 15)
        self.assertEqual(len(res.json()["results"]), 5)

        mon_res = self.client.get("/api/v1/monitoring/incidents/?page_size=500")
        self.assertEqual(mon_res.status_code, status.HTTP_200_OK)
        self.assertLessEqual(mon_res.json()["page_size"], 100)
