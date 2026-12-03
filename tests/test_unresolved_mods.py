"""DB ``mods_unresolved``: mods without a proven Workshop ID warn before Join."""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from dzll_launcher import column_view, db, direct_connect_ui, window
from dzll_launcher.custom_servers import CustomServerStore
from dzll_launcher.direct_connect_ui import DirectConnectUI, unresolved_mods_message
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow, fav_key
from dzll_launcher.workshop_mods import (
    UNREADABLE_UNRESOLVED_MOD,
    UNRESOLVED_MOD_NAMES_MAX,
    parse_unresolved_mod_names,
)

from test_browser_server_ingestion_validation import _BrowserHost
from test_direct_connect import SyncExecutor, click, custom_row, labels, saved_record

IP = "84.158.194.142"
KEY = fav_key(IP, 2302)


# --- parsing ---------------------------------------------------------------------


@pytest.mark.parametrize("raw, expected", [
    (None, ()),
    ("", ()),
    ("  ", ()),
    ('["CodeLock"]', ("CodeLock",)),
    ('["RagsBuild", "Aussiecrayz_RFFS130Fix"]', ("RagsBuild", "Aussiecrayz_RFFS130Fix")),
    ('["CodeLock", "codelock", " CodeLock "]', ("CodeLock",)),
    ('[]', ()),
])
def test_parse_unresolved_names(raw, expected):
    assert parse_unresolved_mod_names(raw) == expected


@pytest.mark.parametrize("raw", ["not json", '{"a": 1}', '"CodeLock"', "5", 7, b"[]"])
def test_unreadable_value_still_warns(raw):
    assert parse_unresolved_mod_names(raw) == (UNREADABLE_UNRESOLVED_MOD,)


def test_odd_entries_are_named_generically_and_capped():
    assert parse_unresolved_mod_names('[null, 3, ""]') == (UNREADABLE_UNRESOLVED_MOD,)
    many = json.dumps([f"mod{i}" for i in range(100)])
    assert len(parse_unresolved_mod_names(many)) == UNRESOLVED_MOD_NAMES_MAX
    long = parse_unresolved_mod_names(json.dumps(["x" * 500]))[0]
    assert len(long) == 80 and long.endswith("…")
    assert parse_unresolved_mod_names('["Code\\u0000Lock\\n"]') == ("CodeLock",)


# --- DB read ---------------------------------------------------------------------


BASE_COLUMNS = (
    "ip", "gport", "qport", "name", "map", "players", "maxPlayers", "password",
    "mods", "modCount", "third_person", "timeWarp", "time", "country", "ping", "bm_rank",
)


def make_db(tmp_path, monkeypatch, *, unresolved_column: bool, value=None):
    path = tmp_path / "servers.db"
    columns = BASE_COLUMNS + (("mods_unresolved",) if unresolved_column else ())
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE servers (" + ", ".join(columns) + ")")
    values = {c: None for c in columns}
    values.update(ip=IP, gport=2302, qport=27016, name="Nebeltal", players=0, maxPlayers=60,
                  mods="[]", modCount=0)
    if unresolved_column:
        values["mods_unresolved"] = value
    con.execute("INSERT INTO servers VALUES (" + ",".join("?" for _ in columns) + ")",
                [values[c] for c in columns])
    con.commit()
    con.close()
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(path))


def test_db_read_returns_the_column(tmp_path, monkeypatch):
    make_db(tmp_path, monkeypatch, unresolved_column=True, value='["CodeLock"]')
    (row,) = db.read_servers_from_db()
    assert row["mods_unresolved"] == '["CodeLock"]'


def test_older_db_without_the_column_still_reads(tmp_path, monkeypatch):
    make_db(tmp_path, monkeypatch, unresolved_column=False)
    (row,) = db.read_servers_from_db()
    assert row["mods_unresolved"] is None and row["name"] == "Nebeltal"


# --- row building ----------------------------------------------------------------


def db_row(ip, unresolved):
    return {"ip": ip, "gport": 2302, "qport": 27016, "name": ip, "map": "chernarusplus",
            "players": 0, "maxPlayers": 60, "mods": json.dumps([{"name": "CF", "steamWorkshopId": 1559212036}]),
            "modCount": 1, "mods_unresolved": unresolved}


def test_builder_sets_unresolved_names(monkeypatch, tmp_path):
    monkeypatch.setattr(window.GLib, "timeout_add_seconds", lambda *_args: 1)
    monkeypatch.setattr(window, "suggestion_cache_path", lambda: tmp_path / "mod_suggestions_v1.json")
    host = _BrowserHost()
    host._custom_server_injected_keys = frozenset()
    assert DZLLWindow._load_rows_into_store(host, [db_row(IP, '["CodeLock"]'), db_row("198.51.100.1", None)])
    assert host._obj_by_key[KEY].mods_unresolved == ("CodeLock",)
    assert host._obj_by_key["198.51.100.1:2302"].mods_unresolved is None


# --- join router -----------------------------------------------------------------


def test_join_router_joins_unresolved_rows_without_asking():
    record = saved_record()
    custom = custom_row(record)
    plain = ServerObject(ip="198.51.100.7", gport=2302, qport=2303, name="DB")
    flagged = ServerObject(ip=IP, gport=2302, qport=27016, name="Nebeltal", mods_unresolved=("CodeLock",))
    calls = []
    host = SimpleNamespace(
        custom_servers=CustomServerStore(),
        _custom_server_injected_keys=frozenset({record.key}),
        direct_connect_ui=SimpleNamespace(rejoin=lambda rec, obj: calls.append(("rejoin", obj))),
        _join_server_for_obj=lambda obj: calls.append(("join", obj)),
    )
    host.custom_servers.upsert(record)
    host._custom_record_for_obj = DZLLWindow._custom_record_for_obj.__get__(host)
    for obj in (custom, plain, flagged):
        DZLLWindow._join_row_for_obj(host, obj)
    assert calls == [("rejoin", custom), ("join", plain), ("join", flagged)]


# --- Direct Connect card ----------------------------------------------------------------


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
        _direct_connect_join=lambda probe, source, fav: joins.append(("direct", probe)),
        _join_server_for_obj=lambda obj: joins.append(("join", obj)),
        _toggle_favorite_for_obj=lambda obj: setattr(obj, "fav", not obj.fav),
    )
    ui = DirectConnectUI(host)
    ui.build(Gtk.Overlay())
    return ui, host, joins


def flagged_row(**kw):
    return ServerObject(ip=IP, gport=2302, qport=27016, name="Nebeltal",
                        mods_unresolved=kw.pop("mods_unresolved", ("CodeLock",)), **kw)


def test_message_names_the_mods():
    one = unresolved_mods_message(("CodeLock",))
    assert one == "DZLL will leave out 1 mod without a Workshop ID: CodeLock. Most servers don't need them."
    two = unresolved_mods_message(("RagsBuild", "Aussiecrayz_RFFS130Fix"))
    assert "2 mods" in two and "RagsBuild, Aussiecrayz_RFFS130Fix." in two
    assert "and 2 more" in unresolved_mods_message(tuple(f"m{i}" for i in range(8)))


def test_direct_connect_to_listed_unresolved_server_notes_and_joins(card):
    ui, host, joins = card
    existing = flagged_row(fav=False)
    host._obj_by_key[KEY] = existing
    ui.open()
    ui.address_entry.set_text(KEY)
    click(ui, "LOOK UP")
    assert ui.state == "in_list" and "leave out 1 mod" in ui.detail_lbl.get_text()
    assert labels(ui) == ["JOIN", "CANCEL"]
    click(ui, "JOIN")
    assert existing.fav is True and joins == [("join", existing)]


def test_direct_connect_to_listed_clean_server_is_unchanged(card):
    ui, host, joins = card
    existing = ServerObject(ip=IP, gport=2302, qport=27016, name="Clean")
    host._obj_by_key[KEY] = existing
    ui.open()
    ui.address_entry.set_text(KEY)
    click(ui, "LOOK UP")
    assert labels(ui) == ["JOIN", "CANCEL"] and "Workshop" not in ui.detail_lbl.get_text()


# --- required-mods popover -------------------------------------------------------


def test_popover_lists_unresolved_names_and_tooltip(monkeypatch):
    tooltips = []
    monkeypatch.setattr(column_view, "_set_required_mods_pointer_cursor", lambda *_a: None)
    monkeypatch.setattr(column_view, "_set_lazy_tooltip", lambda _w, text: tooltips.append(text))
    monkeypatch.setattr(column_view, "_popdown_required_mods_popover", lambda *_a: None)
    widget = SimpleNamespace()
    obj = ServerObject(ip=IP, gport=2302, name="Nebeltal", mods_unresolved=("CodeLock",),
                       mods_json=json.dumps([{"name": "CF", "steamWorkshopId": 1559212036}]))
    column_view._bind_required_mods_popover_target(widget, obj)
    assert widget._dzll_required_mod_names == ["CF", f"CodeLock {column_view.UNRESOLVED_MOD_SUFFIX}"]
    assert tooltips[-1] == "View required mods (1 without a Workshop ID)"
    clean = ServerObject(ip=IP, gport=2302, mods_json=json.dumps([{"name": "CF", "steamWorkshopId": 1559212036}]))
    column_view._bind_required_mods_popover_target(widget, clean)
    assert widget._dzll_required_mod_names == ["CF"] and tooltips[-1] == "View required mods"
