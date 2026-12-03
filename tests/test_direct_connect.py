"""Direct Connect stage 4: Steam query-port lookup, A2S checks, card flow, save after DayZ."""

from __future__ import annotations

import json
import time
import urllib.error
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib, Graphene, Gtk  # noqa: E402

from dzll_launcher import direct_connect as dc
from dzll_launcher import custom_servers as custom_servers_module
from dzll_launcher import direct_connect_ui, window
from dzll_launcher.custom_servers import CustomServer, CustomServerStore
from dzll_launcher.dayz_rules import VERDICT_OK, VERDICT_TRUNCATED, VERDICT_UNIDENTIFIED, DirectConnectModVerdict
from dzll_launcher.direct_connect_ui import DirectConnectUI
from dzll_launcher.window import DZLLWindow, fav_key
from dzll_launcher.workshop_mods import parse_mods_from_db

from test_dayz_rules import FIXTURES, chunk_rules, escape, mod_blob, reply, rule_pairs
from test_browser_server_ingestion_validation import _BrowserHost
from test_core_startup_robustness import (  # noqa: F401
    _close_window,
    _new_app,
    isolated_window_state,
)

IP = "203.0.113.10"


# --- address parsing -----------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("203.0.113.10:2302", ("203.0.113.10", 2302)),
    ("  203.0.113.10:2302 ", ("203.0.113.10", 2302)),
    ("203.0.113.10", None),
    ("203.0.113.10:", None),
    ("203.0.113.10:0", None),
    ("203.0.113.10:70000", None),
    ("example.com:2302", None),
    ("203.0.113.10:23a2", None),
    ("[::1]:2302", None),
])
def test_parse_address(text, expected):
    assert dc.parse_direct_connect_address(text) == expected


@pytest.mark.parametrize("text, expected", [("27016", 27016), (" 2305 ", 2305), ("0", None),
                                            ("65536", None), ("x", None), ("", None)])
def test_parse_query_port(text, expected):
    assert dc.parse_query_port(text) == expected


# --- Steam lookup ----------------------------------------------------------------


def steam_payload(servers, success=True):
    return json.dumps({"response": {"success": success, "servers": servers}}).encode()


def entry(addr, gameport, appid=221100):
    return {"addr": addr, "gameport": gameport, "appid": appid, "steamid": "1", "gamedir": "dayz"}


def test_steam_lookup_picks_the_entered_game_port():
    payload = steam_payload([entry(f"{IP}:2305", 2302), entry(f"{IP}:2325", 2322)])
    assert dc.query_port_from_steam_response(payload, IP, 2322) == dc.QueryPortLookup(dc.LOOKUP_FOUND, 2325)


@pytest.mark.parametrize("servers", [
    [],
    [entry(f"{IP}:2305", 2402)],
    [entry(f"{IP}:2305", 2302, appid=440)],
    [entry(f"198.51.100.1:2305", 2302)],
    [entry(f"{IP}:notaport", 2302)],
])
def test_steam_lookup_not_listed(servers):
    assert dc.query_port_from_steam_response(steam_payload(servers), IP, 2302).status == dc.LOOKUP_NOT_LISTED


def test_steam_lookup_ambiguous():
    payload = steam_payload([entry(f"{IP}:2305", 2302), entry(f"{IP}:27016", 2302)])
    result = dc.query_port_from_steam_response(payload, IP, 2302)
    assert result.status == dc.LOOKUP_AMBIGUOUS and "2305, 27016" in result.detail


@pytest.mark.parametrize("payload", [b"not json", b"{}", steam_payload([], success=False),
                                     json.dumps({"response": {"success": True, "servers": {}}}).encode()])
def test_steam_lookup_unusable_answer(payload):
    assert dc.query_port_from_steam_response(payload, IP, 2302).status == dc.LOOKUP_UNREACHABLE


def test_lookup_sends_only_the_ip():
    seen = []

    def fetch(url, timeout):
        seen.append((url, timeout))
        return steam_payload([entry(f"{IP}:2305", 2302)])

    assert dc.lookup_query_port(IP, 2302, fetch=fetch).qport == 2305
    url = urlsplit(seen[0][0])
    assert url.netloc == "api.steampowered.com" and url.path.endswith("/GetServersAtAddress/v1/")
    assert parse_qs(url.query) == {"addr": [IP]}


def test_lookup_network_error_and_oversize():
    def fail(_url, _timeout):
        raise urllib.error.URLError("down")

    assert dc.lookup_query_port(IP, 2302, fetch=fail).status == dc.LOOKUP_UNREACHABLE
    big = dc.lookup_query_port(IP, 2302, fetch=lambda *_: b" " * (dc._MAX_STEAM_RESPONSE_BYTES + 1))
    assert big.status == dc.LOOKUP_UNREACHABLE


# --- A2S probe -------------------------------------------------------------------


class FakeA2S:
    def __init__(self, *, info=None, info_error=None, rules=None, rules_error=None):
        self._info, self._info_error = info, info_error
        self._rules, self._rules_error = rules, rules_error
        self.calls = []

    def info(self, address, timeout):
        self.calls.append(("info", address))
        if self._info_error:
            raise self._info_error
        return self._info

    def rules(self, address, timeout, encoding):
        self.calls.append(("rules", address, encoding))
        if self._rules_error:
            raise self._rules_error
        return self._rules


def info(port=2302, name="My Server"):
    return SimpleNamespace(server_name=name, map_name="chernarusplus", player_count=3,
                           max_players=60, password_protected=False, port=port)


def real_rules(kind="dlc"):
    return dict(rule_pairs(reply(kind)))


def test_probe_ok_with_real_capture():
    fake = FakeA2S(info=info(), rules=real_rules())
    probe = dc.probe_server(IP, 2302, 27016, a2s_module=fake)
    assert probe.ok and probe.name == "My Server" and probe.reported_gport == 2302
    assert len(probe.verdict.mods) == FIXTURES["dlc"]["mods"]
    assert fake.calls == [("info", (IP, 27016)), ("rules", (IP, 27016), None)]


def test_probe_accepts_missing_reported_port():
    probe = dc.probe_server(IP, 2302, 27016, a2s_module=FakeA2S(info=info(port=None), rules=real_rules("none")))
    assert probe.ok and probe.reported_gport is None and probe.verdict.mods == ()


def test_probe_no_answer():
    probe = dc.probe_server(IP, 2302, 27016, a2s_module=FakeA2S(info_error=TimeoutError("timed out")))
    assert probe.status == dc.PROBE_NO_ANSWER


def test_probe_wrong_server_skips_rules():
    fake = FakeA2S(info=info(port=2402), rules=real_rules())
    probe = dc.probe_server(IP, 2302, 27016, a2s_module=fake)
    assert probe.status == dc.PROBE_WRONG_SERVER and "2402" in probe.detail
    assert [c[0] for c in fake.calls] == ["info"]


def test_probe_rules_failure_and_blocked_mods():
    failed = dc.probe_server(IP, 2302, 27016, a2s_module=FakeA2S(info=info(), rules_error=TimeoutError()))
    assert failed.status == dc.PROBE_MODS_UNAVAILABLE
    raw = mod_blob([(1559212036, "CF")]) + mod_blob([(0, "Repack")], id_len=0)[5:]
    raw = raw[:4] + bytes([2]) + raw[5:]
    blocked = dc.probe_server(IP, 2302, 27016,
                              a2s_module=FakeA2S(info=info(), rules=dict(chunk_rules(escape(raw), 127))))
    assert blocked.status == dc.PROBE_MODS_BLOCKED
    assert blocked.verdict.status == VERDICT_UNIDENTIFIED
    assert "Repack" in direct_connect_ui.mods_blocked_message(blocked)
    bad = dc.probe_server(IP, 2302, 27016, a2s_module=FakeA2S(info=info(), rules={b"\x01\x01": b"\x02"}))
    assert bad.status == dc.PROBE_MODS_UNAVAILABLE


# --- card flow -------------------------------------------------------------------


def ok_probe(qport=27016, mods=((1559212036, "CF"),), name="My Server"):
    return dc.ServerProbe(dc.PROBE_OK, ip=IP, gport=2302, qport=qport, name=name, map="chernarusplus",
                          players=3, max_players=60, reported_gport=2302,
                          verdict=DirectConnectModVerdict(VERDICT_OK, mods=tuple(mods)))


class SyncExecutor:
    def submit(self, fn):
        fn()


@pytest.fixture
def card(monkeypatch):
    monkeypatch.setattr(direct_connect_ui.GLib, "idle_add", lambda fn, *a: fn(*a))
    joins = []
    host = SimpleNamespace(
        _executor=SyncExecutor(),
        _obj_by_key={},
        _custom_server_injected_keys=frozenset(),
        custom_servers=CustomServerStore(),
        _shutdown_cleanup_done=False,
        _direct_connect_join=lambda probe, source, fav: joins.append((probe, source, fav)),
        _join_server_for_obj=lambda obj: joins.append(("existing", obj)),
        _toggle_favorite_for_obj=lambda obj: setattr(obj, "fav", not obj.fav),
    )
    ui = DirectConnectUI(host)
    ui.build(Gtk.Overlay())
    ui.open()
    return ui, host, joins


def labels(ui):
    out, child = [], ui.btn_row.get_first_child()
    while child is not None:
        out.append(child.get_label())
        child = child.get_next_sibling()
    return out


def click(ui, label):
    child = ui.btn_row.get_first_child()
    while child is not None:
        if child.get_label() == label:
            child.emit("clicked")
            return
        child = child.get_next_sibling()
    raise AssertionError(f"no {label} button in {labels(ui)}")


def test_card_opens_on_input(card):
    ui, _host, _joins = card
    assert ui.state == "input" and ui.is_open()
    assert labels(ui) == ["LOOK UP", "CANCEL"] and ui.fav_check.get_active()


def test_card_rejects_bad_address(card):
    ui, _host, _joins = card
    ui.address_entry.set_text("example.com:2302")
    click(ui, "LOOK UP")
    assert ui.state == "input" and "IP:Port" in ui.detail_lbl.get_text()


def test_card_steam_found_then_confirm_and_join(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    probed = []
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: probed.append(qport) or ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert probed == [27016] and ui.state == "confirm"
    assert ui.sub_lbl.get_text() == "My Server" and "1 mod" in ui.detail_lbl.get_text()
    ui.fav_check.set_active(False)
    click(ui, "JOIN")
    assert not ui.is_open()
    probe, source, fav = joins[0]
    assert probe.qport == 27016 and source == "steam" and fav is False


def test_card_not_listed_asks_for_query_port(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_NOT_LISTED))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "need_qport" and "Steam has no record of 203.0.113.10:2302" in ui.sub_lbl.get_text()
    ui.qport_entry.set_text("99999")
    click(ui, "CHECK")
    assert ui.state == "need_qport" and "1 to 65535" in ui.detail_lbl.get_text()
    ui.qport_entry.set_text("2305")
    click(ui, "CHECK")
    assert ui.state == "confirm"
    click(ui, "JOIN")
    assert joins[0][1] == "manual" and joins[0][0].qport == 2305


def test_card_manual_port_wrong_server_asks_again(card, monkeypatch):
    ui, _host, _joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_NOT_LISTED))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: dc.ServerProbe(
        dc.PROBE_WRONG_SERVER, ip=ip, gport=gport, qport=qport,
        detail="the server on that query port uses game port 2402"))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    ui.qport_entry.set_text("2405")
    click(ui, "CHECK")
    assert ui.state == "need_qport" and "different server" in ui.sub_lbl.get_text()


def test_card_steam_unreachable_offers_retry(card, monkeypatch):
    ui, _host, _joins = card
    monkeypatch.setattr(dc, "lookup_query_port",
                        lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_UNREACHABLE, detail="Could not reach Steam: down"))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "error" and labels(ui) == ["TRY AGAIN", "CLOSE"]


def test_card_blocked_mods_cannot_join(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    verdict = DirectConnectModVerdict(VERDICT_TRUNCATED, detail="cut off")
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: dc.ServerProbe(
        dc.PROBE_MODS_BLOCKED, ip=ip, gport=gport, qport=qport, name="Modded", verdict=verdict))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "error" and labels(ui) == ["CLOSE"] and "incomplete" in ui.sub_lbl.get_text()
    assert joins == []


def unidentified_probe(ip, gport, qport, mods=((1559212036, "CF"),), name="Modded"):
    verdict = DirectConnectModVerdict(VERDICT_UNIDENTIFIED, mods=tuple(mods), unidentified_names=("@Repack",))
    return dc.ServerProbe(dc.PROBE_MODS_BLOCKED, ip=ip, gport=gport, qport=qport, name=name,
                          players=0, max_players=10, verdict=verdict)


def test_card_id_zero_mods_are_named_and_cancel_does_not_join(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    monkeypatch.setattr(dc, "probe_server", unidentified_probe)
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "confirm" and labels(ui) == ["JOIN", "CANCEL"]
    assert "leave out 1 mod" in ui.detail_lbl.get_text() and "@Repack" in ui.detail_lbl.get_text()
    click(ui, "CANCEL")
    assert joins == []


def test_card_id_zero_join_uses_the_remaining_mods(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    monkeypatch.setattr(dc, "probe_server", unidentified_probe)
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    click(ui, "JOIN")
    (probe, source, fav), = joins
    assert probe.verdict.mods == ((1559212036, "CF"),) and source == "steam" and fav is True


def test_direct_connect_join_uses_only_mods_with_ids(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    started = []

    def fake_join(obj):
        started.append(obj)
        host._pending_join_attempt_id = 3
        host._pending_last_played_obj = obj

    host._join_server_for_obj = fake_join
    mods = ((1559212036, "CF"), (1828439124, "VPPAdminTools"))
    DZLLWindow._direct_connect_join(host, unidentified_probe(IP, 2302, 27016, mods=mods), "steam", True)
    assert parse_mods_from_db(started[0].mods_json) == list(mods)
    assert host._pending_direct_connect[1].mods == mods


def test_direct_connect_join_with_every_mod_unidentified(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    started = []
    host._join_server_for_obj = started.append
    DZLLWindow._direct_connect_join(host, unidentified_probe(IP, 2302, 27016, mods=()), "manual", False)
    assert len(started) == 1 and parse_mods_from_db(started[0].mods_json) == []


def test_card_server_already_in_db_uses_normal_join(card):
    ui, host, joins = card
    existing = window.ServerObject(ip=IP, gport=2302, qport=2303, name="DB Server", fav=False)
    host._obj_by_key[fav_key(IP, 2302)] = existing
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "in_list" and ui.sub_lbl.get_text() == "DB Server"
    click(ui, "JOIN")
    assert existing.fav is True and joins == [("existing", existing)]


def test_card_saved_record_skips_steam(card, monkeypatch):
    ui, host, joins = card
    host.custom_servers.upsert(CustomServer.create(ip=IP, gport=2302, qport=2305, qport_source="manual"))
    monkeypatch.setattr(dc, "lookup_query_port", lambda *_: pytest.fail("Steam should not be asked"))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "confirm"
    click(ui, "JOIN")
    assert joins[0][0].qport == 2305 and joins[0][1] == "manual"


def test_card_saved_record_falls_back_to_steam_when_port_moved(card, monkeypatch):
    ui, host, _joins = card
    host.custom_servers.upsert(CustomServer.create(ip=IP, gport=2302, qport=2305, qport_source="steam"))
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    probed = []

    def probe(ip, gport, qport):
        probed.append(qport)
        if qport == 2305:
            return dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=ip, gport=gport, qport=qport)
        return ok_probe(qport)

    monkeypatch.setattr(dc, "probe_server", probe)
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert probed == [2305, 27016] and ui.state == "confirm"


def test_card_cancel_ignores_late_results(monkeypatch):
    pending = []
    monkeypatch.setattr(direct_connect_ui.GLib, "idle_add", lambda fn, *a: pending.append((fn, a)))
    host = SimpleNamespace(
        _executor=SyncExecutor(), _obj_by_key={}, _custom_server_injected_keys=frozenset(),
        custom_servers=CustomServerStore(), _shutdown_cleanup_done=False,
    )
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    ui = DirectConnectUI(host)
    ui.build(Gtk.Overlay())
    ui.open()
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    click(ui, "CANCEL")
    for fn, args in pending:
        fn(*args)
    assert ui.state == "checking" and not ui.is_open()


def test_card_warns_when_store_is_read_only(card, monkeypatch):
    ui, host, _joins = card
    host.custom_servers = CustomServerStore(writable=False, load_error="unreadable")
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert "will not be saved" in ui.detail_lbl.get_text()


# --- window: join and save after DayZ ------------------------------------------


def join_host(monkeypatch, tmp_path, store=None):
    monkeypatch.setattr(window.GLib, "timeout_add_seconds", lambda *_args: 1)
    monkeypatch.setattr(window, "suggestion_cache_path", lambda: tmp_path / "mod_suggestions_v1.json")
    monkeypatch.setattr(window, "save_favorites", lambda _favs: None)
    saved = []
    monkeypatch.setattr(window, "save_custom_servers", lambda s: saved.append(dict(s.records)))
    host = _BrowserHost()
    host.custom_servers = store if store is not None else CustomServerStore()
    host._custom_server_injected_keys = frozenset()
    host._server_mod_cache_persisted = {}
    host._pending_join_attempt_id = 0
    host._pending_last_played_obj = None
    host._pending_direct_connect = None
    host.filter_changes = []
    host._on_filter_changed = lambda **kw: host.filter_changes.append(kw.get("reason"))
    host.live_batches = []
    host._submit_live_batch = lambda keys, reason="batch": host.live_batches.append((list(keys), reason))
    for name in ("_build_custom_server_object", "_apply_custom_record_to_row",
                 "_direct_connect_join", "_commit_direct_connect_join", "_clear_join_pending_state"):
        setattr(host, name, getattr(DZLLWindow, name).__get__(host))
    return host, saved


def test_join_builds_custom_object_and_remembers_pending(monkeypatch, tmp_path):
    host, saved = join_host(monkeypatch, tmp_path)
    started = []

    def fake_join(obj):
        started.append(obj)
        host._pending_join_attempt_id = 7
        host._pending_last_played_obj = obj

    host._join_server_for_obj = fake_join
    DZLLWindow._direct_connect_join(host, ok_probe(), "steam", True)
    obj = started[0]
    assert obj.custom and (obj.ip, obj.gport, obj.qport) == (IP, 2302, 27016)
    assert parse_mods_from_db(obj.mods_json) == [(1559212036, "CF")]
    attempt, record, fav = host._pending_direct_connect
    assert attempt == 7 and record.qport_source == "steam" and fav is True
    assert saved == [] and host.favorites == {}            # nothing saved before DayZ runs


def test_join_that_never_starts_leaves_nothing_pending(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    host._join_server_for_obj = lambda obj: None             # busy, declined, invalid
    DZLLWindow._direct_connect_join(host, ok_probe(), "steam", True)
    assert host._pending_direct_connect is None


def test_failed_join_clears_pending(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    host._pending_join_attempt_id = 7
    host._pending_server_companion_obj = None
    host._pending_join_mod_ids = []
    host._pending_join_mod_names_by_id = {}
    host._pending_direct_connect = (7, object(), True)
    assert DZLLWindow._clear_join_pending_state(host, 7)
    assert host._pending_direct_connect is None


def test_commit_saves_favourites_and_shows_row(monkeypatch, tmp_path):
    host, saved = join_host(monkeypatch, tmp_path)
    record = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam",
                                 name="My Server", mods=[(1559212036, "CF")], added_at=1, last_verified_at=2)
    DZLLWindow._commit_direct_connect_join(host, record, True)
    key = record.key
    assert saved and key in saved[-1] and host.favorites == {key: True}
    obj = host._obj_by_key[key]
    assert obj in host.store.items and obj.custom and obj.fav
    assert key in host._custom_server_injected_keys
    assert host.filter_changes == ["direct-connect"] and host.live_batches == [([key], "direct-connect")]


def test_commit_without_favourite_saves_but_row_stays_hidden_by_filter(monkeypatch, tmp_path):
    host, saved = join_host(monkeypatch, tmp_path)
    record = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="manual")
    DZLLWindow._commit_direct_connect_join(host, record, False)
    obj = host._obj_by_key[record.key]
    assert saved and host.favorites == {} and obj.custom and not obj.fav
    state = {"live": {}, "selected_map": "All Maps"}
    assert DZLLWindow._combined_filter_func(
        SimpleNamespace(_filter_state=state, favorites=host.favorites), obj) is False


def test_commit_refreshes_existing_custom_row(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    old = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam", name="Old",
                              mods=[(1559212036, "CF")])
    DZLLWindow._commit_direct_connect_join(host, old, True)
    new = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam", name="New",
                              mods=[(1559212036, "CF"), (1564026768, "COT")])
    DZLLWindow._commit_direct_connect_join(host, new, True)
    obj = host._obj_by_key[old.key]
    assert host.store.items.count(obj) == 1
    assert obj.name == "New" and obj.mod_count == 2


def test_commit_never_touches_a_database_row(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    db_obj = window.ServerObject(ip=IP, gport=2302, qport=2303, name="DB")
    host._obj_by_key[fav_key(IP, 2302)] = db_obj
    record = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam", name="Mine")
    DZLLWindow._commit_direct_connect_join(host, record, False)
    assert db_obj.name == "DB" and not db_obj.custom and host.filter_changes == []


def test_commit_survives_read_only_store(monkeypatch, tmp_path):
    host, _saved = join_host(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "save_custom_servers", custom_servers_module.save_custom_servers)
    host.custom_servers = CustomServerStore(writable=False, load_error="unreadable")
    record = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam")
    DZLLWindow._commit_direct_connect_join(host, record, True)
    assert record.key in host._obj_by_key and host.favorites == {record.key: True}


# --- real window ---------------------------------------------------------------


def _settle(seconds=1.0):
    ctx = GLib.MainContext.default()
    end = time.time() + seconds
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.005)


def test_sidebar_button_matches_reset_and_opens_card(isolated_window_state):
    app = _new_app()
    win = window.DZLLWindow(app)
    try:
        win.set_default_size(1200, 800)
        win.present()
        _settle()
        button, reset = win.direct_connect_btn, win.reset_btn
        assert button.get_label() == "DIRECT CONNECT"
        assert (button.get_width(), button.get_height()) == (reset.get_width(), reset.get_height())
        # Same spacing from the divider above as RESET has from its divider.
        divider = button.get_prev_sibling()
        reset_divider = reset.get_prev_sibling()
        ok, point = button.compute_point(divider, Graphene.Point())
        ok2, point2 = reset.compute_point(reset_divider, Graphene.Point())
        assert ok and ok2 and abs(point.y - point2.y) < 0.5
        # A divider below the button, with the same gap as the divider above.
        below = button.get_next_sibling()
        assert type(below) is type(divider) and below.get_css_classes() == divider.get_css_classes()
        sidebar = button.get_parent()
        top = lambda w: w.compute_point(sidebar, Graphene.Point())[1].y
        gap_above = top(button) - (top(divider) + divider.get_height())
        gap_below = top(below) - (top(button) + button.get_height())
        assert abs(gap_above - gap_below) < 0.5
        assert not win.direct_connect_ui.revealer.get_visible()
        button.emit("clicked")
        _settle(0.5)
        assert win.direct_connect_ui.is_open() and win.direct_connect_ui.state == "input"
        # Card buttons and the entry receive the pointer (no overlay on top).
        targets = [win.direct_connect_ui.address_entry]
        child = win.direct_connect_ui.btn_row.get_first_child()
        while child is not None:
            targets.append(child)
            child = child.get_next_sibling()
        for target in targets:
            ok, point = target.compute_point(
                win, Graphene.Point().init(target.get_width() / 2, target.get_height() / 2)
            )
            assert ok
            picked = win.pick(point.x, point.y, Gtk.PickFlags.DEFAULT)
            while picked is not None and picked is not target:
                picked = picked.get_parent()
            assert picked is target, type(target).__name__
        win.direct_connect_ui.close()
        assert not win.direct_connect_ui.revealer.get_visible()
    finally:
        _close_window(app, win)


# --- mod-list retries (first connect: up to 3 tries) ---------------------------


class SequenceA2S(FakeA2S):
    """A2S_RULES answers in order: a dict is a reply, an exception is raised."""

    def __init__(self, answers):
        super().__init__(info=info())
        self._answers = list(answers)

    def rules(self, address, timeout, encoding):
        self.calls.append(("rules", address, encoding))
        answer = self._answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def incomplete_rules():
    return {k: v for k, v in rule_pairs(reply("dlc")) if not (len(k) == 2 and k[0] == 3)}


def cut_off_rules():
    return dict(chunk_rules(escape(mod_blob([(1559212036, "CF"), (1564026768, "COT")], cut=-2)), 127))


def probe_with(answers):
    fake, sleeps = SequenceA2S(answers), []
    probe = dc.probe_server(IP, 2302, 27016, a2s_module=fake, sleep=sleeps.append)
    return probe, sum(1 for c in fake.calls if c[0] == "rules"), sleeps


def test_missing_chunk_then_complete_list_joins():
    probe, calls, sleeps = probe_with([incomplete_rules(), incomplete_rules(), real_rules()])
    assert probe.ok and len(probe.verdict.mods) == FIXTURES["dlc"]["mods"]
    assert calls == 3 and sleeps == [dc.A2S_RULES_RETRY_DELAY_SECS] * 2


def test_timeout_then_complete_list_joins():
    probe, calls, _sleeps = probe_with([TimeoutError("timed out"), real_rules()])
    assert probe.ok and calls == 2


def test_three_incomplete_lists_give_up_with_retryable_status():
    probe, calls, sleeps = probe_with([incomplete_rules()] * 3)
    assert probe.status == dc.PROBE_MODS_UNAVAILABLE and calls == 3 and len(sleeps) == 2
    assert probe.verdict.status == "incomplete"


def test_first_complete_answer_needs_no_retry():
    probe, calls, sleeps = probe_with([real_rules()])
    assert probe.ok and calls == 1 and sleeps == []


@pytest.mark.parametrize("answer, verdict", [
    (cut_off_rules, "truncated"),
    (lambda: dict(rule_pairs(drop_chunk_reply("none", 1))), "no_mod_payload"),
])
def test_server_list_problems_are_not_retried(answer, verdict):
    probe, calls, sleeps = probe_with([answer(), real_rules()])
    assert probe.status == dc.PROBE_MODS_BLOCKED and probe.verdict.status == verdict
    assert calls == 1 and sleeps == []


def drop_chunk_reply(kind, index):
    from test_dayz_rules import drop_mod_chunk
    return drop_mod_chunk(reply(kind), index)


def test_card_incomplete_after_three_tries_offers_try_again(card, monkeypatch):
    ui, _host, joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    incomplete = dc.ServerProbe(
        dc.PROBE_MODS_UNAVAILABLE, ip=IP, gport=2302, qport=27016, name="Glitchy",
        verdict=DirectConnectModVerdict("incomplete"))
    answers = [incomplete, ok_probe()]
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: answers.pop(0))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "error" and labels(ui) == ["TRY AGAIN", "CLOSE"]
    assert "incomplete mod list after 3 tries" in ui.sub_lbl.get_text()
    click(ui, "TRY AGAIN")
    assert ui.state == "confirm"


# --- stage 5: rejoin from a custom row ----------------------------------------


def saved_record(qport=27016, source="steam"):
    return CustomServer.create(ip=IP, gport=2302, qport=qport, qport_source=source, name="Saved",
                               mods=[(1559212036, "CF")], added_at=1, last_verified_at=2)


def custom_row(record, fav=True):
    obj = window.ServerObject(ip=record.ip, gport=record.gport, qport=record.qport,
                              name=record.name, fav=fav)
    obj.custom = True
    return obj


def rejoin_card(card, record, obj):
    ui, host, joins = card
    ui.close()
    host.custom_servers.upsert(record)
    host._obj_by_key[record.key] = obj
    host._custom_server_injected_keys = frozenset({record.key})
    return ui, host, joins


def test_rejoin_checks_saved_port_then_joins_without_confirmation(card, monkeypatch):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "lookup_query_port", lambda *_: pytest.fail("Steam should not be asked"))
    probed = []
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: probed.append(qport) or ok_probe(
        qport, mods=((1559212036, "CF"), (1564026768, "COT"))))
    ui.rejoin(record, obj)
    assert probed == [27016] and not ui.is_open()
    probe, source, fav = joins[0]
    assert source == "steam" and fav is True and len(probe.verdict.mods) == 2


def test_rejoin_moved_query_port_asks_steam(card, monkeypatch):
    record = saved_record(qport=2305)
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport) if qport == 27016 else
                        dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=ip, gport=gport, qport=qport))
    ui.rejoin(record, obj)
    assert joins[0][0].qport == 27016 and joins[0][1] == "steam"


def test_rejoin_incomplete_mod_list_joins_with_saved_list(card, monkeypatch):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: dc.ServerProbe(
        dc.PROBE_MODS_UNAVAILABLE, ip=ip, gport=gport, qport=qport,
        verdict=DirectConnectModVerdict("incomplete")))
    ui.rejoin(record, obj)
    assert joins == [("existing", obj)] and not ui.is_open()


def test_rejoin_id_zero_mods_join_without_asking(card, monkeypatch):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: dc.ServerProbe(
        dc.PROBE_MODS_BLOCKED, ip=ip, gport=gport, qport=qport, name="Saved",
        verdict=DirectConnectModVerdict(VERDICT_UNIDENTIFIED, unidentified_names=("Repack",))))
    ui.rejoin(record, obj)
    assert not ui.is_open() and len(joins) == 1           # no question: unidentified mods are left out
    probe, _source, fav = joins[0]
    assert probe.verdict.mods == () and fav is True       # favourite follows the row's star


def test_rejoin_offline_offers_retry_that_stays_a_rejoin(card, monkeypatch):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    answers = [dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=IP, gport=2302, qport=27016),
               dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=IP, gport=2302, qport=27016),
               ok_probe()]
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: answers.pop(0))
    ui.rejoin(record, obj)
    assert ui.state == "error" and ui.title_lbl.get_text() == "Server Not Responding"
    click(ui, "TRY AGAIN")
    assert not ui.is_open() and joins[0][1] == "steam"


def test_open_after_rejoin_is_a_fresh_direct_connect(card, monkeypatch):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, joins = rejoin_card(card, record, obj)
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: dc.ServerProbe(
        dc.PROBE_MODS_BLOCKED, ip=ip, gport=gport, qport=qport, verdict=DirectConnectModVerdict(VERDICT_TRUNCATED)))
    ui.rejoin(record, obj)
    ui.close()
    ui.open()
    assert ui.state == "input" and ui.title_lbl.get_text() == "Direct Connect"
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")
    assert ui.state == "confirm" and joins == []


def test_join_row_routes_only_custom_rows_to_the_recheck():
    record = saved_record()
    custom = custom_row(record)
    db_obj = window.ServerObject(ip="198.51.100.7", gport=2302, qport=2303, name="DB")
    calls = []
    host = SimpleNamespace(
        custom_servers=CustomServerStore(),
        _custom_server_injected_keys=frozenset({record.key}),
        direct_connect_ui=SimpleNamespace(rejoin=lambda rec, obj: calls.append(("rejoin", rec.key, obj))),
        _join_server_for_obj=lambda obj: calls.append(("join", obj)),
    )
    host.custom_servers.upsert(record)
    host._custom_record_for_obj = DZLLWindow._custom_record_for_obj.__get__(host)
    DZLLWindow._join_row_for_obj(host, custom)
    DZLLWindow._join_row_for_obj(host, db_obj)
    stray = custom_row(saved_record())
    stray.ip = "198.51.100.8"                                  # custom flag, no record
    DZLLWindow._join_row_for_obj(host, stray)
    assert calls == [("rejoin", record.key, custom), ("join", db_obj), ("join", stray)]


def test_column_view_and_companion_join_use_the_router():
    import inspect
    source = inspect.getsource(DZLLWindow)
    assert "self._background_prepare_for_obj,\n            self._join_row_for_obj," in source
    companion = inspect.getsource(DZLLWindow.join_server_companion)
    assert "self._join_row_for_obj(obj)" in companion and "_join_server_for_obj" not in companion


# --- un-star a custom server: hide or forget ----------------------------------


def remove_card(card, record, obj, monitoring=False):
    ui, host, joins = rejoin_card(card, record, obj)
    host._is_server_companion_monitoring_obj = lambda o: monitoring and o is obj
    host._forgotten = []
    host._forget_custom_server = lambda key: host._forgotten.append(key)
    return ui, host, joins


def button(ui, label):
    child = ui.btn_row.get_first_child()
    while child is not None:
        if child.get_label() == label:
            return child
        child = child.get_next_sibling()
    raise AssertionError(label)


def test_unstar_card_offers_hide_forget_cancel(card):
    record = saved_record()
    obj = custom_row(record)
    ui, _host, _joins = remove_card(card, record, obj)
    ui.ask_remove(record, obj)
    assert ui.is_open() and ui.state == "remove"
    assert ui.title_lbl.get_text() == "Remove Saved?"
    assert labels(ui) == ["HIDE", "FORGET", "CANCEL"] and button(ui, "FORGET").get_sensitive()
    assert not ui.address_entry.get_visible() and not ui.fav_check.get_visible()


def test_hide_unstars_and_keeps_the_record(card):
    record = saved_record()
    obj = custom_row(record)
    ui, host, _joins = remove_card(card, record, obj)
    ui.ask_remove(record, obj)
    click(ui, "HIDE")
    assert not ui.is_open() and obj.fav is False
    assert host.custom_servers.get(record.key) is not None and host._forgotten == []


def test_forget_calls_the_window(card):
    record = saved_record()
    obj = custom_row(record)
    ui, host, _joins = remove_card(card, record, obj)
    ui.ask_remove(record, obj)
    click(ui, "FORGET")
    assert not ui.is_open() and host._forgotten == [record.key] and obj.fav is True


def test_cancel_changes_nothing(card):
    record = saved_record()
    obj = custom_row(record)
    ui, host, _joins = remove_card(card, record, obj)
    ui.ask_remove(record, obj)
    click(ui, "CANCEL")
    assert obj.fav is True and host._forgotten == []


def test_unstar_card_notes_companion_and_read_only(card):
    record = saved_record()
    obj = custom_row(record)
    ui, host, _joins = remove_card(card, record, obj, monitoring=True)
    host.custom_servers = CustomServerStore(writable=False, load_error="unreadable")
    ui.ask_remove(record, obj)
    text = ui.detail_lbl.get_text()
    assert "Server Companion is watching" in text and "cannot be changed" in text
    assert not button(ui, "FORGET").get_sensitive() and button(ui, "HIDE").get_sensitive()


def test_star_click_routes_only_starred_custom_rows_to_the_card():
    record = saved_record()
    custom = custom_row(record)
    calls = []
    host = SimpleNamespace(
        custom_servers=CustomServerStore(),
        _custom_server_injected_keys=frozenset({record.key}),
        direct_connect_ui=SimpleNamespace(ask_remove=lambda rec, obj: calls.append(("ask", obj))),
        _toggle_favorite_for_obj=lambda obj: calls.append(("toggle", obj)),
    )
    host.custom_servers.upsert(record)
    host._custom_record_for_obj = DZLLWindow._custom_record_for_obj.__get__(host)
    db_obj = window.ServerObject(ip="198.51.100.7", gport=2302, qport=2303, name="DB", fav=True)
    DZLLWindow._on_fav_star_clicked(host, custom)
    DZLLWindow._on_fav_star_clicked(host, db_obj)
    custom.fav = False                                      # starring it again: no question
    DZLLWindow._on_fav_star_clicked(host, custom)
    assert calls == [("ask", custom), ("toggle", db_obj), ("toggle", custom)]


def forget_host(monkeypatch, tmp_path, monitoring=False):
    host, _saved = join_host(monkeypatch, tmp_path)
    host.store.get_item = lambda i: host.store.items[i]
    host.live = {}
    host.cleared = []
    host._is_server_companion_monitoring_obj = lambda obj: monitoring
    host.clear_server_companion = lambda: host.cleared.append(True)
    host._forget_custom_server = DZLLWindow._forget_custom_server.__get__(host)
    record = saved_record()
    DZLLWindow._commit_direct_connect_join(host, record, True)
    host.filter_changes.clear()
    return host, record


def test_forget_removes_record_favourite_and_row(monkeypatch, tmp_path):
    saved = []
    host, record = forget_host(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "save_custom_servers", lambda s: saved.append(dict(s.records)))
    obj = host._obj_by_key[record.key]
    assert host._forget_custom_server(record.key) is True
    assert saved == [{}] and host.custom_servers.get(record.key) is None
    assert record.key not in host.favorites and obj not in host.store.items
    assert record.key not in host._obj_by_key and record.key not in host._custom_server_injected_keys
    assert record.key not in host.live and host.filter_changes == ["direct-connect-forget"]
    assert host.cleared == []


def test_forget_stops_companion_for_that_server(monkeypatch, tmp_path):
    host, record = forget_host(monkeypatch, tmp_path, monitoring=True)
    assert host._forget_custom_server(record.key) and host.cleared == [True]


def test_forget_with_read_only_store_changes_nothing(monkeypatch, tmp_path):
    host, record = forget_host(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "save_custom_servers", custom_servers_module.save_custom_servers)
    host.custom_servers.writable = False
    statuses = []
    host._set_server_companion_join_status = lambda text, flash=False: statuses.append(text)
    assert host._forget_custom_server(record.key) is False
    assert host.custom_servers.get(record.key) is not None and host.favorites == {record.key: True}
    assert record.key in host._obj_by_key and statuses


def test_forget_then_direct_connect_starts_fresh(card, monkeypatch):
    ui, host, _joins = card
    monkeypatch.setattr(dc, "lookup_query_port", lambda ip, gport: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016))
    monkeypatch.setattr(dc, "probe_server", lambda ip, gport, qport: ok_probe(qport))
    ui.address_entry.set_text(f"{IP}:2302")
    click(ui, "LOOK UP")                                    # no record: Steam is asked
    assert ui.state == "confirm" and ui._qport_source == "steam"


# --- background prepare re-checks a saved custom server --------------------------


def test_recheck_saved_server_uses_the_saved_port_when_it_answers():
    asked = []
    probe, source = dc.recheck_saved_server(
        IP, 2302, 27016, "manual", probe=lambda ip, g, q: ok_probe(q),
        lookup=lambda ip, g: asked.append(1))
    assert probe.ok and probe.qport == 27016 and source == "manual" and asked == []


def test_recheck_saved_server_asks_steam_when_the_port_moved():
    probes = []

    def fake_probe(ip, g, q):
        probes.append(q)
        if q == 27016:
            return dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=ip, gport=g, qport=q)
        return ok_probe(q)

    probe, source = dc.recheck_saved_server(
        IP, 2302, 27016, "manual", probe=fake_probe,
        lookup=lambda ip, g: dc.QueryPortLookup(dc.LOOKUP_FOUND, 27020))
    assert probes == [27016, 27020] and probe.ok and source == "steam"


@pytest.mark.parametrize("lookup", [
    dc.QueryPortLookup(dc.LOOKUP_FOUND, 27016),           # Steam has the same port
    dc.QueryPortLookup(dc.LOOKUP_NOT_LISTED),
    dc.QueryPortLookup(dc.LOOKUP_UNREACHABLE),
])
def test_recheck_saved_server_keeps_the_first_answer_otherwise(lookup):
    wrong = dc.ServerProbe(dc.PROBE_WRONG_SERVER, ip=IP, gport=2302, qport=27016)
    probe, source = dc.recheck_saved_server(IP, 2302, 27016, "steam",
                                            probe=lambda ip, g, q: wrong, lookup=lambda ip, g: lookup)
    assert probe is wrong and source == "steam"


def prepare_host(monkeypatch, record=None, writable=True):
    monkeypatch.setattr(window.GLib, "idle_add", lambda fn, *a: fn(*a))
    store = CustomServerStore(writable=writable)
    record = record or saved_record()
    store.upsert(record)
    row = custom_row(record)
    host = SimpleNamespace(
        custom_servers=store,
        _custom_server_injected_keys=frozenset({record.key}),
        _obj_by_key={record.key: row},
        _executor=SyncExecutor(),
        _shutdown_cleanup_done=False,
        _custom_prepare_rechecks=set(),
        toasts=[], enqueued=[], saved=[],
        _is_likely_test_server_name=lambda name: False,
    )
    host._show_browser_toast = lambda text, timeout_ms=700, **_kw: host.toasts.append(text)
    host._background_prepare_enqueue = lambda obj: host.enqueued.append(obj)
    host._background_prepare_download_available = lambda obj=None: True
    monkeypatch.setattr(window, "save_custom_servers", lambda s: host.saved.append(dict(s.records)))
    for name in ("_background_prepare_for_obj", "_recheck_custom_then_prepare",
                 "_finish_custom_prepare_recheck", "_custom_record_for_obj", "_apply_custom_record_to_row"):
        setattr(host, name, getattr(DZLLWindow, name).__get__(host))
    return host, record, row


def test_prepare_on_a_database_row_is_unchanged(monkeypatch):
    host, _record, _row = prepare_host(monkeypatch)
    db_obj = window.ServerObject(ip="198.51.100.7", gport=2302, qport=2303, name="DB")
    monkeypatch.setattr(dc, "recheck_saved_server", lambda *a: pytest.fail("no re-check for DB rows"))
    host._background_prepare_for_obj(db_obj)
    assert host.enqueued == [db_obj] and host.toasts == []


def test_prepare_on_a_custom_row_uses_the_fresh_mod_list(monkeypatch):
    host, record, row = prepare_host(monkeypatch)
    fresh = ((1559212036, "CF"), (1828439124, "VPPAdminTools"))
    monkeypatch.setattr(dc, "recheck_saved_server",
                        lambda ip, g, q, src: (ok_probe(q, mods=fresh, name="Renamed"), src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == [row]
    assert parse_mods_from_db(row.mods_json) == list(fresh) and row.name == "Renamed"
    assert host.custom_servers.get(record.key).mods == fresh and len(host.saved) == 1
    assert host._custom_prepare_rechecks == set()


def test_prepare_on_an_unchanged_custom_row_does_not_rewrite_the_file(monkeypatch):
    same = CustomServer.create(ip=IP, gport=2302, qport=27016, qport_source="steam", name="Saved",
                               map="chernarusplus", mods=[(1559212036, "CF")], added_at=1, last_verified_at=2)
    host, record, row = prepare_host(monkeypatch, record=same)
    monkeypatch.setattr(dc, "recheck_saved_server",
                        lambda ip, g, q, src: (ok_probe(q, mods=record.mods, name=record.name), src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == [row] and host.saved == []


def test_prepare_leaves_out_id_zero_mods(monkeypatch):
    host, record, row = prepare_host(monkeypatch)
    verdict = DirectConnectModVerdict(VERDICT_UNIDENTIFIED, mods=((1828439124, "VPPAdminTools"),),
                                      unidentified_names=("@Local",))
    probe = dc.ServerProbe(dc.PROBE_MODS_BLOCKED, ip=IP, gport=2302, qport=27016, name="Saved", verdict=verdict)
    monkeypatch.setattr(dc, "recheck_saved_server", lambda ip, g, q, src: (probe, src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == [row] and parse_mods_from_db(row.mods_json) == [(1828439124, "VPPAdminTools")]


def test_prepare_after_a_mod_list_glitch_uses_the_saved_list(monkeypatch):
    host, record, row = prepare_host(monkeypatch)
    before = row.mods_json
    monkeypatch.setattr(dc, "recheck_saved_server", lambda ip, g, q, src: (
        dc.ServerProbe(dc.PROBE_MODS_UNAVAILABLE, ip=ip, gport=g, qport=q, detail="chunk missing"), src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == [row] and row.mods_json == before and host.saved == []


@pytest.mark.parametrize("status, verdict, words", [
    (dc.PROBE_NO_ANSWER, None, "did not answer"),
    (dc.PROBE_WRONG_SERVER, None, "different server"),
    (dc.PROBE_MODS_BLOCKED, DirectConnectModVerdict(VERDICT_TRUNCATED), "could not be used"),
])
def test_prepare_does_not_download_when_the_check_fails(monkeypatch, status, verdict, words):
    host, record, row = prepare_host(monkeypatch)
    monkeypatch.setattr(dc, "recheck_saved_server", lambda ip, g, q, src: (
        dc.ServerProbe(status, ip=ip, gport=g, qport=q, verdict=verdict), src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == [] and host.saved == []
    assert words in host.toasts[-1] and "not downloaded" in host.toasts[-1]


def test_prepare_survives_a_worker_crash(monkeypatch):
    host, _record, row = prepare_host(monkeypatch)

    def boom(*_a):
        raise RuntimeError("socket exploded")

    monkeypatch.setattr(dc, "recheck_saved_server", boom)
    host._background_prepare_for_obj(row)
    assert host.enqueued == [] and "did not answer" in host.toasts[-1]
    assert host._custom_prepare_rechecks == set()


def test_prepare_with_a_read_only_store_still_uses_fresh_mods(monkeypatch):
    host, record, row = prepare_host(monkeypatch, writable=False)
    fresh = ((1828439124, "VPPAdminTools"),)
    monkeypatch.setattr(dc, "recheck_saved_server", lambda ip, g, q, src: (ok_probe(q, mods=fresh), src))
    host._background_prepare_for_obj(row)
    assert host.saved == [] and host.custom_servers.get(record.key).mods == record.mods
    assert host.enqueued == [row] and parse_mods_from_db(row.mods_json) == list(fresh)


def test_prepare_skips_a_server_forgotten_during_the_check(monkeypatch):
    host, record, row = prepare_host(monkeypatch)

    def forget_then_answer(ip, g, q, src):
        host.custom_servers.remove(record.key)
        return ok_probe(q), src

    monkeypatch.setattr(dc, "recheck_saved_server", forget_then_answer)
    host._background_prepare_for_obj(row)
    assert host.enqueued == [] and host.saved == []


def test_prepare_ignores_a_second_click_while_checking(monkeypatch):
    host, record, row = prepare_host(monkeypatch)
    host._executor = SimpleNamespace(submit=lambda fn: None)   # check never finishes
    calls = []
    monkeypatch.setattr(dc, "recheck_saved_server", lambda *a: calls.append(a))
    host._background_prepare_for_obj(row)
    host._background_prepare_for_obj(row)
    assert host._custom_prepare_rechecks == {record.key} and len(host.toasts) == 1


def test_prepare_after_shutdown_does_nothing(monkeypatch):
    host, _record, row = prepare_host(monkeypatch)
    host._shutdown_cleanup_done = True
    monkeypatch.setattr(dc, "recheck_saved_server", lambda ip, g, q, src: (ok_probe(q), src))
    host._background_prepare_for_obj(row)
    assert host.enqueued == []
