"""Region Filters country-to-region map (server_regions.py)."""

import pytest

from dzll_launcher import server_regions as sr
from dzll_launcher.country_codes import COUNTRY_NAMES


def test_region_order_and_names():
    assert [(r.id, r.label, r.short, r.indent) for r in sr.REGIONS] == [
        ("europe", "Europe", "Eur", False),
        ("ukraine", "Ukraine", "Ukr", True),
        ("russia_cis", "Russia/CIS", "CIS", False),
        ("north_america", "North America", "NA", False),
        ("south_america", "South America", "SA", False),
        ("asia", "Asia", "Asia", False),
        ("oceania", "Oceania", "Oce", False),
        ("africa", "Africa", "Afr", False),
        ("other", "Other", "Oth", False),
    ]


def test_medium_names():
    assert {r.id: r.chip_medium for r in sr.REGIONS if r.medium} == {
        "north_america": "N. America",
        "south_america": "S. America",
    }
    assert sr.REGION_BY_ID["europe"].chip_medium == "Europe"


def test_every_known_country_is_mapped_explicitly():
    missing = sorted(code for code in COUNTRY_NAMES if code not in sr.COUNTRY_REGION)
    assert missing == []


def test_no_country_is_in_two_regions():
    seen = {}
    for region_id, codes in sr._REGION_COUNTRIES.items():
        for code in codes:
            assert code not in seen, f"{code} in {seen.get(code)} and {region_id}"
            seen[code] = region_id


def test_every_region_id_is_known():
    assert set(sr.COUNTRY_REGION.values()) <= set(sr.REGION_IDS)


@pytest.mark.parametrize(
    ("country", "region"),
    [
        ("GB", "europe"),
        ("DE", "europe"),
        ("NO", "europe"),
        ("CH", "europe"),
        ("GE", "europe"),
        ("XK", "europe"),
        ("UA", "ukraine"),
        ("RU", "russia_cis"),
        ("BY", "russia_cis"),
        ("KZ", "russia_cis"),
        ("KG", "russia_cis"),
        ("AZ", "russia_cis"),
        ("MD", "russia_cis"),
        ("AM", "russia_cis"),
        ("TJ", "russia_cis"),
        ("UZ", "russia_cis"),
        ("TM", "russia_cis"),
        ("US", "north_america"),
        ("CA", "north_america"),
        ("MX", "north_america"),
        ("PA", "north_america"),
        ("JM", "north_america"),
        ("PR", "north_america"),
        ("BR", "south_america"),
        ("AR", "south_america"),
        ("TR", "asia"),
        ("AE", "asia"),
        ("SA", "asia"),
        ("IL", "asia"),
        ("CN", "asia"),
        ("SG", "asia"),
        ("AU", "oceania"),
        ("NZ", "oceania"),
        ("ZA", "africa"),
        ("RE", "africa"),
        ("SC", "africa"),
        ("EG", "africa"),
        ("AQ", "other"),
    ],
)
def test_region_for(country, region):
    assert sr.region_for(country) == region


def test_russia_belarus_and_ukraine_are_not_europe():
    assert sr.region_for("RU") != sr.EUROPE
    assert sr.region_for("BY") != sr.EUROPE
    assert sr.region_for("UA") != sr.EUROPE


@pytest.mark.parametrize("country", ["", None, "  ", "ZZ", "GBR", "1A", "U", "?"])
def test_blank_or_unknown_codes_are_other(country):
    assert sr.region_for(country) == sr.OTHER


def test_codes_are_normalized():
    assert sr.region_for(" gb ") == sr.EUROPE
    assert sr.region_for("us") == sr.NORTH_AMERICA


def test_sanitize_keeps_known_ids_in_display_order():
    assert sr.sanitize_region_ids(["other", "europe", "europe", "mars", 3, None, "ukraine"]) == (
        "europe",
        "ukraine",
        "other",
    )


@pytest.mark.parametrize("value", [None, "europe", 1, {"europe": True}, True])
def test_sanitize_rejects_non_lists(value):
    assert sr.sanitize_region_ids(value) == ()


def test_count_by_region():
    counts = sr.count_by_region(["GB", "de", "RU", "UA", "", "ZZ", "US"])
    assert counts["europe"] == 2
    assert counts["russia_cis"] == 1
    assert counts["ukraine"] == 1
    assert counts["north_america"] == 1
    assert counts["other"] == 2
    assert set(counts) == set(sr.REGION_IDS)
