from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone
from enum import Enum
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse
import uuid

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
import requests

from ai_providers.base import ProviderError, ProviderUnavailableError
from ai_providers.youtube_oauth import TokenEncryptionError, YouTubeOAuthManager
from studio.security import redact_sensitive_text

logger = logging.getLogger(__name__)


class UploadErrorClassification(str, Enum):
    RETRYABLE = "RETRYABLE"
    NON_RETRYABLE = "NON_RETRYABLE"
    AMBIGUOUS = "AMBIGUOUS"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    MEDIA_INVALID = "MEDIA_INVALID"
    PERMISSION_DENIED = "PERMISSION_DENIED"


class UploadProviderError(Exception):
    """Structured error raised by upload providers with retry/reconciliation classification."""

    def __init__(
        self,
        message: str,
        *,
        classification: UploadErrorClassification = UploadErrorClassification.RETRYABLE,
        provider_offset: int | None = None,
        session_expired: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.classification = classification
        self.provider_offset = provider_offset
        self.session_expired = session_expired
        self.details = details or {}

    @property
    def is_retryable(self) -> bool:
        return self.classification == UploadErrorClassification.RETRYABLE


@dataclass(frozen=True)
class UploadSession:
    session_id: str
    upload_uri: str
    total_bytes: int
    chunk_size_bytes: int
    offset: int
    expires_at: datetime
    provider_mode: str = "simulation"
    is_simulated: bool = True


@dataclass(frozen=True)
class UploadProgress:
    session_id: str
    bytes_uploaded: int
    total_bytes: int
    completed: bool
    offset: int
    provider_mode: str = "simulation"
    is_simulated: bool = True


@dataclass(frozen=True)
class UploadResult:
    session_id: str
    completed: bool
    verified_externally: bool
    external_video_id: str
    published_at: datetime | None
    provider_mode: str = "simulation"
    is_simulated: bool = True
    status_label: str = "Simulated Upload Complete"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProcessingStatusResult:
    session_id: str
    state: str  # PROCESSING | PROCESSING_COMPLETE | PROCESSING_FAILED
    progress_percent: int = 100
    failure_reason: str = ""
    is_simulated: bool = True


class BaseYouTubeUploadProvider(ABC):
    """Provider-independent interface for resumable YouTube video uploads."""

    provider_mode: str = "base"
    is_simulated: bool = False

    @abstractmethod
    def initiate_session(
        self,
        *,
        job_id: int,
        total_bytes: int,
        chunk_size_bytes: int,
        metadata: dict[str, Any] | None = None,
    ) -> UploadSession:
        """Initiate a new resumable upload session."""

    @abstractmethod
    def upload_chunk(
        self,
        *,
        session_id: str,
        chunk_data: bytes,
        offset: int,
        total_bytes: int,
    ) -> UploadProgress:
        """Upload a bounded byte range starting at `offset`."""

    @abstractmethod
    def query_offset(self, session_id: str) -> int:
        """Query the provider's authoritative confirmed byte offset."""

    @abstractmethod
    def resume_session(self, session_id: str) -> UploadSession:
        """Resume an interrupted upload session and return its current offset."""

    @abstractmethod
    def finalize_upload(self, session_id: str) -> UploadResult:
        """Finalize an upload once all bytes are received."""

    @abstractmethod
    def get_processing_status(
        self, session_id: str, external_ref: str = ""
    ) -> ProcessingStatusResult:
        """Retrieve video processing status for the uploaded session."""


class SimulatedYouTubeUploadProvider(BaseYouTubeUploadProvider):
    """
    Local simulation upload provider.
    Never contacts external APIs, never generates real YouTube video IDs,
    and never marks releases as externally published.
    """

    provider_mode = "simulation"
    is_simulated = True
    CACHE_PREFIX = "midnight_echo:sim_upload_session:"
    SESSION_TTL_SECONDS = 3600

    def _cache_key(self, session_id: str) -> str:
        return f"{self.CACHE_PREFIX}{session_id}"

    def _load_session(self, session_id: str) -> dict[str, Any]:
        if not session_id:
            raise UploadProviderError(
                "Missing upload session identifier.",
                classification=UploadErrorClassification.NON_RETRYABLE,
                session_expired=True,
            )
        state = cache.get(self._cache_key(session_id))
        if not isinstance(state, dict):
            raise UploadProviderError(
                f"Simulated upload session '{session_id}' not found or expired.",
                classification=UploadErrorClassification.RETRYABLE,
                session_expired=True,
            )
        expires_at = datetime.fromisoformat(state["expires_at"])
        if timezone.now() >= expires_at:
            raise UploadProviderError(
                f"Simulated upload session '{session_id}' has expired.",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=int(state.get("offset", 0)),
                session_expired=True,
            )
        return state

    def _save_session(self, session_id: str, state: dict[str, Any]) -> None:
        cache.set(self._cache_key(session_id), state, timeout=self.SESSION_TTL_SECONDS)

    def _to_session(self, state: dict[str, Any]) -> UploadSession:
        return UploadSession(
            session_id=state["session_id"],
            upload_uri=state["upload_uri"],
            total_bytes=int(state["total_bytes"]),
            chunk_size_bytes=int(state["chunk_size_bytes"]),
            offset=int(state["offset"]),
            expires_at=datetime.fromisoformat(state["expires_at"]),
            provider_mode=self.provider_mode,
            is_simulated=True,
        )

    def initiate_session(
        self,
        *,
        job_id: int,
        total_bytes: int,
        chunk_size_bytes: int,
        metadata: dict[str, Any] | None = None,
    ) -> UploadSession:
        if total_bytes <= 0:
            raise UploadProviderError(
                "Video file size must be greater than 0 bytes.",
                classification=UploadErrorClassification.MEDIA_INVALID,
            )
        if chunk_size_bytes <= 0:
            raise UploadProviderError(
                "Chunk size must be positive.",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        meta = dict(metadata or {})
        session_id = f"sim-{job_id}-{uuid.uuid4().hex[:12]}"
        expires_at = timezone.now() + timedelta(seconds=self.SESSION_TTL_SECONDS)
        state = {
            "session_id": session_id,
            "job_id": job_id,
            "upload_uri": f"sim://youtube-resumable/{session_id}",
            "total_bytes": int(total_bytes),
            "chunk_size_bytes": int(chunk_size_bytes),
            "offset": 0,
            "expires_at": expires_at.isoformat(),
            "finalized": False,
            "processing_state": meta.get("simulate_processing_state", "PROCESSING_COMPLETE"),
            "processing_polls": 0,
            "hasher_hex": "",
            "fault_injection": meta.get("fault_injection", {}),
        }
        self._save_session(session_id, state)
        logger.info(
            "Initiated simulated upload session %s for job %s (%s bytes)",
            session_id,
            job_id,
            total_bytes,
        )
        return self._to_session(state)

    def upload_chunk(
        self,
        *,
        session_id: str,
        chunk_data: bytes,
        offset: int,
        total_bytes: int,
    ) -> UploadProgress:
        state = self._load_session(session_id)
        if int(state["total_bytes"]) != int(total_bytes):
            raise UploadProviderError(
                "Total byte size mismatch against initiated upload session.",
                classification=UploadErrorClassification.MEDIA_INVALID,
                provider_offset=int(state["offset"]),
            )

        current_offset = int(state["offset"])
        chunk_len = len(chunk_data)
        if chunk_len == 0:
            raise UploadProviderError(
                "Empty chunk payload.",
                classification=UploadErrorClassification.NON_RETRYABLE,
                provider_offset=current_offset,
            )

        # Idempotent handling for duplicate chunk delivery
        if offset + chunk_len <= current_offset:
            return UploadProgress(
                session_id=session_id,
                bytes_uploaded=current_offset,
                total_bytes=int(state["total_bytes"]),
                completed=current_offset >= int(state["total_bytes"]),
                offset=current_offset,
                provider_mode=self.provider_mode,
                is_simulated=True,
            )

        if offset != current_offset:
            raise UploadProviderError(
                f"Chunk offset mismatch: expected {current_offset}, got {offset}.",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=current_offset,
            )

        faults = state.get("fault_injection") or {}
        if faults.get("fail_on_offset") == offset:
            # Consume fault once so retry can succeed after reconciliation
            faults.pop("fail_on_offset", None)
            partial = int(faults.pop("partial_bytes", 0) or 0)
            if partial > 0 and partial < chunk_len:
                state["offset"] = current_offset + partial
            self._save_session(session_id, state)
            raise UploadProviderError(
                "Simulated transient network drop during chunk upload.",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=int(state["offset"]),
            )

        new_offset = min(current_offset + chunk_len, int(state["total_bytes"]))
        state["offset"] = new_offset
        digest = hashlib.sha256(chunk_data).hexdigest()[:16]
        state["hasher_hex"] = digest
        self._save_session(session_id, state)

        return UploadProgress(
            session_id=session_id,
            bytes_uploaded=new_offset,
            total_bytes=int(state["total_bytes"]),
            completed=new_offset >= int(state["total_bytes"]),
            offset=new_offset,
            provider_mode=self.provider_mode,
            is_simulated=True,
        )

    def query_offset(self, session_id: str) -> int:
        state = self._load_session(session_id)
        return int(state["offset"])

    def resume_session(self, session_id: str) -> UploadSession:
        state = self._load_session(session_id)
        return self._to_session(state)

    def finalize_upload(self, session_id: str) -> UploadResult:
        state = self._load_session(session_id)
        if int(state["offset"]) < int(state["total_bytes"]):
            raise UploadProviderError(
                f"Cannot finalize incomplete upload ({state['offset']}/{state['total_bytes']} bytes).",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=int(state["offset"]),
            )
        faults = state.get("fault_injection") or {}
        if faults.get("ambiguous_finalize"):
            faults.pop("ambiguous_finalize", None)
            state["finalized"] = True
            self._save_session(session_id, state)
            raise UploadProviderError(
                "Simulated timeout after final chunk; publication state is ambiguous.",
                classification=UploadErrorClassification.AMBIGUOUS,
                provider_offset=int(state["offset"]),
            )

        state["finalized"] = True
        self._save_session(session_id, state)
        return UploadResult(
            session_id=session_id,
            completed=True,
            verified_externally=False,
            external_video_id="",
            published_at=None,
            provider_mode=self.provider_mode,
            is_simulated=True,
            status_label="Simulated Completion (Unverified Externally)",
            metadata={"simulated": True, "bytes_received": int(state["total_bytes"])},
        )

    def get_processing_status(
        self, session_id: str, external_ref: str = ""
    ) -> ProcessingStatusResult:
        state = self._load_session(session_id)
        target = str(state.get("processing_state", "PROCESSING_COMPLETE"))
        polls = int(state.get("processing_polls", 0)) + 1
        state["processing_polls"] = polls
        self._save_session(session_id, state)

        if target == "PROCESSING_FAILED":
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING_FAILED",
                progress_percent=0,
                failure_reason="Simulated video processing failure.",
                is_simulated=True,
            )
        if target == "PROCESSING_DELAYED" and polls < 2:
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING",
                progress_percent=50,
                is_simulated=True,
            )
        if target == "PROCESSING":
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING",
                progress_percent=50,
                is_simulated=True,
            )
        return ProcessingStatusResult(
            session_id=session_id,
            state="PROCESSING_COMPLETE",
            progress_percent=100,
            is_simulated=True,
        )


ALLOWED_GOOGLE_API_HOSTS = frozenset(
    {"www.googleapis.com", "youtube.googleapis.com", "oauth2.googleapis.com"}
)
YOUTUBE_RESUMABLE_INIT_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
)
YOUTUBE_VIDEOS_LIST_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_THUMBNAILS_SET_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
YOUTUBE_CHUNK_ALIGNMENT_BYTES = 256 * 1024  # 256 KB alignment recommended by YouTube API


def validate_google_https_url(url: str) -> str:
    """Validate that a target URL uses HTTPS and an official Google API hostname."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() != "https":
        raise UploadProviderError(
            "Only HTTPS endpoints are permitted for YouTube API requests.",
            classification=UploadErrorClassification.NON_RETRYABLE,
        )
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_GOOGLE_API_HOSTS:
        raise UploadProviderError(
            f"Untrusted destination hostname '{host}' rejected.",
            classification=UploadErrorClassification.NON_RETRYABLE,
        )
    return url.strip()


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes = b""

    def json(self) -> dict[str, Any]:
        if not self.body:
            return {}
        try:
            data = json.loads(self.body.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}


class BaseHttpTransport(ABC):
    """Testable HTTP transport abstraction preventing accidental network access in tests."""

    @abstractmethod
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        params: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> HttpResponse:
        """Execute an HTTP request without following redirects to untrusted hosts."""


class RequestsHttpTransport(BaseHttpTransport):
    """Production HTTP transport using `requests` with strict HTTPS/host validation and no redirects."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        params: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> HttpResponse:
        validate_google_https_url(url)
        try:
            resp = requests.request(
                method=method,
                url=url,
                headers=headers or {},
                data=data,
                params=params,
                timeout=timeout,
                allow_redirects=False,
            )
        except requests.Timeout as exc:
            raise UploadProviderError(
                f"YouTube API request timed out: {redact_sensitive_text(str(exc))}",
                classification=UploadErrorClassification.RETRYABLE,
            ) from exc
        except requests.RequestException as exc:
            raise UploadProviderError(
                f"YouTube API network error: {redact_sensitive_text(str(exc))}",
                classification=UploadErrorClassification.RETRYABLE,
            ) from exc

        norm_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
        if resp.status_code in (301, 302, 303, 307):
            raise UploadProviderError(
                f"Unexpected HTTP redirect ({resp.status_code}) rejected.",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        return HttpResponse(status_code=resp.status_code, headers=norm_headers, body=resp.content)


class RealYouTubeUploadProvider(BaseYouTubeUploadProvider):
    """
    Production-grade YouTube Data API v3 resumable upload provider.
    Uses channel-specific OAuth credentials and an injectable HTTP transport.
    """

    provider_mode = "youtube_v3"
    is_simulated = False
    CACHE_PREFIX = "midnight_echo:real_upload_session:"
    SESSION_TTL_SECONDS = 7 * 24 * 3600

    def __init__(
        self,
        *,
        channel_conn,
        oauth_manager: YouTubeOAuthManager | None = None,
        http_transport: BaseHttpTransport | None = None,
    ) -> None:
        if channel_conn is None:
            raise UploadProviderError(
                "YouTubeChannelConnection is required for RealYouTubeUploadProvider.",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        self.channel_conn = channel_conn
        self.oauth_manager = oauth_manager or YouTubeOAuthManager()
        self.transport = http_transport or RequestsHttpTransport()

    def _cache_key(self, session_id: str) -> str:
        return f"{self.CACHE_PREFIX}{session_id}"

    def _load_session(self, session_id: str) -> dict[str, Any]:
        state = cache.get(self._cache_key(session_id))
        if not isinstance(state, dict):
            raise UploadProviderError(
                f"Upload session '{session_id}' not found or expired.",
                classification=UploadErrorClassification.RETRYABLE,
                session_expired=True,
            )
        return state

    def _save_session(self, session_id: str, state: dict[str, Any]) -> None:
        cache.set(self._cache_key(session_id), state, timeout=self.SESSION_TTL_SECONDS)

    def _get_access_token(self) -> str:
        try:
            creds = self.oauth_manager.get_channel_credentials(self.channel_conn)
            if not creds or not creds.token:
                raise UploadProviderError(
                    "Channel OAuth access token is empty.",
                    classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
                )
            return str(creds.token)
        except (TokenEncryptionError, ProviderUnavailableError, ProviderError) as exc:
            raise UploadProviderError(
                redact_sensitive_text(str(exc)),
                classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
            ) from exc

    def _request_with_auth(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        params: dict[str, Any] | None = None,
    ) -> HttpResponse:
        validate_google_https_url(url)
        token = self._get_access_token()
        req_headers = dict(headers or {})
        req_headers["Authorization"] = f"Bearer {token}"

        resp = self.transport.request(method, url, headers=req_headers, data=data, params=params)
        if resp.status_code == 401:
            # Refresh once, then stop if still 401
            try:
                refreshed = self.oauth_manager.refresh_channel_tokens(self.channel_conn)
                new_token = refreshed.get("access_token", "")
                if not new_token:
                    raise UploadProviderError(
                        "Token refresh returned empty access token.",
                        classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
                    )
            except (TokenEncryptionError, ProviderUnavailableError, ProviderError) as exc:
                raise UploadProviderError(
                    f"OAuth token refresh failed: {redact_sensitive_text(str(exc))}",
                    classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
                ) from exc

            req_headers["Authorization"] = f"Bearer {new_token}"
            resp = self.transport.request(method, url, headers=req_headers, data=data, params=params)
            if resp.status_code == 401:
                raise UploadProviderError(
                    "YouTube API rejected refreshed OAuth token (401 Unauthorized).",
                    classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
                )
        return resp

    @staticmethod
    def _extract_api_error_reason(resp: HttpResponse) -> tuple[str, str]:
        payload = resp.json()
        err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        message = redact_sensitive_text(str(err.get("message", f"HTTP {resp.status_code}")))
        errors_list = err.get("errors") if isinstance(err.get("errors"), list) else []
        reason = str(errors_list[0].get("reason", "")) if errors_list and isinstance(errors_list[0], dict) else ""
        return reason, message

    def _raise_for_api_error(
        self,
        resp: HttpResponse,
        *,
        provider_offset: int | None = None,
        ambiguous_on_timeout: bool = False,
    ) -> None:
        code = resp.status_code
        reason, msg = self._extract_api_error_reason(resp)
        details = {"http_status": code, "reason": reason}
        if "retry-after" in resp.headers:
            details["retry_after"] = resp.headers["retry-after"]

        if code == 400:
            raise UploadProviderError(
                f"YouTube API bad request (400): {msg}",
                classification=UploadErrorClassification.NON_RETRYABLE,
                provider_offset=provider_offset,
                details=details,
            )
        if code == 401:
            raise UploadProviderError(
                f"YouTube API unauthorized (401): {msg}",
                classification=UploadErrorClassification.AUTHENTICATION_REQUIRED,
                provider_offset=provider_offset,
                details=details,
            )
        if code == 403:
            if "quota" in reason.lower() or "uploadlimit" in reason.lower() or "quota" in msg.lower():
                raise UploadProviderError(
                    f"YouTube API quota exhausted (403 {reason}): {msg}",
                    classification=UploadErrorClassification.QUOTA_EXCEEDED,
                    provider_offset=provider_offset,
                    details=details,
                )
            raise UploadProviderError(
                f"YouTube API permission denied (403 {reason}): {msg}",
                classification=UploadErrorClassification.PERMISSION_DENIED,
                provider_offset=provider_offset,
                details=details,
            )
        if code in (404, 410):
            raise UploadProviderError(
                f"YouTube upload session or resource not found ({code}): {msg}",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=provider_offset,
                session_expired=True,
                details=details,
            )
        if code in (408, 409, 504):
            raise UploadProviderError(
                f"YouTube API reconciliation required ({code}): {msg}",
                classification=UploadErrorClassification.AMBIGUOUS if ambiguous_on_timeout else UploadErrorClassification.RETRYABLE,
                provider_offset=provider_offset,
                details=details,
            )
        if code in (429, 500, 502, 503):
            raise UploadProviderError(
                f"YouTube API transient error ({code}): {msg}",
                classification=UploadErrorClassification.RETRYABLE,
                provider_offset=provider_offset,
                details=details,
            )
        raise UploadProviderError(
            f"Unexpected YouTube API status ({code}): {msg}",
            classification=UploadErrorClassification.NON_RETRYABLE,
            provider_offset=provider_offset,
            details=details,
        )

    @staticmethod
    def _parse_range_offset(headers: dict[str, str]) -> int:
        range_hdr = (headers.get("range") or "").strip()
        if not range_hdr:
            return 0
        match = re.fullmatch(r"bytes=0-(\d+)", range_hdr)
        if not match:
            raise UploadProviderError(
                f"Malformed Range header in 308 response: '{range_hdr}'.",
                classification=UploadErrorClassification.RETRYABLE,
            )
        return int(match.group(1)) + 1

    def initiate_session(
        self,
        *,
        job_id: int,
        total_bytes: int,
        chunk_size_bytes: int,
        metadata: dict[str, Any] | None = None,
    ) -> UploadSession:
        if total_bytes <= 0:
            raise UploadProviderError(
                "Video file size must be positive.",
                classification=UploadErrorClassification.MEDIA_INVALID,
            )
        if chunk_size_bytes <= 0 or chunk_size_bytes % YOUTUBE_CHUNK_ALIGNMENT_BYTES != 0:
            raise UploadProviderError(
                f"YouTube resumable chunk_size_bytes ({chunk_size_bytes}) must be a positive multiple of {YOUTUBE_CHUNK_ALIGNMENT_BYTES} bytes (256 KB).",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        snap = dict(metadata or {})
        meta_block = snap.get("metadata") if isinstance(snap.get("metadata"), dict) else {}
        title = str(meta_block.get("youtube_title") or snap.get("youtube_title") or "")[:100]
        description = str(meta_block.get("description") or snap.get("description") or "")[:5000]
        tags = list(meta_block.get("tags") or snap.get("tags") or [])[:30]
        privacy = str(snap.get("privacy_status") or "private").lower()
        scheduled_for = snap.get("scheduled_for")
        ai_required = bool(snap.get("ai_disclosure_required", True))
        ai_confirmed = bool(snap.get("ai_disclosure_confirmed", False))

        status_body: dict[str, Any] = {
            "privacyStatus": "private" if scheduled_for else privacy,
            "selfDeclaredMadeForKids": False,
        }
        if ai_required and ai_confirmed:
            status_body["containsSyntheticMedia"] = True
        if scheduled_for:
            status_body["publishAt"] = str(scheduled_for)

        body_bytes = json.dumps(
            {
                "snippet": {
                    "title": title,
                    "description": description,
                    "tags": tags,
                    "categoryId": "10",
                },
                "status": status_body,
            }
        ).encode("utf-8")

        mime_type = str(snap.get("mime_type") or "video/mp4")
        resp = self._request_with_auth(
            "POST",
            YOUTUBE_RESUMABLE_INIT_URL,
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(total_bytes),
                "X-Upload-Content-Type": mime_type,
            },
            data=body_bytes,
        )
        if resp.status_code not in (200, 201):
            self._raise_for_api_error(resp)

        session_uri = resp.headers.get("location", "").strip()
        if not session_uri:
            raise UploadProviderError(
                "YouTube resumable initiation response missing Location header.",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        validate_google_https_url(session_uri)

        session_id = f"ytv3-{job_id}-{uuid.uuid4().hex[:12]}"
        expires_at = timezone.now() + timedelta(seconds=self.SESSION_TTL_SECONDS)
        state = {
            "session_id": session_id,
            "job_id": job_id,
            "channel_connection_id": self.channel_conn.pk,
            "channel_id": self.channel_conn.channel_id,
            "upload_uri": session_uri,
            "total_bytes": int(total_bytes),
            "chunk_size_bytes": int(chunk_size_bytes),
            "offset": 0,
            "expires_at": expires_at.isoformat(),
            "external_video_id": "",
            "privacy_status": status_body["privacyStatus"],
            "scheduled_for": scheduled_for,
        }
        self._save_session(session_id, state)
        return UploadSession(
            session_id=session_id,
            upload_uri=session_uri,
            total_bytes=int(total_bytes),
            chunk_size_bytes=int(chunk_size_bytes),
            offset=0,
            expires_at=expires_at,
            provider_mode=self.provider_mode,
            is_simulated=False,
        )

    def upload_chunk(
        self,
        *,
        session_id: str,
        chunk_data: bytes,
        offset: int,
        total_bytes: int,
    ) -> UploadProgress:
        state = self._load_session(session_id)
        if int(state["total_bytes"]) != int(total_bytes):
            raise UploadProviderError(
                "Total byte size mismatch against upload session.",
                classification=UploadErrorClassification.MEDIA_INVALID,
                provider_offset=int(state["offset"]),
            )
        chunk_len = len(chunk_data)
        if chunk_len == 0:
            raise UploadProviderError(
                "Empty chunk payload.",
                classification=UploadErrorClassification.NON_RETRYABLE,
                provider_offset=int(state["offset"]),
            )
        if offset < 0 or offset >= total_bytes or offset + chunk_len > total_bytes:
            raise UploadProviderError(
                f"Invalid byte range [{offset}, {offset + chunk_len}) for total_bytes={total_bytes}.",
                classification=UploadErrorClassification.NON_RETRYABLE,
                provider_offset=int(state["offset"]),
            )
        is_final_chunk = (offset + chunk_len) == total_bytes
        if not is_final_chunk and chunk_len % YOUTUBE_CHUNK_ALIGNMENT_BYTES != 0:
            raise UploadProviderError(
                f"Non-final chunk size ({chunk_len} bytes) must be a multiple of {YOUTUBE_CHUNK_ALIGNMENT_BYTES} bytes (256 KB).",
                classification=UploadErrorClassification.NON_RETRYABLE,
                provider_offset=int(state["offset"]),
            )
        current_offset = int(state["offset"])
        if offset + chunk_len <= current_offset:
            return UploadProgress(
                session_id=session_id,
                bytes_uploaded=current_offset,
                total_bytes=total_bytes,
                completed=current_offset >= total_bytes,
                offset=current_offset,
                provider_mode=self.provider_mode,
                is_simulated=False,
            )

        end_byte = offset + chunk_len - 1
        resp = self._request_with_auth(
            "PUT",
            state["upload_uri"],
            headers={
                "Content-Length": str(chunk_len),
                "Content-Range": f"bytes {offset}-{end_byte}/{total_bytes}",
            },
            data=chunk_data,
        )
        if resp.status_code == 308:
            confirmed = self._parse_range_offset(resp.headers)
            if confirmed > total_bytes or confirmed < current_offset:
                raise UploadProviderError(
                    f"Unexpected server offset {confirmed} (current={current_offset}, total={total_bytes}).",
                    classification=UploadErrorClassification.RETRYABLE,
                    provider_offset=current_offset,
                )
            state["offset"] = confirmed
            self._save_session(session_id, state)
            return UploadProgress(
                session_id=session_id,
                bytes_uploaded=confirmed,
                total_bytes=total_bytes,
                completed=confirmed >= total_bytes,
                offset=confirmed,
                provider_mode=self.provider_mode,
                is_simulated=False,
            )
        if resp.status_code in (200, 201):
            payload = resp.json()
            vid = str(payload.get("id", "")).strip()
            if not vid:
                raise UploadProviderError(
                    "YouTube upload completed without returning a video ID.",
                    classification=UploadErrorClassification.AMBIGUOUS,
                    provider_offset=total_bytes,
                )
            state["offset"] = total_bytes
            state["external_video_id"] = vid
            state["upload_response"] = payload
            self._save_session(session_id, state)
            return UploadProgress(
                session_id=session_id,
                bytes_uploaded=total_bytes,
                total_bytes=total_bytes,
                completed=True,
                offset=total_bytes,
                provider_mode=self.provider_mode,
                is_simulated=False,
            )

        self._raise_for_api_error(
            resp,
            provider_offset=current_offset,
            ambiguous_on_timeout=(end_byte + 1 >= total_bytes),
        )
        raise UploadProviderError("Unreachable upload state.", classification=UploadErrorClassification.NON_RETRYABLE)

    def query_offset(self, session_id: str) -> int:
        state = self._load_session(session_id)
        total_bytes = int(state["total_bytes"])
        resp = self._request_with_auth(
            "PUT",
            state["upload_uri"],
            headers={
                "Content-Length": "0",
                "Content-Range": f"bytes */{total_bytes}",
            },
            data=b"",
        )
        if resp.status_code == 308:
            confirmed = self._parse_range_offset(resp.headers)
            state["offset"] = confirmed
            self._save_session(session_id, state)
            return confirmed
        if resp.status_code in (200, 201):
            payload = resp.json()
            vid = str(payload.get("id", "")).strip()
            if vid:
                state["external_video_id"] = vid
            state["offset"] = total_bytes
            self._save_session(session_id, state)
            return total_bytes
        self._raise_for_api_error(resp, provider_offset=int(state["offset"]))
        return int(state["offset"])

    def resume_session(self, session_id: str) -> UploadSession:
        state = self._load_session(session_id)
        offset = self.query_offset(session_id)
        return UploadSession(
            session_id=session_id,
            upload_uri=state["upload_uri"],
            total_bytes=int(state["total_bytes"]),
            chunk_size_bytes=int(state["chunk_size_bytes"]),
            offset=offset,
            expires_at=datetime.fromisoformat(state["expires_at"]),
            provider_mode=self.provider_mode,
            is_simulated=False,
        )

    def finalize_upload(self, session_id: str) -> UploadResult:
        state = self._load_session(session_id)
        vid = str(state.get("external_video_id", "")).strip()
        if int(state["offset"]) < int(state["total_bytes"]) or not vid:
            raise UploadProviderError(
                "Upload completion unverified; missing final video ID.",
                classification=UploadErrorClassification.AMBIGUOUS,
                provider_offset=int(state["offset"]),
            )
        return UploadResult(
            session_id=session_id,
            completed=True,
            verified_externally=False,
            external_video_id=vid,
            published_at=None,
            provider_mode=self.provider_mode,
            is_simulated=False,
            status_label="Uploaded — Awaiting Processing & Publication Verification",
            metadata=state.get("upload_response", {}),
        )

    def get_processing_status(
        self, session_id: str, external_ref: str = ""
    ) -> ProcessingStatusResult:
        state = self._load_session(session_id)
        video_id = (external_ref or state.get("external_video_id", "")).strip()
        if not video_id:
            raise UploadProviderError(
                "Missing YouTube video ID for processing status check.",
                classification=UploadErrorClassification.AMBIGUOUS,
            )
        resp = self._request_with_auth(
            "GET",
            YOUTUBE_VIDEOS_LIST_URL,
            params={"part": "status,processingDetails", "id": video_id},
        )
        if resp.status_code != 200:
            self._raise_for_api_error(resp)
        items = resp.json().get("items") or []
        if not items:
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING",
                progress_percent=0,
                is_simulated=False,
            )
        item = items[0]
        proc = item.get("processingDetails") or {}
        p_status = str(proc.get("processingStatus", "")).lower()
        if p_status == "succeeded":
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING_COMPLETE",
                progress_percent=100,
                is_simulated=False,
            )
        if p_status in ("failed", "terminated"):
            return ProcessingStatusResult(
                session_id=session_id,
                state="PROCESSING_FAILED",
                progress_percent=0,
                failure_reason=str(proc.get("processingFailureReason", "YouTube processing failed.")),
                is_simulated=False,
            )
        return ProcessingStatusResult(
            session_id=session_id,
            state="PROCESSING",
            progress_percent=50,
            is_simulated=False,
        )

    def upload_thumbnail(self, *, video_id: str, thumbnail_path: str) -> dict[str, Any]:
        t_path = Path(thumbnail_path)
        if not t_path.is_file():
            raise UploadProviderError(
                "Approved thumbnail file is missing on disk.",
                classification=UploadErrorClassification.MEDIA_INVALID,
            )
        ext = t_path.suffix.lower()
        if ext not in (".jpg", ".jpeg", ".png"):
            raise UploadProviderError(
                f"Unsupported thumbnail extension '{ext}'.",
                classification=UploadErrorClassification.MEDIA_INVALID,
            )
        data = t_path.read_bytes()
        if len(data) == 0 or len(data) > 2 * 1024 * 1024:
            raise UploadProviderError(
                "Thumbnail exceeds YouTube 2 MB limit or is empty.",
                classification=UploadErrorClassification.MEDIA_INVALID,
            )
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        resp = self._request_with_auth(
            "POST",
            YOUTUBE_THUMBNAILS_SET_URL,
            params={"videoId": video_id},
            headers={"Content-Type": mime, "Content-Length": str(len(data))},
            data=data,
        )
        if resp.status_code not in (200, 201):
            self._raise_for_api_error(resp)
        return resp.json()

    def verify_publication(
        self,
        *,
        video_id: str,
        expected_privacy: str,
        scheduled_for: str | None = None,
    ) -> dict[str, Any]:
        if not video_id:
            return {"verified_externally": False, "reason": "Missing video_id."}
        resp = self._request_with_auth(
            "GET",
            YOUTUBE_VIDEOS_LIST_URL,
            params={"part": "snippet,status,processingDetails", "id": video_id},
        )
        if resp.status_code != 200:
            self._raise_for_api_error(resp)
        items = resp.json().get("items") or []
        if not items:
            return {"verified_externally": False, "reason": "Video not found on YouTube."}

        item = items[0]
        snippet = item.get("snippet") or {}
        st = item.get("status") or {}
        if snippet.get("channelId") != self.channel_conn.channel_id:
            return {"verified_externally": False, "reason": "Video belongs to a different YouTube channel."}
        if st.get("uploadStatus") != "processed":
            return {"verified_externally": False, "reason": f"Upload status is '{st.get('uploadStatus')}'."}

        actual_privacy = str(st.get("privacyStatus", "")).lower()
        target_privacy = "private" if scheduled_for else expected_privacy.lower()
        if actual_privacy != target_privacy:
            return {"verified_externally": False, "reason": f"Privacy mismatch ({actual_privacy} != {target_privacy})."}

        published_at_raw = snippet.get("publishedAt") or st.get("publishAt")
        if not published_at_raw:
            return {"verified_externally": False, "reason": "Authoritative publication timestamp missing."}

        return {
            "verified_externally": True,
            "youtube_video_id": video_id,
            "youtube_url": f"https://www.youtube.com/watch?v={video_id}",
            "privacy_status": actual_privacy,
            "published_at": published_at_raw,
            "is_scheduled": bool(scheduled_for and actual_privacy == "private"),
            "is_public": bool(actual_privacy == "public" and not scheduled_for),
        }


def get_upload_provider(
    mode: str | None = None,
    *,
    channel_conn=None,
    http_transport: BaseHttpTransport | None = None,
    oauth_manager: YouTubeOAuthManager | None = None,
) -> BaseYouTubeUploadProvider:
    """
    Resolve the configured upload provider.
    Safety invariants:
    - Default mode is 'simulation'.
    - Real provider execution is blocked when YOUTUBE_PUBLISHING_ENABLED is False.
    - Never automatically falls back between simulation and real modes.
    - Unknown provider modes fail closed.
    """
    selected = (mode or getattr(settings, "YOUTUBE_UPLOAD_PROVIDER", "simulation") or "simulation").strip().lower()
    if selected == "simulation":
        return SimulatedYouTubeUploadProvider()

    enabled = bool(getattr(settings, "YOUTUBE_PUBLISHING_ENABLED", False))
    if not enabled:
        raise UploadProviderError(
            f"Upload provider '{selected}' is blocked because YOUTUBE_PUBLISHING_ENABLED is False. "
            "Automatic fallback to simulation is disabled.",
            classification=UploadErrorClassification.NON_RETRYABLE,
        )

    if selected in ("youtube_v3", "real"):
        if channel_conn is None:
            raise UploadProviderError(
                "A YouTubeChannelConnection is required for RealYouTubeUploadProvider.",
                classification=UploadErrorClassification.NON_RETRYABLE,
            )
        return RealYouTubeUploadProvider(
            channel_conn=channel_conn,
            oauth_manager=oauth_manager,
            http_transport=http_transport,
        )

    raise UploadProviderError(
        f"Unknown upload provider '{selected}'. Failing closed.",
        classification=UploadErrorClassification.NON_RETRYABLE,
    )
