"""Real ping window glue (real_ping_controller.py) and the window helpers."""

from types import SimpleNamespace

from dzll_launcher import real_ping as rp
from dzll_launcher.real_ping_controller import RealPingController
from dzll_launcher.window import DZLLWindow


class _Prober:
    def __init__(self, values=None, available=True):
        self.values = dict(values or {})
        self._available = available

    def available(self):
        return self._available

    def ping(self, ip, timeout=rp.ICMP_TIMEOUT_S):
        return self.values.get(ip)


class _SyncRunner:
    """Runs a probe at submit time and hands the result straight back."""

    def __init__(self, prober, on_result):
        self.prober = prober
        self.on_result = on_result
        self.submitted = []
        self.closed = False

    def submit(self, ip):
        self.submitted.append(ip)
        self.on_result(ip, self.prober.ping(ip))
        return True

    def shutdown(self):
        self.closed = True


class _Row:
    def __init__(self, ping):
        self.ping = ping


def _controller(tmp_path, values, available=True, done=None):
    rows = {}
    writes = []
    runners = []

    def factory(on_result):
        runner = _SyncRunner(prober, on_result)
        runners.append(runner)
        return runner

    prober = _Prober(values, available)

    def write(obj, key, ms):
        writes.append((key, ms))
        obj.ping = ms

    controller = RealPingController(
        str(tmp_path),
        get_obj=rows.get,
        write_ping=write,
        idle_add=lambda fn, *args: fn(*args),
        on_startup_check_done=done,
        prober=prober,
        runner_factory=factory,
    )
    return controller, rows, writes, runners


def _add(controller, rows, key, ip, a2s, country="US", city="Chicago", asn=400529):
    controller.register_row(key, ip, country, city, asn)
    rows[key] = _Row(controller.effective(key, a2s))


def test_disabled_controller_passes_everything_through(tmp_path):
    controller, rows, writes, runners = _controller(tmp_path, {}, available=False)
    assert controller.enabled is False
    controller.register_row("k", "1.1.1.1", "US", None, None)
    assert controller.effective("k", 15) == 15
    assert controller.initial_ping("1.1.1.1", 24) == 24
    assert controller.start_startup_check() == 0
    assert controller.visible_tick(["k"]) == 0
    assert controller.last_raw("k") is None
    assert runners == []
    controller.shutdown()


def test_startup_check_corrects_proxied_and_keeps_honest(tmp_path):
    done = []
    controller, rows, writes, runners = _controller(
        tmp_path,
        {"172.111.51.131": 105.0, "95.156.250.49": 12.0},
        done=lambda: done.append(True),
    )
    _add(controller, rows, "proxied", "172.111.51.131", 15)
    _add(controller, rows, "honest", "95.156.250.49", 30, country="GB", city="London", asn=1)
    _add(controller, rows, "far", "20.0.0.1", 120)  # not a candidate: never probed
    assert rows["proxied"].ping == 15  # unchecked: unchanged until the check

    assert controller.start_startup_check() == 2
    assert sorted(runners[0].submitted) == ["172.111.51.131", "95.156.250.49"]
    assert rows["proxied"].ping == 105
    assert rows["honest"].ping == 30
    assert rows["far"].ping == 120
    assert done == [True]
    assert controller.cache.get("172.111.51.131")["v"] == rp.PROXIED
    assert controller.cache.get("95.156.250.49")["v"] == rp.HONEST

    # Later live results for the proxied row keep showing the real ping.
    assert controller.effective("proxied", 14) == 105
    assert controller.last_raw("proxied") == 14
    # Runs only once per session.
    assert controller.start_startup_check() == 0


def test_startup_check_with_nothing_to_probe_still_finishes(tmp_path):
    done = []
    controller, rows, writes, runners = _controller(tmp_path, {}, done=lambda: done.append(True))
    _add(controller, rows, "far", "20.0.0.1", 120)
    assert controller.start_startup_check() == 0
    assert done == [True]


def test_visible_tick_repings_proxied_rows(tmp_path):
    controller, rows, writes, runners = _controller(tmp_path, {"172.111.51.131": 105.0})
    _add(controller, rows, "proxied", "172.111.51.131", 15)
    controller.start_startup_check()
    runner = runners[0]
    runner.submitted.clear()

    runner.prober.values["172.111.51.131"] = 112.0
    assert controller.visible_tick(["proxied"]) == 1
    assert runner.submitted == ["172.111.51.131"]
    assert rows["proxied"].ping == 112  # the real ping moves

    runner.prober.values["172.111.51.131"] = 113.0
    controller.visible_tick(["proxied"])
    assert rows["proxied"].ping == 112  # under the 3 ms write dampening


def test_blocked_ip_gets_group_estimate(tmp_path):
    values = {"172.111.52.%d" % i: 100.0 + i for i in range(1, 4)}
    controller, rows, writes, runners = _controller(tmp_path, values)
    for i in range(1, 4):
        _add(controller, rows, f"n{i}", f"172.111.52.{i}", 15)
    _add(controller, rows, "blocked", "172.111.99.9", 12)  # same provider + city, no ICMP
    controller.start_startup_check()
    assert controller.cache.get("172.111.99.9")["v"] == rp.BLOCKED
    assert rows["blocked"].ping == 102


def test_initial_ping_uses_cached_verdict(tmp_path):
    controller, rows, writes, runners = _controller(tmp_path, {"172.111.51.131": 105.0})
    _add(controller, rows, "proxied", "172.111.51.131", 15)
    controller.start_startup_check()
    controller.shutdown()
    assert runners[0].closed

    again, _rows, _writes, _runners = _controller(tmp_path, {})
    assert again.initial_ping("172.111.51.131", 24) == 105
    assert again.initial_ping("172.111.51.131", 110) == 110  # not fake against 105
    assert again.initial_ping("9.9.9.9", 24) == 24
    assert again.initial_ping("172.111.51.131", -1) == -1


def test_shared_ip_only_corrects_the_faked_port(tmp_path):
    controller, rows, writes, runners = _controller(tmp_path, {"168.100.160.182": 107.0})
    _add(controller, rows, "fake-port", "168.100.160.182", 15)
    _add(controller, rows, "honest-port", "168.100.160.182", 144)
    controller.start_startup_check()
    assert rows["fake-port"].ping == 107
    assert rows["honest-port"].ping == 144


# --- window helpers ------------------------------------------------------------

def _host(**extra):
    host = SimpleNamespace(
        live={},
        _ping_cutoff_ms=100,
        sorted_rows=[],
        **extra,
    )
    host._update_row_sort_ping = lambda obj: setattr(obj, "sort_ping", obj.ping)
    return host


def test_window_write_updates_sort_and_high_ping_flag():
    host = _host()
    obj = SimpleNamespace(ping=15, sort_ping=15)
    DZLLWindow._real_ping_write(host, obj, "k", 105)
    assert obj.ping == 105 and obj.sort_ping == 105
    assert host.live["k"]["hide_high_ping"] is True
    DZLLWindow._real_ping_write(host, obj, "k", 60)
    assert host.live["k"]["hide_high_ping"] is False


def test_window_helpers_without_controller_pass_through():
    host = _host(_real_ping=None)
    obj = SimpleNamespace(ping=40)
    assert DZLLWindow._real_ping_register_row(host, "k", "1.1.1.1", "US", {}, 24) == 24
    assert DZLLWindow._real_ping_effective(host, "k", 15) == 15
    assert DZLLWindow._real_ping_last_raw(host, "k", obj) == 40
    DZLLWindow._real_ping_visible_tick(host, ["k"])
    DZLLWindow._real_ping_start_startup_check(host)


def test_startup_check_done_resorts_ascending_unless_user_sorted():
    calls = []

    def set_sort(key, user_initiated=True):
        # mirrors _set_sort: same key toggles the direction
        host.sort_asc = not host.sort_asc
        calls.append((key, user_initiated, host.sort_asc))

    host = SimpleNamespace(_sort_changed_by_user=False, sort_key="ping", sort_asc=True, _set_sort=set_sort)
    DZLLWindow._real_ping_startup_check_done(host)
    assert calls == [("ping", False, True)]

    calls.clear()
    host._sort_changed_by_user = True
    DZLLWindow._real_ping_startup_check_done(host)
    host._sort_changed_by_user = False
    host.sort_key = "players"
    DZLLWindow._real_ping_startup_check_done(host)
    assert calls == []


# --- through the window's live-result path --------------------------------------

def test_live_results_show_real_ping_after_startup_check(tmp_path):
    from dzll_launcher.ui_row import ServerObject
    from dzll_launcher.window import fav_key

    ip, gport, qport = "172.111.51.131", 2302, 27016
    key = fav_key(ip, gport)
    obj = ServerObject(ip=ip, gport=gport, qport=qport, players=10, max_players=60, ping=24, time="12:00")
    host = SimpleNamespace(
        _obj_by_key={key: obj},
        _browser_live_offline_streaks={},
        _browser_live_token=1,
        column_view_store=object(),
        live={key: {"offline": False}},
        dead={},
        _dead_session=set(),
        sort_key="ping",
        sort_asc=True,
        _ping_cutoff_ms=100,
        _active_filter_depends_on_live_values=lambda: False,
        _browser_reorder=SimpleNamespace(log=lambda *args, **kwargs: None),
        _sort_debug=SimpleNamespace(note_live_update=lambda *args, **kwargs: None),
        _apply_titlebar_counts=lambda: None,
        _update_row_sort_ping=lambda value: setattr(value, "sort_ping", value.ping),
        _update_row_sort_players=lambda value: None,
        _on_filter_changed=lambda **kwargs: None,
    )
    prober = _Prober({ip: 105.0})
    host._real_ping = RealPingController(
        str(tmp_path),
        get_obj=host._obj_by_key.get,
        write_ping=lambda o, k, ms: DZLLWindow._real_ping_write(host, o, k, ms),
        idle_add=lambda fn, *args: fn(*args),
        prober=prober,
        runner_factory=lambda on_result: _SyncRunner(prober, on_result),
    )
    DZLLWindow._real_ping_register_row(host, key, ip, "US", {"city": "Chicago", "asn": 400529}, 24)

    def live(ping_ms):
        return {"ok": True, "ping_ms": ping_ms, "players": 10, "max_players": 60,
                "queue": None, "time": "12:30", "password": False}

    DZLLWindow._apply_live_results(host, [(key, live(15))], reason="browser-live")
    assert obj.ping == 15                       # not checked yet
    assert host.live[key]["hide_high_ping"] is False

    DZLLWindow._real_ping_start_startup_check(host)
    assert obj.ping == 105 and obj.sort_ping == 105
    assert host.live[key]["hide_high_ping"] is True   # over the 100 ms cutoff

    DZLLWindow._apply_live_results(host, [(key, live(14))], reason="browser-live")
    assert obj.ping == 105                      # stays real on later results
    assert host.live[key]["hide_high_ping"] is True
    assert DZLLWindow._real_ping_last_raw(host, key, obj) == 14


def test_startup_check_with_pings_failing_everywhere_learns_nothing(tmp_path):
    # VPN on: almost nothing answers. Known verdicts stay, nothing new is cached.
    log = []
    first, rows, _w, _r = _controller(tmp_path, {"172.111.51.131": 105.0})
    _add(first, rows, "proxied", "172.111.51.131", 15)
    first.start_startup_check()
    first.shutdown()

    values = {"10.0.0.1": 30.0}  # one lucky reply among 30 probes
    controller, rows, writes, runners = _controller(tmp_path, values)
    controller._log = log.append
    _add(controller, rows, "proxied", "172.111.51.131", 15)
    for i in range(30):
        _add(controller, rows, f"n{i}", f"10.0.0.{i}", 12, country="DE", city="Berlin", asn=7)
    controller.start_startup_check()

    assert controller._gate.state == rp.GATE_UNRELIABLE
    assert controller.cache.get("172.111.51.131")["v"] == rp.PROXIED
    assert controller.cache.get("172.111.51.131")["icmp"] == 105.0
    assert all(controller.cache.get(f"10.0.0.{i}") is None for i in range(30))
    assert rows["proxied"].ping == 105  # cached real ping still shown
    assert any("pings unreliable" in line for line in log)
    runners[0].submitted.clear()
    assert controller.visible_tick(["proxied", "n1"]) == 0
    assert runners[0].submitted == []


def test_missed_echo_keeps_a_known_real_ping(tmp_path):
    controller, rows, writes, runners = _controller(tmp_path, {"172.111.51.131": 105.0})
    _add(controller, rows, "proxied", "172.111.51.131", 15)
    controller.start_startup_check()
    runners[0].prober.values.pop("172.111.51.131")
    controller.visible_tick(["proxied"])
    assert controller.cache.get("172.111.51.131")["v"] == rp.PROXIED
    assert controller.cache.get("172.111.51.131")["icmp"] == 105.0
    assert rows["proxied"].ping == 105
