from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
import hashlib
import json
import logging
from pathlib import Path
import secrets
from typing import Any, Callable

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
import requests

from studio.models import SystemSetting
from studio.permissions import is_operator_user
from studio.security import redact_sensitive_text
from .base import ProviderError, ProviderQuotaError, ProviderUnavailableError

logger = logging.getLogger(__name__)

# Least-privilege scopes: broad "https://www.googleapis.com/auth/youtube" is intentionally excluded.
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
YOUTUBE_ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
YOUTUBE_OAUTH_SCOPES = [
    YOUTUBE_UPLOAD_SCOPE,
    YOUTUBE_READONLY_SCOPE,
]

# Deprecated legacy SystemSetting keys (read-only/cleanup compatibility only; never used for active OAuth).
TOKEN_SETTING_KEY = "youtube_oauth_credentials_encrypted"
STATE_SETTING_KEY = "youtube_oauth_pending_state"
STATE_TTL_SECONDS = 600


class TokenEncryptionError(ProviderError):
    """Raised when OAuth token encryption/decryption configuration is missing, invalid, or corrupt."""


def _get_fernets() -> list[Fernet]:
    """
    Resolve dedicated Fernet key(s) from YOUTUBE_TOKEN_ENCRYPTION_KEYS / YOUTUBE_TOKEN_ENCRYPTION_KEY.
    Never falls back to DJANGO_SECRET_KEY when dedicated keys are required (default: True).
    """
    raw_keys = getattr(settings, "YOUTUBE_TOKEN_ENCRYPTION_KEYS", "") or getattr(
        settings, "YOUTUBE_TOKEN_ENCRYPTION_KEY", ""
    )
    if not raw_keys or not str(raw_keys).strip():
        raise TokenEncryptionError(
            "Dedicated YOUTUBE_TOKEN_ENCRYPTION_KEY / YOUTUBE_TOKEN_ENCRYPTION_KEYS is required; "
            "fallback to DJANGO_SECRET_KEY is disabled."
        )

    fernets: list[Fernet] = []
    for k in str(raw_keys).split(","):
        ks = k.strip()
        if not ks:
            continue
        try:
            fernets.append(Fernet(ks.encode("utf-8")))
        except Exception as exc:
            raise TokenEncryptionError("Invalid YOUTUBE_TOKEN_ENCRYPTION_KEY format.") from exc
    if not fernets:
        raise TokenEncryptionError("YOUTUBE_TOKEN_ENCRYPTION_KEY is empty.")
    return fernets


def _get_fernet() -> MultiFernet | Fernet:
    fernets = _get_fernets()
    return fernets[0] if len(fernets) == 1 else MultiFernet(fernets)


def encrypt_token_value(plaintext: str) -> str:
    """Encrypt an OAuth token string with dedicated Fernet keys; never falls back to plaintext."""
    if not plaintext:
        return ""
    fernet = _get_fernet()
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_token_value(ciphertext: str) -> str:
    """Decrypt an OAuth token string; fails closed with TokenEncryptionError on invalid key or ciphertext."""
    if not ciphertext:
        return ""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, TokenEncryptionError) as exc:
        raise TokenEncryptionError("Unable to decrypt stored OAuth token.") from exc


def _hash_oauth_state(raw_state: str) -> str:
    return hashlib.sha256(raw_state.encode("utf-8")).hexdigest()


# Deprecated legacy helpers — active persistence is disabled for security.
def save_encrypted_tokens(token_payload: dict[str, Any]) -> None:
    """Deprecated: global SystemSetting OAuth token storage is disabled."""
    raise ProviderUnavailableError(
        "Legacy global SystemSetting OAuth token storage is disabled. Use YouTubeChannelConnection."
    )


def load_encrypted_tokens() -> dict[str, Any] | None:
    """Deprecated compatibility reader (returns None when keys/legacy rows are absent)."""
    setting = SystemSetting.objects.filter(key=TOKEN_SETTING_KEY).first()
    if not setting or not isinstance(setting.value, dict):
        return None
    ciphertext = setting.value.get("ciphertext")
    if not ciphertext:
        return None
    try:
        decrypted = _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        return json.loads(decrypted)
    except (InvalidToken, TokenEncryptionError, json.JSONDecodeError):
        return None


def delete_encrypted_tokens() -> None:
    """Clean up deprecated legacy SystemSetting OAuth rows."""
    SystemSetting.objects.filter(key=TOKEN_SETTING_KEY).delete()
    SystemSetting.objects.filter(key=STATE_SETTING_KEY).delete()


class YouTubeOAuthManager:
    """Manages channel-specific, least-privilege YouTube OAuth 2.0 flow and encrypted token lifecycle."""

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

    def _load_client_config(self) -> dict[str, str]:
        """Load OAuth client_id and client_secret exclusively from server-side secrets file."""
        if not self.client_secrets_file or not Path(self.client_secrets_file).is_file():
            raise ProviderUnavailableError(
                "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is not configured or missing."
            )
        raw = json.loads(Path(self.client_secrets_file).read_text(encoding="utf-8"))
        block = raw.get("web") or raw.get("installed") or {}
        return {
            "client_id": str(block.get("client_id", "")),
            "client_secret": str(block.get("client_secret", "")),
            "token_uri": str(block.get("token_uri", "https://oauth2.googleapis.com/token")),
        }

    def _assert_channel_access(self, user, channel_conn) -> None:
        if not user or not getattr(user, "is_authenticated", False):
            raise ProviderError("Authenticated user is required.")
        if channel_conn is None:
            raise ProviderUnavailableError("YouTubeChannelConnection does not exist.")
        if channel_conn.owner_id != user.pk and not is_operator_user(user):
            raise ProviderError("You do not have permission to access this YouTube channel connection.")

    def get_connection_status(self, channel_conn=None) -> dict[str, Any]:
        secrets_ok = bool(self.client_secrets_file and Path(self.client_secrets_file).exists())
        if channel_conn is None:
            return {
                "connected": False,
                "client_secrets_configured": secrets_ok,
                "channel_id": "",
                "channel_title": "",
                "scopes": [],
                "analytics_authorized": False,
                "expiry": "",
                "token_expired": False,
            }
        from studio.models import YouTubeChannelStatus

        expired = bool(
            channel_conn.token_expires_at and channel_conn.token_expires_at <= timezone.now()
        )
        scopes = list(channel_conn.scopes or [])
        return {
            "connected": channel_conn.status == YouTubeChannelStatus.CONNECTED,
            "client_secrets_configured": secrets_ok,
            "channel_id": channel_conn.channel_id,
            "channel_title": channel_conn.channel_title,
            "scopes": scopes,
            "analytics_authorized": YOUTUBE_ANALYTICS_SCOPE in scopes,
            "expiry": channel_conn.token_expires_at.isoformat() if channel_conn.token_expires_at else "",
            "token_expired": expired,
        }

    def get_readiness_status(self, channel_conn=None) -> dict[str, Any]:
        """Return secret-free YouTube OAuth and channel upload readiness."""
        conn = self.get_connection_status(channel_conn)
        secrets_ok = conn["client_secrets_configured"]
        has_dedicated_key = bool(
            getattr(settings, "YOUTUBE_TOKEN_ENCRYPTION_KEYS", "")
            or getattr(settings, "YOUTUBE_TOKEN_ENCRYPTION_KEY", "")
        )
        missing: list[str] = []
        if not secrets_ok:
            missing.append("YOUTUBE_OAUTH_CLIENT_SECRETS_FILE")
        if not self.redirect_uri:
            missing.append("YOUTUBE_OAUTH_REDIRECT_URI")
        if not has_dedicated_key:
            missing.append("YOUTUBE_TOKEN_ENCRYPTION_KEYS")

        if channel_conn is None:
            oauth_status = "UNCONFIGURED" if not secrets_ok else "DISCONNECTED"
            return {
                "oauth_status": oauth_status,
                "connected": False,
                "client_secrets_configured": secrets_ok,
                "redirect_uri_configured": bool(self.redirect_uri),
                "token_valid": False,
                "token_expired": False,
                "has_refresh_token": False,
                "channel_id": "",
                "channel_title": "",
                "upload_capable": False,
                "analytics_authorized": False,
                "scopes": [],
                "expiry": "",
                "missing_requirements": missing,
            }

        decryption_ok = True
        has_refresh = False
        try:
            tokens = self.load_channel_tokens(channel_conn)
            has_refresh = bool(tokens.get("refresh_token"))
        except (TokenEncryptionError, ProviderUnavailableError):
            decryption_ok = False
            missing.append("YOUTUBE_OAUTH_TOKEN_DECRYPTION_FAILED")

        token_expired = conn["token_expired"]
        if not secrets_ok:
            oauth_status = "UNCONFIGURED"
        elif not conn["connected"]:
            oauth_status = "DISCONNECTED"
        elif not decryption_ok:
            oauth_status = "TOKEN_INVALID"
        elif token_expired and not has_refresh:
            oauth_status = "EXPIRED"
        else:
            oauth_status = "CONNECTED"

        token_valid = bool(conn["connected"] and decryption_ok and (not token_expired or has_refresh))
        upload_capable = bool(
            secrets_ok and token_valid and YOUTUBE_UPLOAD_SCOPE in conn["scopes"]
        )
        return {
            "oauth_status": oauth_status,
            "connected": conn["connected"],
            "client_secrets_configured": secrets_ok,
            "redirect_uri_configured": bool(self.redirect_uri),
            "token_valid": token_valid,
            "token_expired": token_expired,
            "has_refresh_token": has_refresh,
            "channel_id": conn["channel_id"],
            "channel_title": conn["channel_title"],
            "upload_capable": upload_capable,
            "analytics_authorized": conn["analytics_authorized"],
            "scopes": conn["scopes"],
            "expiry": conn["expiry"],
            "missing_requirements": missing,
        }

    def store_channel_tokens(
        self,
        channel_conn,
        *,
        access_token: str,
        refresh_token: str = "",
        expires_at=None,
        scopes: list[str] | None = None,
        connected_by: str = "",
    ):
        """
        Encrypt and persist channel-specific OAuth tokens without client_secret
        and without sharing across channels.
        """
        from studio.models import YouTubeChannelStatus

        if not access_token:
            raise TokenEncryptionError("Access token must be non-empty.")
        channel_conn.encrypted_access_token = encrypt_token_value(access_token)
        if refresh_token:
            channel_conn.encrypted_refresh_token = encrypt_token_value(refresh_token)
        channel_conn.token_expires_at = expires_at
        if scopes is not None:
            channel_conn.scopes = list(scopes)
        channel_conn.status = YouTubeChannelStatus.CONNECTED
        channel_conn.disconnected_at = None
        channel_conn.revoked_at = None
        if connected_by:
            channel_conn.connected_by = connected_by
        channel_conn.save()
        return channel_conn

    def load_channel_tokens(self, channel_conn, *, acting_user=None) -> dict[str, Any]:
        """Decrypt and return isolated tokens for a specific YouTubeChannelConnection."""
        from studio.models import YouTubeChannelStatus

        if acting_user is not None:
            self._assert_channel_access(acting_user, channel_conn)
        if channel_conn is None:
            raise ProviderUnavailableError("YouTubeChannelConnection does not exist.")
        if channel_conn.status in (YouTubeChannelStatus.DISCONNECTED, YouTubeChannelStatus.REVOKED):
            raise ProviderUnavailableError(
                f"Channel '{channel_conn.channel_id}' is {channel_conn.status}."
            )
        access = decrypt_token_value(channel_conn.encrypted_access_token)
        refresh = decrypt_token_value(channel_conn.encrypted_refresh_token)
        expired = bool(
            channel_conn.token_expires_at and channel_conn.token_expires_at <= timezone.now()
        )
        return {
            "channel_id": channel_conn.channel_id,
            "access_token": access,
            "refresh_token": refresh,
            "token_expires_at": channel_conn.token_expires_at,
            "expired": expired,
            "scopes": list(channel_conn.scopes or []),
        }

    def refresh_channel_tokens(self, channel_conn, *, acting_user=None, request_factory=None) -> dict[str, Any]:
        """
        Refresh an expired channel access token using server-side client credentials
        under row-level locking, never storing client_secret in the database.
        """
        from studio.models import YouTubeChannelConnection, YouTubeChannelStatus

        revoked_err: RefreshError | None = None
        with transaction.atomic():
            locked = YouTubeChannelConnection.objects.select_for_update().get(pk=channel_conn.pk)
            if acting_user is not None:
                self._assert_channel_access(acting_user, locked)
            if locked.status in (YouTubeChannelStatus.DISCONNECTED, YouTubeChannelStatus.REVOKED):
                raise ProviderUnavailableError(f"Channel '{locked.channel_id}' is {locked.status}.")

            tokens = self.load_channel_tokens(locked)
            if not tokens["refresh_token"]:
                self.mark_channel_expired(locked)
                raise ProviderUnavailableError("No refresh token available; reconnect channel.")

            client_cfg = self._load_client_config()
            creds = Credentials(
                token=tokens["access_token"],
                refresh_token=tokens["refresh_token"],
                token_uri=client_cfg["token_uri"],
                client_id=client_cfg["client_id"],
                client_secret=client_cfg["client_secret"],
                scopes=tokens["scopes"],
            )
            try:
                creds.refresh(request_factory or GoogleAuthRequest())
            except RefreshError as exc:
                revoked_err = exc
            except Exception as exc:
                raise ProviderError(
                    f"Failed to refresh channel token: {redact_sensitive_text(str(exc))}"
                ) from exc

            if revoked_err is None:
                expiry = creds.expiry
                if expiry and expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=dt_timezone.utc)
                self.store_channel_tokens(
                    locked,
                    access_token=creds.token,
                    refresh_token=creds.refresh_token or tokens["refresh_token"],
                    expires_at=expiry,
                    scopes=list(creds.scopes or tokens["scopes"]),
                )
                return self.load_channel_tokens(locked)

        # Persist revocation outside transaction.atomic() so it is never rolled back
        self.revoke_channel_connection(channel_conn)
        raise ProviderError(
            f"Refresh token revoked or invalid: {redact_sensitive_text(str(revoked_err))}"
        ) from revoked_err

    def get_channel_credentials(self, channel_conn, *, acting_user=None) -> Credentials:
        """Build isolated Google Credentials for a single YouTubeChannelConnection."""
        tokens = self.load_channel_tokens(channel_conn, acting_user=acting_user)
        if tokens["expired"]:
            tokens = self.refresh_channel_tokens(channel_conn, acting_user=acting_user)
        client_cfg = self._load_client_config()
        expiry_dt = tokens["token_expires_at"]
        if expiry_dt and expiry_dt.tzinfo is not None:
            expiry_dt = expiry_dt.astimezone(dt_timezone.utc).replace(tzinfo=None)
        return Credentials(
            token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
            token_uri=client_cfg["token_uri"],
            client_id=client_cfg["client_id"],
            client_secret=client_cfg["client_secret"],
            scopes=tokens["scopes"],
            expiry=expiry_dt,
        )

    def rotate_channel_tokens(self, channel_conn):
        """Re-encrypt stored tokens with the active primary Fernet key."""
        tokens = self.load_channel_tokens(channel_conn)
        if tokens["access_token"]:
            channel_conn.encrypted_access_token = encrypt_token_value(tokens["access_token"])
        if tokens["refresh_token"]:
            channel_conn.encrypted_refresh_token = encrypt_token_value(tokens["refresh_token"])
        channel_conn.encryption_key_version += 1
        channel_conn.save(
            update_fields=[
                "encrypted_access_token",
                "encrypted_refresh_token",
                "encryption_key_version",
                "updated_at",
            ]
        )
        return channel_conn

    def mark_channel_expired(self, channel_conn):
        from studio.models import YouTubeChannelStatus

        channel_conn.status = YouTubeChannelStatus.EXPIRED
        channel_conn.save(update_fields=["status", "updated_at"])
        return channel_conn

    def revoke_channel_connection(self, channel_conn):
        from studio.models import YouTubeChannelStatus

        channel_conn.encrypted_access_token = ""
        channel_conn.encrypted_refresh_token = ""
        channel_conn.status = YouTubeChannelStatus.REVOKED
        channel_conn.revoked_at = timezone.now()
        channel_conn.save()
        return channel_conn

    def disconnect_channel_connection(self, channel_conn):
        from studio.models import YouTubeChannelStatus

        channel_conn.encrypted_access_token = ""
        channel_conn.encrypted_refresh_token = ""
        channel_conn.status = YouTubeChannelStatus.DISCONNECTED
        channel_conn.disconnected_at = timezone.now()
        channel_conn.save()
        return channel_conn

    def create_channel_authorization_url(
        self,
        *,
        user,
        channel_conn,
        session_key: str = "",
        include_analytics: bool = False,
    ) -> dict[str, str]:
        """
        Initiate channel-specific OAuth 2.0 authorization with one-time, expiring,
        user- and channel-bound SHA-256 state.
        """
        from studio.models import YouTubeOAuthState

        self._assert_channel_access(user, channel_conn)
        if not self.client_secrets_file or not Path(self.client_secrets_file).exists():
            raise ProviderUnavailableError(
                "YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is not configured or does not exist."
            )

        # Clean up expired states
        YouTubeOAuthState.objects.filter(expires_at__lte=timezone.now()).delete()

        scopes = list(YOUTUBE_OAUTH_SCOPES)
        if include_analytics:
            scopes.append(YOUTUBE_ANALYTICS_SCOPE)

        raw_state = secrets.token_urlsafe(32)
        flow = Flow.from_client_secrets_file(
            self.client_secrets_file,
            scopes=scopes,
            redirect_uri=self.redirect_uri,
        )
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=raw_state,
        )
        YouTubeOAuthState.objects.create(
            state_hash=_hash_oauth_state(raw_state),
            user=user,
            channel_connection=channel_conn,
            session_key=(session_key or "")[:64],
            expires_at=timezone.now() + timedelta(seconds=STATE_TTL_SECONDS),
        )
        return {"authorization_url": auth_url, "state": raw_state}

    def exchange_channel_code(
        self,
        *,
        user,
        channel_conn,
        code: str,
        state: str,
        session_key: str = "",
    ) -> dict[str, Any]:
        """
        Validate one-time user/channel-bound OAuth state under a row lock,
        exchange the code, and store tokens in YouTubeChannelConnection without client_secret.
        """
        from studio.models import YouTubeOAuthState

        self._assert_channel_access(user, channel_conn)
        if not code or not state:
            raise ProviderError("Missing OAuth code or state parameter.")
        if not self.client_secrets_file or not Path(self.client_secrets_file).exists():
            raise ProviderUnavailableError("YOUTUBE_OAUTH_CLIENT_SECRETS_FILE is missing.")

        state_hash = _hash_oauth_state(state)
        with transaction.atomic():
            state_rec = (
                YouTubeOAuthState.objects.select_for_update()
                .filter(state_hash=state_hash)
                .first()
            )
            if state_rec is None:
                raise ProviderError("Invalid or unknown OAuth state parameter.")
            if state_rec.consumed_at is not None:
                raise ProviderError("OAuth state has already been consumed (replay rejected).")
            if state_rec.expires_at <= timezone.now():
                raise ProviderError("OAuth state parameter has expired.")
            if state_rec.user_id != user.pk:
                raise ProviderError("OAuth state does not belong to the authenticated user.")
            if state_rec.channel_connection_id != channel_conn.pk:
                raise ProviderError("OAuth state does not match the target channel connection.")
            if state_rec.session_key and session_key and state_rec.session_key != session_key:
                raise ProviderError("OAuth state session mismatch.")

            state_rec.consumed_at = timezone.now()
            state_rec.save(update_fields=["consumed_at", "updated_at"])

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
        expiry = creds.expiry
        if expiry and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=dt_timezone.utc)

        self.store_channel_tokens(
            channel_conn,
            access_token=creds.token,
            refresh_token=creds.refresh_token or "",
            expires_at=expiry,
            scopes=list(creds.scopes or YOUTUBE_OAUTH_SCOPES),
            connected_by=user.username,
        )
        return {
            "connected": True,
            "channel_connection_id": channel_conn.pk,
            "scopes": list(channel_conn.scopes or []),
        }

    # Deprecated global SystemSetting methods (fail closed)
    def create_authorization_url(self) -> dict[str, str]:
        raise ProviderUnavailableError(
            "Legacy global OAuth flow is disabled. Use create_channel_authorization_url()."
        )

    def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        raise ProviderUnavailableError(
            "Legacy global OAuth flow is disabled. Use exchange_channel_code()."
        )

    def get_credentials(self) -> Credentials:
        raise ProviderUnavailableError(
            "Legacy global OAuth credentials are disabled. Use get_channel_credentials(channel_conn)."
        )

    def disconnect(self) -> dict[str, Any]:
        delete_encrypted_tokens()
        return {"connected": False, "revoked": False, "deprecated": True}


class YouTubePublisher:
    """YouTube Data API v3 uploader bound to a specific YouTubeChannelConnection."""

    def __init__(self, oauth_manager: YouTubeOAuthManager | None = None, channel_conn=None) -> None:
        self.oauth_manager = oauth_manager or YouTubeOAuthManager()
        self.channel_conn = channel_conn

    def _service(self):
        if self.channel_conn is None:
            raise ProviderUnavailableError("A YouTubeChannelConnection is required.")
        creds = self.oauth_manager.get_channel_credentials(self.channel_conn)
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
