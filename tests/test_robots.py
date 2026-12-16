from radar.robots import RobotsTxt

EIGHTFOLD = """
User-agent: *
Disallow: /
Allow: /$
Allow: /careers
Allow: /api/pcsx
"""

WORKDAY = """
User-agent: *
Allow: /NVIDIAExternalCareerSite/
Disallow: /refreshFacet/
"""


def test_longest_match_wins_over_order() -> None:
    robots = RobotsTxt.parse(EIGHTFOLD)
    assert robots.can_fetch("InternshipRadar", "/api/pcsx/search?domain=x")
    assert robots.can_fetch("InternshipRadar", "/")  # "Allow: /$"
    assert not robots.can_fetch("InternshipRadar", "/api/other")
    assert not robots.can_fetch("InternshipRadar", "/admin")


def test_unlisted_path_is_allowed() -> None:
    robots = RobotsTxt.parse(WORKDAY)
    assert robots.can_fetch("InternshipRadar", "/wday/cxs/nvidia/site/jobs")
    assert not robots.can_fetch("InternshipRadar", "/refreshFacet/x")


def test_specific_group_beats_wildcard() -> None:
    robots = RobotsTxt.parse(
        "User-agent: *\nAllow: /\n\nUser-agent: internshipradar\nDisallow: /\n"
    )
    assert not robots.can_fetch("InternshipRadar", "/jobs")
    assert robots.can_fetch("OtherBot", "/jobs")


def test_wildcards_and_end_anchor() -> None:
    robots = RobotsTxt.parse("User-agent: *\nDisallow: /*.pdf$\nDisallow: /private*/\n")
    assert not robots.can_fetch("x", "/files/a.pdf")
    assert robots.can_fetch("x", "/files/a.pdf?download=1")
    assert not robots.can_fetch("x", "/private-area/doc")


def test_tie_goes_to_allow_and_empty_disallow() -> None:
    assert RobotsTxt.parse("User-agent: *\nDisallow: /a\nAllow: /a\n").can_fetch("x", "/a")
    assert RobotsTxt.parse("User-agent: *\nDisallow:\n").can_fetch("x", "/anything")
    assert RobotsTxt.allow_all().can_fetch("x", "/anything")
