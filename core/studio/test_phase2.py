import json
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from agents.base import AgentContext
from agents.phase2 import (
    CreativeDirectorAgent,
    LyricsCriticAgent,
    LyricsWriterAgent,
    YouTubeResearchAgent,
    run_lyrics_with_critic_loop,
)
from ai_providers.base import ProviderResponse
from ai_providers.youtube_provider import YouTubeDataProvider
from studio.models import (
    LyricsValidation,
    LyricsVersion,
    PipelineState,
    ProductionProject,
    ProviderConfiguration,
    ResearchReport,
    SongIdea,
)
from studio.tasks import run_lyrics_critic_loop_task, run_pipeline_stage_task


class Phase2YouTubeResearchTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Monsoon Echo", language="Hindi", target_genre="Lo-Fi"
        )

    def test_youtube_research_unconfigured_returns_explicit_status(self):
        agent = YouTubeResearchAgent(provider=YouTubeDataProvider(api_key=""))
        res = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.IDEA_RESEARCH)
        )
        self.assertFalse(res.success)
        self.assertEqual(res.output_payload["integration_status"], "unconfigured")
        self.assertEqual(ResearchReport.objects.count(), 0)

    @patch("ai_providers.youtube_provider.requests.get")
    def test_youtube_research_persists_real_metadata_and_quota(self, mock_get):
        def fake_get(url, params=None, timeout=15):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            if url.endswith("/search"):
                resp.json.return_value = {
                    "items": [{"id": {"videoId": "vid123"}}]
                }
            elif url.endswith("/videos"):
                resp.json.return_value = {
                    "items": [
                        {
                            "id": "vid123",
                            "snippet": {
                                "title": "Midnight Rain Hindi Lofi",
                                "channelId": "ch1",
                                "channelTitle": "Indie Echo",
                                "publishedAt": "2026-10-01T00:00:00Z",
                                "tags": ["lofi", "midnight", "hindi"],
                            },
                            "statistics": {
                                "viewCount": "50000",
                                "likeCount": "3200",
                                "commentCount": "140",
                            },
                        }
                    ]
                }
            elif url.endswith("/channels"):
                resp.json.return_value = {
                    "items": [
                        {
                            "id": "ch1",
                            "snippet": {"title": "Indie Echo"},
                            "statistics": {"subscriberCount": "120000", "videoCount": "45"},
                        }
                    ]
                }
            else:
                resp.json.return_value = {
                    "items": [
                        {
                            "snippet": {
                                "topLevelComment": {
                                    "snippet": {"textDisplay": "Love this midnight vibe!"}
                                }
                            }
                        }
                    ]
                }
            return resp

        mock_get.side_effect = fake_get
        agent = YouTubeResearchAgent(provider=YouTubeDataProvider(api_key="test-yt-key"))
        res = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.IDEA_RESEARCH)
        )
        self.assertTrue(res.success)
        report = ResearchReport.objects.get(project=self.project)
        self.assertEqual(report.video_signals[0]["view_count"], 50000)
        self.assertEqual(report.competitor_channels[0]["subscriber_count"], 120000)
        self.assertGreater(report.quota_units_used, 100)
        cfg = ProviderConfiguration.objects.get(name="youtube_data_api")
        self.assertEqual(cfg.usage_today, report.quota_units_used)


class Phase2CreativeDirectorTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Starlight Drift", language="English", target_genre="Synthwave"
        )

    def test_creative_director_parses_and_ranks_10_concepts(self):
        concepts = [
            {
                "song_title": f"Concept {i}",
                "language": "English",
                "genre": "Synthwave",
                "emotional_theme": "Longing",
                "target_audience": "Night drivers",
                "storyline": f"Storyline {i}",
                "mood": "Dreamy",
                "musical_direction": "Analog pads",
                "target_duration_seconds": 190,
                "bpm_recommendation": 98,
                "originality_assessment": "Fresh synth motif",
                "opportunity_score": 70 + i,
                "overall_ranking": 11 - i,
            }
            for i in range(1, 11)
        ]
        mock_gemini = MagicMock()
        mock_gemini.name = "gemini"
        mock_gemini.generate_json.return_value = {"concepts": concepts}

        agent = CreativeDirectorAgent(provider=mock_gemini)
        res = agent.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.IDEA_GENERATION)
        )
        self.assertTrue(res.success)
        self.assertEqual(self.project.song_ideas.count(), 10)
        top = self.project.song_ideas.order_by("rank").first()
        self.assertEqual(top.song_title, "Concept 10")
        self.assertTrue(top.is_recommended)


class Phase2LyricsAndCriticLoopTests(TestCase):
    def setUp(self):
        self.project = ProductionProject.objects.create(
            title="Raat Ki Baarish", language="Hindi", target_genre="Acoustic"
        )
        self.idea = SongIdea.objects.create(
            project=self.project,
            song_title="Raat Ki Baarish",
            language="Hindi",
            genre="Acoustic",
            emotional_theme="Nostalgia",
            target_audience="Indie listeners",
            storyline="Walking home in late-night rain",
            mood="Melancholic",
            musical_direction="Fingerpicked guitar",
            originality_assessment="Poetic imagery",
            opportunity_score=90.0,
            is_selected=True,
        )

    def test_lyrics_writer_preserves_versions_and_parses_sections(self):
        sample_lyrics = (
            "INTRO\nSoft rain falls\n\n"
            "VERSE 1\nWalking down the quiet street\n\n"
            "PRE-CHORUS\nMemories rise\n\n"
            "CHORUS\nMidnight echo in the rain\n\n"
            "VERSE 2\nNeon reflections fade\n\n"
            "BRIDGE\nHold on to the night\n\n"
            "FINAL CHORUS\nMidnight echo in the rain\n\n"
            "OUTRO\nSilence remains"
        )
        mock_ollama = MagicMock()
        mock_ollama.model = "qwen3:8b"
        mock_ollama.generate.return_value = ProviderResponse(
            text=sample_lyrics, model="qwen3:8b", provider="ollama"
        )
        writer = LyricsWriterAgent(provider=mock_ollama)
        res1 = writer.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.LYRICS_GENERATION)
        )
        res2 = writer.execute_with_tracking(
            AgentContext(project=self.project, stage=PipelineState.LYRICS_GENERATION)
        )
        self.assertTrue(res1.success)
        self.assertTrue(res2.success)
        self.assertEqual(self.project.lyrics_versions.count(), 2)
        v1 = self.project.lyrics_versions.get(version_number=1)
        self.assertIn("CHORUS", v1.structured_sections)

    def test_three_revision_limit_enforced_when_score_below_85(self):
        mock_writer_ollama = MagicMock()
        mock_writer_ollama.model = "qwen3:8b"
        mock_writer_ollama.generate.return_value = ProviderResponse(
            text="INTRO\nLine\nCHORUS\nLine", model="qwen3:8b", provider="ollama"
        )
        mock_critic_ollama = MagicMock()
        mock_critic_ollama.model = "qwen3:8b"
        mock_critic_ollama.generate_json.return_value = {
            "grammar": 15,
            "emotional_impact": 14,
            "storytelling": 10,
            "rhyming": 10,
            "singability": 10,
            "originality": 10,
            "feedback": "Needs stronger chorus imagery.",
        }

        result = run_lyrics_with_critic_loop(
            self.project,
            song_idea=self.idea,
            max_revisions=3,
            writer=LyricsWriterAgent(provider=mock_writer_ollama),
            critic=LyricsCriticAgent(provider=mock_critic_ollama),
        )
        self.assertTrue(result["success"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["revisions_used"], 3)
        # 1 initial + 3 revisions = 4 versions & 4 validations
        self.assertEqual(self.project.lyrics_versions.count(), 4)
        self.assertEqual(LyricsValidation.objects.filter(lyrics_version__project=self.project).count(), 4)
        latest_val = LyricsValidation.objects.first()
        self.assertIn("plagiarism detection", latest_val.feedback.lower())

    def test_critic_loop_stops_early_when_score_passes(self):
        mock_writer_ollama = MagicMock()
        mock_writer_ollama.model = "qwen3:8b"
        mock_writer_ollama.generate.return_value = ProviderResponse(
            text="INTRO\nRain\nCHORUS\nEcho", model="qwen3:8b", provider="ollama"
        )
        mock_critic_ollama = MagicMock()
        mock_critic_ollama.model = "qwen3:8b"
        mock_critic_ollama.generate_json.side_effect = [
            {
                "grammar": 14,
                "emotional_impact": 14,
                "storytelling": 10,
                "rhyming": 10,
                "singability": 10,
                "originality": 10,
                "feedback": "Improve verse 1.",
            },
            {
                "grammar": 18,
                "emotional_impact": 18,
                "storytelling": 13,
                "rhyming": 13,
                "singability": 14,
                "originality": 13,
                "feedback": "Strong revision.",
            },
        ]
        result = run_lyrics_with_critic_loop(
            self.project,
            song_idea=self.idea,
            max_revisions=3,
            writer=LyricsWriterAgent(provider=mock_writer_ollama),
            critic=LyricsCriticAgent(provider=mock_critic_ollama),
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["revisions_used"], 1)
        self.assertEqual(result["final_score"], 89.0)


class Phase2CeleryAndAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.operator = get_user_model().objects.create_user(username="p2_op", password="pw", is_staff=True)
        self.client.force_authenticate(user=self.operator)
        self.project = ProductionProject.objects.create(
            title="Bengal Twilight", language="Bengali", target_genre="Folk Fusion"
        )

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_skips_completed_research_unless_forced(self):
        ResearchReport.objects.create(project=self.project, status="completed", summary="Done")
        res = run_pipeline_stage_task.delay(self.project.pk, PipelineState.IDEA_RESEARCH).get()
        self.assertEqual(res["status"], "skipped")

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_celery_lyrics_critic_loop_task_runs_eager(self):
        idea = SongIdea.objects.create(
            project=self.project,
            song_title="Bengal Twilight",
            language="Bengali",
            genre="Folk Fusion",
            emotional_theme="Hope",
            target_audience="Youth",
            storyline="Riverbank dusk",
            mood="Warm",
            musical_direction="Dotara + ambient pad",
            originality_assessment="Unique",
            opportunity_score=88.0,
            is_selected=True,
        )
        with patch("ai_providers.ollama_provider.OllamaProvider.generate") as mock_gen, patch(
            "ai_providers.ollama_provider.OllamaProvider.generate_json"
        ) as mock_json:
            mock_gen.return_value = ProviderResponse(
                text="INTRO\nDusk\nCHORUS\nRiver", model="qwen3:8b", provider="ollama"
            )
            mock_json.return_value = {
                "grammar": 18,
                "emotional_impact": 18,
                "storytelling": 13,
                "rhyming": 13,
                "singability": 13,
                "originality": 13,
                "feedback": "Great.",
            }
            res = run_lyrics_critic_loop_task.delay(self.project.pk, idea.pk).get()
            self.assertTrue(res["passed"])

    def test_phase2_rest_endpoints_rank_select_and_approval_gate(self):
        i1 = SongIdea.objects.create(
            project=self.project,
            song_title="Idea A",
            language="Bengali",
            genre="Folk",
            emotional_theme="Joy",
            target_audience="All",
            storyline="A",
            mood="Bright",
            musical_direction="Flute",
            originality_assessment="Good",
            opportunity_score=65.0,
        )
        i2 = SongIdea.objects.create(
            project=self.project,
            song_title="Idea B",
            language="Bengali",
            genre="Folk",
            emotional_theme="Nostalgia",
            target_audience="All",
            storyline="B",
            mood="Calm",
            musical_direction="Dotara",
            originality_assessment="Great",
            opportunity_score=92.0,
        )
        rank_resp = self.client.post(f"/api/v1/projects/{self.project.pk}/rank-ideas/")
        self.assertEqual(rank_resp.status_code, 200)
        i2.refresh_from_db()
        self.assertEqual(i2.rank, 1)

        sel_resp = self.client.post(f"/api/v1/song-ideas/{i2.pk}/select/")
        self.assertEqual(sel_resp.status_code, 200)
        i2.refresh_from_db()
        self.assertTrue(i2.is_selected)

        lv = LyricsVersion.objects.create(
            project=self.project,
            song_idea=i2,
            version_number=1,
            language="Bengali",
            content="CHORUS\nTest",
        )
        LyricsValidation.objects.create(lyrics_version=lv, overall_score=70.0, passed=False)
        blocked_resp = self.client.post(f"/api/v1/lyrics-versions/{lv.pk}/approve/")
        self.assertEqual(blocked_resp.status_code, 400)

        forced_resp = self.client.post(
            f"/api/v1/lyrics-versions/{lv.pk}/approve/",
            {"force": True},
            format="json",
        )
        self.assertEqual(forced_resp.status_code, 200)
        self.assertTrue(forced_resp.data["is_approved"])
