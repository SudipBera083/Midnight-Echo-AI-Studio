import base64
import logging
import mimetypes
from pathlib import Path
import time
from typing import Any
from django.conf import settings
from google import genai

from studio.security import redact_sensitive_text
from .base import (
    MusicProvider,
    ProviderError,
    ProviderQuotaError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)

SUPPORTED_LYRIA_MODELS = ("lyria-3-pro-preview", "lyria-3-clip-preview")
ALLOWED_AUDIO_MIMES = {
    "audio/wav",
    "audio/x-wav",
    "audio/mpeg",
    "audio/mp3",
    "audio/ogg",
    "audio/flac",
    "audio/aac",
    "audio/mp4",
    "audio/webm",
}
MIME_EXTENSION_MAP = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/aac": ".aac",
    "audio/mp4": ".m4a",
    "audio/webm": ".webm",
}


class LyriaMusicProvider(MusicProvider):
    """
    Google Lyria Music Provider using the Gemini Platform Interactions API (store=False).

    Supports:
    - lyria-3-pro-preview (full song generation)
    - lyria-3-clip-preview (short clip generation)
    """

    name = "lyria"

    def __init__(
        self,
        enabled: bool | None = None,
        model: str | None = None,
        auth_mode: str | None = None,
        api_key: str | None = None,
        project_id: str | None = None,
        location: str | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.enabled = getattr(settings, "LYRIA_ENABLED", False) if enabled is None else enabled
        self.model = model or getattr(settings, "LYRIA_MODEL", "lyria-3-pro-preview")
        self.auth_mode = (auth_mode or getattr(settings, "LYRIA_AUTH_MODE", "api_key")).strip().lower()
        self.api_key = api_key if api_key is not None else getattr(settings, "LYRIA_API_KEY", "")
        self.project_id = project_id if project_id is not None else getattr(settings, "LYRIA_PROJECT_ID", "")
        self.location = location or getattr(settings, "LYRIA_LOCATION", "global")
        self.timeout = timeout or getattr(settings, "LYRIA_TIMEOUT", 120)
        self.max_retries = getattr(settings, "LYRIA_MAX_RETRIES", 2) if max_retries is None else max_retries

    def check_health(self) -> dict[str, Any]:
        """Report Lyria configuration readiness without exposing credentials."""
        if not self.enabled:
            return {
                "status": "disabled",
                "provider": self.name,
                "model": self.model,
                "auth_mode": self.auth_mode,
                "api_key_present": bool(self.api_key),
                "message": "Set LYRIA_ENABLED=true and configure LYRIA_API_KEY (or Vertex credentials) to enable.",
            }
        has_auth = bool(self.api_key) if self.auth_mode == "api_key" else bool(self.project_id)
        return {
            "status": "configured" if has_auth else "unconfigured",
            "provider": self.name,
            "model": self.model,
            "auth_mode": self.auth_mode,
            "api_key_present": bool(self.api_key),
            "project_id_present": bool(self.project_id),
        }

    def _build_client(self) -> genai.Client:
        if not self.enabled:
            raise ProviderUnavailableError(
                "Google Lyria integration is disabled (LYRIA_ENABLED=false). "
                "Enable LYRIA_ENABLED=true and configure valid Lyria credentials."
            )
        if self.model not in SUPPORTED_LYRIA_MODELS:
            raise ProviderError(
                f"Unsupported Lyria model '{self.model}'. Supported models: {', '.join(SUPPORTED_LYRIA_MODELS)}."
            )
        if self.auth_mode == "api_key":
            if not self.api_key:
                raise ProviderUnavailableError(
                    "LYRIA_API_KEY is not configured for LYRIA_AUTH_MODE=api_key."
                )
            return genai.Client(api_key=self.api_key)
        if self.auth_mode == "vertex_ai":
            if not self.project_id:
                raise ProviderUnavailableError(
                    "LYRIA_PROJECT_ID is required for LYRIA_AUTH_MODE=vertex_ai."
                )
            return genai.Client(vertexai=True, project=self.project_id, location=self.location)
        raise ProviderError(f"Unsupported LYRIA_AUTH_MODE: {self.auth_mode}")

    @staticmethod
    def _extract_audio_from_interaction(interaction: Any) -> tuple[bytes, str, dict[str, Any]]:
        """Extract raw audio bytes and MIME type from an Interactions API response."""
        outputs = getattr(interaction, "outputs", None) or []
        if isinstance(interaction, dict):
            outputs = interaction.get("outputs", [])

        for output in outputs:
            out_type = output.get("type") if isinstance(output, dict) else getattr(output, "type", "")
            mime_type = (
                output.get("mime_type") if isinstance(output, dict) else getattr(output, "mime_type", "")
            ) or ""
            data = output.get("data") if isinstance(output, dict) else getattr(output, "data", None)

            if data and (out_type == "audio" or mime_type.startswith("audio/")):
                if isinstance(data, str):
                    try:
                        raw_bytes = base64.b64decode(data, validate=True)
                    except Exception as exc:
                        raise ProviderError(f"Failed to base64-decode Lyria audio payload: {exc}") from exc
                elif isinstance(data, (bytes, bytearray)):
                    raw_bytes = bytes(data)
                else:
                    raise ProviderError("Unsupported audio payload type in Lyria response.")

                normalized_mime = mime_type.split(";")[0].strip().lower() or "audio/wav"
                if normalized_mime not in ALLOWED_AUDIO_MIMES:
                    raise ProviderError(f"Unsupported MIME type returned by Lyria: {normalized_mime}")

                if not raw_bytes:
                    raise ProviderError("Lyria returned an empty audio payload.")

                return raw_bytes, normalized_mime, {"output_type": out_type, "mime_type": normalized_mime}

        raise ProviderError("Lyria interaction completed but no audio output was returned.")

    def generate_music(self, spec: dict[str, Any]) -> dict[str, Any]:
        """
        Submit a stateless music generation request via Gemini Interactions API (store=False).

        spec expects:
          - prompt (str): Complete English prompt + embedded original lyrics
          - destination_dir (str | Path): Directory to write original.<ext>
          - model (optional str)
        """
        prompt = (spec.get("prompt") or "").strip()
        if not prompt:
            raise ProviderError("Music generation prompt cannot be empty.")

        destination_dir = spec.get("destination_dir")
        if not destination_dir:
            raise ProviderError("destination_dir is required to store generated audio.")

        model = spec.get("model") or self.model
        client = self._build_client()
        last_error: Exception | None = None

        try:
            for attempt in range(self.max_retries + 1):
                try:
                    interaction = client.interactions.create(
                        model=model,
                        input=prompt,
                        response_modalities=["AUDIO"],
                        store=False,
                        timeout=self.timeout,
                    )
                    interaction_id = (
                        interaction.get("id") if isinstance(interaction, dict) else getattr(interaction, "id", "")
                    ) or ""
                    status = (
                        interaction.get("status")
                        if isinstance(interaction, dict)
                        else getattr(interaction, "status", "completed")
                    ) or "completed"

                    if str(status).lower() in ("failed", "blocked", "safety_blocked"):
                        raise ProviderError(f"Lyria interaction ended with status: {status}")

                    audio_bytes, mime_type, meta = self._extract_audio_from_interaction(interaction)
                    ext = MIME_EXTENSION_MAP.get(mime_type) or mimetypes.guess_extension(mime_type) or ".wav"
                    dest_dir = Path(destination_dir)
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    output_path = dest_dir / f"original{ext}"
                    if output_path.exists():
                        raise ProviderError(
                            f"Refusing to overwrite existing audio artifact: {output_path}"
                        )
                    output_path.write_bytes(audio_bytes)

                    return {
                        "status": "completed",
                        "request_id": interaction_id,
                        "model": model,
                        "mime_type": mime_type,
                        "file_path": str(output_path),
                        "file_size_bytes": len(audio_bytes),
                        "metadata": {
                            **meta,
                            "interaction_status": status,
                            "attempt": attempt + 1,
                        },
                    }
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    msg = redact_sensitive_text(str(exc))
                    if code == 429 or "quota" in msg.lower():
                        raise ProviderQuotaError(f"Lyria quota exhausted: {msg}") from exc
                    if code in (401, 403):
                        raise ProviderError(f"Lyria authentication/permission error ({code}): {msg}") from exc
                    if "safety" in msg.lower() or "blocked" in msg.lower():
                        raise ProviderError(f"Lyria safety block: {msg}") from exc

                    last_error = exc
                    is_retryable = code in (500, 502, 503, 504) or isinstance(
                        exc, (TimeoutError, ConnectionError)
                    )
                    if is_retryable and attempt < self.max_retries:
                        delay = 2 ** attempt
                        logger.warning("Lyria transient error (attempt %s), retrying in %ss: %s", attempt + 1, delay, msg)
                        time.sleep(delay)
                        continue
                    if isinstance(exc, (ProviderError, ProviderQuotaError, ProviderUnavailableError)):
                        raise
                    raise ProviderError(f"Lyria generation failed: {msg}") from exc
        finally:
            try:
                client.close()
            except Exception:
                pass

        raise ProviderError(f"Lyria generation failed after retries: {redact_sensitive_text(str(last_error))}")

    def get_generation_status(self, job_id: str) -> dict[str, Any]:
        """Interactions API with store=False is stateless; report job_id status check."""
        return {
            "job_id": job_id,
            "status": "stateless_completed",
            "note": "Lyria Interactions API uses store=False stateless execution.",
        }

    def download_audio(self, job_id: str, destination_path: str) -> str:
        """Audio bytes are decoded directly from the stateless interaction response."""
        path = Path(destination_path)
        if not path.exists():
            raise ProviderError(f"Audio file not found at {destination_path} for job {job_id}.")
        return str(path)

    def validate_output(self, file_path: str) -> dict[str, Any]:
        path = Path(file_path)
        exists = path.exists() and path.is_file()
        size = path.stat().st_size if exists else 0
        return {
            "exists": exists,
            "file_size_bytes": size,
            "valid": exists and size > 0,
        }
