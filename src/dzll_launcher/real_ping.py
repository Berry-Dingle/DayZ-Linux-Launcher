"""Real ping: show how a server will actually play.

Some hosting or DDoS-protection networks answer the A2S server query from a
nearby edge, so the query time looks far lower than the real distance to the
game server. Game traffic still goes to the real server.

This module holds the logic, with no GTK:

- ``IcmpProber`` sends one unprivileged ICMP echo (a datagram ICMP socket, which
  works when ``net.ipv4.ping_group_range`` includes the user). If the socket
  cannot be opened, the whole feature turns itself off.
- ``RealPingCache`` keeps a per-IP verdict (honest, proxied or blocked) on
  disk. Honest and blocked verdicts last 7 days. Proxied IPs are pinged again
  each session, because their real ping depends on the player's connection.
- ``GroupStats`` estimates a ping for IPs that do not answer ICMP, from servers
  in the same /24, then the same provider and city, city, provider and country,
  and country.
- ``JitterTracker`` lets an estimate move with the server's own A2S jitter.
- ``RealPingResolver.effective`` decides what ping to show.
- ``IcmpRunner`` runs probes on worker threads, rate limited.

Thresholds come from the 2026-12-07 full sweep (9,803 servers): 661 of the 662
fakes showed under 40 ms, honest servers' A2S time is rarely more than about
7 ms below ICMP, and fakes are a median 56 ms below.
"""

from __future__ import annotations

import os
import random
import socket
import statistics
import struct
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Iterable

from .atomic_json import atomic_write_json

CANDIDATE_ABS_MS = 40
CANDIDATE_REL = 0.7
FAKE_MIN_GAP_MS = 10
FAKE_RATIO = 0.7
VERDICT_TTL_S = 7 * 86400
CACHE_PRUNE_AGE_S = 30 * 86400
GROUP_MIN_MEMBERS = 3
GROUP_MAX_SPREAD_MS = 30.0
COUNTRY_FLOOR_MIN_MEMBERS = 5
JITTER_CLAMP_MS = 15
JITTER_WINDOW = 10
ICMP_TIMEOUT_S = 1.0
RUNNER_WORKERS = 16
RUNNER_MAX_PER_SECOND = 50

HONEST = "honest"
PROXIED = "proxied"
BLOCKED = "blocked"
VERDICTS = (HONEST, PROXIED, BLOCKED)


def is_fake(shown_ms: float, real_ms: float) -> bool:
    """True when the shown (A2S) ping is clearly lower than the real one."""
    try:
        shown = float(shown_ms)
        real = float(real_ms)
    except (TypeError, ValueError):
        return False
    if shown < 0 or real <= 0:
        return False
    return real - shown >= FAKE_MIN_GAP_MS and shown < FAKE_RATIO * real


def is_candidate(a2s_ms: float, estimate_ms: float | None = None) -> bool:
    """True when an A2S time is low enough that it could be answered by a proxy."""
    try:
        a2s = float(a2s_ms)
    except (TypeError, ValueError):
        return False
    if a2s < 0:
        return False
    if a2s < CANDIDATE_ABS_MS:
        return True
    return estimate_ms is not None and estimate_ms > 0 and a2s < CANDIDATE_REL * float(estimate_ms)


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


def subnet24(ip: str) -> str:
    return str(ip or "").rsplit(".", 1)[0]


# --------------------------------------------------------------------------
# ICMP
# --------------------------------------------------------------------------


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


class IcmpProber:
    """One ICMP echo per call, over an unprivileged datagram ICMP socket."""

    def __init__(self) -> None:
        self._available: bool | None = None

    def available(self) -> bool:
        if self._available is None:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
                sock.close()
                self._available = True
            except OSError:
                self._available = False
        return self._available

    def ping(self, ip: str, timeout: float = ICMP_TIMEOUT_S) -> float | None:
        """Round trip in ms, or None when there is no reply in time."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        except OSError:
            return None
        try:
            seq = random.randint(0, 0xFFFF)
            payload = os.urandom(8)
            # The kernel sets the identifier and the checksum is recomputed by
            # it too, but a correct one keeps strict stacks happy.
            header = struct.pack("!BBHHH", 8, 0, 0, 0, seq)
            packet = struct.pack("!BBHHH", 8, 0, _checksum(header + payload), 0, seq) + payload
            deadline = time.monotonic() + float(timeout)
            sent = time.monotonic()
            sock.sendto(packet, (ip, 0))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                sock.settimeout(remaining)
                try:
                    data, _addr = sock.recvfrom(1024)
                except socket.timeout:
                    return None
                if len(data) < 8:
                    continue
                kind, _code, _sum, _ident, reply_seq = struct.unpack("!BBHHH", data[:8])
                if kind == 0 and reply_seq == seq and data[8:16] == payload:
                    return (time.monotonic() - sent) * 1000.0
        except OSError:
            return None
        finally:
            sock.close()


class IcmpRunner:
    """Runs ICMP probes on worker threads, at most ``max_per_second`` sends.

    ``on_result(ip, ms_or_none)`` is called on the worker thread; the caller
    hands it back to its own main loop.
    """

    def __init__(
        self,
        prober: IcmpProber,
        on_result: Callable[[str, float | None], None],
        *,
        workers: int = RUNNER_WORKERS,
        max_per_second: float = RUNNER_MAX_PER_SECOND,
    ) -> None:
        self._prober = prober
        self._on_result = on_result
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dzll-icmp")
        self._interval = 1.0 / float(max_per_second) if max_per_second else 0.0
        self._lock = threading.Lock()
        self._next_send = 0.0
        self._pending: set[str] = set()
        self._closed = False

    def submit(self, ip: str) -> bool:
        ip = str(ip or "")
        with self._lock:
            if self._closed or not ip or ip in self._pending:
                return False
            self._pending.add(ip)
        self._executor.submit(self._run, ip)
        return True

    def pending(self) -> int:
        with self._lock:
            return len(self._pending)

    def _wait_turn(self) -> None:
        if not self._interval:
            return
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_send)
            self._next_send = start + self._interval
        delay = start - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _run(self, ip: str) -> None:
        result = None
        try:
            if not self._closed:
                self._wait_turn()
                result = self._prober.ping(ip)
        except Exception:
            result = None
        finally:
            with self._lock:
                self._pending.discard(ip)
                closed = self._closed
        if not closed:
            try:
                self._on_result(ip, result)
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------


class RealPingCache:
    """Per-IP verdicts, saved as JSON: ``{ip: {"v", "icmp", "t"}}``."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path
        self._data: dict[str, dict] = {}
        self._session_checked: set[str] = set()
        self._dirty = False

    def load(self) -> None:
        self._data = {}
        if not self.path:
            return
        try:
            import json

            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        for ip, rec in raw.items():
            if not isinstance(rec, dict) or rec.get("v") not in VERDICTS:
                continue
            try:
                icmp = rec.get("icmp")
                icmp = None if icmp is None else float(icmp)
                stamp = float(rec.get("t", 0))
            except (TypeError, ValueError):
                continue
            if icmp is not None and icmp <= 0:
                icmp = None
            self._data[str(ip)] = {"v": rec["v"], "icmp": icmp, "t": stamp}

    def save(self, now: float | None = None) -> None:
        if not self.path or not self._dirty:
            return
        now = time.time() if now is None else now
        keep = {ip: rec for ip, rec in self._data.items() if now - rec["t"] <= CACHE_PRUNE_AGE_S}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            atomic_write_json(self.path, keep, separators=(",", ":"), sort_keys=True)
            self._dirty = False
        except Exception:
            pass

    def get(self, ip: str) -> dict | None:
        return self._data.get(str(ip or ""))

    def record(self, ip: str, icmp_ms: float | None, verdict: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        ip = str(ip or "")
        self._data[ip] = {"v": verdict, "icmp": icmp_ms, "t": now}
        self._session_checked.add(ip)
        self._dirty = True

    def mark_checked(self, ip: str) -> None:
        """Count ``ip`` as probed this session without changing its record."""
        self._session_checked.add(str(ip or ""))

    def checked_this_session(self, ip: str) -> bool:
        return str(ip or "") in self._session_checked

    def needs_check(self, ip: str, a2s_ms: float, now: float | None = None, estimate_ms: float | None = None) -> bool:
        """True when ``ip`` should get an ICMP probe now."""
        if not is_candidate(a2s_ms, estimate_ms):
            return False
        now = time.time() if now is None else now
        rec = self.get(ip)
        if rec is None:
            return True
        if rec["v"] == PROXIED:
            return not self.checked_this_session(ip)
        if now - rec["t"] > VERDICT_TTL_S:
            return True
        # Evidence: an honest IP whose query time now falls clearly below its
        # real ping may have moved behind a proxy.
        if rec["v"] == HONEST and rec["icmp"] is not None and is_fake(a2s_ms, rec["icmp"]):
            return not self.checked_this_session(ip)
        return False

    def __len__(self) -> int:
        return len(self._data)


def verdict_for(a2s_ms: float | None, icmp_ms: float | None) -> str:
    if icmp_ms is None:
        return BLOCKED
    if a2s_ms is not None and is_fake(a2s_ms, icmp_ms):
        return PROXIED
    return HONEST


# --------------------------------------------------------------------------
# Session reliability
# --------------------------------------------------------------------------

GATE_UNKNOWN = "unknown"
GATE_RELIABLE = "reliable"
GATE_UNRELIABLE = "unreliable"
GATE_MIN_SAMPLE = 20
GATE_WINDOW = 40
GATE_MAX_FAIL_RATIO = 0.5


class ReliabilityGate:
    """Decides whether this session's ICMP results can be trusted.

    On a working connection roughly 12-21 % of probed IPs never answer. When
    far more fail (a VPN or firewall dropping echo requests), results say
    nothing about the servers, so the session learns nothing. Unreliable is
    sticky for the session.
    """

    def __init__(self) -> None:
        self.state = GATE_UNKNOWN
        self._recent: list[bool] = []
        self.answered = 0
        self.failed = 0

    def _fail_ratio(self) -> float:
        return self._recent.count(False) / len(self._recent) if self._recent else 0.0

    def add(self, answered: bool) -> str:
        if answered:
            self.answered += 1
        else:
            self.failed += 1
        if self.state == GATE_UNRELIABLE:
            return self.state
        self._recent.append(bool(answered))
        if len(self._recent) > GATE_WINDOW:
            self._recent.pop(0)
        if len(self._recent) >= GATE_MIN_SAMPLE:
            self.state = GATE_UNRELIABLE if self._fail_ratio() > GATE_MAX_FAIL_RATIO else GATE_RELIABLE
        return self.state

    def finalize(self) -> str:
        """Decide from a small sample (end of the startup check)."""
        if self.state == GATE_UNKNOWN and self._recent:
            self.state = GATE_UNRELIABLE if self._fail_ratio() > GATE_MAX_FAIL_RATIO else GATE_RELIABLE
        return self.state


# --------------------------------------------------------------------------
# Estimates
# --------------------------------------------------------------------------


# Wide close-neighbour groups (same /24, or same provider + city) fall back to
# their 10th percentile instead of being skipped.
LOW_EDGE_LEVELS = ("/24", "asn+city")
LOW_EDGE_MIN_MEMBERS = 5


class GroupStats:
    """Ping estimates from the player's own ICMP measurements of other servers.

    ``entries`` are ``(ip, country, city, asn, icmp_ms)``; entries with no
    ICMP time are skipped.
    """

    def __init__(self, entries: Iterable[tuple]) -> None:
        self._levels: dict[str, dict] = {"/24": {}, "asn+city": {}, "city": {}, "asn+country": {}, "country": {}}
        self._ips_seen: dict[str, float] = {}
        for ip, country, city, asn, value in entries:
            if value is None:
                continue
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value <= 0:
                continue
            ip = str(ip or "")
            if ip in self._ips_seen:
                continue  # one sample per IP
            self._ips_seen[ip] = value
            for name, key in self._keys(ip, country, city, asn):
                self._levels[name].setdefault(key, []).append((ip, value))
        self._country_floor: dict[str, float] = {}
        self._country_median: dict[str, float] = {}
        for cc, members in self._levels["country"].items():
            vals = [v for _ip, v in members]
            if len(vals) >= COUNTRY_FLOOR_MIN_MEMBERS:
                self._country_floor[cc] = _percentile(vals, 0.1)
                self._country_median[cc] = statistics.median(vals)

    @staticmethod
    def _keys(ip, country, city, asn):
        cc = str(country or "").strip().upper() or None
        city = str(city or "").strip() or None
        try:
            asn = int(asn) if asn not in (None, "") else None
        except (TypeError, ValueError):
            asn = None
        keys = [("/24", subnet24(ip))]
        if asn and city and cc:
            keys.append(("asn+city", (asn, city, cc)))
        if city and cc:
            keys.append(("city", (city, cc)))
        if asn and cc:
            keys.append(("asn+country", (asn, cc)))
        if cc:
            keys.append(("country", cc))
        return keys

    def estimate(self, ip, country, city, asn, *, exclude_self: bool = True) -> tuple[str | None, float | None]:
        ip = str(ip or "")
        for name, key in self._keys(ip, country, city, asn):
            members = self._levels[name].get(key) or []
            vals = [v for (member, v) in members if not (exclude_self and member == ip)]
            need = 1 if name == "/24" else GROUP_MIN_MEMBERS
            if len(vals) < need:
                continue
            if len(vals) >= 3 and _percentile(vals, 0.9) - _percentile(vals, 0.1) > GROUP_MAX_SPREAD_MS:
                if name in LOW_EDGE_LEVELS and len(vals) >= LOW_EDGE_MIN_MEMBERS:
                    # Close neighbours split across sites: the low edge is the
                    # most we can safely claim, and it can only err low.
                    return name, float(_percentile(vals, 0.1))
                continue
            return name, float(statistics.median(vals))
        return None, None

    def country_floor(self, country) -> float | None:
        return self._country_floor.get(str(country or "").strip().upper())

    def country_median(self, country) -> float | None:
        return self._country_median.get(str(country or "").strip().upper())


class JitterTracker:
    """Recent A2S samples per server, for moving an estimate with real jitter."""

    def __init__(self, window: int = JITTER_WINDOW) -> None:
        self._window = window
        self._samples: dict[str, deque] = {}

    def add(self, key: str, a2s_ms: float) -> None:
        try:
            value = float(a2s_ms)
        except (TypeError, ValueError):
            return
        if value < 0:
            return
        self._samples.setdefault(key, deque(maxlen=self._window)).append(value)

    def typical(self, key: str) -> float | None:
        """The median of recent samples, once there are at least 3."""
        samples = self._samples.get(key)
        if not samples or len(samples) < 3:
            return None
        return float(statistics.median(samples))

    def offset(self, key: str, a2s_ms: float) -> float:
        typical = self.typical(key)
        if typical is None:
            return 0.0
        delta = float(a2s_ms) - typical
        return max(-JITTER_CLAMP_MS, min(JITTER_CLAMP_MS, delta))

    def forget(self, key: str) -> None:
        self._samples.pop(key, None)


# --------------------------------------------------------------------------
# Decision
# --------------------------------------------------------------------------


class RealPingResolver:
    """Decides the ping to show for one server."""

    def __init__(self, cache: RealPingCache) -> None:
        self.cache = cache
        self.stats = GroupStats(())
        self.jitter = JitterTracker()

    def set_stats(self, stats: GroupStats) -> None:
        self.stats = stats

    def honest_value(self, ip: str) -> float | None:
        """The value this IP adds to the group statistics: its measured ICMP time.

        A2S times are not used: on some hosts they carry 20-40 ms of game-loop
        delay, which would make honest neighbours look faked.
        """
        rec = self.cache.get(ip)
        if rec is not None and rec["icmp"] is not None:
            return rec["icmp"]
        return None

    def effective(self, key: str, ip: str, country, city, asn, a2s_ms: int) -> int:
        """The ping to show. ``a2s_ms`` < 0 means offline and passes through."""
        try:
            a2s = int(a2s_ms)
        except (TypeError, ValueError):
            return a2s_ms
        if a2s < 0:
            return a2s
        rec = self.cache.get(ip)
        # Decide on the server's typical query time, so one slow reply does not
        # flip a proxied server back to its raw value for a tick.
        base = self.jitter.typical(key)
        base = a2s if base is None else base
        if rec is not None and rec["icmp"] is not None and rec["v"] in (PROXIED, HONEST):
            # Verdicts are per IP, but servers sharing an IP can differ (one
            # query port behind a proxy, another not), so check this server.
            if is_fake(base, rec["icmp"]):
                return int(round(rec["icmp"]))
            return a2s
        if rec is None or rec["v"] != BLOCKED:
            return a2s  # not checked yet
        _level, estimate = self.stats.estimate(ip, country, city, asn)
        if not is_candidate(base, estimate):
            return a2s
        jitter = self.jitter.offset(key, a2s)
        if estimate is not None and is_fake(base, estimate):
            return max(1, int(round(estimate + jitter)))
        floor = self.stats.country_floor(country)
        median = self.stats.country_median(country)
        if floor is not None and median is not None and is_fake(base, floor):
            return max(1, int(round(median + jitter)))
        return a2s
