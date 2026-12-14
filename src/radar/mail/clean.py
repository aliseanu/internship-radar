"""Reduce a mail to the part the model needs: no quoted history, signature or tracking links."""

import re

# Lines that start the quoted history of a reply or forward.
_HISTORY_START = re.compile(
    r"^\s*(?:"
    r"am\s.{4,160}\sschrieb\s.{0,160}:"
    r"|on\s.{4,160}\swrote:"
    r"|-{2,}\s*(?:original message|ursprüngliche nachricht|forwarded message"
    r"|weitergeleitete nachricht)"
    r"|(?:von|from):\s.+(?:gesendet|sent|datum|date):"
    r")",
    re.IGNORECASE,
)
_SIGNATURE = re.compile(r"^--\s*$")
_URL = re.compile(r"https?://\S+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_body(text: str, max_chars: int) -> str:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if line.lstrip().startswith(">"):
            continue
        has_content = any(existing.strip() for existing in lines)
        if has_content and (_SIGNATURE.match(line) or _HISTORY_START.match(line)):
            break
        lines.append(_URL.sub("[Link]", line))
    cleaned = _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip() + "\n[gekürzt]"
    return cleaned
