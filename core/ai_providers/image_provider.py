from pathlib import Path
from typing import Any
from django.conf import settings
from google import genai
from google.genai import types

from studio.security import redact_sensitive_text
from .base import ImageProvider, ProviderError, ProviderQuotaError, ProviderUnavailableError


class GeminiImageProvider(ImageProvider):
    """Reference-image provider using Google Imagen via google-genai."""

    name = "gemini_image"

    def __init__(
        self,
        enabled: bool | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.enabled = getattr(settings, "IMAGE_GEN_ENABLED", False) if enabled is None else enabled
        self.model = model or getattr(settings, "IMAGE_GEN_MODEL", "imagen-3.0-generate-002")
        self.api_key = api_key if api_key is not None else getattr(settings, "GEMINI_API_KEY", "")

    def check_health(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "status": "disabled",
                "provider": self.name,
                "model": self.model,
                "message": "Set IMAGE_GEN_ENABLED=true to enable reference image generation.",
            }
        return {
            "status": "configured" if self.api_key else "unconfigured",
            "provider": self.name,
            "model": self.model,
            "api_key_present": bool(self.api_key),
        }

    def generate_image(self, prompt: str, destination_path: str, aspect_ratio: str = "16:9") -> str:
        if not self.enabled:
            raise ProviderUnavailableError("Image generation is disabled (IMAGE_GEN_ENABLED=false).")
        if not self.api_key:
            raise ProviderUnavailableError("GEMINI_API_KEY is required for reference image generation.")

        dest = Path(destination_path)
        if dest.exists():
            raise ProviderError(f"Refusing to overwrite existing reference image: {dest}")

        client = genai.Client(api_key=self.api_key)
        try:
            response = client.models.generate_images(
                model=self.model,
                prompt=prompt,
                config=types.GenerateImagesConfig(
                    number_of_images=1,
                    aspect_ratio=aspect_ratio,
                ),
            )
            images = getattr(response, "generated_images", None) or []
            if not images:
                raise ProviderError("Image generation returned no images.")
            img_bytes = getattr(images[0].image, "image_bytes", None)
            if not img_bytes:
                raise ProviderError("Image generation returned empty bytes.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(bytes(img_bytes))
            return str(dest)
        except Exception as exc:
            code = getattr(exc, "code", None)
            msg = redact_sensitive_text(str(exc))
            if code == 429:
                raise ProviderQuotaError(f"Image generation quota exhausted: {msg}") from exc
            if isinstance(exc, (ProviderError, ProviderQuotaError, ProviderUnavailableError)):
                raise
            raise ProviderError(f"Image generation failed: {msg}") from exc
        finally:
            try:
                client.close()
            except Exception:
                pass
