"""Gmail API, read-only.

Only the scope `gmail.readonly` is requested, and this client has no method that could change
anything: no send, modify, label, trash or delete. Even a bug cannot touch the mailbox, because
Google refuses such requests for a read-only token.

Login uses OAuth for a "desktop app": `credentials.json` (the OAuth client from Google Cloud) and
the resulting `token.json` live in the git-ignored `secrets/` folder.
"""

import base64
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from email.utils import parseaddr
from pathlib import Path
from typing import Any

import httpx

from radar.mail.message import MailMessage
from radar.text import html_to_text

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailAuthError(Exception):
    """No usable read-only login; the message says what to do."""


def _granted_scopes(token_file: Path) -> set[str]:
    data = json.loads(token_file.read_text(encoding="utf-8"))
    scopes = data.get("scopes") or []
    return set(scopes.split() if isinstance(scopes, str) else scopes)


EXPIRED_LOGIN = (
    "The Gmail login has expired or was revoked (while the Google OAuth app is in 'Testing' "
    "status, Google ends logins after 7 days). Run `uv run python -m radar mail login` again."
)


def _refresh(creds: Any) -> None:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request

    try:
        creds.refresh(Request())
    except RefreshError as exc:
        raise GmailAuthError(EXPIRED_LOGIN) from exc


def load_credentials(credentials_file: Path, token_file: Path, *, interactive: bool) -> Any:
    """Return valid Google credentials for the read-only scope.

    With `interactive=True` (only `radar mail login`) a browser window asks for consent; the
    daily run never opens a browser and fails with a clear message instead.
    """
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = None
    if token_file.exists():
        if _granted_scopes(token_file) != set(SCOPES):
            raise GmailAuthError(
                f"{token_file} was granted other scopes than gmail.readonly. Delete it and run "
                "`radar mail login` again."
            )
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)  # type: ignore[no-untyped-call]
    if creds is not None and not creds.valid and creds.expired and creds.refresh_token:
        _refresh(creds)
        token_file.write_text(creds.to_json(), encoding="utf-8")
    if creds is not None and creds.valid:
        return creds
    if not interactive:
        raise GmailAuthError("No valid Gmail login. Run `uv run python -m radar mail login` once.")
    if not credentials_file.exists():
        raise GmailAuthError(
            f"{credentials_file} is missing: download the OAuth client (type 'Desktop app') "
            "from Google Cloud and save it there."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    return creds


class GmailReader:
    """Search and read messages. Deliberately read-only: only GET requests exist here."""

    def __init__(
        self,
        credentials: Any,
        *,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._creds = credentials
        self._http = httpx.Client(base_url=API, timeout=timeout_seconds, transport=transport)
        self.request_count = 0

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self._creds.valid:
            _refresh(self._creds)
        self.request_count += 1
        response = self._http.get(
            path, params=params, headers={"Authorization": f"Bearer {self._creds.token}"}
        )
        if response.status_code in (401, 403):
            raise GmailAuthError(f"Gmail refused the request (HTTP {response.status_code}).")
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result

    def search(self, query: str, limit: int = 500) -> list[str]:
        """Message ids for a Gmail search query, newest first."""
        ids: list[str] = []
        page: str | None = None
        while len(ids) < limit:
            params: dict[str, Any] = {"q": query, "maxResults": min(100, limit - len(ids))}
            if page:
                params["pageToken"] = page
            data = self._get("/messages", params)
            ids.extend(m["id"] for m in data.get("messages", []))
            page = data.get("nextPageToken")
            if not page:
                break
        return ids

    def message(self, gmail_id: str) -> MailMessage:
        return parse_message(self._get(f"/messages/{gmail_id}", {"format": "full"}))

    def messages(self, ids: list[str]) -> Iterator[MailMessage]:
        for gmail_id in ids:
            yield self.message(gmail_id)


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _parts(part: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield part
    for child in part.get("parts") or []:
        yield from _parts(child)


def _body_text(payload: dict[str, Any]) -> str:
    plain = html = ""
    for part in _parts(payload):
        data = (part.get("body") or {}).get("data")
        if not data:
            continue
        mime = part.get("mimeType", "")
        if mime == "text/plain" and not plain:
            plain = _decode(data)
        elif mime == "text/html" and not html:
            html = _decode(data)
    return plain if plain.strip() else html_to_text(html)


def parse_message(data: dict[str, Any]) -> MailMessage:
    payload = data.get("payload") or {}
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    received = datetime.fromtimestamp(int(data.get("internalDate", "0")) / 1000, tz=UTC)
    return MailMessage(
        gmail_id=data["id"],
        thread_id=data.get("threadId", ""),
        received_at=received,
        sender=parseaddr(headers.get("from", ""))[1].lower(),
        subject=" ".join(headers.get("subject", "").split()),
        body=_body_text(payload),
        mass_mail="list-unsubscribe" in headers,
    )


def search_query(terms: tuple[str, ...], after: datetime, extra: str = "") -> str:
    """Gmail query: received after `after`, not sent by the user, containing one of `terms`."""
    query = f"after:{int(after.timestamp())} -in:sent -in:chats ({' OR '.join(terms)})"
    return f"{query} {extra}".strip()
