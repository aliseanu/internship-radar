"""Normalise free-text location strings into (city, federal state, country).

Sources format locations very differently, for example:

* ``"Munich, Germany"`` (Greenhouse)
* ``"Düsseldorf, NRW, DE"`` (Eightfold ``standardizedLocations``)
* ``"Germany - Munich"`` (Workday)
* ``"Berlin, Frankfurt am Main, Hamburg, Köln"`` (several cities in one string)
* ``"Remote, Germany"``

The parser splits a string into segments and tokens and looks tokens up in the gazetteer
``config/regions.yaml``. It is deliberately simple and rule-based: predictable, testable and easy
to extend by adding a city to the YAML file.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from radar.settings import get_settings

GERMANY = "DE"
_SEGMENT_SPLIT_RE = re.compile(r"[;|/\n]")
_TOKEN_SPLIT_RE = re.compile(r",|\s+-\s+|\(|\)")


@dataclass(frozen=True)
class ParsedLocation:
    raw: str
    city: str | None
    state: str | None  # full German state name, e.g. "Nordrhein-Westfalen"
    country: str | None  # ISO 3166-1 alpha-2


@dataclass(frozen=True)
class Gazetteer:
    city_by_alias: dict[str, tuple[str, str]]  # alias -> (canonical city, state name)
    state_by_alias: dict[str, str]  # alias -> state name
    state_by_code: dict[str, str]  # "nw" -> "Nordrhein-Westfalen"; only used next to "DE"
    country_by_alias: dict[str, str]
    foreign_countries: frozenset[str]


def _key(text: str) -> str:
    return " ".join(text.split()).casefold()


def load_gazetteer(path: Path) -> Gazetteer:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    states: dict[str, str] = data["states"]

    state_by_alias: dict[str, str] = {_key(name): name for name in states.values()}
    for code, aliases in data.get("state_aliases", {}).items():
        for alias in aliases:
            state_by_alias[_key(alias)] = states[code]

    city_by_alias: dict[str, tuple[str, str]] = {}
    for city, info in data["cities"].items():
        state = states[info["state"]]
        for alias in [city, *info.get("aliases", [])]:
            city_by_alias[_key(alias)] = (city, state)

    country_by_alias = {
        _key(alias): code for code, aliases in data["country_aliases"].items() for alias in aliases
    }
    return Gazetteer(
        city_by_alias=city_by_alias,
        state_by_alias=state_by_alias,
        # Two-letter codes are kept separately: "BE" alone could also mean Belgium.
        state_by_code={_key(code): name for code, name in states.items()},
        country_by_alias=country_by_alias,
        foreign_countries=frozenset(_key(c) for c in data["foreign_countries"]),
    )


@lru_cache
def default_gazetteer() -> Gazetteer:
    return load_gazetteer(get_settings().config_dir / "regions.yaml")


def _strip_city_noise(token: str) -> str:
    # "Berlin (Hybrid)" / "Munich office" -> "Berlin" / "Munich"
    return re.sub(r"\b(office|hybrid|remote|hq)\b", "", token, flags=re.IGNORECASE).strip()


def parse_location(raw: str, gazetteer: Gazetteer | None = None) -> list[ParsedLocation]:
    """Parse one location string into one or more locations.

    Returns one entry per recognised German city. If no city is recognised but the string
    clearly refers to Germany (or a German state), one entry with only state/country is
    returned. Otherwise a single entry keeps the raw text with unknown city/state/country.
    """
    g = gazetteer or default_gazetteer()
    raw = raw.strip()
    if not raw:
        return []

    cities: dict[str, ParsedLocation] = {}
    country: str | None = None
    state: str | None = None

    for segment in _SEGMENT_SPLIT_RE.split(raw):
        tokens = [_key(t) for t in _TOKEN_SPLIT_RE.split(segment) if t.strip()]
        if not tokens:
            continue
        if any(t in g.foreign_countries for t in tokens):
            continue
        segment_is_german = any(g.country_by_alias.get(t) == GERMANY for t in tokens)
        for token in tokens:
            if g.country_by_alias.get(token) == GERMANY:
                country = GERMANY
                continue
            # Cities first: Berlin, Hamburg and Bremen are cities *and* federal states.
            match = g.city_by_alias.get(token) or g.city_by_alias.get(
                _key(_strip_city_noise(token))
            )
            if match:
                city, city_state = match
                cities.setdefault(
                    city, ParsedLocation(raw=raw, city=city, state=city_state, country=GERMANY)
                )
                continue
            if token in g.state_by_alias:
                state = g.state_by_alias[token]
                country = GERMANY
                continue
            if segment_is_german and token in g.state_by_code:
                state = g.state_by_code[token]

    if cities:
        if len(cities) == 1:
            return list(cities.values())
        # Several cities in one string: keep each city as its own location; `raw` must be unique
        # per job in the database, so it becomes the city name.
        return [
            ParsedLocation(raw=c, city=c, state=p.state, country=GERMANY) for c, p in cities.items()
        ]
    if country == GERMANY:
        return [ParsedLocation(raw=raw, city=None, state=state, country=GERMANY)]
    return [ParsedLocation(raw=raw, city=None, state=None, country=None)]


def parse_locations(raws: tuple[str, ...] | list[str]) -> list[ParsedLocation]:
    """Parse several location strings; duplicates (same raw text) are removed."""
    seen: dict[str, ParsedLocation] = {}
    for raw in raws:
        for loc in parse_location(raw):
            seen.setdefault(loc.raw, loc)
    return list(seen.values())


def is_in_germany(raws: tuple[str, ...] | list[str]) -> bool:
    return any(loc.country == GERMANY for loc in parse_locations(raws))
