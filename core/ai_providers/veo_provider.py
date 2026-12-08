import logging
from pathlib import Path
import time
from typing import Any
from django.conf import settings
from google import genai
from google.genai import types

from studio.security import redact_sensitive_text
from .base import (
    ProviderError,
    ProviderQuotaError,
    ProviderUnavailableError,
    VideoProvider,
)

logger = logging.getLogger(__name__)

SUPPORTED_VEO_MODELS = (
    "veo-3.1-fast-generate-001",
    "veo-3.1-generate-001",
    "veo-3.1-lite-generate-001",
)
ALLOWED_VIDEO_MIMES = {"video/mp4", "video/webm", "video/quicktime"}


class VeoVideoProvider(VideoProvider):
    """
    Google Veo Video Provider using the official google-genai SDK asynchronous
    `models.generate_videos` + `operations.get` polling mechanism.
    """

    name = "veo"

    def __init__(
        self,
        enabled: bool | None = None,
        model: str | None = None,
        auth_mode: str | None = None,
        api_key: str | None = None,
        project_id: str | None = None,
        location: str | None = None,
        timeout: int | None = None,
        poll_interval: int | None = None,
        max_retries: int | None = None,
        output_bucket: str | None = None,
    ) -> None:
        self.enabled = getattr(settings, "VEO_ENABLED", False) if enabled is None else enabled
        self.model = model or getattr(settings, "VEO_MODEL", "veo-3.1-fast-generate-001")
        self.auth_mode = (auth_mode or getattr(settings, "VEO_AUTH_MODE", "vertex_ai")).strip().lower()
        self.api_key = api_key if api_key is not None else getattr(settings, "VEO_API_KEY", "")
        self.project_id = project_id if project_id is not None else getattr(settings, "VEO_PROJECT_ID", "")
        self.location = location or getattr(settings, "VEO_LOCATION", "global")
        self.timeout = timeout or getattr(settings, "VEO_TIMEOUT", 300)
        self.poll_interval = poll_interval or getattr(settings, "VEO_POLL_INTERVAL", 5)
        self.max_retries = getattr(settings, "VEO_MAX_RETRIES", 2) if max_retries is None else max_retries
        self.output_bucket = output_bucket if output_bucket is not None else getattr(settings, "VEO_OUTPUT_BUCKET", "")

    def check_health(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "status": "disabled",
                "provider": self.name,
                "model": self.model,
                "auth_mode": self.auth_mode,
                "message": "Set VEO_ENABLED=true and configure Veo credentials to enable.",
            }
        has_auth = bool(self.project_id) if self.auth_mode == "vertex_ai" else bool(self.api_key)
        return {
            "status": "configured" if has_auth else "unconfigured",
            "provider": self.name,
            "model": self.model,
            "auth_mode": self.auth_mode,
            "project_id_present": bool(self.project_id),
            "api_key_present": bool(self.api_key),
        }

    def _build_client(self) -> genai.Client:
        if not self.enabled:
            raise ProviderUnavailableError(
                "Google Veo integration is disabled (VEO_ENABLED=false). "
                "Enable VEO_ENABLED=true and configure Vertex AI or API key credentials."
            )
        if self.model not in SUPPORTED_VEO_MODELS:
            raise ProviderError(
                f"Unsupported Veo model '{self.model}'. Supported: {', '.join(SUPPORTED_VEO_MODELS)}."
            )
        if self.auth_mode == "vertex_ai":
            if not self.project_id:
                raise ProviderUnavailableError("VEO_PROJECT_ID is required for VEO_AUTH_MODE=vertex_ai.")
            return genai.Client(vertexai=True, project=self.project_id, location=self.location)
        if self.auth_mode == "api_key":
            if not self.api_key:
                raise ProviderUnavailableError("VEO_API_KEY is required for VEO_AUTH_MODE=api_key.")
            return genai.Client(api_key=self.api_key)
        raise ProviderError(f"Unsupported VEO_AUTH_MODE: {self.auth_mode}")

    def generate_scene(self, scene_spec: dict[str, Any], destination_path: str) -> dict[str, Any]:
        """
        Generate a single scene video clip asynchronously via Veo and save to destination_path.
        """
        prompt = (scene_spec.get("prompt") or "").strip()
        if not prompt:
            raise ProviderError("Veo scene prompt cannot be empty.")

        dest = Path(destination_path)
        if dest.exists():
            raise ProviderError(f"Refusing to overwrite existing scene video: {dest}")

        model = scene_spec.get("model") or self.model
        aspect_ratio = scene_spec.get("aspect_ratio", "16:9")
        duration_seconds = int(scene_spec.get("duration_seconds", 8))
        # Clamp to Veo supported discrete durations (4, 6, 8)
        if duration_seconds <= 4:
            duration_seconds = 4
        elif duration_seconds <= 6:
            duration_seconds = 6
        else:
            duration_seconds = 8

        ref_image_path = scene_spec.get("reference_image_path")
        image_arg = None
        if ref_image_path and Path(ref_image_path).exists():
            image_arg = types.Image(
                image_bytes=Path(ref_image_path).read_bytes(),
                mime_type="image/png",
            )

        config_kwargs: dict[str, Any] = {
            "aspect_ratio": aspect_ratio,
            "duration_seconds": duration_seconds,
            "number_of_videos": 1,
        }
        if self.output_bucket:
            config_kwargs["output_gcs_uri"] = self.output_bucket

        client = self._build_client()
        last_error: Exception | None = None

        try:
            for attempt in range(self.max_retries + 1):
                try:
                    op = client.models.generate_videos(
                        model=model,
                        prompt=prompt,
                        image=image_arg,
                        config=types.GenerateVideosConfig(**config_kwargs),
                    )
                    op_name = getattr(op, "name", "") or ""
                    deadline = time.monotonic() + self.timeout
                    while not getattr(op, "done", False):
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Veo operation {op_name} timed out after {self.timeout}s.")
                        time.sleep(self.poll_interval)
                        op = client.operations.get(op)

                    if getattr(op, "error", None):
                        raise ProviderError(f"Veo operation failed: {redact_sensitive_text(str(op.error))}")

                    response = getattr(op, "response", None)
                    generated_videos = getattr(response, "generated_videos", None) or []
                    if not generated_videos:
                        raise ProviderError("Veo operation completed with no generated_videos.")

                    vid_obj = getattr(generated_videos[0], "video", None)
                    if not vid_obj:
                        raise ProviderError("Veo response missing video object.")

                    mime_type = (getattr(vid_obj, "mime_type", None) or "video/mp4").split(";")[0].strip().lower()
                    if mime_type not in ALLOWED_VIDEO_MIMES:
                        raise ProviderError(f"Unsupported Veo video MIME type: {mime_type}")

                    video_bytes = getattr(vid_obj, "video_bytes", None)
                    if not video_bytes:
                        # Try SDK files.download if URI/file reference is returned
                        try:
                            video_bytes = client.files.download(file=vid_obj)
                        except Exception as dl_exc:
                            gcs_uri = getattr(vid_obj, "uri", "")
                            raise ProviderError(
                                f"Veo video bytes unavailable locally (uri={gcs_uri}): {dl_exc}"
                            ) from dl_exc

                    if not video_bytes:
                        raise ProviderError("Veo returned empty video bytes.")

                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(bytes(video_bytes))

                    return {
                        "status": "completed",
                        "request_id": op_name,
                        "model": model,
                        "mime_type": mime_type,
                        "file_path": str(dest),
                        "file_size_bytes": len(video_bytes),
                        "duration_seconds": duration_seconds,
                        "aspect_ratio": aspect_ratio,
                        "attempt": attempt + 1,
                    }
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    msg = redact_sensitive_text(str(exc))
                    if code == 429 or "quota" in msg.lower():
                        raise ProviderQuotaError(f"Veo quota exhausted: {msg}") from exc
                    if code in (401, 403):
                        raise ProviderError(f"Veo authentication/permission error ({code}): {msg}") from exc
                    if "safety" in msg.lower() or "blocked" in msg.lower():
                        raise ProviderError(f"Veo safety block: {msg}") from exc

                    last_error = exc
                    is_retryable = code in (500, 502, 503, 504) or isinstance(
                        exc, (TimeoutError, ConnectionError)
                    )
                    if is_retryable and attempt < self.max_retries:
                        time.sleep(2 ** attempt)
                        continue
                    if isinstance(exc, (ProviderError, ProviderQuotaError, ProviderUnavailableError)):
                        raise
                    raise ProviderError(f"Veo generation failed: {msg}") from exc
        finally:
            try:
                client.close()
            except Exception:
                pass

        raise ProviderError(f"Veo generation failed after retries: {redact_sensitive_text(str(last_error))}")
