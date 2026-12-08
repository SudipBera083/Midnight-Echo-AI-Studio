import logging
from typing import Any
import requests
from django.conf import settings

from .base import ProviderError, ProviderQuotaError, ProviderUnavailableError

logger = logging.getLogger(__name__)

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"


class YouTubeDataProvider:
    """Quota-aware YouTube Data API v3 client for music trend research."""

    name = "youtube_data_api"

    def __init__(self, api_key: str | None = None, timeout_seconds: int = 15) -> None:
        self.api_key = api_key if api_key is not None else getattr(settings, "YOUTUBE_API_KEY", "")
        self.timeout_seconds = timeout_seconds

    def check_health(self) -> dict[str, Any]:
        configured = bool(self.api_key)
        return {
            "status": "configured" if configured else "unconfigured",
            "provider": self.name,
            "api_key_present": configured,
            "daily_quota_limit": getattr(settings, "YOUTUBE_DAILY_QUOTA_LIMIT", 10000),
        }

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderUnavailableError(
                "YOUTUBE_API_KEY is not configured. Add it to core/.env to enable live YouTube research."
            )
        query = {**params, "key": self.api_key}
        url = f"{YOUTUBE_API_BASE}/{endpoint}"
        try:
            resp = requests.get(url, params=query, timeout=self.timeout_seconds)
            if resp.status_code == 403:
                body = resp.json() if resp.content else {}
                reason = (
                    body.get("error", {})
                    .get("errors", [{}])[0]
                    .get("reason", "")
                )
                if reason in ("quotaExceeded", "dailyLimitExceeded"):
                    raise ProviderQuotaError("YouTube Data API daily quota exceeded.")
                if reason == "commentsDisabled":
                    return {"items": [], "comments_disabled": True}
            if resp.status_code == 429:
                raise ProviderQuotaError("YouTube Data API rate limit reached.")
            resp.raise_for_status()
            return resp.json()
        except (ProviderQuotaError, ProviderUnavailableError):
            raise
        except requests.RequestException as exc:
            raise ProviderError(f"YouTube Data API request failed: {exc}") from exc

    def search_music_videos(
        self,
        query: str,
        max_results: int = 10,
        relevance_language: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search YouTube music videos (category 10 = Music). Costs 100 quota units."""
        params: dict[str, Any] = {
            "part": "snippet",
            "type": "video",
            "videoCategoryId": "10",
            "order": "viewCount",
            "q": query,
            "maxResults": min(max(max_results, 1), 25),
        }
        if relevance_language:
            params["relevanceLanguage"] = relevance_language
        data = self._get("search", params)
        return data.get("items", [])

    def get_video_details(self, video_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch snippet and statistics for up to 50 video IDs. Costs 1 quota unit."""
        if not video_ids:
            return []
        data = self._get(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(video_ids[:50]),
            },
        )
        return data.get("items", [])

    def get_channel_details(self, channel_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch competitor channel statistics. Costs 1 quota unit."""
        if not channel_ids:
            return []
        data = self._get(
            "channels",
            {
                "part": "snippet,statistics",
                "id": ",".join(list(dict.fromkeys(channel_ids))[:50]),
            },
        )
        return data.get("items", [])

    def get_top_comments(self, video_id: str, max_results: int = 5) -> list[str]:
        """Fetch top-level comments for a video if enabled. Costs 1 quota unit."""
        data = self._get(
            "commentThreads",
            {
                "part": "snippet",
                "videoId": video_id,
                "order": "relevance",
                "maxResults": min(max(max_results, 1), 20),
                "textFormat": "plainText",
            },
        )
        comments: list[str] = []
        for item in data.get("items", []):
            text = (
                item.get("snippet", {})
                .get("topLevelComment", {})
                .get("snippet", {})
                .get("textDisplay", "")
            )
            if text:
                comments.append(text.strip())
        return comments
