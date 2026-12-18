import json
import logging
import re
import time
from typing import Any
from django.conf import settings
from google import genai
from google.genai import types

from studio.security import redact_sensitive_text
from .base import (
    LLMProvider,
    ProviderError,
    ProviderQuotaError,
    ProviderResponse,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)


class GeminiProvider(LLMProvider):
    """Provider-independent adapter around Google Gemini API."""

    name = "gemini"

    def __init__(
        self,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.model = model or settings.GEMINI_MODEL
        self.timeout_seconds = timeout_seconds or getattr(settings, "GEMINI_TIMEOUT_SECONDS", 30)
        self.max_retries = getattr(settings, "GEMINI_MAX_RETRIES", 2) if max_retries is None else max_retries

    def check_health(self) -> dict[str, Any]:
        """Report Gemini configuration readiness without exposing secret keys."""
        configured = bool(settings.GEMINI_API_KEY)
        return {
            "status": "configured" if configured else "unconfigured",
            "provider": self.name,
            "configured_model": self.model,
            "api_key_present": configured,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
        }

    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> ProviderResponse:
        if not settings.GEMINI_API_KEY:
            raise ProviderUnavailableError(
                "GEMINI_API_KEY is not configured.",
                code="missing_credentials",
                provider=self.name,
                retryable=False,
            )

        from .registry import record_provider_usage

        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        last_error: Exception | None = None
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    response = client.models.generate_content(
                        model=self.model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction or None,
                            temperature=temperature,
                            max_output_tokens=max_tokens,
                            http_options=types.HttpOptions(timeout=self.timeout_seconds * 1000),
                        ),
                    )
                    if not response.text:
                        raise ProviderError(
                            "Gemini returned an empty response.",
                            code="empty_response",
                            provider=self.name,
                        )
                    usage_meta = getattr(response, "usage_metadata", None)
                    tokens_used = getattr(usage_meta, "total_token_count", None)
                    record_provider_usage(self.name, tokens_used=tokens_used or 0, requests_count=1)
                    return ProviderResponse(
                        text=response.text.strip(),
                        model=self.model,
                        provider=self.name,
                        tokens_used=tokens_used,
                    )
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    safe_msg = redact_sensitive_text(str(exc))
                    if code == 429 or "quota" in safe_msg.lower() or "rate limit" in safe_msg.lower():
                        raise ProviderQuotaError(
                            f"Gemini quota/rate limit reached: {safe_msg}",
                            provider=self.name,
                        ) from exc
                    if code in (401, 403):
                        raise ProviderError(
                            f"Gemini authentication/permission error ({code}): {safe_msg}",
                            code="authentication_error",
                            provider=self.name,
                            retryable=False,
                            http_status=code,
                        ) from exc

                    last_error = exc
                    is_timeout = isinstance(exc, TimeoutError) or "timeout" in safe_msg.lower()
                    is_retryable = code in (500, 502, 503, 504) or is_timeout or isinstance(exc, ConnectionError)
                    if is_retryable and attempt < self.max_retries:
                        delay = 2 ** attempt
                        logger.warning(
                            "Gemini transient error (attempt %s/%s), retrying in %ss: %s",
                            attempt + 1,
                            self.max_retries + 1,
                            delay,
                            safe_msg,
                        )
                        time.sleep(delay)
                        continue
                    if is_timeout:
                        raise ProviderTimeoutError(
                            f"Gemini request timed out after {self.timeout_seconds}s: {safe_msg}",
                            provider=self.name,
                        ) from exc
                    if code == 503:
                        raise ProviderUnavailableError(
                            f"Gemini model {self.model} temporarily unavailable.",
                            provider=self.name,
                        ) from exc
                    if isinstance(exc, (ProviderError, ProviderQuotaError, ProviderUnavailableError)):
                        raise
                    raise ProviderError(
                        f"Gemini API error: {safe_msg}",
                        provider=self.name,
                        http_status=code if isinstance(code, int) else None,
                    ) from exc
        finally:
            try:
                client.close()
            except Exception:
                pass

        raise ProviderError(
            f"Gemini API failed after retries: {redact_sensitive_text(str(last_error))}",
            provider=self.name,
        )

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
        raise ProviderError(
            f"Gemini returned invalid JSON after {max_retries + 1} attempts: {last_error}",
            code="invalid_json",
            provider=self.name,
        )
