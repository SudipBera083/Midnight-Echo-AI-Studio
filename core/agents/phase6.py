from collections import defaultdict
from datetime import date, timedelta
import logging
from typing import Any
from django.utils import timezone

from ai_providers.youtube_analytics import YouTubeAnalyticsProvider
from studio.models import (
    AnalyticsInsight,
    AnalyticsSyncJob,
    ContentPerformanceProfile,
    DailyAnalyticsRecord,
    ExecutionStatus,
    PipelineState,
    SystemSetting,
    VideoAnalyticsSnapshot,
    YouTubeVideo,
)

from .base import AgentContext, AgentResult, BaseAgent

logger = logging.getLogger(__name__)


def classify_youtube_video(yt_video: YouTubeVideo) -> tuple[str, float, str]:
    """
    Classify a YouTubeVideo as 'shorts', 'long_form', or 'other'.
    Never assumes every vertical video is a Short.
    """
    duration = yt_video.duration_seconds
    aspect = (yt_video.aspect_ratio or "").strip()
    title_lower = (yt_video.title or "").lower()
    has_shorts_tag = "#shorts" in title_lower

    if duration is None:
        vg = yt_video.project.video_generations.filter(is_approved=True).first()
        if vg and vg.validations.exists():
            duration = vg.validations.first().duration_seconds
            aspect = aspect or vg.aspect_ratio

    if duration is not None:
        if duration <= 60.0 and (aspect == "9:16" or has_shorts_tag):
            return "shorts", 0.95, "duration_and_format"
        if duration <= 60.0:
            return "shorts", 0.75, "duration_le_60s"
        if duration > 180.0:
            return "long_form", 0.9, "duration_gt_180s"
        if aspect == "16:9":
            return "long_form", 0.85, "duration_and_16x9"
        if has_shorts_tag and aspect == "9:16":
            return "shorts", 0.8, "shorts_tag_and_vertical"

    if aspect == "9:16":
        # Do not assume every vertical video is a Short without duration/tag confirmation
        return "other", 0.4, "vertical_unconfirmed"
    return "other", 0.3, "insufficient_metadata"


def compute_performance_profile(yt_video: YouTubeVideo) -> ContentPerformanceProfile:
    """
    Compute age-normalized, separate 5-axis performance scores for a YouTubeVideo.
    """
    fmt, conf, src = classify_youtube_video(yt_video)
    if yt_video.content_format != fmt or yt_video.classification_source != src:
        yt_video.content_format = fmt
        yt_video.classification_confidence = conf
        yt_video.classification_source = src
        yt_video.save(
            update_fields=["content_format", "classification_confidence", "classification_source", "updated_at"]
        )

    latest = yt_video.video_analytics_snapshots.first()
    ref_date = yt_video.published_at or yt_video.created_at
    age_days = max(1, (timezone.now() - ref_date).days)

    idea = yt_video.project.song_ideas.filter(is_selected=True).first()
    language = yt_video.project.language
    genre = idea.genre if idea else yt_video.project.target_genre
    theme = idea.emotional_theme if idea else ""

    reach_score = None
    engagement_score = None
    watch_quality_score = None
    sub_conv_score = None
    consistency_score = None

    if latest and latest.views is not None:
        views_per_day = latest.views / float(age_days)
        # Baseline 100 views/day = 70 reach score (clearly labeled estimated)
        reach_score = round(min(100.0, (views_per_day / 100.0) * 70.0), 2)

        if latest.views > 0 and (latest.likes is not None or latest.comments is not None or latest.shares is not None):
            interactions = (latest.likes or 0) + (latest.comments or 0) * 2 + (latest.shares or 0) * 3
            rate = interactions / float(latest.views)
            engagement_score = round(min(100.0, rate * 1000.0), 2)

        if latest.average_view_percentage is not None:
            watch_quality_score = round(min(100.0, latest.average_view_percentage), 2)

        if latest.views > 0 and latest.subscribers_gained is not None:
            net_subs = (latest.subscribers_gained or 0) - (latest.subscribers_lost or 0)
            conv_rate = max(0.0, net_subs / float(latest.views))
            sub_conv_score = round(min(100.0, conv_rate * 5000.0), 2)

        daily_cnt = yt_video.daily_records.count()
        consistency_score = round(min(100.0, (daily_cnt / 7.0) * 100.0), 2) if daily_cnt else None

    profile, _ = ContentPerformanceProfile.objects.update_or_create(
        youtube_video=yt_video,
        defaults={
            "content_format": fmt,
            "language": language,
            "genre": genre,
            "emotional_theme": theme,
            "reach_score": reach_score,
            "engagement_score": engagement_score,
            "watch_time_quality_score": watch_quality_score,
            "subscriber_conversion_score": sub_conv_score,
            "content_consistency_score": consistency_score,
            "video_age_days": age_days,
            "is_estimated": True,
            "metadata": {
                "classification_confidence": conf,
                "classification_source": src,
                "note": "Experimental age-normalized scores; not directly comparable across different formats.",
            },
        },
    )
    return profile


def sync_analytics_data(
    provider: YouTubeAnalyticsProvider,
    start_date: date,
    end_date: date,
    sync_type: str = "full_sync",
    celery_task_id: str = "",
) -> AnalyticsSyncJob:
    """Synchronize channel daily and per-video analytics from YouTube Analytics API v2."""
    last_ok = (
        AnalyticsSyncJob.objects.filter(status=ExecutionStatus.COMPLETED)
        .order_by("-completed_at")
        .first()
    )
    job = AnalyticsSyncJob.objects.create(
        sync_type=sync_type,
        start_date=start_date,
        end_date=end_date,
        status=ExecutionStatus.RUNNING,
        celery_task_id=celery_task_id,
        started_at=timezone.now(),
        last_successful_sync_at=last_ok.completed_at if last_ok else None,
    )

    s_str = start_date.isoformat()
    e_str = end_date.isoformat()
    records_synced = 0

    channel_res = provider.get_channel_daily_report(s_str, e_str)
    int_status = channel_res.get("integration_status", "error")
    job.integration_status = int_status

    if int_status != "connected":
        job.status = ExecutionStatus.FAILED
        job.error_message = channel_res.get("error", f"Analytics sync blocked ({int_status}).")
        job.completed_at = timezone.now()
        job.save()
        return job

    for row in channel_res.get("rows", []):
        rec_day = row.get("day")
        if not rec_day:
            continue
        DailyAnalyticsRecord.objects.update_or_create(
            record_date=rec_day,
            youtube_video=None,
            dimensions="day",
            defaults={
                "views": row.get("views"),
                "engaged_views": row.get("engaged_views"),
                "watch_time_minutes": row.get("watch_time_minutes"),
                "average_view_duration_seconds": row.get("average_view_duration_seconds"),
                "average_view_percentage": row.get("average_view_percentage"),
                "likes": row.get("likes"),
                "comments": row.get("comments"),
                "shares": row.get("shares"),
                "subscribers_gained": row.get("subscribers_gained"),
                "subscribers_lost": row.get("subscribers_lost"),
                "integration_status": "connected",
                "raw_metadata": row,
            },
        )
        records_synced += 1

    yt_videos = list(YouTubeVideo.objects.all())
    if yt_videos:
        vid_map = {v.youtube_video_id: v for v in yt_videos}
        video_res = provider.get_video_performance_report(s_str, e_str, list(vid_map.keys()))
        if video_res.get("integration_status") == "connected":
            for row in video_res.get("rows", []):
                vid_id = row.get("video")
                yt_obj = vid_map.get(vid_id)
                if not yt_obj:
                    continue
                VideoAnalyticsSnapshot.objects.update_or_create(
                    youtube_video=yt_obj,
                    start_date=start_date,
                    end_date=end_date,
                    dimensions="video",
                    defaults={
                        "views": row.get("views"),
                        "engaged_views": row.get("engaged_views"),
                        "watch_time_minutes": row.get("watch_time_minutes"),
                        "average_view_duration_seconds": row.get("average_view_duration_seconds"),
                        "average_view_percentage": row.get("average_view_percentage"),
                        "likes": row.get("likes"),
                        "comments": row.get("comments"),
                        "shares": row.get("shares"),
                        "subscribers_gained": row.get("subscribers_gained"),
                        "subscribers_lost": row.get("subscribers_lost"),
                        "integration_status": "connected",
                        "raw_metadata": row,
                    },
                )
                compute_performance_profile(yt_obj)
                records_synced += 1

    now = timezone.now()
    job.records_synced = records_synced
    job.status = ExecutionStatus.COMPLETED
    job.completed_at = now
    job.last_successful_sync_at = now
    job.save()
    return job


class AnalyticsAgent(BaseAgent):
    name = "AnalyticsAgent"
    stage = PipelineState.ANALYTICS_MONITORING
    provider_name = "youtube_analytics_v2"
    target_phase = 6
    description = "Analyzes YouTube Analytics performance, classifies Shorts/long-form, and generates advisory insights."

    def run(self, context: AgentContext) -> AgentResult:
        profiles = [compute_performance_profile(v) for v in YouTubeVideo.objects.all()]
        snapshots = list(VideoAnalyticsSnapshot.objects.select_related("youtube_video", "youtube_video__project"))

        if not snapshots:
            return AgentResult(
                success=True,
                output_payload={
                    "insights_created": 0,
                    "profiles_updated": len(profiles),
                    "message": "No VideoAnalyticsSnapshot records available yet; connect YouTube Analytics and sync.",
                },
                logs="AnalyticsAgent completed with 0 snapshots.",
            )

        by_format: dict[str, list[int]] = defaultdict(list)
        by_language: dict[str, list[int]] = defaultdict(list)
        by_genre: dict[str, list[int]] = defaultdict(list)

        for snap in snapshots:
            if snap.views is None:
                continue
            yt = snap.youtube_video
            by_format[yt.content_format].append(snap.views)
            by_language[yt.project.language].append(snap.views)
            idea = yt.project.song_ideas.filter(is_selected=True).first()
            genre = idea.genre if idea else yt.project.target_genre or "Unspecified"
            by_genre[genre].append(snap.views)

        created_insights: list[int] = []
        if by_language:
            best_lang = max(by_language.items(), key=lambda kv: sum(kv[1]) / len(kv[1]))
            avg_views = round(sum(best_lang[1]) / len(best_lang[1]), 1)
            ins = AnalyticsInsight.objects.create(
                project=context.project,
                insight_type="language_performance",
                title=f"Top Observed Language: {best_lang[0]}",
                summary=f"Videos in {best_lang[0]} averaged {avg_views} views across {len(best_lang[1])} snapshot(s).",
                supporting_evidence={"language": best_lang[0], "avg_views": avg_views, "sample_size": len(best_lang[1])},
                confidence_level="medium" if len(best_lang[1]) >= 3 else "low",
                limitations="Observational correlation only; small sample size does not establish causation.",
                suggested_experiment=f"Schedule one upcoming {best_lang[0]} release and compare 7-day retention.",
            )
            created_insights.append(ins.pk)

        if by_format:
            format_summary = {k: round(sum(v) / len(v), 1) for k, v in by_format.items()}
            ins_fmt = AnalyticsInsight.objects.create(
                project=context.project,
                insight_type="format_comparison",
                title="Shorts vs Long-Form Observed Reach",
                summary=f"Average views by format: {format_summary}.",
                supporting_evidence={"avg_views_by_format": format_summary},
                confidence_level="medium" if len(snapshots) >= 4 else "low",
                limitations="Shorts and long-form formats have different discovery surfaces; compare retention separately.",
                suggested_experiment="Publish a paired 9:16 teaser Short 24h after a 16:9 music video.",
            )
            created_insights.append(ins_fmt.pk)

        feedback_payload = {
            "updated_at": timezone.now().isoformat(),
            "top_languages": sorted(
                ((k, round(sum(v) / len(v), 1)) for k, v in by_language.items()),
                key=lambda x: x[1],
                reverse=True,
            ),
            "top_genres": sorted(
                ((k, round(sum(v) / len(v), 1)) for k, v in by_genre.items()),
                key=lambda x: x[1],
                reverse=True,
            ),
            "format_averages": {k: round(sum(v) / len(v), 1) for k, v in by_format.items()},
            "advisory_only": True,
        }
        SystemSetting.objects.update_or_create(
            key="analytics_feedback_context",
            defaults={"value": feedback_payload, "description": "Advisory analytics feedback for Research/Creative/SEO agents."},
        )

        return AgentResult(
            success=True,
            output_payload={
                "insights_created": len(created_insights),
                "profiles_updated": len(profiles),
                "feedback": feedback_payload,
            },
            logs=f"AnalyticsAgent generated {len(created_insights)} advisory insights.",
        )
