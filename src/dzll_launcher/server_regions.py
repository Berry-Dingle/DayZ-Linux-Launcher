# server_regions.py
"""Server location regions for the sidebar Region Filters.

The server database gives each server the ISO 3166 alpha-2 country of its
hosting IP (MaxMind GeoLite2). This module maps that country to a region.
The map is a fixed launcher-side table: MaxMind's continents put Russia,
Belarus and Ukraine in Europe, which does not fit the filter's purpose.

A country code the table does not know, or a blank one, is "other", so a
new code is never dropped silently. The region is a player preference
only; it must never feed ranking or any trust decision.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    id: str
    label: str  # full name: tick box and chip
    short: str  # chip name when the row is too tight for the full name
    indent: bool = False  # shown under the region above it in the popup
    medium: str = ""  # chip name tried before cutting the full name; "" = none

    @property
    def chip_medium(self) -> str:
        return self.medium or self.label


EUROPE = "europe"
UKRAINE = "ukraine"
RUSSIA_CIS = "russia_cis"
NORTH_AMERICA = "north_america"
SOUTH_AMERICA = "south_america"
ASIA = "asia"
OCEANIA = "oceania"
AFRICA = "africa"
OTHER = "other"

# Display order: popup tick boxes and chips.
REGIONS: tuple[Region, ...] = (
    Region(EUROPE, "Europe", "Eur"),
    Region(UKRAINE, "Ukraine", "Ukr", indent=True),
    Region(RUSSIA_CIS, "Russia/CIS", "CIS"),
    Region(NORTH_AMERICA, "North America", "NA", medium="N. America"),
    Region(SOUTH_AMERICA, "South America", "SA", medium="S. America"),
    Region(ASIA, "Asia", "Asia"),
    Region(OCEANIA, "Oceania", "Oce"),
    Region(AFRICA, "Africa", "Afr"),
    Region(OTHER, "Other", "Oth"),
)

REGION_IDS: tuple[str, ...] = tuple(region.id for region in REGIONS)
REGION_BY_ID: dict[str, Region] = {region.id: region for region in REGIONS}


def _codes(text: str) -> tuple[str, ...]:
    return tuple(text.split())


_REGION_COUNTRIES: dict[str, tuple[str, ...]] = {
    # Europe without Russia, Belarus and Ukraine. Georgia counts as Europe.
    EUROPE: _codes(
        "AD AL AT AX BA BE BG CH CY CZ DE DK EE ES FI FO FR GB GE GG GI GR HR HU IE IM IS IT JE "
        "LI LT LU LV MC ME MK MT NL NO PL PT RO RS SE SI SJ SK SM VA XK"
    ),
    UKRAINE: _codes("UA"),
    RUSSIA_CIS: _codes("RU BY KZ KG AZ MD AM TJ UZ TM"),
    # Includes Central America, the Caribbean, Greenland and Bermuda.
    NORTH_AMERICA: _codes(
        "US CA MX GL BM PM "
        "BZ CR GT HN NI PA SV "
        "AG AI AW BB BL BQ BS CU CW DM DO GD GP HT JM KN KY LC MF MQ MS PR SX TC TT VC VG VI"
    ),
    SOUTH_AMERICA: _codes("AR BO BR CL CO EC FK GF GY PE PY SR UY VE"),
    # Includes Turkey and the Middle East.
    ASIA: _codes(
        "AE AF BD BH BN BT CN HK ID IL IN IQ IR JO JP KH KP KR KW LA LB LK MM MN MO MV MY NP OM "
        "PH PK PS QA SA SG SY TH TL TR TW VN YE"
    ),
    OCEANIA: _codes(
        "AS AU CC CK CX FJ FM GU KI MH MP NC NF NR NU NZ PF PG PN PW SB TK TO TV UM VU WF WS"
    ),
    AFRICA: _codes(
        "AO BF BI BJ BW CD CF CG CI CM CV DJ DZ EG EH ER ET GA GH GM GN GQ GW KE KM LR LS LY MA "
        "MG ML MR MU MW MZ NA NE NG RE RW SC SD SH SL SN SO SS ST SZ TD TG TN TZ UG YT ZA ZM ZW"
    ),
    # Antarctica and uninhabited territories.
    OTHER: _codes("AQ BV GS HM IO TF"),
}

COUNTRY_REGION: dict[str, str] = {
    code: region_id for region_id, codes in _REGION_COUNTRIES.items() for code in codes
}


def normalize_country(country) -> str:
    """Upper-case two-letter code, or "" for anything else."""
    code = str(country or "").strip().upper()
    return code if len(code) == 2 and code.isalpha() else ""


def region_for(country) -> str:
    """Region ID for a country code; blank or unknown codes are OTHER."""
    return COUNTRY_REGION.get(normalize_country(country), OTHER)


def sanitize_region_ids(value) -> tuple[str, ...]:
    """Known region IDs from a saved value, in display order, without duplicates."""
    if not isinstance(value, (list, tuple)):
        return ()
    wanted = {item for item in value if isinstance(item, str)}
    return tuple(region_id for region_id in REGION_IDS if region_id in wanted)


def count_by_region(countries) -> dict[str, int]:
    """Number of servers per region ID for an iterable of country codes."""
    counts = dict.fromkeys(REGION_IDS, 0)
    for country in countries:
        counts[region_for(country)] += 1
    return counts
