"""LLM providers. `create_provider` returns None when LLM_PROVIDER=none."""

from typing import Literal

from radar.llm.base import LLMError, LLMProvider, LLMRateLimitError, LLMStopError
from radar.llm.gemini import GeminiProvider
from radar.llm.ollama import OllamaProvider
from radar.settings import Settings

Task = Literal["enrich", "mail"]

__all__ = [
    "CloudNotAllowedError",
    "GeminiProvider",
    "LLMError",
    "LLMProvider",
    "LLMRateLimitError",
    "LLMStopError",
    "MissingApiKeyError",
    "OllamaProvider",
    "Task",
    "create_provider",
]


class MissingApiKeyError(Exception):
    pass


class CloudNotAllowedError(Exception):
    """Private data would be sent to a cloud model without explicit permission."""


def create_provider(settings: Settings, task: Task = "enrich") -> LLMProvider | None:
    """Provider for one task: `enrich` (public postings) or `mail` (private mails)."""
    name = settings.llm_provider if task == "enrich" else settings.llm_provider_mail
    if task == "mail" and name == "gemini" and not settings.allow_mail_to_cloud:
        raise CloudNotAllowedError(
            "LLM_PROVIDER_MAIL=gemini would send private mails to Google. "
            "Use ollama, or set ALLOW_MAIL_TO_CLOUD=true if you really want that."
        )
    if name == "gemini":
        if not settings.gemini_api_key:
            raise MissingApiKeyError(
                "Gemini needs GEMINI_API_KEY in .env "
                "(free key from Google AI Studio, no billing needed)."
            )
        return GeminiProvider(
            settings.gemini_api_key,
            settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            min_interval_seconds=settings.llm_min_interval_seconds,
        )
    if name == "ollama":
        return OllamaProvider(
            settings.ollama_base_url,
            settings.ollama_model,
            num_ctx=settings.ollama_num_ctx,
            num_predict=settings.ollama_num_predict,
            think=settings.ollama_think,
            timeout_seconds=settings.ollama_timeout_seconds,
            min_interval_seconds=0,  # local server: no rate limit, the CPU paces itself
            # A timeout already took up to 300 s; retrying four more times would block for 25 min.
            max_attempts=2,
        )
    return None
