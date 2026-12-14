from radar.locations import is_in_germany, parse_location, parse_locations


def test_city_and_country() -> None:
    [loc] = parse_location("Munich, Germany")
    assert (loc.city, loc.state, loc.country) == ("München", "Bayern", "DE")


def test_eightfold_standardized_with_state_code() -> None:
    [loc] = parse_location("Düsseldorf, NRW, DE")
    assert (loc.city, loc.state, loc.country) == ("Düsseldorf", "Nordrhein-Westfalen", "DE")


def test_workday_format() -> None:
    [loc] = parse_location("Germany - Munich")
    assert loc.city == "München"


def test_several_cities_in_one_string() -> None:
    locs = parse_location("Berlin, Frankfurt am Main, Hamburg, Köln, München, Stuttgart")
    assert [loc.city for loc in locs] == [
        "Berlin",
        "Frankfurt am Main",
        "Hamburg",
        "Köln",
        "München",
        "Stuttgart",
    ]
    assert {loc.state for loc in locs if loc.city == "Köln"} == {"Nordrhein-Westfalen"}
    assert len({loc.raw for loc in locs}) == len(locs)  # raw must be unique per job


def test_country_only_and_remote() -> None:
    [loc] = parse_location("Remote, Germany")
    assert (loc.city, loc.country) == (None, "DE")


def test_state_name_without_city() -> None:
    [loc] = parse_location("Hesse, Germany")
    assert (loc.city, loc.state, loc.country) == (None, "Hessen", "DE")


def test_foreign_location_is_not_german() -> None:
    [loc] = parse_location("California - San Francisco")
    assert loc.country is None
    assert not is_in_germany(["Ireland - Dublin", "United States of America"])


def test_german_city_name_in_foreign_country_is_ignored() -> None:
    assert not is_in_germany(["Berlin, New Hampshire, United States"])


def test_state_code_needs_german_context() -> None:
    # "BE" alone could be Belgium; only next to "DE" it means Berlin.
    [loc] = parse_location("Brussels, BE")
    assert loc.country is None


def test_parse_locations_deduplicates() -> None:
    locs = parse_locations(["Munich, Germany", "Munich, Germany", "Berlin, Germany"])
    assert [loc.city for loc in locs] == ["München", "Berlin"]


def test_empty_string() -> None:
    assert parse_location("   ") == []


def test_locations_seen_in_first_live_run() -> None:
    assert parse_location("BN, NRW, DE")[0].city == "Bonn"
    assert parse_location("Leinfelden-Echterdingen, BW, DE")[0].state == "Baden-Württemberg"
