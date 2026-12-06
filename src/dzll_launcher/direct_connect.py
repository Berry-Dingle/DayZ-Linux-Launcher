# direct_connect.py
"""Network side of Direct Connect: find a server by ip:gameport and check it.

1. Query port: Steam's keyless ``ISteamApps/GetServersAtAddress`` lists the
   servers registered at an IP with their game and query ports.
2. Identity: A2S_INFO on the query port; the game port the server reports
   must equal the one the user entered.
3. Mods: A2S_RULES decoded by ``dayz_rules`` and judged by the Direct
   Connect policy.

Blocking calls only; run them off the GTK thread. The vendored a2s client
already ignores datagrams from any address other than the queried one.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .dayz_rules import (
    VERDICT_DECODE_FAILED,
    VERDICT_INCOMPLETE,
    DirectConnectModVerdict,
    assess_direct_connect_rules,
)
from .db import DB_USER_AGENT
from .server_endpoint import ServerEndpointValidationError, normalize_server_endpoint

logger = logging.getLogger(__name__)

DAYZ_APPID = 221100
STEAM_SERVERS_AT_ADDRESS_URL = "https://api.steampowered.com/ISteamApps/GetServersAtAddress/v1/"
STEAM_LOOKUP_TIMEOUT_SECS = 8.0
A2S_INFO_TIMEOUT_SECS = 3.0
A2S_RULES_TIMEOUT_SECS = 4.0
# A missing mod chunk is a one-off glitch (UC: 2 in ~417,000 polls; the next
# poll was complete), so the mod list is asked for up to this many times.
A2S_RULES_ATTEMPTS = 3
A2S_RULES_RETRY_DELAY_SECS = 0.5
# Verdicts worth asking again for; the others describe the server's list.
_RETRYABLE_VERDICTS = frozenset({VERDICT_DECODE_FAILED, VERDICT_INCOMPLETE})
_MAX_STEAM_RESPONSE_BYTES = 256 * 1024


def parse_direct_connect_address(text: str) -> tuple[str, int] | None:
    """``"a.b.c.d:port"`` -> (ip, game port); None when not strict IPv4:port."""
    text = (text or "").strip()
    ip_part, sep, port_part = text.rpartition(":")
    if not sep or not ip_part.strip() or not port_part.strip().isdigit():
        return None
    try:
        ip, gport, _qport = normalize_server_endpoint(ip_part.strip(), int(port_part), int(port_part))
    except (AttributeError, ValueError, ServerEndpointValidationError):
        return None
    return ip, gport


def parse_query_port(text: str) -> int | None:
    text = (text or "").strip()
    if not text.isdigit():
        return None
    port = int(text)
    return port if 1 <= port <= 65535 else None


# --- Steam query-port lookup ------------------------------------------------

LOOKUP_FOUND = "found"
LOOKUP_NOT_LISTED = "not_listed"      # Steam answered; no DayZ server on that game port
LOOKUP_AMBIGUOUS = "ambiguous"        # several query ports for one game port
LOOKUP_UNREACHABLE = "unreachable"    # network error or an unusable answer


@dataclass(frozen=True)
class QueryPortLookup:
    status: str
    qport: int = 0
    detail: str = ""


def _default_fetch(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": DB_USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(_MAX_STEAM_RESPONSE_BYTES + 1)


def query_port_from_steam_response(payload: bytes, ip: str, gport: int) -> QueryPortLookup:
    try:
        document = json.loads(payload.decode("utf-8"))
        response = document["response"]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return QueryPortLookup(LOOKUP_UNREACHABLE, detail="Steam sent an unreadable answer")
    if not isinstance(response, dict) or response.get("success") is not True:
        return QueryPortLookup(LOOKUP_UNREACHABLE, detail="Steam did not answer the lookup")
    servers = response.get("servers", [])
    if not isinstance(servers, list):
        return QueryPortLookup(LOOKUP_UNREACHABLE, detail="Steam sent an unreadable answer")
    qports: set[int] = set()
    for entry in servers:
        if not isinstance(entry, dict):
            continue
        if entry.get("appid") != DAYZ_APPID or entry.get("gameport") != gport:
            continue
        addr_ip, sep, addr_port = str(entry.get("addr") or "").rpartition(":")
        if not sep or addr_ip != ip or not addr_port.isdigit():
            continue
        port = int(addr_port)
        if 1 <= port <= 65535:
            qports.add(port)
    if not qports:
        return QueryPortLookup(LOOKUP_NOT_LISTED)
    if len(qports) > 1:
        return QueryPortLookup(
            LOOKUP_AMBIGUOUS, detail="Steam lists more than one query port: "
            + ", ".join(str(p) for p in sorted(qports)),
        )
    return QueryPortLookup(LOOKUP_FOUND, qport=qports.pop())


def lookup_query_port(ip: str, gport: int, *, timeout: float = STEAM_LOOKUP_TIMEOUT_SECS,
                      fetch: Callable[[str, float], bytes] | None = None) -> QueryPortLookup:
    """Ask Steam which query port belongs to ``ip:gport``. Sends only the IP."""
    url = STEAM_SERVERS_AT_ADDRESS_URL + "?" + urllib.parse.urlencode({"addr": ip})
    try:
        payload = (fetch or _default_fetch)(url, timeout)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning("Direct Connect Steam lookup failed for %s: %s", ip, exc)
        return QueryPortLookup(
            LOOKUP_UNREACHABLE,
            detail="Could not reach Steam. Check your internet connection and try again.",
        )
    if len(payload) > _MAX_STEAM_RESPONSE_BYTES:
        return QueryPortLookup(LOOKUP_UNREACHABLE, detail="Steam's answer was too large")
    return query_port_from_steam_response(payload, ip, gport)


# --- A2S checks ---------------------------------------------------------------

PROBE_OK = "ok"
PROBE_NO_ANSWER = "no_answer"          # A2S_INFO timed out or failed
PROBE_WRONG_SERVER = "wrong_server"    # reported game port differs
PROBE_MODS_UNAVAILABLE = "mods_unavailable"   # A2S_RULES failed, unreadable or incomplete every time
PROBE_MODS_BLOCKED = "mods_blocked"    # policy refused the mod list


@dataclass(frozen=True)
class ServerProbe:
    status: str
    ip: str
    gport: int
    qport: int
    name: str = ""
    map: str = ""
    players: int = 0
    max_players: int = 0
    password: bool = False
    reported_gport: int | None = None
    verdict: DirectConnectModVerdict | None = None
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status == PROBE_OK


def _a2s():
    from . import a2s
    return a2s


def probe_server(ip: str, gport: int, qport: int, *,
                 info_timeout: float = A2S_INFO_TIMEOUT_SECS,
                 rules_timeout: float = A2S_RULES_TIMEOUT_SECS,
                 rules_attempts: int = A2S_RULES_ATTEMPTS,
                 retry_delay: float = A2S_RULES_RETRY_DELAY_SECS,
                 a2s_module=None, sleep: Callable[[float], None] = time.sleep) -> ServerProbe:
    """A2S_INFO identity check, then A2S_RULES mod list.

    The mod list is asked for up to ``rules_attempts`` times while the query
    fails, cannot be decoded or arrives with a chunk missing. A cut-off list,
    unidentified mods or no mod payload are not retried.
    """
    a2s = a2s_module or _a2s()
    base = dict(ip=ip, gport=gport, qport=qport)
    try:
        info = a2s.info((ip, int(qport)), timeout=float(info_timeout))
    except Exception as exc:  # timeouts, refused, malformed replies
        return ServerProbe(PROBE_NO_ANSWER, detail=str(exc) or type(exc).__name__, **base)
    reported = getattr(info, "port", None)
    reported = int(reported) if isinstance(reported, int) and reported > 0 else None
    fields = dict(
        name=str(getattr(info, "server_name", "") or "").strip(),
        map=str(getattr(info, "map_name", "") or "").strip(),
        players=int(getattr(info, "player_count", 0) or 0),
        max_players=int(getattr(info, "max_players", 0) or 0),
        password=bool(getattr(info, "password_protected", False)),
        reported_gport=reported,
    )
    if reported is not None and reported != int(gport):
        return ServerProbe(
            PROBE_WRONG_SERVER,
            detail=f"the server on that query port uses game port {reported}",
            **base, **fields,
        )
    attempts = max(1, int(rules_attempts))
    failure: ServerProbe | None = None
    for attempt in range(attempts):
        if attempt:
            sleep(float(retry_delay))
        try:
            rules = a2s.rules((ip, int(qport)), timeout=float(rules_timeout), encoding=None)
        except Exception as exc:
            failure = ServerProbe(PROBE_MODS_UNAVAILABLE, detail=str(exc) or type(exc).__name__,
                                  **base, **fields)
            continue
        verdict = assess_direct_connect_rules(rules)
        if verdict.ok:
            return ServerProbe(PROBE_OK, verdict=verdict, **base, **fields)
        if verdict.status not in _RETRYABLE_VERDICTS:
            return ServerProbe(PROBE_MODS_BLOCKED, verdict=verdict, detail=verdict.detail,
                               **base, **fields)
        failure = ServerProbe(PROBE_MODS_UNAVAILABLE, verdict=verdict, detail=verdict.detail,
                              **base, **fields)
    return failure


def recheck_saved_server(ip: str, gport: int, qport: int, qport_source: str, *,
                         probe=None, lookup=None) -> tuple[ServerProbe, str]:
    """Check a saved custom server again (no UI), as a rejoin does.

    Probes the saved query port; when the server does not answer there or a
    different server does, asks Steam for the port again and probes that.
    Returns ``(probe, qport_source)`` for the probe that decides.
    """
    probe = probe or probe_server
    lookup = lookup or lookup_query_port
    first = probe(ip, gport, qport)
    if first.status not in (PROBE_NO_ANSWER, PROBE_WRONG_SERVER):
        return first, qport_source
    found = lookup(ip, gport)
    if found.status != LOOKUP_FOUND or found.qport is None or int(found.qport) == int(qport):
        return first, qport_source
    return probe(ip, gport, int(found.qport)), "steam"
