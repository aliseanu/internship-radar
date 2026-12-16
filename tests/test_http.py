import httpx
import pytest
import respx

from radar.http import PoliteClient, RobotsDisallowedError, SourceBlockedError, TemporaryHTTPError

UA = "InternshipRadar/0.1 (+https://example.org)"


class FakeTime:
    """Deterministic clock: sleeping advances time instantly."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def client(fake_time: FakeTime) -> PoliteClient:
    return PoliteClient(UA, delay_seconds=2.0, sleep=fake_time.sleep, clock=fake_time.clock)


@respx.mock
def test_sends_user_agent_and_waits_between_requests(
    client: PoliteClient, fake_time: FakeTime
) -> None:
    respx.get("https://a.example/robots.txt").respond(404)
    route = respx.get("https://a.example/jobs").respond(json={"ok": True})
    assert client.get_json("https://a.example/jobs") == {"ok": True}
    client.get_json("https://a.example/jobs")
    assert route.calls[0].request.headers["User-Agent"] == UA
    # robots.txt, jobs, jobs: two pauses of 2 seconds each on the same host
    assert fake_time.sleeps == [2.0, 2.0]


@respx.mock
def test_retries_temporary_errors_then_succeeds(client: PoliteClient) -> None:
    respx.get("https://a.example/robots.txt").respond(404)
    respx.get("https://a.example/jobs").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    )
    assert client.get_json("https://a.example/jobs") == {"ok": 1}


@respx.mock
def test_gives_up_after_max_attempts(client: PoliteClient) -> None:
    respx.get("https://a.example/robots.txt").respond(404)
    route = respx.get("https://a.example/jobs").respond(429)
    with pytest.raises(TemporaryHTTPError):
        client.get_json("https://a.example/jobs")
    assert route.call_count == 3


@respx.mock
def test_blocked_is_not_retried(client: PoliteClient) -> None:
    respx.get("https://a.example/robots.txt").respond(404)
    route = respx.get("https://a.example/jobs").respond(403)
    with pytest.raises(SourceBlockedError):
        client.get_json("https://a.example/jobs")
    assert route.call_count == 1


@respx.mock
def test_captcha_page_counts_as_blocked(client: PoliteClient) -> None:
    respx.get("https://a.example/robots.txt").respond(404)
    respx.get("https://a.example/jobs").respond(
        200, html="<html><title>Please complete the CAPTCHA</title></html>"
    )
    with pytest.raises(SourceBlockedError):
        client.get_json("https://a.example/jobs")


@respx.mock
def test_robots_disallow_prevents_request(client: PoliteClient) -> None:
    respx.get("https://a.example/robots.txt").respond(200, text="User-agent: *\nDisallow: /jobs\n")
    route = respx.get("https://a.example/jobs")
    with pytest.raises(RobotsDisallowedError):
        client.get_json("https://a.example/jobs")
    assert not route.called


@respx.mock
def test_robots_is_fetched_once_per_host(client: PoliteClient) -> None:
    robots = respx.get("https://a.example/robots.txt").respond(
        200, text="User-agent: *\nAllow: /\n"
    )
    respx.get("https://a.example/jobs").respond(json={})
    client.get_json("https://a.example/jobs")
    client.get_json("https://a.example/jobs")
    assert robots.call_count == 1


@respx.mock
def test_robots_is_requested_as_text_and_4xx_means_unrestricted(client: PoliteClient) -> None:
    robots = respx.get("https://a.example/robots.txt").respond(406)
    respx.get("https://a.example/jobs").respond(json={"ok": True})
    assert client.get_json("https://a.example/jobs") == {"ok": True}
    assert robots.calls[0].request.headers["Accept"].startswith("text/plain")


@respx.mock
def test_non_json_answer_is_a_clear_source_error(client: PoliteClient) -> None:
    from radar.http import UnexpectedResponseError

    respx.get("https://a.example/robots.txt").respond(404)
    respx.get("https://a.example/jobs").respond(200, text="Please try again later")
    with pytest.raises(UnexpectedResponseError, match="Please try again later"):
        client.get_json("https://a.example/jobs")
