"""Common interface for LLM providers and the errors they raise."""

import json
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


class LLMError(Exception):
    """The provider could not produce a usable answer for this posting."""


class LLMStopError(LLMError):
    """Further requests make no sense in this run (quota, wrong key, server down)."""


class LLMRateLimitError(LLMStopError):
    """HTTP 429: free-tier quota or rate limit reached."""


class _RetryableError(LLMError):
    """5xx or network error; retried a few times."""


class LLMProvider(ABC):
    """One LLM backend. Subclasses only translate a request into the provider's HTTP API."""

    #: Stored in job_enrichment.model, e.g. "gemini:gemini-3.6-flash".
    model_id: str

    def __init__(
        self,
        *,
        timeout_seconds: float,
        min_interval_seconds: float,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_attempts: int = 5,
    ) -> None:
        self._http = httpx.Client(timeout=timeout_seconds, transport=transport)
        self._min_interval = min_interval_seconds
        self._sleep = sleep
        self._clock = clock
        self._last_call: float | None = None
        self._max_attempts = max_attempts
        self.request_count = 0

    def close(self) -> None:
        self._http.close()

    def extract_json(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Send one prompt and return the parsed JSON object the model produced."""

        @retry(
            retry=retry_if_exception_type(_RetryableError),
            stop=stop_after_attempt(self._max_attempts),
            # 503 "high demand" on the free tier often lasts tens of seconds: 5, 10, 20, 40 s.
            wait=wait_exponential(multiplier=5, max=60),
            sleep=self._sleep,
            reraise=True,
        )
        def attempt() -> str:
            self._pace()
            self.request_count += 1
            try:
                return self._complete(system, user, schema)
            except httpx.TransportError as exc:
                raise _RetryableError(f"network error: {exc}") from exc

        try:
            text = attempt()
        except _RetryableError as exc:
            raise LLMStopError(f"{self.model_id} unavailable after retries: {exc}") from exc
        return _parse_object(text)

    def _pace(self) -> None:
        """Keep a minimum interval between calls (free tiers limit requests per minute)."""
        if self._last_call is not None:
            remaining = self._min_interval - (self._clock() - self._last_call)
            if remaining > 0:
                self._sleep(remaining)
        self._last_call = self._clock()

    @abstractmethod
    def _complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """Return the raw text answer. Raise the errors defined in this module."""

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 429:
            raise LLMRateLimitError(f"{self.model_id}: rate limit or quota reached (HTTP 429)")
        if status in (401, 403):
            raise LLMStopError(f"{self.model_id}: access denied (HTTP {status}); check the key")
        if status >= 500:
            raise _RetryableError(f"{self.model_id}: HTTP {status}")
        if status >= 400:
            snippet = " ".join(response.text[:300].split())
            raise LLMStopError(f"{self.model_id}: HTTP {status}: {snippet}")


def _parse_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    # Some models wrap JSON in a Markdown code fence despite the JSON mode.
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(f"answer is not valid JSON: {cleaned[:120]!r}") from exc
    if not isinstance(value, dict):
        raise LLMError("answer is not a JSON object")
    return value
