"""Real ping logic (real_ping.py): thresholds, cache, estimates, decision."""

import json
import threading

import pytest

from dzll_launcher import real_ping as rp


# --- thresholds --------------------------------------------------------------

@pytest.mark.parametrize(
    ("shown", "real", "fake"),
    [
        (15, 105, True),     # KarmaKrew NA from the UK
        (7, 202, True),
        (40, 70, True),      # gap 30, 40 < 49
        (15, 30, False),     # gap 15: small slip on a low ping
        (50, 70, False),     # gap 20 but 50 >= 49
        (90, 100, False),
        (110, 100, False),   # A2S above ICMP is normal
        (-1, 100, False),
        (10, None, False),
    ],
)
def test_is_fake(shown, real, fake):
    assert rp.is_fake(shown, real) is fake


@pytest.mark.parametrize(
    ("a2s", "estimate", "candidate"),
    [
        (39, None, True),
        (40, None, False),
        (150, 300, True),    # far from Europe: under 0.7 x estimate
        (250, 300, False),
        (-1, None, False),
        ("x", None, False),
    ],
)
def test_is_candidate(a2s, estimate, candidate):
    assert rp.is_candidate(a2s, estimate) is candidate


def test_verdict_for():
    assert rp.verdict_for(15, 105) == rp.PROXIED
    assert rp.verdict_for(30, 28) == rp.HONEST
    assert rp.verdict_for(15, None) == rp.BLOCKED


# --- cache -------------------------------------------------------------------

def test_cache_round_trip_and_prune(tmp_path):
    path = tmp_path / "real_ping.json"
    cache = rp.RealPingCache(str(path))
    cache.record("1.1.1.1", 105.0, rp.PROXIED, now=1000)
    cache.record("2.2.2.2", None, rp.BLOCKED, now=1000)
    cache.record("3.3.3.3", 20.0, rp.HONEST, now=1000 - rp.CACHE_PRUNE_AGE_S - 1)
    cache.save(now=1000)

    loaded = rp.RealPingCache(str(path))
    loaded.load()
    assert loaded.get("1.1.1.1") == {"v": rp.PROXIED, "icmp": 105.0, "t": 1000}
    assert loaded.get("2.2.2.2")["v"] == rp.BLOCKED
    assert loaded.get("3.3.3.3") is None  # pruned
    assert not loaded.checked_this_session("1.1.1.1")


def test_cache_ignores_bad_records(tmp_path):
    path = tmp_path / "real_ping.json"
    path.write_text(json.dumps({
        "1.1.1.1": {"v": "nope", "icmp": 1, "t": 1},
        "2.2.2.2": "junk",
        "3.3.3.3": {"v": "honest", "icmp": "bad", "t": 1},
        "4.4.4.4": {"v": "honest", "icmp": -5, "t": 1},
    }))
    cache = rp.RealPingCache(str(path))
    cache.load()
    assert cache.get("1.1.1.1") is None
    assert cache.get("2.2.2.2") is None
    assert cache.get("3.3.3.3") is None
    assert cache.get("4.4.4.4")["icmp"] is None


def test_cache_unreadable_file_is_empty(tmp_path):
    path = tmp_path / "real_ping.json"
    path.write_text("{not json")
    cache = rp.RealPingCache(str(path))
    cache.load()
    assert len(cache) == 0


def test_needs_check_rules():
    now = 10_000_000
    cache = rp.RealPingCache()
    assert cache.needs_check("9.9.9.9", 15, now) is True        # unknown candidate
    assert cache.needs_check("9.9.9.9", 80, now) is False       # not a candidate

    cache._data["1.1.1.1"] = {"v": rp.PROXIED, "icmp": 105.0, "t": now}
    assert cache.needs_check("1.1.1.1", 15, now) is True        # proxied: once per session
    cache.record("1.1.1.1", 104.0, rp.PROXIED, now=now)
    assert cache.needs_check("1.1.1.1", 15, now) is False

    cache._data["2.2.2.2"] = {"v": rp.HONEST, "icmp": 20.0, "t": now - 3600}
    assert cache.needs_check("2.2.2.2", 22, now) is False       # fresh honest
    cache._data["2.2.2.2"]["t"] = now - rp.VERDICT_TTL_S - 1
    assert cache.needs_check("2.2.2.2", 22, now) is True        # expired

    cache._data["3.3.3.3"] = {"v": rp.HONEST, "icmp": 100.0, "t": now}
    assert cache.needs_check("3.3.3.3", 15, now) is True        # evidence of a new proxy
    cache._data["4.4.4.4"] = {"v": rp.BLOCKED, "icmp": None, "t": now}
    assert cache.needs_check("4.4.4.4", 15, now) is False       # fresh blocked


# --- estimates ---------------------------------------------------------------

def _stats():
    entries = [
        # Chicago, provider 400529: 100-110 ms
        ("172.111.51.10", "US", "Chicago", 400529, 104),
        ("172.111.52.10", "US", "Chicago", 400529, 106),
        ("172.111.53.10", "US", "Chicago", 400529, 108),
        # same /24 as the blocked server below
        ("10.0.0.5", "US", "Dallas", 1, 120),
        # US country spread is wide (80-150)
        ("20.0.0.1", "US", "New York", 2, 80),
        ("20.0.1.1", "US", "Seattle", 3, 150),
        ("20.0.2.1", "US", "Miami", 4, 115),
        ("20.0.3.1", "US", "Denver", 5, 130),
        # Germany tight
        ("30.0.0.1", "DE", "Frankfurt", 6, 24),
        ("30.0.1.1", "DE", "Berlin", 7, 26),
        ("30.0.2.1", "DE", "Munich", 8, 28),
        ("30.0.3.1", "DE", "Hamburg", 9, 25),
        ("30.0.4.1", "DE", None, 10, 27),
        (None, "DE", None, None, None),  # ignored
    ]
    return rp.GroupStats(entries)


def test_estimate_levels():
    stats = _stats()
    assert stats.estimate("10.0.0.99", "US", "Dallas", 1) == ("/24", 120.0)
    assert stats.estimate("172.111.99.1", "US", "Chicago", 400529) == ("asn+city", 106.0)
    level, value = stats.estimate("40.0.0.1", "DE", "Leipzig", 99)
    assert level == "country" and value == 26.0
    # US country spread is too wide, and no tighter group exists
    assert stats.estimate("50.0.0.1", "US", "Boise", 77) == (None, None)


def test_estimate_excludes_self():
    stats = rp.GroupStats([("10.0.0.5", "US", "Dallas", 1, 120)])
    assert stats.estimate("10.0.0.5", "US", "Dallas", 1) == (None, None)


def test_country_floor_and_median():
    stats = _stats()
    assert stats.country_floor("us") == 80.0
    assert stats.country_median("US") is not None
    assert stats.country_floor("FR") is None


def test_jitter_offset_is_clamped():
    jt = rp.JitterTracker()
    assert jt.offset("k", 20) == 0.0
    for value in (15, 16, 15, 17, 15):
        jt.add("k", value)
    assert jt.offset("k", 18) == pytest.approx(3.0)
    assert jt.offset("k", 90) == rp.JITTER_CLAMP_MS
    assert jt.offset("k", -100) == -rp.JITTER_CLAMP_MS


# --- decision ----------------------------------------------------------------

def _resolver():
    cache = rp.RealPingCache()
    resolver = rp.RealPingResolver(cache)
    resolver.set_stats(_stats())
    return resolver, cache


def test_effective_proxied_shows_real_ping():
    resolver, cache = _resolver()
    cache.record("172.111.51.131", 105.4, rp.PROXIED)
    assert resolver.effective("k", "172.111.51.131", "US", "Chicago", 400529, 15) == 105


def test_effective_honest_and_unchecked_keep_a2s():
    resolver, cache = _resolver()
    cache.record("5.5.5.5", 18.0, rp.HONEST)
    assert resolver.effective("k", "5.5.5.5", "GB", "London", 1, 21) == 21
    assert resolver.effective("k", "6.6.6.6", "GB", "London", 1, 21) == 21  # unchecked
    assert resolver.effective("k", "7.7.7.7", "US", "Chicago", 400529, 120) == 120  # not candidate


def test_effective_offline_passes_through():
    resolver, _cache = _resolver()
    assert resolver.effective("k", "1.2.3.4", "US", None, None, -1) == -1


def test_effective_blocked_uses_group_estimate():
    resolver, cache = _resolver()
    cache.record("172.111.60.5", None, rp.BLOCKED)
    assert resolver.effective("k", "172.111.60.5", "US", "Chicago", 400529, 12) == 106


def test_effective_blocked_honest_low_ping_unchanged():
    resolver, cache = _resolver()
    cache.record("30.9.9.9", None, rp.BLOCKED)
    # a German server at 22 ms is believable from where the player is
    assert resolver.effective("k", "30.9.9.9", "DE", "Leipzig", 99, 22) == 22


def test_effective_blocked_country_floor_fallback():
    resolver, cache = _resolver()
    cache.record("50.0.0.1", None, rp.BLOCKED)
    # no group estimate (wide US spread), but 10 ms is under 0.7 x the US floor
    value = resolver.effective("k", "50.0.0.1", "US", "Boise", 77, 10)
    assert value == round(resolver.stats.country_median("US"))


def test_effective_blocked_estimate_moves_with_own_jitter():
    resolver, cache = _resolver()
    cache.record("172.111.60.5", None, rp.BLOCKED)
    for value in (12, 12, 12, 12):
        resolver.jitter.add("k", value)
    assert resolver.effective("k", "172.111.60.5", "US", "Chicago", 400529, 17) == 111
    assert resolver.effective("k", "172.111.60.5", "US", "Chicago", 400529, 80) == 106 + rp.JITTER_CLAMP_MS


def test_honest_value():
    resolver, cache = _resolver()
    cache.record("1.1.1.1", 105.0, rp.PROXIED)
    cache.record("2.2.2.2", None, rp.BLOCKED)
    assert resolver.honest_value("1.1.1.1") == 105.0
    assert resolver.honest_value("2.2.2.2") is None   # blocked: no ICMP time
    assert resolver.honest_value("3.3.3.3") is None   # never measured


# --- runner ------------------------------------------------------------------

class _FakeProber:
    def __init__(self, values):
        self.values = values
        self.calls = []

    def available(self):
        return True

    def ping(self, ip, timeout=rp.ICMP_TIMEOUT_S):
        self.calls.append(ip)
        return self.values.get(ip)


def test_runner_deduplicates_and_reports():
    prober = _FakeProber({"1.1.1.1": 105.0})
    results = {}
    done = threading.Event()

    def on_result(ip, ms):
        results[ip] = ms
        if len(results) == 2:
            done.set()

    runner = rp.IcmpRunner(prober, on_result, workers=2, max_per_second=0)
    try:
        assert runner.submit("1.1.1.1") is True
        runner.submit("2.2.2.2")
        assert done.wait(5)
    finally:
        runner.shutdown()
    assert results == {"1.1.1.1": 105.0, "2.2.2.2": None}


def test_runner_after_shutdown_rejects():
    runner = rp.IcmpRunner(_FakeProber({}), lambda *_a: None, workers=1, max_per_second=0)
    runner.shutdown()
    assert runner.submit("1.1.1.1") is False
