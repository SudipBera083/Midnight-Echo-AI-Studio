from collections import Counter
import json
import logging
import re
from typing import Any
from django.conf import settings
from django.db.models import Max

from ai_providers.base import ProviderError, ProviderQuotaError, ProviderUnavailableError
from ai_providers.gemini_provider import GeminiProvider
from ai_providers.ollama_provider import OllamaProvider
from ai_providers.youtube_provider import YouTubeDataProvider
from studio.models import (
    AnalyticsSnapshot,
    LyricsValidation,
    LyricsVersion,
    PipelineState,
    ProviderConfiguration,
    ResearchReport,
    SongIdea,
)
from studio.storage import get_project_artifact_path

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = ("Hindi", "Bengali", "English", "Sanskrit")

LANGUAGE_SEARCH_QUERIES: dict[str, tuple[str, str]] = {
    "Hindi": ("trending hindi independent music", "hi"),
    "Bengali": ("trending bengali indie song", "bn"),
    "English": ("trending indie chill english music", "en"),
    "Sanskrit": ("sanskrit fusion devotional ambient music", "sa"),
}

REQUIRED_LYRICS_SECTIONS = (
    "INTRO",
    "VERSE 1",
    "PRE-CHORUS",
    "CHORUS",
    "VERSE 2",
    "BRIDGE",
    "FINAL CHORUS",
    "OUTRO",
)

CRITIC_RUBRIC_MAX: dict[str, int] = {
    "grammar": 20,
    "emotional_impact": 20,
    "storytelling": 15,
    "rhyming": 15,
    "singability": 15,
    "originality": 15,
}


def _track_provider_usage(provider_name: str, units: int) -> None:
    config, _ = ProviderConfiguration.objects.get_or_create(
        name=provider_name,
        defaults={
            "provider_type": "youtube" if "youtube" in provider_name else "llm",
            "is_free_tier": True,
            "daily_quota_limit": getattr(settings, "YOUTUBE_DAILY_QUOTA_LIMIT", 10000)
            if "youtube" in provider_name
            else getattr(settings, "GEMINI_DAILY_REQUEST_LIMIT", 100),
        },
    )
    config.usage_today += units
    config.save(update_fields=["usage_today", "updated_at"])


def _extract_keywords(texts: list[str], top_n: int = 15) -> list[str]:
    stopwords = {
        "the", "and", "for", "with", "official", "video", "song", "music",
        "lyrics", "new", "full", "audio", "feat", "from", "this", "that",
    }
    counter: Counter[str] = Counter()
    for text in texts:
        for token in re.findall(r"[A-Za-z\u0900-\u097F\u0980-\u09FF]{3,}", text.lower()):
            if token not in stopwords:
                counter[token] += 1
    return [word for word, _ in counter.most_common(top_n)]


def parse_lyrics_sections(content: str) -> dict[str, str]:
    """Extract structured song sections from generated lyrics text."""
    sections: dict[str, str] = {}
    current_key = "INTRO"
    buffer: list[str] = []
    header_pattern = re.compile(
        r"^\s*[\[\(#*]*(INTRO|VERSE\s*1|PRE-CHORUS|CHORUS|VERSE\s*2|BRIDGE|FINAL\s*CHORUS|OUTRO)[\]\):#*\s]*$",
        re.IGNORECASE,
    )
    for line in content.splitlines():
        match = header_pattern.match(line)
        if match:
            if buffer:
                sections[current_key] = "\n".join(buffer).strip()
                buffer = []
            current_key = re.sub(r"\s+", " ", match.group(1).upper())
        else:
            buffer.append(line)
    if buffer:
        sections[current_key] = "\n".join(buffer).strip()
    return sections


class YouTubeResearchAgent(BaseAgent):
    name = "YouTubeResearchAgent"
    stage = PipelineState.IDEA_RESEARCH
    provider_name = "youtube_data_api"
    target_phase = 2
    description = "Researches YouTube trends, competitor channels, and engagement signals via YouTube Data API v3."

    def __init__(self, provider: YouTubeDataProvider | None = None) -> None:
        self.provider = provider or YouTubeDataProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        keywords_override = context.input_payload.get("keywords") or []
        categories = context.input_payload.get("categories") or [project.language]
        for lang in categories:
            if lang not in LANGUAGE_SEARCH_QUERIES and not keywords_override:
                categories = [project.language if project.language in LANGUAGE_SEARCH_QUERIES else "English"]
                break

        if not self.provider.api_key:
            return AgentResult(
                success=False,
                output_payload={"integration_status": "unconfigured"},
                error_message="YouTube Data API key is not configured (YOUTUBE_API_KEY).",
                logs="Aborted YouTube research: YOUTUBE_API_KEY missing.",
            )

        quota_used = 0
        queries: list[tuple[str, str | None]] = []
        for kw in keywords_override:
            queries.append((str(kw), None))
        if not queries:
            for lang in categories:
                q, code = LANGUAGE_SEARCH_QUERIES.get(lang, LANGUAGE_SEARCH_QUERIES["English"])
                if project.target_genre:
                    q = f"{project.target_genre} {q}"
                queries.append((q, code))

        video_ids: list[str] = []
        query_topics: list[str] = []
        try:
            for query_text, lang_code in queries[:4]:
                query_topics.append(query_text)
                search_items = self.provider.search_music_videos(
                    query=query_text,
                    max_results=int(context.input_payload.get("max_results", 8)),
                    relevance_language=lang_code,
                )
                quota_used += 100
                for item in search_items:
                    vid = item.get("id", {}).get("videoId")
                    if vid and vid not in video_ids:
                        video_ids.append(vid)

            video_details = self.provider.get_video_details(video_ids)
            quota_used += 1 if video_ids else 0

            channel_ids = [
                v.get("snippet", {}).get("channelId", "")
                for v in video_details
                if v.get("snippet", {}).get("channelId")
            ]
            channel_details = self.provider.get_channel_details(channel_ids)
            quota_used += 1 if channel_ids else 0

            video_signals: list[dict[str, Any]] = []
            text_corpus: list[str] = []
            comment_insights: list[dict[str, Any]] = []

            for v in video_details:
                snippet = v.get("snippet", {})
                stats = v.get("statistics", {})
                vid = v.get("id", "")
                title = snippet.get("title", "")
                tags = snippet.get("tags", []) or []
                text_corpus.append(title)
                text_corpus.extend(tags[:10])
                video_signals.append(
                    {
                        "video_id": vid,
                        "title": title,
                        "channel_title": snippet.get("channelTitle", ""),
                        "published_at": snippet.get("publishedAt", ""),
                        "view_count": int(stats.get("viewCount", 0) or 0),
                        "like_count": int(stats.get("likeCount", 0) or 0),
                        "comment_count": int(stats.get("commentCount", 0) or 0),
                        "tags": tags[:10],
                    }
                )

            # Fetch comments for top 3 videos only to conserve quota
            for sig in sorted(video_signals, key=lambda x: x["view_count"], reverse=True)[:3]:
                comments = self.provider.get_top_comments(sig["video_id"], max_results=5)
                quota_used += 1
                if comments:
                    comment_insights.append(
                        {"video_id": sig["video_id"], "title": sig["title"], "comments": comments}
                    )

            competitor_channels = [
                {
                    "channel_id": ch.get("id", ""),
                    "title": ch.get("snippet", {}).get("title", ""),
                    "subscriber_count": int(ch.get("statistics", {}).get("subscriberCount", 0) or 0),
                    "video_count": int(ch.get("statistics", {}).get("videoCount", 0) or 0),
                }
                for ch in channel_details
            ]

            extracted_keywords = _extract_keywords(text_corpus)
            historical_count = AnalyticsSnapshot.objects.count()
            historical_comparison = {
                "historical_snapshots_available": historical_count,
                "note": (
                    "Historical channel snapshots compared."
                    if historical_count > 0
                    else "No historical YouTube Analytics snapshots recorded yet."
                ),
            }

            summary = (
                f"Analyzed {len(video_signals)} YouTube music videos across {len(competitor_channels)} "
                f"channels for queries: {', '.join(query_topics)}."
            )

            report = ResearchReport.objects.create(
                project=project,
                query_topics=query_topics,
                trending_themes=extracted_keywords[:8],
                keywords=extracted_keywords,
                competitor_channels=competitor_channels,
                video_signals=video_signals,
                comment_insights=comment_insights,
                historical_comparison=historical_comparison,
                summary=summary,
                quota_units_used=quota_used,
                status="completed",
                source_provider=self.provider.name,
            )

            report_path = get_project_artifact_path(
                "research", project.production_id, f"research_{report.pk}.json"
            )
            report_path.write_text(
                json.dumps(
                    {
                        "report_id": report.pk,
                        "query_topics": query_topics,
                        "keywords": extracted_keywords,
                        "video_signals": video_signals,
                        "competitor_channels": competitor_channels,
                        "comment_insights": comment_insights,
                        "historical_comparison": historical_comparison,
                        "quota_units_used": quota_used,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            report.report_file_path = str(report_path)
            report.save(update_fields=["report_file_path", "updated_at"])
            _track_provider_usage(self.provider.name, quota_used)

            return AgentResult(
                success=True,
                output_payload={
                    "report_id": report.pk,
                    "videos_analyzed": len(video_signals),
                    "channels_analyzed": len(competitor_channels),
                    "quota_units_used": quota_used,
                    "keywords": extracted_keywords,
                },
                generated_files=[str(report_path)],
                logs=summary,
            )
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            return AgentResult(
                success=False,
                output_payload={"integration_status": "error", "quota_units_used": quota_used},
                error_message=str(exc),
                logs=f"YouTube research failed: {exc}",
            )


class CreativeDirectorAgent(BaseAgent):
    name = "CreativeDirectorAgent"
    stage = PipelineState.IDEA_GENERATION
    provider_name = "gemini"
    target_phase = 2
    description = "Generates and ranks 10 original song concepts using Gemini."

    def __init__(self, provider: GeminiProvider | None = None) -> None:
        self.provider = provider or GeminiProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        research = project.research_reports.first()
        research_context = (
            {
                "summary": research.summary,
                "keywords": research.keywords,
                "trending_themes": research.trending_themes,
            }
            if research
            else {"note": "No research report attached; use project brief."}
        )

        system_instruction = (
            "You are the Creative Director for Midnight Echo AI Studio. "
            "Return ONLY valid JSON: an object {\"concepts\": [...]} containing 10 original song concepts. "
            "Each concept must include keys: song_title, language, genre, emotional_theme, target_audience, "
            "storyline, mood, musical_direction, target_duration_seconds (int), bpm_recommendation (int), "
            "originality_assessment, opportunity_score (0-100 float), overall_ranking (int 1-10)."
        )
        prompt = (
            f"Project Title: {project.title}\n"
            f"Language: {project.language}\n"
            f"Genre: {project.target_genre or 'Open'}\n"
            f"Creative Brief: {project.creative_brief or 'Original emotionally resonant song'}\n"
            f"Research Context: {json.dumps(research_context)}\n\n"
            "Generate 10 original, commercially viable song concepts."
        )

        try:
            payload = self.provider.generate_json(
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=0.8,
                max_tokens=4096,
            )
        except (ProviderQuotaError, ProviderUnavailableError, ProviderError) as exc:
            return AgentResult(
                success=False,
                output_payload={"integration_status": "error"},
                error_message=str(exc),
                logs=f"CreativeDirectorAgent failed: {exc}",
            )

        raw_concepts = payload.get("concepts") if isinstance(payload, dict) else payload
        if not isinstance(raw_concepts, list) or len(raw_concepts) == 0:
            return AgentResult(
                success=False,
                error_message="Gemini did not return a valid list of song concepts.",
                logs="Invalid JSON structure from CreativeDirectorAgent.",
            )

        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_concepts[:10], start=1):
            if not isinstance(item, dict) or not item.get("song_title"):
                continue
            score = float(item.get("opportunity_score", 75.0))
            score = max(0.0, min(100.0, score))
            duration = int(item.get("target_duration_seconds", 180))
            duration = max(60, min(600, duration))
            bpm = int(item.get("bpm_recommendation", 90))
            bpm = max(40, min(220, bpm))
            normalized.append(
                {
                    "song_title": str(item["song_title"])[:255],
                    "language": str(item.get("language") or project.language)[:50],
                    "genre": str(item.get("genre") or project.target_genre or "Indie")[:100],
                    "emotional_theme": str(item.get("emotional_theme") or "Nostalgia")[:200],
                    "target_audience": str(item.get("target_audience") or "Global music listeners")[:200],
                    "storyline": str(item.get("storyline") or ""),
                    "mood": str(item.get("mood") or "Atmospheric")[:100],
                    "musical_direction": str(item.get("musical_direction") or ""),
                    "target_duration_seconds": duration,
                    "bpm_recommendation": bpm,
                    "originality_assessment": str(item.get("originality_assessment") or "Original concept"),
                    "opportunity_score": score,
                    "raw_rank": int(item.get("overall_ranking", idx)),
                }
            )

        if not normalized:
            return AgentResult(
                success=False,
                error_message="No valid song concepts could be parsed from Gemini response.",
            )

        normalized.sort(key=lambda c: c["opportunity_score"], reverse=True)
        if context.input_payload.get("replace_unselected", True):
            project.song_ideas.filter(is_selected=False).delete()

        created_ids: list[int] = []
        for rank_idx, c in enumerate(normalized, start=1):
            idea = SongIdea.objects.create(
                project=project,
                research_report=research,
                song_title=c["song_title"],
                language=c["language"],
                genre=c["genre"],
                emotional_theme=c["emotional_theme"],
                target_audience=c["target_audience"],
                storyline=c["storyline"],
                mood=c["mood"],
                musical_direction=c["musical_direction"],
                target_duration_seconds=c["target_duration_seconds"],
                bpm_recommendation=c["bpm_recommendation"],
                originality_assessment=c["originality_assessment"],
                opportunity_score=c["opportunity_score"],
                rank=rank_idx,
                is_recommended=(rank_idx == 1),
            )
            created_ids.append(idea.pk)

        _track_provider_usage(self.provider.name, 1)
        return AgentResult(
            success=True,
            output_payload={"created_idea_ids": created_ids, "count": len(created_ids)},
            logs=f"Generated and ranked {len(created_ids)} song concepts.",
        )


class LyricsWriterAgent(BaseAgent):
    name = "LyricsWriterAgent"
    stage = PipelineState.LYRICS_GENERATION
    provider_name = "ollama"
    target_phase = 2
    description = "Writes original structured lyrics in Hindi, Bengali, English, or Sanskrit using local Qwen3."

    def __init__(self, provider: OllamaProvider | None = None) -> None:
        self.provider = provider or OllamaProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        song_idea_id = context.input_payload.get("song_idea_id")
        song_idea = (
            project.song_ideas.filter(pk=song_idea_id).first()
            if song_idea_id
            else project.song_ideas.filter(is_selected=True).first()
        )
        if not song_idea:
            return AgentResult(
                success=False,
                error_message="A selected SongIdea is required before generating lyrics.",
            )

        language = song_idea.language or project.language
        if language not in SUPPORTED_LANGUAGES:
            language = "English"

        feedback = context.input_payload.get("feedback", "")
        parent_version_id = context.input_payload.get("parent_version_id")
        parent_version = (
            LyricsVersion.objects.filter(pk=parent_version_id, project=project).first()
            if parent_version_id
            else None
        )

        system_instruction = (
            f"You are an acclaimed {language} songwriter for Midnight Echo AI Studio. "
            "Write 100% original, deeply emotional, singable lyrics with natural grammar, "
            "meaningful rhyming, memorable chorus, and zero filler repetition. "
            "You MUST structure the song using these exact section headers on their own lines:\n"
            "INTRO\nVERSE 1\nPRE-CHORUS\nCHORUS\nVERSE 2\nBRIDGE\nFINAL CHORUS\nOUTRO"
        )
        revision_block = (
            f"\nREVISION FEEDBACK FROM CRITIC TO ADDRESS:\n{feedback}\n"
            if feedback
            else ""
        )
        prompt = (
            f"Song Title: {song_idea.song_title}\n"
            f"Language: {language}\n"
            f"Genre: {song_idea.genre}\n"
            f"Mood: {song_idea.mood}\n"
            f"Emotional Theme: {song_idea.emotional_theme}\n"
            f"Storyline: {song_idea.storyline}\n"
            f"Musical Direction: {song_idea.musical_direction}\n"
            f"Target Duration: {song_idea.target_duration_seconds}s at {song_idea.bpm_recommendation} BPM\n"
            f"{revision_block}\n"
            "Return only the complete structured lyrics."
        )

        try:
            response = self.provider.generate(
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=0.75,
                max_tokens=2048,
            )
        except (ProviderUnavailableError, ProviderError) as exc:
            return AgentResult(
                success=False,
                error_message=str(exc),
                logs=f"LyricsWriterAgent failed: {exc}",
            )

        max_ver = project.lyrics_versions.aggregate(m=Max("version_number"))["m"] or 0
        next_version = max_ver + 1
        structured = parse_lyrics_sections(response.text)

        lyrics_path = get_project_artifact_path(
            "lyrics", project.production_id, f"lyrics.txt", version=next_version
        )
        lyrics_path.write_text(response.text, encoding="utf-8")

        version = LyricsVersion.objects.create(
            project=project,
            song_idea=song_idea,
            parent_version=parent_version,
            version_number=next_version,
            language=language,
            model_used=response.model,
            content=response.text,
            structured_sections=structured,
            revision_notes=feedback,
            file_path=str(lyrics_path),
            is_approved=False,
        )

        return AgentResult(
            success=True,
            output_payload={
                "lyrics_version_id": version.pk,
                "version_number": next_version,
                "sections_found": list(structured.keys()),
            },
            generated_files=[str(lyrics_path)],
            logs=f"Generated LyricsVersion v{next_version} ({language}) using {response.model}.",
        )


class LyricsCriticAgent(BaseAgent):
    name = "LyricsCriticAgent"
    stage = PipelineState.LYRICS_VALIDATION
    provider_name = "ollama"
    target_phase = 2
    description = "Evaluates lyrics on 6 criteria (min score 85/100) using an independent Qwen3 pass."

    def __init__(self, provider: OllamaProvider | None = None) -> None:
        self.provider = provider or OllamaProvider()

    def run(self, context: AgentContext) -> AgentResult:
        project = context.project
        lyrics_id = context.input_payload.get("lyrics_version_id")
        attempt_number = int(context.input_payload.get("attempt_number", 1))

        lyrics_version = (
            project.lyrics_versions.filter(pk=lyrics_id).first()
            if lyrics_id
            else project.lyrics_versions.first()
        )
        if not lyrics_version:
            return AgentResult(
                success=False,
                error_message="No LyricsVersion found to validate.",
            )

        system_instruction = (
            "You are an independent, strict Lyrics Critic. Evaluate the lyrics on this exact 100-point rubric "
            "and return ONLY valid JSON with keys: "
            "grammar (0-20), emotional_impact (0-20), storytelling (0-15), rhyming (0-15), "
            "singability (0-15), originality (0-15), feedback (detailed constructive string). "
            "Note: originality is a stylistic assessment only, not a definitive plagiarism check."
        )
        prompt = (
            f"Language: {lyrics_version.language}\n"
            f"Target Concept: {lyrics_version.song_idea.song_title if lyrics_version.song_idea else project.title}\n\n"
            f"LYRICS:\n{lyrics_version.content}"
        )

        try:
            data = self.provider.generate_json(
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=0.2,
                max_tokens=1024,
            )
        except (ProviderUnavailableError, ProviderError) as exc:
            return AgentResult(
                success=False,
                error_message=str(exc),
                logs=f"LyricsCriticAgent failed: {exc}",
            )

        if not isinstance(data, dict):
            return AgentResult(
                success=False,
                error_message="LyricsCriticAgent received non-object JSON from Ollama.",
            )

        criteria_scores: dict[str, float] = {}
        for key, max_pts in CRITIC_RUBRIC_MAX.items():
            val = float(data.get(key, 0.0))
            criteria_scores[key] = max(0.0, min(float(max_pts), val))

        overall_score = round(sum(criteria_scores.values()), 2)
        passed = overall_score >= 85.0
        disclaimer = "Note: AI originality scoring is a stylistic assessment and does not constitute definitive plagiarism detection."
        feedback = f"{str(data.get('feedback', '')).strip()}\n\n{disclaimer}".strip()

        report_path = get_project_artifact_path(
            "validation_reports",
            project.production_id,
            f"lyrics_validation_v{lyrics_version.version_number}_attempt{attempt_number}.json",
        )
        report_path.write_text(
            json.dumps(
                {
                    "lyrics_version_id": lyrics_version.pk,
                    "version_number": lyrics_version.version_number,
                    "attempt_number": attempt_number,
                    "overall_score": overall_score,
                    "passed": passed,
                    "criteria_scores": criteria_scores,
                    "feedback": feedback,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        validation = LyricsValidation.objects.create(
            lyrics_version=lyrics_version,
            critic_model=self.provider.model,
            overall_score=overall_score,
            criteria_scores=criteria_scores,
            feedback=feedback,
            passed=passed,
            attempt_number=attempt_number,
            report_file_path=str(report_path),
        )

        return AgentResult(
            success=True,
            output_payload={
                "validation_id": validation.pk,
                "lyrics_version_id": lyrics_version.pk,
                "overall_score": overall_score,
                "passed": passed,
                "criteria_scores": criteria_scores,
                "feedback": feedback,
                "attempt_number": attempt_number,
            },
            validation_score=overall_score,
            generated_files=[str(report_path)],
            logs=f"Lyrics v{lyrics_version.version_number} scored {overall_score}/100 (passed={passed}).",
        )


def run_lyrics_with_critic_loop(
    project,
    song_idea: SongIdea | None = None,
    max_revisions: int = 3,
    writer: LyricsWriterAgent | None = None,
    critic: LyricsCriticAgent | None = None,
) -> dict[str, Any]:
    """
    Run LyricsWriterAgent + LyricsCriticAgent with up to `max_revisions` (default 3)
    automatic revision attempts when the score is below 85.
    """
    writer_agent = writer or LyricsWriterAgent()
    critic_agent = critic or LyricsCriticAgent()

    feedback = ""
    parent_version_id = None
    attempts_history: list[dict[str, Any]] = []

    # Initial attempt (0) + up to max_revisions (1..3) => max 4 total evaluations
    for attempt in range(max_revisions + 1):
        write_ctx = AgentContext(
            project=project,
            stage=PipelineState.LYRICS_GENERATION,
            input_payload={
                "song_idea_id": song_idea.pk if song_idea else None,
                "feedback": feedback,
                "parent_version_id": parent_version_id,
            },
        )
        write_res = writer_agent.execute_with_tracking(write_ctx)
        if not write_res.success:
            return {
                "success": False,
                "passed": False,
                "attempts": attempts_history,
                "error_message": write_res.error_message,
            }

        lyrics_version_id = write_res.output_payload["lyrics_version_id"]
        critic_ctx = AgentContext(
            project=project,
            stage=PipelineState.LYRICS_VALIDATION,
            input_payload={
                "lyrics_version_id": lyrics_version_id,
                "attempt_number": attempt + 1,
            },
        )
        critic_res = critic_agent.execute_with_tracking(critic_ctx)
        if not critic_res.success:
            return {
                "success": False,
                "passed": False,
                "attempts": attempts_history,
                "error_message": critic_res.error_message,
            }

        attempts_history.append(critic_res.output_payload)
        if critic_res.output_payload.get("passed"):
            return {
                "success": True,
                "passed": True,
                "final_lyrics_version_id": lyrics_version_id,
                "final_score": critic_res.output_payload["overall_score"],
                "revisions_used": attempt,
                "attempts": attempts_history,
            }

        feedback = critic_res.output_payload.get("feedback", "")
        parent_version_id = lyrics_version_id

    return {
        "success": True,
        "passed": False,
        "final_lyrics_version_id": parent_version_id,
        "final_score": attempts_history[-1]["overall_score"] if attempts_history else 0.0,
        "revisions_used": max_revisions,
        "attempts": attempts_history,
    }
