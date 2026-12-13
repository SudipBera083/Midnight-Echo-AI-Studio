from decimal import Decimal
import logging
from typing import Any
from django.conf import settings
from django.db.models import F

from .base import LLMProvider, ProviderCapability, ProviderUnavailableError
from .gemini_provider import GeminiProvider
from .image_provider import GeminiImageProvider
from .lyria_provider import LyriaMusicProvider
from .ollama_provider import OllamaProvider
from .veo_provider import VeoVideoProvider

logger = logging.getLogger(__name__)


PROVIDER_CAPABILITIES: dict[str, ProviderCapability] = {
    "ollama": ProviderCapability(
        provider_id="ollama",
        display_name="Ollama (Local LLM)",
        category="llm",
        execution_mode="local",
        is_local=True,
        is_free_tier=True,
        requires_billing=False,
        env_vars=("OLLAMA_BASE_URL", "OLLAMA_MODEL", "OLLAMA_TIMEOUT_SECONDS"),
        default_model=getattr(settings, "OLLAMA_MODEL", "qwen3:8b"),
    ),
    "gemini": ProviderCapability(
        provider_id="gemini",
        display_name="Google Gemini LLM",
        category="llm",
        execution_mode="free_tier",
        is_local=False,
        is_free_tier=True,
        requires_billing=False,
        env_vars=("GEMINI_API_KEY", "GEMINI_MODEL"),
        default_model=getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash"),
    ),
    "lyria": ProviderCapability(
        provider_id="lyria",
        display_name="Google Lyria Music",
        category="music",
        execution_mode="paid",
        is_local=False,
        is_free_tier=False,
        requires_billing=True,
        env_vars=("LYRIA_ENABLED", "LYRIA_API_KEY", "LYRIA_PROJECT_ID", "LYRIA_MODEL"),
        enable_flag="LYRIA_ENABLED",
        default_model=getattr(settings, "LYRIA_MODEL", "lyria-3-pro-preview"),
    ),
    "veo": ProviderCapability(
        provider_id="veo",
        display_name="Google Veo Video",
        category="video",
        execution_mode="paid",
        is_local=False,
        is_free_tier=False,
        requires_billing=True,
        env_vars=("VEO_ENABLED", "VEO_API_KEY", "VEO_PROJECT_ID", "VEO_MODEL"),
        enable_flag="VEO_ENABLED",
        default_model=getattr(settings, "VEO_MODEL", "veo-3.1-fast-generate-001"),
    ),
    "gemini_image": ProviderCapability(
        provider_id="gemini_image",
        display_name="Google Imagen (Reference Images)",
        category="image",
        execution_mode="paid",
        is_local=False,
        is_free_tier=False,
        requires_billing=True,
        env_vars=("IMAGE_GEN_ENABLED", "GEMINI_API_KEY", "IMAGE_GEN_MODEL"),
        enable_flag="IMAGE_GEN_ENABLED",
        default_model=getattr(settings, "IMAGE_GEN_MODEL", "imagen-3.0-generate-002"),
    ),
}


def get_llm_provider(provider_name: str, model: str | None = None) -> LLMProvider:
    """Resolve an LLM provider by name."""
    normalized = (provider_name or "").strip().lower()
    if normalized == "ollama":
        return OllamaProvider(model=model)
    if normalized == "gemini":
        return GeminiProvider(model=model)
    raise ValueError(f"Unsupported LLM provider: {provider_name}")


def get_provider_instance(provider_id: str, model: str | None = None) -> Any:
    """Instantiate any registered AI provider by provider_id."""
    normalized = (provider_id or "").strip().lower()
    if normalized == "ollama":
        return OllamaProvider(model=model)
    if normalized == "gemini":
        return GeminiProvider(model=model)
    if normalized == "lyria":
        return LyriaMusicProvider(model=model)
    if normalized == "veo":
        return VeoVideoProvider(model=model)
    if normalized == "gemini_image":
        return GeminiImageProvider(model=model)
    raise ValueError(f"Unsupported provider_id: {provider_id}")


def get_provider_capabilities(category: str | None = None) -> list[dict[str, Any]]:
    """Return capability metadata for all registered providers (optionally filtered by category)."""
    items = [
        cap.to_dict()
        for cap in PROVIDER_CAPABILITIES.values()
        if category is None or cap.category == category
    ]
    return items


def _is_provider_ready(provider_id: str) -> tuple[bool, dict[str, Any]]:
    """Check whether a provider is configured and reachable without consuming paid quota."""
    instance = get_provider_instance(provider_id)
    health = instance.check_health()
    status_val = str(health.get("status", "")).lower()
    if provider_id == "ollama":
        ready = status_val == "online" and bool(health.get("model_available", False))
    else:
        ready = status_val in ("configured", "online", "healthy")
    return ready, health


def select_provider(
    category: str,
    *,
    allow_paid: bool = False,
    preferred_provider: str | None = None,
) -> dict[str, Any]:
    """
    Zero-cost-first provider selection strategy.

    1. Never selects a paid provider unless allow_paid=True AND its enable flag + credentials are active.
    2. Never silently falls back from a free/local provider to a paid provider.
    3. Prefers local providers over free-tier cloud providers over paid providers.
    """
    candidates = [
        cap for cap in PROVIDER_CAPABILITIES.values() if cap.category == category
    ]
    if not candidates:
        raise ProviderUnavailableError(
            f"No providers registered for category '{category}'.",
            code="unknown_category",
        )

    if preferred_provider:
        preferred_norm = preferred_provider.strip().lower()
        candidates.sort(
            key=lambda c: (
                0 if c.provider_id == preferred_norm else 1,
                0 if c.is_local else (1 if c.is_free_tier else 2),
            )
        )
    else:
        candidates.sort(key=lambda c: (0 if c.is_local else (1 if c.is_free_tier else 2)))

    diagnostics: list[dict[str, Any]] = []
    for cap in candidates:
        if cap.requires_billing and not allow_paid:
            diagnostics.append(
                {
                    "provider_id": cap.provider_id,
                    "eligible": False,
                    "reason": "paid_provider_blocked_by_zero_cost_policy",
                }
            )
            continue

        ready, health = _is_provider_ready(cap.provider_id)
        diagnostics.append(
            {
                "provider_id": cap.provider_id,
                "eligible": ready,
                "status": health.get("status"),
            }
        )
        if ready:
            return {
                "provider_id": cap.provider_id,
                "capability": cap.to_dict(),
                "health": health,
                "zero_cost_only": not allow_paid,
                "diagnostics": diagnostics,
            }

    raise ProviderUnavailableError(
        f"No eligible ready provider available for category '{category}' "
        f"(allow_paid={allow_paid}). Diagnostics: {diagnostics}",
        code="no_ready_provider",
        retryable=False,
    )


def record_provider_usage(
    provider_id: str,
    *,
    tokens_used: int = 0,
    requests_count: int = 1,
    estimated_cost_usd: float = 0.0,
) -> None:
    """Safely record non-secret usage and estimated cost counters in ProviderConfiguration."""
    try:
        from studio.models import ProviderConfiguration

        cap = PROVIDER_CAPABILITIES.get(provider_id)
        if not cap:
            return
        cfg, _ = ProviderConfiguration.objects.get_or_create(
            name=provider_id,
            defaults={
                "provider_type": cap.category if cap.category in ("llm", "music", "video", "image", "youtube") else "llm",
                "is_enabled": not cap.requires_billing,
                "is_local": cap.is_local,
                "is_free_tier": cap.is_free_tier,
                "default_model": cap.default_model,
                "credential_env_var": cap.env_vars[0] if cap.env_vars else "",
            },
        )
        increment = max(1, int(requests_count)) if tokens_used <= 0 else int(tokens_used)
        ProviderConfiguration.objects.filter(pk=cfg.pk).update(
            usage_today=F("usage_today") + increment,
            estimated_cost_usd=F("estimated_cost_usd") + Decimal(str(round(estimated_cost_usd, 4))),
        )
    except Exception as exc:
        logger.debug("Skipping provider usage persistence for %s: %s", provider_id, exc)


def get_provider_readiness_summary() -> dict[str, Any]:
    """Build a secret-free readiness and zero-cost-first selection dashboard summary."""
    providers: list[dict[str, Any]] = []
    for pid, cap in PROVIDER_CAPABILITIES.items():
        ready, health = _is_provider_ready(pid)
        providers.append(
            {
                **cap.to_dict(),
                "ready": ready,
                "health": health,
            }
        )

    category_selection: dict[str, Any] = {}
    for category in ("llm", "music", "video", "image"):
        try:
            chosen = select_provider(category, allow_paid=False)
            category_selection[category] = {
                "selected_provider": chosen["provider_id"],
                "execution_mode": chosen["capability"]["execution_mode"],
                "ready": True,
            }
        except ProviderUnavailableError as exc:
            category_selection[category] = {
                "selected_provider": None,
                "ready": False,
                "reason": exc.message,
            }

    return {
        "zero_cost_first": True,
        "paid_execution_enabled_by_default": False,
        "provider_priority_order": [
            "local_providers",
            "gemini_manual_google_ai_pro_import",
            "configured_free_tier_api",
        ],
        "google_ai_pro_manual_workspace": {
            "enabled": True,
            "requires_gemini_api_key": False,
            "mode": "manual_prompt_and_import",
        },
        "providers": providers,
        "category_selection": category_selection,
    }
