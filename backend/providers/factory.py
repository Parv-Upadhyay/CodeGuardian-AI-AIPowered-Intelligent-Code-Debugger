"""CodeGuardian AI - explicit AI provider selection and labeling."""
import logging
import socket
import time
from typing import Any, Dict, Optional, Tuple

import httpx

from backend.core.config import settings
from backend.providers.anthropic_provider import AnthropicProvider
from backend.providers.base import AIProvider
from backend.providers.gemini_provider import GeminiAIProvider
from backend.providers.local_finetuned_provider import LocalFineTunedProvider
from backend.providers.mock_provider import MockAIProvider
from backend.providers.openai_provider import OpenAICompatibleProvider

logger = logging.getLogger("codeguardian.factory")

# Cached connectivity state: (is_online: bool, checked_at_monotonic: float)
_connectivity_cache: Optional[Tuple[bool, float]] = None


def reset_connectivity_cache() -> None:
    """Clear the cached connectivity probe (useful in tests or manual refresh)."""
    global _connectivity_cache
    _connectivity_cache = None


def _probe_gemini_connectivity(timeout_sec: Optional[float] = None) -> bool:
    """Fast TCP check (~1.5s max) to generativelanguage.googleapis.com:443 without API quota."""
    timeout = timeout_sec if timeout_sec is not None else settings.CONNECTIVITY_TIMEOUT_SECONDS
    try:
        with socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=timeout):
            return True
    except OSError as e:
        logger.info("Gemini connectivity probe failed (%s).", type(e).__name__)
        return False


def is_gemini_reachable(force_refresh: bool = False) -> bool:
    """Check Gemini reachability with a short TTL cache so rapid typing stays instant."""
    global _connectivity_cache
    now = time.monotonic()
    ttl = settings.CONNECTIVITY_CACHE_TTL_SECONDS

    if not force_refresh and _connectivity_cache is not None:
        cached_online, checked_at = _connectivity_cache
        if (now - checked_at) < ttl:
            return cached_online

    online = _probe_gemini_connectivity()
    _connectivity_cache = (online, now)
    return online


def _mark_offline_in_cache() -> None:
    """Immediately mark connectivity offline after a live network failure."""
    global _connectivity_cache
    _connectivity_cache = (False, time.monotonic())


class AutoGeminiProvider(AIProvider):
    """Legacy auto selection wrapper that never changes providers silently."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self._gemini = GeminiAIProvider(api_key=api_key, model=model)
        self.last_provider_used: str = "gemini"

    @staticmethod
    def _is_network_error(exc: Exception) -> bool:
        cause = getattr(exc, "__cause__", None)
        network_types = (httpx.TimeoutException, httpx.NetworkError, httpx.ConnectError, OSError)
        if isinstance(exc, network_types) or isinstance(cause, network_types):
            return True
        msg = str(exc).lower()
        return any(tok in msg for tok in ("connection error", "timed out", "timeout", "name resolution", "getaddrinfo"))

    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        return await self._gemini.generate_completion(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            response_schema=response_schema,
        )


def get_provider_label(provider: AIProvider) -> str:
    """Return canonical active provider identifier ('gemini', 'mock', 'local_finetuned', etc.)."""
    if isinstance(provider, AutoGeminiProvider):
        return provider.last_provider_used
    if isinstance(provider, GeminiAIProvider):
        return "gemini"
    if isinstance(provider, MockAIProvider):
        return "mock"
    if isinstance(provider, LocalFineTunedProvider):
        return "local_finetuned"
    if isinstance(provider, AnthropicProvider):
        return "anthropic"
    if isinstance(provider, OpenAICompatibleProvider):
        return provider.provider_name
    return type(provider).__name__.lower()


def get_provider_model(provider: AIProvider) -> Optional[str]:
    """Return the model used by the latest successful request, if known."""
    if isinstance(provider, AutoGeminiProvider):
        return provider._gemini.model_used or provider._gemini.model
    if isinstance(provider, GeminiAIProvider):
        return provider.model_used or provider.model
    if isinstance(provider, OpenAICompatibleProvider):
        return provider.model_used or provider.model
    if isinstance(provider, AnthropicProvider):
        return provider.model
    if isinstance(provider, LocalFineTunedProvider):
        return str(provider.model_path)
    if isinstance(provider, MockAIProvider):
        return "heuristic"
    return None


def get_ai_provider() -> AIProvider:
    provider_name = settings.AI_PROVIDER.lower().strip()

    if provider_name in ("", "unconfigured"):
        raise ValueError(
            "No AI provider is selected. Set CODEGUARDIAN_AI_PROVIDER to gemini, ollama, another supported provider, or mock explicitly."
        )

    if provider_name == "auto":
        if not settings.GEMINI_API_KEY or not settings.GEMINI_API_KEY.strip():
            raise ValueError("Gemini provider selected by 'auto' but GEMINI_API_KEY is not configured.")
        logger.info("AI provider 'auto': Gemini selected; provider failures will be reported without switching providers.")
        return AutoGeminiProvider()

    if provider_name in ("local", "local_finetuned", "finetuned", "peft", "gguf"):
        logger.info("AI provider selected: 'local_finetuned'.")
        return LocalFineTunedProvider()
    elif provider_name == "gemini":
        if not settings.GEMINI_API_KEY:
            raise ValueError(
                "Configuration Error: CODEGUARDIAN_AI_PROVIDER is set to 'gemini', but GEMINI_API_KEY is not configured. "
                "Set GEMINI_API_KEY in your .env or set CODEGUARDIAN_AI_PROVIDER=mock (or auto) for offline evaluation mode."
            )
        logger.info("AI provider selected: 'gemini'.")
        return GeminiAIProvider()
    elif provider_name in ("openai",):
        if not settings.OPENAI_API_KEY:
            raise ValueError(
                "Configuration Error: CODEGUARDIAN_AI_PROVIDER is set to 'openai', but OPENAI_API_KEY is not configured. "
                "Set OPENAI_API_KEY in your .env or set CODEGUARDIAN_AI_PROVIDER=mock for offline evaluation mode."
            )
        logger.info("AI provider selected: 'openai'.")
        return OpenAICompatibleProvider(
            api_key=settings.OPENAI_API_KEY,
            base_url=settings.OPENAI_BASE_URL,
            model=settings.OPENAI_MODEL,
        )
    elif provider_name in ("anthropic", "claude"):
        if not settings.ANTHROPIC_API_KEY:
            raise ValueError(
                "Configuration Error: CODEGUARDIAN_AI_PROVIDER is set to 'anthropic', but ANTHROPIC_API_KEY is not configured. "
                "Set ANTHROPIC_API_KEY in your .env or set CODEGUARDIAN_AI_PROVIDER=mock for offline evaluation mode."
            )
        logger.info("AI provider selected: 'anthropic'.")
        return AnthropicProvider()
    elif provider_name == "ollama":
        logger.info("AI provider selected: 'ollama' (%s).", settings.OLLAMA_MODEL)
        return OpenAICompatibleProvider(
            api_key="ollama",
            base_url=f"{settings.OLLAMA_BASE_URL.rstrip('/')}/v1",
            model=settings.OLLAMA_MODEL,
            provider_name="ollama",
        )
    elif provider_name == "groq":
        if not settings.OPENAI_API_KEY:
            raise ValueError(
                "Configuration Error: CODEGUARDIAN_AI_PROVIDER is set to 'groq', but OPENAI_API_KEY (Groq API key) is missing."
            )
        logger.info("AI provider selected: 'groq'.")
        return OpenAICompatibleProvider(
            api_key=settings.OPENAI_API_KEY,
            base_url="https://api.groq.com/openai/v1",
            model="llama-3.3-70b-versatile",
            provider_name="groq",
        )
    elif provider_name in ("mock", "offline", "heuristic"):
        logger.info("AI provider selected: 'mock'.")
        return MockAIProvider()

    raise ValueError(
        f"Unknown AI Provider '{provider_name}'. Supported providers: "
        "'auto', 'local', 'local_finetuned', 'gemini', 'openai', 'anthropic', 'ollama', 'groq', 'mock'."
    )
