import json
import logging
import re
from typing import Any
from django.conf import settings
from google import genai
from google.genai import types

from .base import (
    LLMProvider,
    ProviderError,
    ProviderQuotaError,
    ProviderResponse,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)


class GeminiProvider(LLMProvider):
    """Provider-independent adapter around Google Gemini API."""

    name = "gemini"

    def __init__(self, model: str | None = None) -> None:
        self.model = model or settings.GEMINI_MODEL

    def check_health(self) -> dict[str, Any]:
        """Report Gemini configuration readiness without exposing secret keys."""
        configured = bool(settings.GEMINI_API_KEY)
        return {
            "status": "configured" if configured else "unconfigured",
            "provider": self.name,
            "configured_model": self.model,
            "api_key_present": configured,
        }

    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> ProviderResponse:
        if not settings.GEMINI_API_KEY:
            raise ProviderUnavailableError("GEMINI_API_KEY is not configured.")

        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        try:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction or None,
                    temperature=temperature,
                    max_output_tokens=max_tokens,
                ),
            )
            if not response.text:
                raise ProviderError("Gemini returned an empty response.")
            return ProviderResponse(
                text=response.text.strip(),
                model=self.model,
                provider=self.name,
            )
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code == 429:
                raise ProviderQuotaError(f"Gemini quota/rate limit reached: {exc}") from exc
            if code == 503:
                raise ProviderUnavailableError(f"Gemini model {self.model} temporarily unavailable.") from exc
            raise ProviderError(f"Gemini API error: {exc}") from exc
        finally:
            client.close()

    def generate_json(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        max_retries: int = 2,
    ) -> Any:
        """Generate and parse a JSON payload from Gemini with fence stripping and retries."""
        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            response = self.generate(
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", response.text.strip(), flags=re.MULTILINE)
            try:
                return json.loads(cleaned)
            except json.JSONDecodeError as exc:
                last_error = exc
                logger.warning("Gemini JSON parse failed on attempt %s: %s", attempt + 1, exc)
        raise ProviderError(f"Gemini returned invalid JSON after {max_retries + 1} attempts: {last_error}")
