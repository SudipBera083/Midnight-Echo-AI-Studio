import json
import logging
import re
import time
from typing import Any
import requests
from django.conf import settings

from .base import (
    LLMProvider,
    ProviderError,
    ProviderResponse,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)


class OllamaProvider(LLMProvider):
    """Local Ollama HTTP client for Qwen3 lyrics generation and criticism."""

    name = "ollama"

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.timeout_seconds = timeout_seconds or settings.OLLAMA_TIMEOUT_SECONDS
        self.max_retries = getattr(settings, "OLLAMA_MAX_RETRIES", 1) if max_retries is None else max_retries

    def check_health(self) -> dict[str, Any]:
        """Query Ollama /api/tags to verify daemon connectivity and available models."""
        url = f"{self.base_url}/api/tags"
        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()
            payload = response.json()
            models = [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
            model_available = any(
                m == self.model or m.startswith(f"{self.model}:") for m in models
            )
            return {
                "status": "online",
                "provider": self.name,
                "base_url": self.base_url,
                "configured_model": self.model,
                "model_available": model_available,
                "available_models": models,
            }
        except requests.RequestException as exc:
            logger.warning("Ollama health check failed at %s: %s", self.base_url, exc)
            return {
                "status": "offline",
                "provider": self.name,
                "base_url": self.base_url,
                "configured_model": self.model,
                "model_available": False,
                "available_models": [],
                "error": str(exc),
            }

    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> ProviderResponse:
        """Generate text via Ollama /api/generate."""
        url = f"{self.base_url}/api/generate"
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        if system_instruction:
            payload["system"] = system_instruction

        from .registry import record_provider_usage

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = requests.post(url, json=payload, timeout=self.timeout_seconds)
                if response.status_code == 404:
                    raise ProviderError(
                        f"Ollama model '{self.model}' not found. Pull it with: ollama pull {self.model}",
                        code="model_not_found",
                        provider=self.name,
                        http_status=404,
                    )
                response.raise_for_status()
                data = response.json()
                text = (data.get("response") or "").strip()
                if not text:
                    raise ProviderError(
                        "Ollama returned an empty response.",
                        code="empty_response",
                        provider=self.name,
                    )
                tokens_used = data.get("eval_count")
                record_provider_usage(
                    self.name,
                    tokens_used=tokens_used or 0,
                    requests_count=1,
                    estimated_cost_usd=0.0,
                )
                return ProviderResponse(
                    text=text,
                    model=data.get("model", self.model),
                    provider=self.name,
                    raw={"done": data.get("done"), "eval_count": tokens_used},
                    tokens_used=tokens_used,
                )
            except requests.ConnectionError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                raise ProviderUnavailableError(
                    f"Cannot reach local Ollama server at {self.base_url}.",
                    code="connection_error",
                    provider=self.name,
                ) from exc
            except requests.Timeout as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                raise ProviderTimeoutError(
                    f"Ollama request timed out after {self.timeout_seconds}s.",
                    provider=self.name,
                ) from exc
            except requests.RequestException as exc:
                raise ProviderError(f"Ollama HTTP error: {exc}", provider=self.name) from exc

        raise ProviderUnavailableError(
            f"Ollama failed after retries: {last_error}",
            provider=self.name,
        )

    def generate_json(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.3,
        max_tokens: int = 2048,
        max_retries: int = 2,
    ) -> Any:
        """Generate and parse a JSON payload from Ollama with fence stripping and retries."""
        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            response = self.generate(
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", response.text.strip(), flags=re.MULTILINE)
            # Extract first JSON object/array if model added surrounding prose
            match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
            candidate = match.group(1) if match else cleaned
            try:
                return json.loads(candidate)
            except json.JSONDecodeError as exc:
                last_error = exc
                logger.warning("Ollama JSON parse failed on attempt %s: %s", attempt + 1, exc)
        raise ProviderError(f"Ollama returned invalid JSON after {max_retries + 1} attempts: {last_error}")
