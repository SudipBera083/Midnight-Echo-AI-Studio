from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """Base exception for AI provider failures."""


class ProviderQuotaError(ProviderError):
    """Raised when a free-tier quota or rate limit is exhausted."""


class ProviderUnavailableError(ProviderError):
    """Raised when a provider endpoint or dependency is unreachable."""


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
