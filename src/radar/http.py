"""A polite HTTP client for career sites.

Rules it enforces for every request:

* an honest User-Agent that names the project,
* a minimum pause between two requests to the same host,
* a robots.txt check before the first request to a host (disallowed paths are never fetched),
* limited retries with exponential backoff, only for temporary problems (timeouts, 429, 5xx),
* no retry and no workaround when a site blocks us (401/403 or a CAPTCHA page): the source is
  skipped and the reason is logged.
"""

import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from radar.robots import RobotsTxt

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}
BLOCK_STATUS = {401, 403}
CAPTCHA_MARKERS = ("captcha", "are you a robot", "cf-challenge", "access denied")


class SourceError(RuntimeError):
    """Base class for problems with a source; the pipeline records them per company."""


class SourceBlockedError(SourceError):
    """The site refused access (403, CAPTCHA, ...). We do not try to get around it."""


class RobotsDisallowedError(SourceError):
    """robots.txt disallows the URL for our User-Agent."""


class TemporaryHTTPError(SourceError):
    """A response that is worth retrying (rate limit or server error)."""


def _is_temporary(exc: BaseException) -> bool:
    return isinstance(exc, TemporaryHTTPError | httpx.TransportError)


class PoliteClient:
    def __init__(
        self,
        user_agent: str,
        delay_seconds: float,
        timeout_seconds: float = 20.0,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_attempts: int = 3,
    ) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            timeout=timeout_seconds,
            follow_redirects=True,
            transport=transport,
        )
        self.user_agent = user_agent
        self.delay_seconds = delay_seconds
        self._sleep = sleep
        self._clock = clock
        self._last_request_at: dict[str, float] = {}
        self._robots: dict[str, RobotsTxt] = {}
        # Product token matched against robots.txt user-agent groups, e.g. "praktikumsradar".
        self.product_token = user_agent.split("/", 1)[0]
        self.request_count = 0
        self._send_with_retry = retry(
            retry=retry_if_exception(_is_temporary),
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=delay_seconds, max=60),
            sleep=sleep,
            reraise=True,
        )(self._send_once)

    # -- public API ---------------------------------------------------------------------------

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        return _decode_json(self.request("GET", url, params=params))

    def post_json(self, url: str, body: dict[str, Any]) -> Any:
        return _decode_json(self.request("POST", url, json=body))

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.ensure_allowed(url)
        return self._send_with_retry(method, url, **kwargs)

    def ensure_allowed(self, url: str) -> None:
        """Raise RobotsDisallowedError if robots.txt forbids `url` for our User-Agent."""
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if not self._robots_for(url).can_fetch(self.product_token, path):
            raise RobotsDisallowedError(f"robots.txt disallows {url}")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PoliteClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ----------------------------------------------------------------------------

    def _wait_for_host(self, host: str) -> None:
        last = self._last_request_at.get(host)
        if last is not None:
            remaining = self.delay_seconds - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at[host] = self._clock()

    def _send_once(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        host = urlsplit(url).netloc
        self._wait_for_host(host)
        self.request_count += 1
        log.debug("%s %s", method, url)
        response = self._client.request(method, url, **kwargs)
        if response.status_code in BLOCK_STATUS or _looks_like_captcha(response):
            raise SourceBlockedError(f"{host} refused access (HTTP {response.status_code})")
        if response.status_code in RETRY_STATUS:
            raise TemporaryHTTPError(f"{host} answered HTTP {response.status_code}")
        response.raise_for_status()
        return response

    def _robots_for(self, url: str) -> RobotsTxt:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        robots = self._robots.get(origin)
        if robots is None:
            try:
                response = self._send_with_retry(
                    "GET", f"{origin}/robots.txt", headers={"Accept": "text/plain, */*"}
                )
                robots = RobotsTxt.parse(response.text)
            except httpx.HTTPStatusError as exc:
                # RFC 9309: a 4xx answer means "unavailable", i.e. no restrictions. (401/403 never
                # get here: they raise SourceBlockedError and the source is skipped.)
                if not 400 <= exc.response.status_code < 500:
                    raise
                robots = RobotsTxt.allow_all()
            self._robots[origin] = robots
        return robots


class UnexpectedResponseError(SourceError):
    """The source answered, but not with the JSON we expect (e.g. "Please try again later")."""


def _decode_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        snippet = " ".join(response.text[:80].split())
        raise UnexpectedResponseError(
            f"{response.request.url.host} returned non-JSON (HTTP {response.status_code}): "
            f"{snippet!r}"
        ) from exc


def _looks_like_captcha(response: httpx.Response) -> bool:
    content_type = response.headers.get("content-type", "")
    if "html" not in content_type:
        return False
    head = response.text[:5000].casefold()
    return any(marker in head for marker in CAPTCHA_MARKERS)
