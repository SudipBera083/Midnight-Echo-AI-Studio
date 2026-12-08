from .base import LLMProvider
from .gemini_provider import GeminiProvider
from .ollama_provider import OllamaProvider


def get_llm_provider(provider_name: str, model: str | None = None) -> LLMProvider:
    """Resolve an LLM provider by name."""
    normalized = (provider_name or "").strip().lower()
    if normalized == "ollama":
        return OllamaProvider(model=model)
    if normalized == "gemini":
        return GeminiProvider(model=model)
    raise ValueError(f"Unsupported LLM provider: {provider_name}")
