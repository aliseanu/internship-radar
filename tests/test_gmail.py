"""Gmail reader against mocked HTTP: no account and no network needed."""

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import respx

from radar.mail import gmail
from radar.mail.gmail import GmailAuthError, GmailReader, parse_message, search_query


class FakeCreds:
    valid = True
    token = "test-token"  # noqa: S105 - fake value for the mocked API


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def raw_message(**payload: Any) -> dict[str, Any]:
    return {"id": "m1", "threadId": "t1", "internalDate": "1799999999000", "payload": payload}


def test_reader_has_no_method_that_changes_the_mailbox() -> None:
    public = {name for name in dir(GmailReader) if not name.startswith("_")}
    assert public == {"close", "message", "messages", "search"}
    assert gmail.SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]


def test_search_follows_pages(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{gmail.API}/messages").mock(
        side_effect=[
            respx.MockResponse(200, json={"messages": [{"id": "a"}], "nextPageToken": "p2"}),
            respx.MockResponse(200, json={"messages": [{"id": "b"}]}),
        ]
    )
    assert GmailReader(FakeCreds()).search("q") == ["a", "b"]
    assert route.calls[1].request.url.params["pageToken"] == "p2"
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-token"


def test_refused_request_is_an_auth_error(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{gmail.API}/messages").respond(403)
    with pytest.raises(GmailAuthError):
        GmailReader(FakeCreds()).search("q")


def test_expired_login_is_a_clear_auth_error() -> None:
    from google.auth.exceptions import RefreshError

    class ExpiredCreds:
        valid = False

        def refresh(self, request: Any) -> None:
            raise RefreshError("invalid_grant")  # type: ignore[no-untyped-call]

    with pytest.raises(GmailAuthError, match="mail login"):
        GmailReader(ExpiredCreds()).search("q")


def test_parse_multipart_prefers_plain_text() -> None:
    message = parse_message(
        raw_message(
            mimeType="multipart/alternative",
            headers=[
                {"name": "From", "value": "ACME Recruiting <Jobs@ACME.de>"},
                {"name": "Subject", "value": "Ihre  Bewerbung"},
            ],
            parts=[
                {"mimeType": "text/html", "body": {"data": b64("<p>HTML</p>")}},
                {"mimeType": "text/plain", "body": {"data": b64("Plain äöü")}},
            ],
        )
    )
    assert (message.sender, message.sender_domain) == ("jobs@acme.de", "acme.de")
    assert message.subject == "Ihre Bewerbung" and message.body == "Plain äöü"
    assert message.received_at == datetime.fromtimestamp(1799999999, tz=UTC)
    assert not message.mass_mail


def test_parse_html_only_and_mass_mail() -> None:
    message = parse_message(
        raw_message(
            mimeType="text/html",
            headers=[{"name": "List-Unsubscribe", "value": "<mailto:x@y.z>"}],
            body={"data": b64("<p>Hallo</p><p>Welt</p>")},
        )
    )
    assert message.body == "Hallo\n\nWelt" and message.mass_mail


def test_search_query() -> None:
    after = datetime(2027, 1, 1, tzinfo=UTC)
    assert search_query(("Absage", '"Ihre Bewerbung"'), after) == (
        f'after:{int(after.timestamp())} -in:sent -in:chats (Absage OR "Ihre Bewerbung")'
    )


def test_token_with_other_scopes_is_refused(tmp_path: Path) -> None:
    token = tmp_path / "token.json"
    token.write_text(json.dumps({"scopes": ["https://mail.google.com/"]}), encoding="utf-8")
    with pytest.raises(GmailAuthError, match="other scopes"):
        gmail.load_credentials(tmp_path / "c.json", token, interactive=False)


def test_no_login_without_browser(tmp_path: Path) -> None:
    with pytest.raises(GmailAuthError, match="mail login"):
        gmail.load_credentials(tmp_path / "c.json", tmp_path / "t.json", interactive=False)
