"""Wipe badge: DB ``wipe_reported_at``/``wipe_basis`` shown as a corner triangle."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GObject, Gtk  # noqa: E402

from dzll_launcher import column_view, db, window
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow
from dzll_launcher.wipe_badge import (
    TIER_FRESH,
    TIER_RECENT,
    TIER_STALE,
    parse_wipe,
    wipe_age_days,
    wipe_age_tier,
    wipe_tooltip_text,
)

from test_browser_server_ingestion_validation import _BrowserHost
from test_lazy_tooltip_gtk import (  # noqa: F401 (fixtures)
    column_view_window,
    name_cell_for,
    query_tooltip,
    shown_tooltips,
)


def utc(*args) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


NOW = utc(2026, 12, 8, 12, 0)


# --- parsing ---------------------------------------------------------------------


@pytest.mark.parametrize("reported_at, basis", [
    (None, "date"),
    (0, "date"),
    (-5, "date"),
    ("1796342400", "date"),
    (1796342400.0, "date"),
    (True, "date"),
    (1796342400, None),
    (1796342400, ""),
    (1796342400, "DATE"),
    (1796342400, "guess"),
    (10 ** 20, "date"),
])
def test_invalid_values_mean_no_badge(reported_at, basis):
    assert parse_wipe(reported_at, basis) is None


def test_valid_values_parse():
    assert parse_wipe(1796342400, "date") == (1796342400, "date")
    assert parse_wipe(1795971687, "rename") == (1795971687, "rename")


# --- age and tiers -----------------------------------------------------------------


def test_date_basis_counts_utc_calendar_days():
    written = utc(2026, 12, 4)  # "WIPE 04/12": midnight UTC
    assert wipe_age_days(written, "date", NOW) == 4
    assert wipe_age_days(written, "date", utc(2026, 12, 4, 23, 59)) == 0
    assert wipe_age_days(written, "date", utc(2026, 12, 5, 0, 1)) == 1


def test_rename_basis_counts_whole_days():
    seen = NOW - 3 * 86400 - 60
    assert wipe_age_days(seen, "rename", NOW) == 3
    assert wipe_age_days(NOW - 86399, "rename", NOW) == 0


def test_future_reports_clamp_to_today():
    assert wipe_age_days(NOW + 5 * 86400, "date", NOW) == 0
    assert wipe_age_days(NOW + 600, "rename", NOW) == 0


@pytest.mark.parametrize("days, tier", [
    (0, TIER_FRESH), (7, TIER_FRESH), (8, TIER_RECENT), (30, TIER_RECENT),
    (31, TIER_STALE), (300, TIER_STALE),
])
def test_age_tiers(days, tier):
    assert wipe_age_tier(days) == tier


# --- tooltip -----------------------------------------------------------------


def test_date_tooltip_uses_the_utc_day_in_any_timezone(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        text = wipe_tooltip_text(utc(2026, 10, 15), "date", NOW)
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()
    assert text == "Last wipe reported 54 days ago\nWipe date in the server name: 15 Oct 2026"


def test_rename_tooltip_shows_local_time():
    seen = NOW - 10 * 86400
    local = datetime.fromtimestamp(seen)
    assert wipe_tooltip_text(seen, "rename", NOW) == (
        "Last wipe reported 10 days ago\n"
        f"Wipe added to the server name on {local.day} {local:%b} {local.year}, {local:%H:%M}"
    )


@pytest.mark.parametrize("age, words", [(0, "today"), (1, "1 day ago"), (2, "2 days ago")])
def test_tooltip_day_words(age, words):
    text = wipe_tooltip_text(NOW - age * 86400, "rename", NOW)
    assert text.startswith(f"Last wipe reported {words}\n")


# --- DB read ---------------------------------------------------------------------


BASE_COLUMNS = (
    "ip", "gport", "qport", "name", "map", "players", "maxPlayers", "password",
    "mods", "modCount", "third_person", "timeWarp", "time", "country", "ping", "bm_rank",
)


def make_db(tmp_path, monkeypatch, *, wipe_columns: bool):
    path = tmp_path / "servers.db"
    columns = BASE_COLUMNS + (("wipe_reported_at", "wipe_basis") if wipe_columns else ())
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE servers (" + ", ".join(columns) + ")")
    values = {c: None for c in columns}
    values.update(ip="198.51.100.1", gport=2302, qport=27016, name="X | WIPE 04/12",
                  players=0, maxPlayers=60, mods="[]", modCount=0)
    if wipe_columns:
        values.update(wipe_reported_at=1796342400, wipe_basis="date")
    con.execute("INSERT INTO servers VALUES (" + ",".join("?" for _ in columns) + ")",
                [values[c] for c in columns])
    con.commit()
    con.close()
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(path))


def test_db_read_returns_the_columns(tmp_path, monkeypatch):
    make_db(tmp_path, monkeypatch, wipe_columns=True)
    (row,) = db.read_servers_from_db()
    assert row["wipe_reported_at"] == 1796342400 and row["wipe_basis"] == "date"


def test_older_db_without_the_columns_still_reads(tmp_path, monkeypatch):
    make_db(tmp_path, monkeypatch, wipe_columns=False)
    (row,) = db.read_servers_from_db()
    assert row["wipe_reported_at"] is None and row["wipe_basis"] is None


# --- row building ----------------------------------------------------------------


def db_row(ip, reported_at, basis):
    return {"ip": ip, "gport": 2302, "qport": 27016, "name": ip, "map": "chernarusplus",
            "players": 0, "maxPlayers": 60,
            "mods": json.dumps([{"name": "CF", "steamWorkshopId": 1559212036}]),
            "modCount": 1, "wipe_reported_at": reported_at, "wipe_basis": basis}


def test_builder_sets_the_wipe(monkeypatch, tmp_path):
    monkeypatch.setattr(window.GLib, "timeout_add_seconds", lambda *_args: 1)
    monkeypatch.setattr(window, "suggestion_cache_path", lambda: tmp_path / "mod_suggestions_v1.json")
    host = _BrowserHost()
    host._custom_server_injected_keys = frozenset()
    assert DZLLWindow._load_rows_into_store(host, [
        db_row("198.51.100.1", 1796342400, "date"),
        db_row("198.51.100.2", None, None),
        db_row("198.51.100.3", "junk", "date"),
    ])
    assert host._obj_by_key["198.51.100.1:2302"].wipe == (1796342400, "date")
    assert host._obj_by_key["198.51.100.2:2302"].wipe is None
    assert host._obj_by_key["198.51.100.3:2302"].wipe is None


def test_both_row_creation_sites_set_the_wipe():
    source = window.__file__
    text = open(source, encoding="utf-8").read()
    assert text.count('wipe=parse_wipe(dbrow.get("wipe_reported_at"), dbrow.get("wipe_basis"))') == 2


# --- name cell (real GTK) ----------------------------------------------------------


@pytest.fixture
def gtk_display():
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip("usable GTK display is unavailable")


def server(name, wipe=None):
    return ServerObject(name=name, ip="198.51.100.9", gport=2302, qport=27016, wipe=wipe)


def tooltip_at(widget, shown, x, y):
    tooltip = GObject.new(Gtk.Tooltip)
    handled = widget.emit("query-tooltip", x, y, False, tooltip)
    return shown.get(tooltip) if handled else None


def test_badge_shows_only_for_a_wipe_and_clears_the_name(
    gtk_display, column_view_window, shown_tooltips,
):
    reported = int(time.time()) - 3 * 86400
    view, _store = column_view_window([server("Wiped", (reported, "rename")), server("Plain")])
    wiped = name_cell_for(view, "Wiped")
    plain = name_cell_for(view, "Plain")

    badge = wiped._dzll_wipe_badge
    assert badge.get_visible() and badge.get_content_width() == column_view.WIPE_BADGE_SIZE
    assert wiped._dzll_name_label.get_margin_end() == column_view.WIPE_NAME_CLEARANCE
    assert query_tooltip(badge, shown_tooltips).startswith("Last wipe reported 3 days ago\n")
    # The empty lower-left half of the square is not part of the triangle.
    assert tooltip_at(badge, shown_tooltips, 2, 15) is None

    assert not plain._dzll_wipe_badge.get_visible()
    assert plain._dzll_name_label.get_margin_end() == 0
    assert query_tooltip(plain._dzll_wipe_badge, shown_tooltips) is None


@pytest.mark.parametrize("light", [False, True])
def test_recycled_cell_follows_the_new_server(gtk_display, column_view_window, light):
    view, _store = column_view_window([server("Wiped", (utc(2026, 12, 4), "date"))])
    cell = name_cell_for(view, "Wiped")
    bind = column_view._bind_name_cell_light if light else column_view._bind_name_cell

    bind(cell, server("Plain"))
    assert not cell._dzll_wipe_badge.get_visible()
    assert cell._dzll_wipe_badge._dzll_wipe is None
    assert cell._dzll_name_label.get_margin_end() == 0

    bind(cell, server("Again", (utc(2026, 11, 1), "date")))
    assert cell._dzll_wipe_badge.get_visible()
    assert cell._dzll_wipe_badge._dzll_wipe == (utc(2026, 11, 1), "date")

    bind(cell, None)
    assert not cell._dzll_wipe_badge.get_visible()


def test_badge_does_not_change_the_row_height(gtk_display, column_view_window):
    view, _store = column_view_window([server("Wiped", (utc(2026, 12, 4), "date")), server("Plain")])
    wiped = name_cell_for(view, "Wiped")
    plain = name_cell_for(view, "Plain")
    assert wiped.measure(Gtk.Orientation.VERTICAL, 300)[:2] == plain.measure(Gtk.Orientation.VERTICAL, 300)[:2]
