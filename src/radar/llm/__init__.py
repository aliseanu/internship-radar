"""LLM providers. `create_provider` returns None when LLM_PROVIDER=none."""

from radar.llm.base import LLMError, LLMProvider, LLMRateLimitError, LLMStopError
from radar.llm.gemini import GeminiProvider
from radar.llm.ollama import OllamaProvider
from radar.settings import Settings

__all__ = [
    "GeminiProvider",
    "LLMError",
    "LLMProvider",
    "LLMRateLimitError",
    "LLMStopError",
    "MissingApiKeyError",
    "OllamaProvider",
    "create_provider",
]


class MissingApiKeyError(Exception):
    pass


def create_provider(settings: Settings) -> LLMProvider | None:
    common = {
        "timeout_seconds": settings.llm_timeout_seconds,
        "min_interval_seconds": settings.llm_min_interval_seconds,
    }
    if settings.llm_provider == "gemini":
        if not settings.gemini_api_key:
            raise MissingApiKeyError(
                "LLM_PROVIDER=gemini needs GEMINI_API_KEY in .env "
                "(free key from Google AI Studio, no billing needed)."
            )
        return GeminiProvider(settings.gemini_api_key, settings.gemini_model, **common)
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.ollama_base_url, settings.ollama_model, **common)
    return None
