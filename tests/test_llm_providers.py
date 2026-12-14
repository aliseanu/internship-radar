"""LLM providers against mocked HTTP: no key and no network needed."""

import json
from typing import Any

import httpx
import pytest
import respx

from radar.llm import (
    CloudNotAllowedError,
    GeminiProvider,
    LLMError,
    LLMRateLimitError,
    LLMStopError,
    MissingApiKeyError,
    OllamaProvider,
    create_provider,
)
from radar.settings import Settings

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/test-model:generateContent"
OLLAMA = "http://ollama.test/api/chat"
SCHEMA = {"type": "object"}


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


def gemini(fake_time: FakeTime, interval: float = 0.0) -> GeminiProvider:
    return GeminiProvider(
        "secret-key",
        "test-model",
        timeout_seconds=5,
        min_interval_seconds=interval,
        sleep=fake_time.sleep,
        clock=fake_time.clock,
    )


def gemini_answer(*parts: dict[str, Any]) -> dict[str, Any]:
    return {"candidates": [{"content": {"parts": list(parts)}, "finishReason": "STOP"}]}


def test_gemini_sends_key_in_header_and_parses_answer(
    respx_mock: respx.MockRouter, fake_time: FakeTime
) -> None:
    route = respx_mock.post(GEMINI).respond(
        200,
        json=gemini_answer({"text": "thinking...", "thought": True}, {"text": '{"a": 1}'}),
    )
    assert gemini(fake_time).extract_json("sys", "user", SCHEMA) == {"a": 1}
    request = route.calls.last.request
    assert request.headers["x-goog-api-key"] == "secret-key"
    assert "secret-key" not in str(request.url)
    body = json.loads(request.content)
    assert body["generationConfig"]["responseJsonSchema"] == SCHEMA
    assert body["generationConfig"]["temperature"] == 0


def test_gemini_429_stops_without_retry(respx_mock: respx.MockRouter, fake_time: FakeTime) -> None:
    route = respx_mock.post(GEMINI).respond(429, json={"error": {"message": "quota"}})
    with pytest.raises(LLMRateLimitError):
        gemini(fake_time).extract_json("s", "u", SCHEMA)
    assert route.call_count == 1


def test_gemini_5xx_is_retried(respx_mock: respx.MockRouter, fake_time: FakeTime) -> None:
    respx_mock.post(GEMINI).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=gemini_answer({"text": "{}"}))]
    )
    assert gemini(fake_time).extract_json("s", "u", SCHEMA) == {}
    assert fake_time.sleeps  # backoff happened


def test_gemini_persistent_5xx_becomes_stop_error(
    respx_mock: respx.MockRouter, fake_time: FakeTime
) -> None:
    respx_mock.post(GEMINI).respond(500)
    with pytest.raises(LLMStopError):
        gemini(fake_time).extract_json("s", "u", SCHEMA)


def test_invalid_json_is_a_per_posting_error(
    respx_mock: respx.MockRouter, fake_time: FakeTime
) -> None:
    respx_mock.post(GEMINI).respond(200, json=gemini_answer({"text": "not json"}))
    with pytest.raises(LLMError) as info:
        gemini(fake_time).extract_json("s", "u", SCHEMA)
    assert not isinstance(info.value, LLMStopError)


def test_code_fence_around_json_is_tolerated(
    respx_mock: respx.MockRouter, fake_time: FakeTime
) -> None:
    respx_mock.post(GEMINI).respond(200, json=gemini_answer({"text": '```json\n{"b": 2}\n```'}))
    assert gemini(fake_time).extract_json("s", "u", SCHEMA) == {"b": 2}


def test_min_interval_between_calls(respx_mock: respx.MockRouter, fake_time: FakeTime) -> None:
    respx_mock.post(GEMINI).respond(200, json=gemini_answer({"text": "{}"}))
    provider = gemini(fake_time, interval=6.0)
    provider.extract_json("s", "u", SCHEMA)
    provider.extract_json("s", "u", SCHEMA)
    assert fake_time.sleeps == [6.0]
    assert provider.request_count == 2


def test_ollama_parses_message_content(respx_mock: respx.MockRouter, fake_time: FakeTime) -> None:
    route = respx_mock.post(OLLAMA).respond(200, json={"message": {"content": '{"c": 3}'}})
    provider = OllamaProvider("http://ollama.test", "m", timeout_seconds=5, min_interval_seconds=0)
    assert provider.extract_json("s", "u", SCHEMA) == {"c": 3}
    assert provider.model_id == "ollama:m"
    assert json.loads(route.calls.last.request.content)["format"] == SCHEMA


def test_ollama_not_running_stops(respx_mock: respx.MockRouter) -> None:
    respx_mock.post(OLLAMA).mock(side_effect=httpx.ConnectError("refused"))
    provider = OllamaProvider("http://ollama.test", "m", timeout_seconds=5, min_interval_seconds=0)
    with pytest.raises(LLMStopError, match="not reachable"):
        provider.extract_json("s", "u", SCHEMA)


def test_factory() -> None:
    assert create_provider(Settings(llm_provider="none")) is None
    with pytest.raises(MissingApiKeyError):
        create_provider(Settings(llm_provider="gemini", gemini_api_key=None))
    provider = create_provider(Settings(llm_provider="gemini", gemini_api_key="k"))
    assert provider is not None and provider.model_id.startswith("gemini:")


def test_ollama_sends_think_and_context_options(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(OLLAMA).respond(200, json={"message": {"content": "{}"}})
    provider = OllamaProvider(
        "http://ollama.test", "m", num_ctx=8192, num_predict=512, think=False, timeout_seconds=5,
        min_interval_seconds=0,
    )  # fmt: skip
    provider.extract_json("s", "u", SCHEMA)
    body = json.loads(route.calls.last.request.content)
    assert body["think"] is False and body["stream"] is False
    assert body["options"] == {"temperature": 0, "num_ctx": 8192, "num_predict": 512}


def test_think_can_be_left_out(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(OLLAMA).respond(200, json={"message": {"content": "{}"}})
    OllamaProvider(
        "http://ollama.test", "m", timeout_seconds=5, min_interval_seconds=0
    ).extract_json("s", "u", SCHEMA)
    assert "think" not in json.loads(route.calls.last.request.content)


def test_provider_per_task() -> None:
    settings = Settings(llm_provider="gemini", gemini_api_key="k", llm_provider_mail="ollama")
    enrich = create_provider(settings, "enrich")
    mail = create_provider(settings, "mail")
    assert enrich is not None and enrich.model_id.startswith("gemini:")
    assert mail is not None and mail.model_id.startswith("ollama:")


def test_mails_never_go_to_the_cloud_by_default() -> None:
    settings = Settings(llm_provider_mail="gemini", gemini_api_key="k", allow_mail_to_cloud=False)
    with pytest.raises(CloudNotAllowedError):
        create_provider(settings, "mail")
    allowed = settings.model_copy(update={"allow_mail_to_cloud": True})
    assert create_provider(allowed, "mail") is not None
