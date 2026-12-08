"""Window glue for real ping (see real_ping.py for the logic).

- ``register_row`` records each server's IP, country, city and provider from
  the DB.
- ``effective(k, a2s_ms)`` is called where live A2S results are applied, and
  gives the ping to show.
- ``start_startup_check`` runs once the startup A2S sweep is done: it probes
  every IP whose A2S time looks low enough to be proxied, unless a cached
  verdict still holds.
- ``visible_tick(keys)`` runs with each browser-live tick: proxied servers in
  view get one fresh ICMP echo, so their real ping moves naturally.
- ICMP results come back on worker threads and are applied on the main loop
  through ``GLib.idle_add``; ``write_ping(obj, k, ms)`` (from the window)
  writes the row.

If unprivileged ICMP is not available, everything here is a no-op and DZLL
behaves as before.
"""

from __future__ import annotations

import os
import time
from typing import Callable

from . import real_ping as rp

CACHE_FILENAME = "real_ping.json"
STATS_REBUILD_MIN_INTERVAL_S = 2.0
WRITE_DAMPEN_MS = 3


class RealPingController:
    def __init__(
        self,
        cache_dir: str,
        *,
        get_obj: Callable[[str], object],
        write_ping: Callable[[object, str, int], None],
        idle_add: Callable,
        on_startup_check_done: Callable[[], None] | None = None,
        prober: rp.IcmpProber | None = None,
        runner_factory: Callable | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._prober = prober or rp.IcmpProber()
        self.enabled = bool(self._prober.available())
        self.cache = rp.RealPingCache(os.path.join(cache_dir, CACHE_FILENAME) if cache_dir else None)
        self.resolver = rp.RealPingResolver(self.cache)
        self._get_obj = get_obj
        self._write_ping = write_ping
        self._idle_add = idle_add
        self._on_startup_check_done = on_startup_check_done
        self._log = log or (lambda _msg: None)
        self._geo: dict[str, tuple] = {}         # key -> (ip, country, city, asn)
        self._raw: dict[str, int] = {}           # key -> last A2S time
        self._ip_keys: dict[str, set] = {}       # ip -> keys
        self._ip_geo: dict[str, tuple] = {}      # ip -> (country, city, asn)
        self._stats_dirty = True
        self._stats_built_at = 0.0
        self._startup_pending: set[str] = set()
        self._startup_started = False
        self._startup_submitting = False
        self._startup_done = False
        self._startup_started_at = 0.0
        self._startup_stats = {"probed": 0, "blocked": 0, "proxied": 0}
        self._startup_ips: set[str] = set()
        # Results wait here until the gate decides whether pings work at all.
        self._gate = rp.ReliabilityGate()
        self._held: list[tuple] = []
        self._closed = False
        self._runner = None
        if self.enabled:
            self.cache.load()
            factory = runner_factory or (lambda on_result: rp.IcmpRunner(self._prober, on_result))
            self._runner = factory(self._on_worker_result)

    # ---- rows ---------------------------------------------------------------

    def register_row(self, key: str, ip, country, city, asn) -> None:
        ip = str(ip or "")
        try:
            asn = int(asn) if asn not in (None, "") else None
        except (TypeError, ValueError):
            asn = None
        city = str(city).strip() if city else None
        country = str(country or "").strip().upper() or None
        old = self._geo.get(key)
        if old and old[0] != ip:
            self._ip_keys.get(old[0], set()).discard(key)
        self._geo[key] = (ip, country, city, asn)
        self._ip_keys.setdefault(ip, set()).add(key)
        self._ip_geo[ip] = (country, city, asn)
        self._stats_dirty = True

    def initial_ping(self, ip, db_ping: int) -> int:
        """Row creation: a cached proxied verdict applies at once."""
        if not self.enabled:
            return db_ping
        rec = self.cache.get(ip)
        try:
            db_ping = int(db_ping)
        except (TypeError, ValueError):
            return db_ping
        if db_ping >= 0 and rec is not None and rec["icmp"] is not None and rp.is_fake(db_ping, rec["icmp"]):
            return int(round(rec["icmp"]))
        return db_ping

    # ---- live results -------------------------------------------------------

    def last_raw(self, key: str) -> int | None:
        """The last A2S time seen for ``key`` (before any correction)."""
        return self._raw.get(key) if self.enabled else None

    def effective(self, key: str, a2s_ms: int) -> int:
        if not self.enabled:
            return a2s_ms
        try:
            a2s = int(a2s_ms)
        except (TypeError, ValueError):
            return a2s_ms
        geo = self._geo.get(key)
        if geo is None or a2s < 0:
            return a2s
        self._raw[key] = a2s
        self.resolver.jitter.add(key, a2s)
        self._maybe_rebuild_stats()
        ip, country, city, asn = geo
        return self.resolver.effective(key, ip, country, city, asn, a2s)

    def _maybe_rebuild_stats(self, force: bool = False) -> None:
        if not self._stats_dirty and not force:
            return
        now = time.monotonic()
        if not force and now - self._stats_built_at < STATS_REBUILD_MIN_INTERVAL_S:
            return
        entries = (
            (ip, geo[0], geo[1], geo[2], self.resolver.honest_value(ip))
            for ip, geo in self._ip_geo.items()
        )
        self.resolver.set_stats(rp.GroupStats(entries))
        self._stats_dirty = False
        self._stats_built_at = now

    # ---- probing ------------------------------------------------------------

    def _ip_typical_a2s(self, ip: str) -> int | None:
        """The lowest typical A2S time among servers on ``ip``."""
        values = []
        for key in self._ip_keys.get(ip, ()):
            typical = self.resolver.jitter.typical(key)
            if typical is None:
                typical = self._raw.get(key)
            if typical is not None and typical >= 0:
                values.append(typical)
        return min(values) if values else None

    def _ip_needs_check(self, ip: str, now: float) -> bool:
        a2s = self._ip_typical_a2s(ip)
        if a2s is None:
            return False
        country, city, asn = self._ip_geo.get(ip, (None, None, None))
        _level, estimate = self.resolver.stats.estimate(ip, country, city, asn)
        return self.cache.needs_check(ip, a2s, now, estimate)

    def start_startup_check(self) -> int:
        """Probe every IP that needs it, once per session. Returns the count queued."""
        if not self.enabled or self._closed or self._startup_started:
            return 0
        self._startup_started = True
        self._startup_started_at = time.monotonic()
        self._maybe_rebuild_stats(force=True)
        now = time.time()
        to_probe = [ip for ip in list(self._ip_keys) if self._ip_needs_check(ip, now)]
        # Track every IP before submitting any: a result can come back at once.
        self._startup_pending = set(to_probe)
        self._startup_ips = set(to_probe)
        self._startup_submitting = True
        queued = 0
        try:
            for ip in to_probe:
                if self._runner.submit(ip):
                    queued += 1
                else:
                    self._startup_pending.discard(ip)
        finally:
            self._startup_submitting = False
        self._log(f"[REAL-PING] startup check queued={queued} cached={len(self.cache)}")
        if not self._startup_pending:
            self._complete_startup_check()
        return queued

    def visible_tick(self, keys) -> int:
        """One fresh ICMP echo for proxied servers in view, plus any unchecked candidates."""
        if not self.enabled or self._closed or self._gate.state == rp.GATE_UNRELIABLE:
            return 0
        now = time.time()
        queued = 0
        for ip in {self._geo[k][0] for k in keys if k in self._geo}:
            rec = self.cache.get(ip)
            if rec is not None and rec["v"] == rp.PROXIED:
                due = True
            else:
                due = self._ip_needs_check(ip, now)
            if due and self._runner.submit(ip):
                queued += 1
        return queued

    def _on_worker_result(self, ip: str, ms) -> None:
        if self._closed:
            return
        try:
            self._idle_add(self._apply_result, ip, ms)
        except Exception:
            pass

    def _apply_result(self, ip: str, ms) -> bool:
        if self._closed:
            return False
        before = self._gate.state
        state = self._gate.add(ms is not None)
        if state == rp.GATE_UNKNOWN:
            self._held.append((ip, ms))
        else:
            if before != state:
                self._on_gate_decided(before, state)
            if state == rp.GATE_RELIABLE:
                self._commit_result(ip, ms)
        if ip in self._startup_pending:
            self._startup_pending.discard(ip)
            if not self._startup_pending and not self._startup_submitting:
                self._complete_startup_check()
        return False

    def _on_gate_decided(self, before: str, state: str) -> None:
        held, self._held = self._held, []
        if state == rp.GATE_RELIABLE:
            for held_ip, held_ms in held:
                self._commit_result(held_ip, held_ms)
            return
        gate = self._gate
        self._log(
            f"[REAL-PING] pings unreliable this session answered={gate.answered} "
            f"failed={gate.failed}; nothing learned, cached results kept"
        )

    def _commit_result(self, ip: str, ms) -> None:
        rec = self.cache.get(ip)
        if ms is None and rec is not None and rec["icmp"] is not None:
            # One missed echo never overwrites a real ping we already know.
            self.cache.mark_checked(ip)
            return
        verdict = rp.verdict_for(self._ip_typical_a2s(ip), ms)
        self.cache.record(ip, ms, verdict)
        self._stats_dirty = True
        if ip in self._startup_ips:
            self._startup_stats["probed"] += 1
            if verdict == rp.BLOCKED:
                self._startup_stats["blocked"] += 1
            elif verdict == rp.PROXIED:
                self._startup_stats["proxied"] += 1
        self._refresh_ip_rows(ip)

    def _refresh_ip_rows(self, ip: str) -> None:
        keys = list(self._ip_keys.get(ip, ()))
        if not keys:
            return
        self._maybe_rebuild_stats()
        self._refresh_keys(keys)

    def _refresh_all_rows(self) -> None:
        self._refresh_keys([k for k in self._raw])

    def _refresh_keys(self, keys) -> None:
        for key in keys:
            raw = self._raw.get(key)
            geo = self._geo.get(key)
            if raw is None or geo is None:
                continue
            obj = self._get_obj(key)
            if obj is None:
                continue
            ip, country, city, asn = geo
            value = self.resolver.effective(key, ip, country, city, asn, raw)
            try:
                current = int(getattr(obj, "ping", -1))
            except (TypeError, ValueError):
                current = -1
            if current < 0 or value < 0:
                continue
            if abs(value - current) < WRITE_DAMPEN_MS:
                continue
            self._write_ping(obj, key, value)

    def _complete_startup_check(self) -> None:
        if self._startup_done:
            return
        before = self._gate.state
        state = self._gate.finalize()
        if before != state:
            self._on_gate_decided(before, state)
        self._startup_done = True
        self._maybe_rebuild_stats(force=True)
        self._refresh_all_rows()
        self._finish_startup_check()

    def _finish_startup_check(self) -> None:
        elapsed = time.monotonic() - self._startup_started_at if self._startup_started_at else 0.0
        stats = self._startup_stats
        self._log(
            f"[REAL-PING] startup check done probed={stats['probed']} proxied={stats['proxied']} "
            f"blocked={stats['blocked']} pings={self._gate.state} elapsed={elapsed:.1f}s"
        )
        self.cache.save()
        if self._on_startup_check_done is not None:
            try:
                self._on_startup_check_done()
            except Exception:
                pass

    # ---- lifecycle ----------------------------------------------------------

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._runner is not None:
            self._runner.shutdown()
        if self.enabled:
            self.cache.save()
