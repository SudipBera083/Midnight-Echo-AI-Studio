import base64
from datetime import datetime, timezone as dt_timezone
import hashlib
import json
import logging
from pathlib import Path
import secrets
from typing import Any, Callable
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
import requests

from studio.models import SystemSetting
from studio.security import redact_sensitive_text
from .base import ProviderError, ProviderQuotaError, ProviderUnavailableError

logger = logging.getLogger(__name__)

YOUTUBE_ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
YOUTUBE_OAUTH_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    YOUTUBE_ANALYTICS_SCOPE,
]
TOKEN_SETTING_KEY = "youtube_oauth_credentials_encrypted"
STATE_SETTING_KEY = "youtube_oauth_pending_state"
STATE_TTL_SECONDS = 600
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"


def _get_fernet() -> Fernet:
    raw_key = getattr(settings, "YOUTUBE_TOKEN_ENCRYPTION_KEY", "") or ""
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            pass
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def save_encrypted_tokens(token_payload: dict[str, Any]) -> None:
    """Encrypt OAuth token JSON with Fernet and persist in SystemSetting."""
    fernet = _get_fernet()
    encrypted = fernet.encrypt(json.dumps(token_payload).encode("utf-8")).decode("utf-8")
    SystemSetting.objects.update_or_create(
        key=TOKEN_SETTING_KEY,
        defaults={
            "value": {
                "ciphertext": encrypted,
                "channel_title": token_payload.get("channel_title", ""),
                "scopes": token_payload.get("scopes", YOUTUBE_OAUTH_SCOPES),
                "expiry": token_payload.get("expiry", ""),
            },
            "description": "Encrypted YouTube OAuth 2.0 credentials (Fernet).",
        },
    )


def load_encrypted_tokens() -> dict[str, Any] | None:
    setting = SystemSetting.objects.filter(key=TOKEN_SETTING_KEY).first()
    if not setting or not isinstance(setting.value, dict):
        return None
    ciphertext = setting.value.get("ciphertext")
    if not ciphertext:
        return None
    try:
        decrypted = _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        return json.loads(decrypted)
    except (InvalidToken, json.JSONDecodeError) as exc:
        logger.warning("Failed to decrypt YouTube OAuth token: %s", exc)
        return None


def delete_encrypted_tokens() -> None:
    SystemSetting.objects.filter(key=TOKEN_SETTING_KEY).delete()
    SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()


class YouTubeOAuthManager:
    """Manages least-privilege YouTube OAuth 2.0 flow and encrypted token lifecycle."""

    def __init__(
        self,
        client_secrets_file: str | None = None,
        redirect_uri: str | None = None,
    ) -> None:
        self.client_secrets_file = (
            client_secrets_file
            if client_secrets_file is not None
            else getattr(settings, "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE", "")
        )
        self.redirect_uri = redirect_uri or getattr(
            settings,
            "YOUTUBE_OAUTH_REDIRECT_URI",
            "http://127.0.0.1:8000/api/v1/youtube/oauth-callback/",
        )

    def get_connection_status(self) -> dict[str, Any]:
        secrets_ok = bool(self.client_secrets_file and Path(self.client_secrets_file).exists())
        setting = SystemSetting.objects.filter(key=TOKEN_SETTING_KEY).first()
        has_token = bool(setting and setting.value.get("ciphertext"))
        scopes = setting.value.get("scopes", []) if has_token else []
        expiry_str = setting.value.get("expiry", "") if has_token else ""
        token_expired = False
        if expiry_str:
            try:
                exp_dt = datetime.fromisoformat(expiry_str)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=dt_timezone.utc)
                token_expired = exp_dt <= datetime.now(dt_timezone.utc)
            except ValueError:
                token_expired = False
        return {
            "connected": has_token,
            "client_secrets_configured": secrets_ok,
            "channel_id": setting.value.get("channel_id", "") if has_token else "",
            "channel_title": setting.value.get("channel_title", "") if has_token else "",
            "scopes": scopes,
            "analytics_authorized": YOUTUBE_ANALYTICS_SCOPE in scopes,
            "expiry": expiry_str,
            "token_expired": token_expired,
        }

    def get_readiness_status(self) -> dict[str, Any]:
        """Return secret-free YouTube OAuth and channel upload readiness."""
        conn = self.get_connection_status()
        secrets_ok = conn["client_secrets_configured"]
        has_token = conn["connected"]
        token_expired = conn["token_expired"]
        scopes = conn["scopes"]

        token_data = load_encrypted_tokens() if has_token else None
        decryption_ok = (not has_token) or (token_data is not None)
        has_refresh = bool(token_data and token_data.get("refresh_token"))

        missing: list[str] = []
        if not secrets_ok:
            missing.append("YOUTUBE_OAUTH_CLIENT_SECRETS_FILE")
        if not self.redirect_uri:
            missing.append("YOUTUBE_OAUTH_REDIRECT_URI")
        if has_token and not decryption_ok:
            missing.append("YOUTUBE_OAUTH_TOKEN_DECRYPTION_FAILED")
        if not getattr(settings, "YOUTUBE_TOKEN_ENCRYPTION_KEY", ""):
            missing.append("YOUTUBE_TOKEN_ENCRYPTION_KEY (optional; falling back to SECRET_KEY-derived key)")

        if not secrets_ok:
            oauth_status = "UNCONFIGURED"
        elif not has_token:
            oauth_status = "DISCONNECTED"
        elif not decryption_ok:
            oauth_status = "TOKEN_INVALID"
        elif token_expired and not has_refresh:
            oauth_status = "EXPIRED"
        else:
            oauth_status = "CONNECTED"

        token_valid = bool(has_token and decryption_ok and (not token_expired or has_refresh))
        upload_capable = bool(
            secrets_ok and token_valid and YOUTUBE_UPLOAD_SCOPE in scopes
        )
        return {
            "oauth_status": oauth_status,
            "connected": has_token,
            "client_secrets_configured": secrets_ok,
            "redirect_uri_configured": bool(self.redirect_uri),
            "token_valid": token_valid,
            "token_expired": token_expired,
            "has_refresh_token": has_refresh,
            "channel_id": conn.get("channel_id", ""),
            "channel_title": conn["channel_title"],
            "upload_capable": upload_capable,
            "analytics_authorized": conn["analytics_authorized"],
            "scopes": scopes,
            "expiry": conn["expiry"],
            "missing_requirements": missing,
        }

    def has_analytics_scope(self) -> bool:
        return bool(self.get_connection_status().get("analytics_authorized"))

    def create_authorization_url(self) -> dict[str, str]:
        if not self.client_secrets_file or not Path(self.client_secrets_file).exists():
            raise ProviderUnavailableError(
                "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is not configured or does not exist."
            )
        state = secrets.token_urlsafe(32)
        flow = Flow.from_client_secrets_file(
            self.client_secrets_file,
            scopes=YOUTUBE_OAUTH_SCOPES,
            redirect_uri=self.redirect_uri,
        )
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=state,
        )
        SystemSetting.objects.update_or_create(
            key=STATE_SETTING_KEY,
            defaults={"value": {"state": state, "created_at": datetime.now(dt_timezone.utc).isoformat()}},
        )
        return {"authorization_url": auth_url, "state": state}

    def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        if not code or not state:
            raise ProviderError("Missing OAuth code or state parameter.")
        pending = SystemSetting.objects.filter(key=STATE_SETTING_KEY).first()
        pending_val = pending.value if pending and isinstance(pending.value, dict) else {}
        expected_state = pending_val.get("state", "")
        if not expected_state or not secrets.compare_digest(expected_state, state):
            raise ProviderError("Invalid or expired OAuth state parameter.")
        created_at_str = pending_val.get("created_at", "")
        if not created_at_str:
            SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()
            raise ProviderError("Invalid or expired OAuth state parameter.")
        try:
            created_at = datetime.fromisoformat(created_at_str)
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=dt_timezone.utc)
            if (datetime.now(dt_timezone.utc) - created_at).total_seconds() > STATE_TTL_SECONDS:
                SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()
                raise ProviderError("OAuth state parameter has expired.")
        except ValueError as exc:
            SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()
            raise ProviderError("Invalid OAuth state timestamp.") from exc
        if not self.client_secrets_file or not Path(self.client_secrets_file).exists():
            raise ProviderUnavailableError("YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is missing.")

        flow = Flow.from_client_secrets_file(
            self.client_secrets_file,
            scopes=YOUTUBE_OAUTH_SCOPES,
            state=state,
            redirect_uri=self.redirect_uri,
        )
        try:
            flow.fetch_token(code=code)
        except Exception as exc:
            raise ProviderError(
                f"Failed to exchange OAuth authorization code: {redact_sensitive_text(str(exc))}"
            ) from exc
        creds = flow.credentials
        existing = load_encrypted_tokens() or {}
        preserved_refresh = creds.refresh_token or existing.get("refresh_token")
        merged_scopes = list(
            dict.fromkeys(list(existing.get("scopes", [])) + list(creds.scopes or YOUTUBE_OAUTH_SCOPES))
        )
        token_payload = {
            "token": creds.token,
            "refresh_token": preserved_refresh,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": merged_scopes,
            "channel_title": existing.get("channel_title", ""),
            "expiry": creds.expiry.isoformat() if creds.expiry else "",
        }
        save_encrypted_tokens(token_payload)
        SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()
        return {"connected": True, "scopes": token_payload["scopes"]}

    def get_credentials(self) -> Credentials:
        data = load_encrypted_tokens()
        if not data:
            raise ProviderUnavailableError("YouTube channel is not connected via OAuth 2.0.")
        expiry_dt = None
        if data.get("expiry"):
            try:
                parsed_exp = datetime.fromisoformat(data["expiry"])
                if parsed_exp.tzinfo is not None:
                    parsed_exp = parsed_exp.astimezone(dt_timezone.utc).replace(tzinfo=None)
                expiry_dt = parsed_exp
            except ValueError:
                expiry_dt = None
        creds = Credentials(
            token=data.get("token"),
            refresh_token=data.get("refresh_token"),
            token_uri=data.get("token_uri", "https://oauth2.googleapis.com/token"),
            client_id=data.get("client_id"),
            client_secret=data.get("client_secret"),
            scopes=data.get("scopes", YOUTUBE_OAUTH_SCOPES),
            expiry=expiry_dt,
        )
        if creds.expired:
            if not creds.refresh_token:
                raise ProviderUnavailableError(
                    "YouTube OAuth token expired and no refresh token is available. Reconnect YouTube OAuth."
                )
            try:
                creds.refresh(GoogleAuthRequest())
                data["token"] = creds.token
                data["expiry"] = creds.expiry.isoformat() if creds.expiry else ""
                save_encrypted_tokens(data)
            except Exception as exc:
                raise ProviderError(f"Failed to refresh YouTube OAuth token: {redact_sensitive_text(str(exc))}") from exc
        return creds

    def disconnect(self) -> dict[str, Any]:
        data = load_encrypted_tokens()
        revoked = False
        if data and data.get("token"):
            try:
                resp = requests.post(
                    "https://oauth2.googleapis.com/revoke",
                    params={"token": data["token"]},
                    headers={"content-type": "application/x-www-form-urlencoded"},
                    timeout=10,
                )
                revoked = resp.status_code in (200, 400)
            except requests.RequestException:
                revoked = False
        delete_encrypted_tokens()
        return {"connected": False, "revoked": revoked}


class YouTubePublisher:
    """YouTube Data API v3 resumable video uploader, thumbnail setter, and playlist manager."""

    def __init__(self, oauth_manager: YouTubeOAuthManager | None = None) -> None:
        self.oauth_manager = oauth_manager or YouTubeOAuthManager()

    def _service(self):
        creds = self.oauth_manager.get_credentials()
        return build("youtube", "v3", credentials=creds, cache_discovery=False)

    @staticmethod
    def _classify_http_error(exc: HttpError) -> Exception:
        status_code = getattr(exc.resp, "status", None)
        msg = redact_sensitive_text(str(exc))
        if status_code == 403 and "quota" in msg.lower():
            return ProviderQuotaError(f"YouTube API quota exhausted: {msg}")
        if status_code in (401, 403):
            return ProviderError(f"YouTube authorization/permission error ({status_code}): {msg}")
        return ProviderError(f"YouTube API error ({status_code}): {msg}")

    def upload_video(
        self,
        video_path: str,
        title: str,
        description: str,
        tags: list[str],
        category_id: str = "10",
        privacy_status: str = "private",
        publish_at_utc: datetime | None = None,
        progress_callback: Callable[[int], None] | None = None,
        resumable_uri_callback: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        if privacy_status not in ("private", "unlisted", "public"):
            raise ProviderError(f"Invalid privacy_status: {privacy_status}")

        status_body: dict[str, Any] = {
            "privacyStatus": "private" if publish_at_utc else privacy_status,
            "selfDeclaredMadeForKids": False,
        }
        if publish_at_utc:
            if publish_at_utc <= datetime.now(dt_timezone.utc):
                raise ProviderError("Scheduled publishAt time must be in the future.")
            status_body["publishAt"] = publish_at_utc.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:5000],
                "tags": tags[:30],
                "categoryId": category_id,
            },
            "status": status_body,
        }

        try:
            yt = self._service()
            media = MediaFileUpload(video_path, chunksize=5 * 1024 * 1024, resumable=True)
            request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

            response = None
            last_resumable_uri = ""
            while response is None:
                chunk_status, response = request.next_chunk()
                resumable_uri = getattr(request, "resumable_uri", None)
                if resumable_uri and resumable_uri != last_resumable_uri and resumable_uri_callback:
                    last_resumable_uri = str(resumable_uri)
                    resumable_uri_callback(last_resumable_uri)
                if chunk_status and progress_callback:
                    progress_callback(int(chunk_status.progress() * 100))

            video_id = response.get("id")
            if not video_id:
                raise ProviderError("YouTube upload completed without returning a video ID.")
            if progress_callback:
                progress_callback(100)

            return {
                "youtube_video_id": video_id,
                "youtube_url": f"https://www.youtube.com/watch?v={video_id}",
                "status": response.get("status", {}),
            }
        except HttpError as exc:
            raise self._classify_http_error(exc) from exc

    def upload_thumbnail(self, video_id: str, thumbnail_path: str) -> dict[str, Any]:
        try:
            yt = self._service()
            ext = Path(thumbnail_path).suffix.lower()
            mimetype = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
            media = MediaFileUpload(thumbnail_path, mimetype=mimetype)
            return yt.thumbnails().set(videoId=video_id, media_body=media).execute()
        except HttpError as exc:
            raise self._classify_http_error(exc) from exc

    def ensure_playlist_and_assign(self, video_id: str, playlist_title: str) -> str | None:
        if not playlist_title:
            return None
        try:
            yt = self._service()
            pl = (
                yt.playlists()
                .insert(
                    part="snippet,status",
                    body={"snippet": {"title": playlist_title}, "status": {"privacyStatus": "private"}},
                )
                .execute()
            )
            pl_id = pl.get("id")
            if pl_id:
                yt.playlistItems().insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "playlistId": pl_id,
                            "resourceId": {"kind": "youtube#video", "videoId": video_id},
                        }
                    },
                ).execute()
            return pl_id
        except HttpError as exc:
            raise self._classify_http_error(exc) from exc

    def get_video_status(self, video_id: str) -> dict[str, Any]:
        try:
            yt = self._service()
            res = yt.videos().list(part="status,processingDetails", id=video_id).execute()
            items = res.get("items", [])
            return items[0] if items else {}
        except HttpError as exc:
            raise self._classify_http_error(exc) from exc
