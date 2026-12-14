"""Minimal robots.txt evaluation following RFC 9309.

Python's ``urllib.robotparser`` applies the *first* matching rule. RFC 9309 (and Google) apply
the *most specific* (longest) matching rule, and ``Allow`` wins a tie. The difference matters for
real sites: Eightfold career sites publish

    Disallow: /
    Allow: /api/pcsx

which allows ``/api/pcsx/search`` under RFC 9309 but would be blocked by ``urllib.robotparser``.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class _Rule:
    allow: bool
    pattern: str

    def matches(self, path: str) -> bool:
        return _pattern_to_regex(self.pattern).match(path) is not None


@dataclass
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[_Rule] = field(default_factory=list)


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    # "*" matches any sequence, a trailing "$" anchors the end; everything else is literal.
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    return re.compile(regex + ("$" if anchored else ""))


class RobotsTxt:
    def __init__(self, groups: list[_Group]) -> None:
        self._groups = groups

    @classmethod
    def parse(cls, text: str) -> "RobotsTxt":
        groups: list[_Group] = []
        current: _Group | None = None
        last_was_agent = False
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            key = key.casefold()
            if key == "user-agent":
                # Consecutive user-agent lines share one group.
                if current is None or not last_was_agent:
                    current = _Group()
                    groups.append(current)
                current.agents.append(value.casefold())
                last_was_agent = True
                continue
            last_was_agent = False
            if current is None or key not in {"allow", "disallow"}:
                continue
            if key == "disallow" and value == "":
                continue  # "Disallow:" with empty value allows everything
            current.rules.append(_Rule(allow=key == "allow", pattern=value))
        return cls(groups)

    @classmethod
    def allow_all(cls) -> "RobotsTxt":
        return cls([])

    def _rules_for(self, product_token: str) -> list[_Rule]:
        token = product_token.casefold()
        specific = [g for g in self._groups if any(a != "*" and a in token for a in g.agents)]
        chosen = specific or [g for g in self._groups if "*" in g.agents]
        return [rule for group in chosen for rule in group.rules]

    def can_fetch(self, product_token: str, path: str) -> bool:
        """True if `path` (including query string) may be fetched by `product_token`."""
        if path == "/robots.txt":
            return True
        matching = [r for r in self._rules_for(product_token) if r.matches(path)]
        if not matching:
            return True
        longest = max(len(r.pattern) for r in matching)
        best = [r for r in matching if len(r.pattern) == longest]
        return any(r.allow for r in best)
