"""Recognise server names that advertise a test or development server.

Used by the "Hide Test Servers" browser filter. Matching is token based so
ordinary words that merely contain a marker ("fittest", "latest", "devils",
"devastation") are not treated as test servers.
"""

from __future__ import annotations

import re

from .config import (
    TEST_SERVER_ENGLISH_PREFIX_EXCLUSIONS,
    TEST_SERVER_ENGLISH_SUFFIX_EXCLUSIONS,
    TEST_SERVER_IN_PROGRESS_WORDS,
    TEST_SERVER_IN_PROGRESS_MARKERS,
    TEST_SERVER_SUBSTRINGS,
    TEST_SERVER_WORDS,
)

_CAMEL_LOWER_UPPER = re.compile(r"([a-z])([A-Z])")
_CAMEL_ACRONYM = re.compile(r"([A-Z]+)([A-Z][a-z])")
# A ".dev" web domain (getfran.dev) is not a development marker.
_DEV_DOMAIN = re.compile(r"(?<=[a-z0-9])\.dev\b")
_SEPARATORS = re.compile(r"[\W_]+")
_LETTER_DIGIT = re.compile(r"([a-z])(\d)")
_DIGIT_LETTER = re.compile(r"(\d)([a-z])")
# "test"/"dev" glued to a server-ish suffix: testsrv, devbuild, testbed.
_GLUED_PREFIX = re.compile(r"(?:test|dev)(?:servers?|srv|builds?|branch|phase|bed|lab|env)")


def _tokens(name: str) -> list[str]:
    s = _CAMEL_LOWER_UPPER.sub(r"\1 \2", name)
    s = _CAMEL_ACRONYM.sub(r"\1 \2", s)
    s = s.lower()
    s = _DEV_DOMAIN.sub(" ", s)
    s = _SEPARATORS.sub(" ", s)
    s = _LETTER_DIGIT.sub(r"\1 \2", s)
    s = _DIGIT_LETTER.sub(r"\1 \2", s)
    return s.split()


def _token_is_marker(token: str) -> bool:
    if token in TEST_SERVER_WORDS or _GLUED_PREFIX.fullmatch(token):
        return True
    if any(part in token for part in TEST_SERVER_SUBSTRINGS):
        return not token.startswith(TEST_SERVER_ENGLISH_PREFIX_EXCLUSIONS)
    # Name glued to "test" (bdtest, Sunrisetest), but not English words
    # ending in "test" (latest, fittest, contest).
    if len(token) > 4 and token.endswith("test"):
        return not token.endswith(TEST_SERVER_ENGLISH_SUFFIX_EXCLUSIONS)
    return False


def is_likely_test_server_name(name: str) -> bool:
    tokens = _tokens(str(name or "").strip())
    previous = ""
    for token in tokens:
        # "In Development" / "Under Development" describes a public server
        # that is still being built, not a test server.
        in_progress = token in TEST_SERVER_IN_PROGRESS_MARKERS and previous in TEST_SERVER_IN_PROGRESS_WORDS
        if not in_progress and _token_is_marker(token):
            return True
        previous = token
    return False
