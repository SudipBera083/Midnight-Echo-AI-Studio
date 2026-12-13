from unittest.mock import MagicMock, patch
from django.db import IntegrityError
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from agents.base import AgentContext, PhaseNotImplementedError
from agents.registry import AGENT_CLASSES, list_registered_agents
from ai_providers.base import ProviderUnavailableError
from ai_providers.ollama_provider import OllamaProvider
from studio.models import (
    AgentExecution,
    ExecutionStatus,
    LyricsValidation,
    LyricsVersion,
    PipelineState,
    ProductionProject,
    SongIdea,
)
from studio.security import redact_sensitive_text
from studio.state_machine import (
    InvalidTransitionError,
    PrerequisiteGateError,
    transition_project,
)
from studio.storage import MEDIA_SUBDIRECTORIES, ensure_media_directories, get_project_artifact_path
from studio.tasks import health_ping_task


class StorageAndSecurityTests(TestCase):
    def test_ensure_media_directories_creates_all_subdirectories(self):
        paths = ensure_media_directories()
        for sub in MEDIA_SUBDIRECTORIES:
            self.assertIn(sub, paths)
            self.assertTrue(paths[sub].exists())

    def test_get_project_artifact_path_never_overwrites_existing(self):
        project = ProductionProject.objects.create(title="Midnight Rain")
        first = get_project_artifact_path("lyrics", project.production_id, "song.txt", version=1)
        first.write_text("Approved v1", encoding="utf-8")
        second = get_project_artifact_path("lyrics", project.production_id, "song.txt", version=1)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_text(encoding="utf-8"), "Approved v1")

    def test_secret_redaction_strips_keys_and_tokens(self):
        sample = "Failed with AIzaSyDummyKey123456789012345678 and Bearer secret-token-123"
        redacted = redact_sensitive_text(sample)
        self.assertNotIn("AIzaSyDummyKey", redacted)
        self.assertNotIn("secret-token-123", redacted)
        self.assertIn("[REDACTED_GOOGLE_KEY]", redacted)


class StateMachineAndModelTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Echoes of Dawn",
            language="Hindi",
            target_genre="Ambient Lo-Fi",
        )

    def test_lyrics_version_unique_per_project(self):
        LyricsVersion.objects.create(project=self.project, version_number=1, language="Hindi", content="Test")
        with self.assertRaises(IntegrityError):
            LyricsVersion.objects.create(project=self.project, version_number=1, language="Hindi", content="Dup")

    def test_prerequisite_gate_blocks_lyrics_without_selected_idea(self):
        transition_project(self.project, PipelineState.IDEA_GENERATION)
        transition_project(self.project, PipelineState.IDEA_VALIDATION)
        with self.assertRaises(PrerequisiteGateError):
            transition_project(self.project, PipelineState.LYRICS_GENERATION)

        SongIdea.objects.create(
            project=self.project,
            song_title="Echoes of Dawn",
            language="Hindi",
            genre="Ambient Lo-Fi",
            emotional_theme="Nostalgia",
            target_audience="Night listeners",
            storyline="A quiet train journey at 2 AM",
            mood="Melancholic",
            musical_direction="Soft Rhodes + rain ambience",
            originality_assessment="Original metaphor",
            opportunity_score=91.0,
            is_selected=True,
        )
        updated = transition_project(self.project, PipelineState.LYRICS_GENERATION)
        self.assertEqual(updated.current_state, PipelineState.LYRICS_GENERATION)

    def test_prerequisite_gate_blocks_music_without_passed_lyrics(self):
        self.project.current_state = PipelineState.LYRICS_VALIDATION
        self.project.save()

        lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="Hindi",
            content="[Verse 1]\nRaat ki khamoshi...",
            is_approved=True,
        )
        LyricsValidation.objects.create(
            lyrics_version=lyrics,
            overall_score=72.0,
            passed=False,
        )
        with self.assertRaises(PrerequisiteGateError):
            transition_project(self.project, PipelineState.MUSIC_GENERATION)

        LyricsValidation.objects.create(
            lyrics_version=lyrics,
            overall_score=89.0,
            passed=True,
        )
        updated = transition_project(self.project, PipelineState.MUSIC_GENERATION)
        self.assertEqual(updated.current_state, PipelineState.MUSIC_GENERATION)

    def test_pause_resume_and_cancel_transitions(self):
        paused = transition_project(self.project, PipelineState.PAUSED)
        self.assertEqual(paused.current_state, PipelineState.PAUSED)
        self.assertEqual(paused.previous_state, PipelineState.IDEA_RESEARCH)

        resumed = transition_project(paused, PipelineState.IDEA_RESEARCH)
        self.assertEqual(resumed.current_state, PipelineState.IDEA_RESEARCH)

        cancelled = transition_project(resumed, PipelineState.CANCELLED)
        with self.assertRaises(InvalidTransitionError):
            transition_project(cancelled, PipelineState.IDEA_RESEARCH)


class AgentAndProviderTests(TestCase):
    def test_all_13_agents_registered(self):
        self.assertGreaterEqual(len(AGENT_CLASSES), 13)

    def test_all_agents_active_in_phase6(self):
        agents = list_registered_agents()
        self.assertTrue(all(a["status"] == "active" for a in agents))

    @patch("ai_providers.ollama_provider.requests.get")
    def test_ollama_health_check_online(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"models": [{"name": "qwen3:8b"}]}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        health = OllamaProvider(model="qwen3:8b").check_health()
        self.assertEqual(health["status"], "online")
        self.assertTrue(health["model_available"])

    @patch("ai_providers.ollama_provider.requests.post")
    def test_ollama_generate_offline_raises_unavailable(self, mock_post):
        import requests as req_lib

        mock_post.side_effect = req_lib.ConnectionError("Connection refused")
        with self.assertRaises(ProviderUnavailableError):
            OllamaProvider().generate("Write a chorus")


class CeleryAndAPITests(TestCase):
    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_health_ping_task_eager(self):
        res = health_ping_task.delay("studio-check").get()
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["echo"], "studio-check")

    def test_api_endpoints(self):
        client = APIClient()
        op = get_user_model().objects.create_user(username="api_op", password="pw", is_staff=True)
        client.force_authenticate(user=op)
        create_resp = client.post(
            "/api/v1/projects/",
            {"title": "Midnight Horizon", "language": "English", "target_genre": "Synthwave"},
            format="json",
        )
        self.assertEqual(create_resp.status_code, 201)
        project_id = create_resp.data["id"]

        overview_resp = client.get("/api/v1/overview/")
        self.assertEqual(overview_resp.status_code, 200)
        self.assertEqual(overview_resp.data["metrics"]["total_projects"], 1)

        agents_resp = client.get("/api/v1/agents/")
        self.assertEqual(agents_resp.status_code, 200)
        self.assertGreaterEqual(len(agents_resp.data["agents"]), 13)

        pause_resp = client.post(f"/api/v1/projects/{project_id}/pause/")
        self.assertEqual(pause_resp.status_code, 200)
        self.assertEqual(pause_resp.data["current_state"], PipelineState.PAUSED)

        resume_resp = client.post(f"/api/v1/projects/{project_id}/resume/")
        self.assertEqual(resume_resp.status_code, 200)
        self.assertEqual(resume_resp.data["current_state"], PipelineState.IDEA_RESEARCH)

        approve_resp = client.post(f"/api/v1/projects/{project_id}/approve/")
        self.assertEqual(approve_resp.status_code, 200)
        self.assertTrue(approve_resp.data["final_approved"])
