from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any


class ProviderError(Exception):
    """Base exception for AI provider failures with structured metadata."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_error",
        provider: str = "",
        retryable: bool = False,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.provider = provider
        self.retryable = retryable
        self.http_status = http_status

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_type": self.__class__.__name__,
            "code": self.code,
            "provider": self.provider,
            "retryable": self.retryable,
            "http_status": self.http_status,
            "message": self.message,
        }


class ProviderQuotaError(ProviderError):
    """Raised when a free-tier quota or rate limit is exhausted."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "rate_limit_or_quota_exhausted",
        provider: str = "",
        retryable: bool = False,
        http_status: int | None = 429,
    ) -> None:
        super().__init__(
            message,
            code=code,
            provider=provider,
            retryable=retryable,
            http_status=http_status,
        )


class ProviderUnavailableError(ProviderError):
    """Raised when a provider endpoint, credential, or dependency is unavailable."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "provider_unavailable",
        provider: str = "",
        retryable: bool = True,
        http_status: int | None = 503,
    ) -> None:
        super().__init__(
            message,
            code=code,
            provider=provider,
            retryable=retryable,
            http_status=http_status,
        )


class ProviderTimeoutError(ProviderUnavailableError):
    """Raised when a provider request exceeds its configured timeout."""

    def __init__(self, message: str, *, provider: str = "") -> None:
        super().__init__(
            message,
            code="provider_timeout",
            provider=provider,
            retryable=True,
            http_status=504,
        )


@dataclass(frozen=True)
class ProviderCapability:
    """Declarative capability and cost metadata for an AI or media provider."""

    provider_id: str
    display_name: str
    category: str  # llm | music | video | image | media_tool
    execution_mode: str  # local | free_tier | paid
    is_local: bool
    is_free_tier: bool
    requires_billing: bool
    env_vars: tuple[str, ...]
    enable_flag: str | None = None
    default_model: str = ""
    supports_timeout: bool = True
    supports_retries: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProviderResponse:
    text: str
    model: str
    provider: str
    raw: dict[str, Any] = field(default_factory=dict)
    tokens_used: int | None = None


class LLMProvider(ABC):
    """Provider-independent interface for text/reasoning models."""

    name: str

    @abstractmethod
    def check_health(self) -> dict[str, Any]:
        """Verify provider reachability and readiness."""

    @abstractmethod
    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.7,
        max_tokens: int = 2048,
    ) -> ProviderResponse:
        """Generate text from a prompt."""


class MusicProvider(ABC):
    """Provider abstraction for music generation backends."""

    name: str

    @abstractmethod
    def generate_music(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Submit a music generation request."""

    @abstractmethod
    def get_generation_status(self, job_id: str) -> dict[str, Any]:
        """Check status of an asynchronous music generation job."""

    @abstractmethod
    def download_audio(self, job_id: str, destination_path: str) -> str:
        """Download generated audio to destination_path."""

    @abstractmethod
    def validate_output(self, file_path: str) -> dict[str, Any]:
        """Validate downloaded audio artifact."""


class ImageProvider(ABC):
    """Provider abstraction for thumbnail/image generation."""

    name: str

    @abstractmethod
    def generate_image(self, prompt: str, destination_path: str, aspect_ratio: str = "16:9") -> str:
        """Generate an image and save to destination_path."""


class VideoProvider(ABC):
    """Provider abstraction for video scene generation."""

    name: str

    @abstractmethod
    def generate_scene(self, scene_spec: dict[str, Any], destination_path: str) -> dict[str, Any]:
        """Generate a video scene clip."""
