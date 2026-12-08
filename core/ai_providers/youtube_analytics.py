import logging
from typing import Any
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from studio.security import redact_sensitive_text
from .base import ProviderError, ProviderUnavailableError
from .youtube_oauth import YOUTUBE_ANALYTICS_SCOPE, YouTubeOAuthManager

logger = logging.getLogger(__name__)

# Official YouTube Analytics API v2 column-to-field mapping
METRIC_FIELD_MAP: dict[str, str] = {
    "views": "views",
    "engagedViews": "engaged_views",
    "estimatedMinutesWatched": "watch_time_minutes",
    "averageViewDuration": "average_view_duration_seconds",
    "averageViewPercentage": "average_view_percentage",
    "likes": "likes",
    "comments": "comments",
    "shares": "shares",
    "subscribersGained": "subscribers_gained",
    "subscribersLost": "subscribers_lost",
}


class YouTubeAnalyticsProvider:
    """Official YouTube Analytics API v2 client using YouTubeOAuthManager."""

    name = "youtube_analytics_v2"

    def __init__(self, oauth_manager: YouTubeOAuthManager | None = None) -> None:
        self.oauth_manager = oauth_manager or YouTubeOAuthManager()

    def check_health(self) -> dict[str, Any]:
        conn = self.oauth_manager.get_connection_status()
        if not conn["connected"]:
            return {
                "integration_status": "unconfigured" if not conn["client_secrets_configured"] else "unauthorized",
                "connected": False,
                "analytics_authorized": False,
            }
        if not conn.get("analytics_authorized"):
            return {
                "integration_status": "permission_required",
                "connected": True,
                "analytics_authorized": False,
                "missing_scope": YOUTUBE_ANALYTICS_SCOPE,
            }
        return {
            "integration_status": "connected",
            "connected": True,
            "analytics_authorized": True,
            "channel_title": conn.get("channel_title", ""),
        }

    def _service(self):
        health = self.check_health()
        status = health["integration_status"]
        if status != "connected":
            raise ProviderUnavailableError(f"YouTube Analytics unavailable (status={status}).")
        creds = self.oauth_manager.get_credentials()
        return build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)

    @staticmethod
    def _parse_rows(response: dict[str, Any]) -> list[dict[str, Any]]:
        headers = [h.get("name", "") for h in response.get("columnHeaders", [])]
        parsed: list[dict[str, Any]] = []
        for row in response.get("rows") or []:
            entry: dict[str, Any] = {}
            for idx, col_name in enumerate(headers):
                val = row[idx] if idx < len(row) else None
                mapped = METRIC_FIELD_MAP.get(col_name, col_name)
                entry[mapped] = val
            parsed.append(entry)
        return parsed

    def query_report(
        self,
        start_date: str,
        end_date: str,
        metrics: str,
        dimensions: str = "",
        filters: str = "",
        sort: str = "",
        max_results: int = 200,
    ) -> dict[str, Any]:
        health = self.check_health()
        if health["integration_status"] != "connected":
            return {
                "integration_status": health["integration_status"],
                "rows": [],
                "raw": {},
                "error": f"YouTube Analytics status: {health['integration_status']}",
            }

        try:
            service = self._service()
            params: dict[str, Any] = {
                "ids": "channel==MINE",
                "startDate": start_date,
                "endDate": end_date,
                "metrics": metrics,
                "maxResults": max_results,
            }
            if dimensions:
                params["dimensions"] = dimensions
            if filters:
                params["filters"] = filters
            if sort:
                params["sort"] = sort

            response = service.reports().query(**params).execute()
            return {
                "integration_status": "connected",
                "rows": self._parse_rows(response),
                "raw": {
                    "kind": response.get("kind", ""),
                    "columnHeaders": response.get("columnHeaders", []),
                    "rowCount": len(response.get("rows") or []),
                },
            }
        except ProviderUnavailableError as exc:
            return {"integration_status": "unauthorized", "rows": [], "error": str(exc)}
        except ProviderError as exc:
            return {"integration_status": "unauthorized", "rows": [], "error": str(exc)}
        except HttpError as exc:
            code = getattr(exc.resp, "status", None)
            msg = redact_sensitive_text(str(exc))
            if code == 401:
                status = "unauthorized"
            elif code == 403:
                status = "quota_exceeded" if "quota" in msg.lower() else "permission_required"
            elif code == 429:
                status = "quota_exceeded"
            elif code in (500, 502, 503, 504):
                status = "temporarily_unavailable"
            else:
                status = "error"
            return {"integration_status": status, "rows": [], "error": msg}
        except Exception as exc:
            return {"integration_status": "error", "rows": [], "error": redact_sensitive_text(str(exc))}

    def get_channel_daily_report(self, start_date: str, end_date: str) -> dict[str, Any]:
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="day",
            metrics=(
                "views,engagedViews,estimatedMinutesWatched,averageViewDuration,"
                "averageViewPercentage,likes,comments,shares,subscribersGained,subscribersLost"
            ),
            sort="day",
        )

    def get_video_performance_report(
        self, start_date: str, end_date: str, video_ids: list[str] | None = None
    ) -> dict[str, Any]:
        filters = f"video=={','.join(video_ids[:50])}" if video_ids else ""
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="video",
            metrics=(
                "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                "likes,comments,shares,subscribersGained,subscribersLost"
            ),
            filters=filters,
            sort="-views",
        )

    def get_daily_video_report(self, start_date: str, end_date: str, video_id: str) -> dict[str, Any]:
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="day",
            filters=f"video=={video_id}",
            metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,comments",
            sort="day",
        )

    def get_traffic_source_report(self, start_date: str, end_date: str) -> dict[str, Any]:
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="insightTrafficSourceType",
            metrics="views,estimatedMinutesWatched",
            sort="-views",
        )

    def get_geography_report(self, start_date: str, end_date: str) -> dict[str, Any]:
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="country",
            metrics="views,estimatedMinutesWatched",
            sort="-views",
        )

    def get_audience_retention_report(
        self, start_date: str, end_date: str, video_id: str
    ) -> dict[str, Any]:
        return self.query_report(
            start_date=start_date,
            end_date=end_date,
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id}",
            metrics="audienceWatchRatio,relativeRetentionPerformance",
        )
