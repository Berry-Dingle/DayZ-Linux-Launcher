"""Direct Connect stage 3: blue star, favourites-only visibility, yellow-above-blue tiers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dzll_launcher import column_view, window
from dzll_launcher.custom_servers import CustomServer, CustomServerStore
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow, fav_key

from test_browser_server_ingestion_validation import _BrowserHost


def obj(name, *, fav=False, custom=False, ip="10.0.0.1", gport=2302, ping=50, played_days=999999):
    o = ServerObject(name=name, ip=ip, gport=gport, qport=gport + 1, fav=fav, custom=custom,
                     ping=ping, sort_ping=ping, players=1, max_players=60,
                     sort_played_days=played_days, played="1 day" if played_days < 999999 else "")
    o.filter_key = fav_key(ip, gport)
    o.search_blob = name.lower()
    return o


# --- star ----------------------------------------------------------------------


def label():
    lbl = SimpleNamespace(markup="")
    lbl.set_markup = lambda value: setattr(lbl, "markup", value)
    return lbl


def button():
    btn = SimpleNamespace(_dzll_label=label(), tooltip="unset")
    btn.set_tooltip_text = lambda value: setattr(btn, "tooltip", value)
    return btn


@pytest.mark.parametrize("fav, custom, state", [
    (False, False, False),
    (True, False, True),
    (True, True, "custom"),
    (False, True, False),
])
def test_star_state(fav, custom, state):
    assert column_view._fav_star_state(ServerObject(fav=fav, custom=custom)) == state


def test_full_bind_colours_and_tooltip():
    btn = button()
    column_view._bind_fav_button(btn, ServerObject(fav=True, custom=True))
    assert "#4ea4f6" in btn._dzll_label.markup and "★" in btn._dzll_label.markup
    assert "hides it from the list" in btn.tooltip
    column_view._bind_fav_button(btn, ServerObject(fav=True))
    assert "#f5c542" in btn._dzll_label.markup and btn.tooltip is None
    column_view._bind_fav_button(btn, ServerObject(fav=False))
    assert "☆" in btn._dzll_label.markup


def test_light_bind_rewrites_on_yellow_to_blue_and_skips_same_state():
    btn = button()
    column_view._bind_fav_button_light(btn, ServerObject(fav=True))
    assert "#f5c542" in btn._dzll_label.markup
    column_view._bind_fav_button_light(btn, ServerObject(fav=True, custom=True))
    assert "#4ea4f6" in btn._dzll_label.markup
    btn._dzll_label.markup = "sentinel"
    column_view._bind_fav_button_light(btn, ServerObject(fav=True, custom=True))
    assert btn._dzll_label.markup == "sentinel"


def test_light_bind_without_tooltip_support():
    btn = SimpleNamespace(_dzll_label=label(), _dzll_fav_state=False)
    column_view._bind_fav_button_light(btn, ServerObject(fav=True, custom=True))
    assert "#4ea4f6" in btn._dzll_label.markup


# --- row flag from the builder -------------------------------------------------


def test_builder_marks_only_injected_custom_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(window.GLib, "timeout_add_seconds", lambda *_args: 1)
    monkeypatch.setattr(window, "suggestion_cache_path", lambda: tmp_path / "mod_suggestions_v1.json")
    rec = CustomServer.create(ip="203.0.113.10", gport=2302, qport=27016, qport_source="steam",
                              name="Mine", mods=[(1559212036, "CF")])
    db_row = dict(rec.to_db_row(), ip="198.51.100.1", name="DB server")
    host = _BrowserHost()
    host._custom_server_injected_keys = frozenset({rec.key})
    assert DZLLWindow._load_rows_into_store(host, [db_row, rec.to_db_row()])
    assert host._obj_by_key[rec.key].custom is True
    assert host._obj_by_key["198.51.100.1:2302"].custom is False


def test_apply_db_rows_sets_injected_keys_before_building():
    store = CustomServerStore()
    store.upsert(CustomServer.create(ip="203.0.113.10", gport=2302, qport=27016, qport_source="manual"))
    seen = []
    host = SimpleNamespace(
        custom_servers=store,
        _startup_live_generation=0,
        _server_companion_rows_loaded=False,
        _set_map_choices=lambda *_: None,
        _restore_server_companion_if_enabled=lambda: None,
        _set_updating=lambda *_: None,
        _auto_sort_lowest_ping_after_startup=lambda: None,
        _complete_startup_presentation=lambda: None,
    )
    host._load_rows_into_store = lambda rows: seen.append(set(host._custom_server_injected_keys)) or True
    DZLLWindow._apply_db_rows(host, [], False)
    assert seen == [{"203.0.113.10:2302"}]


# --- visibility --------------------------------------------------------------


def filter_host(favorites, **state):
    base = {"live": {}, "selected_map": "All Maps", "hide_test_servers": True}
    base.update(state)
    return SimpleNamespace(_filter_state=base, favorites=favorites)


def test_custom_server_hidden_unless_favourite():
    custom = obj("Mine", custom=True)
    assert DZLLWindow._combined_filter_func(filter_host({}), custom) is False
    custom.fav = True
    assert DZLLWindow._combined_filter_func(filter_host({custom.filter_key: True}), custom) is True


def test_favourite_custom_server_gets_favourite_exemptions():
    custom = obj("my test server", fav=True, custom=True, ping=-1)
    custom.is_likely_test_server = True
    host = filter_host({custom.filter_key: True}, online_only=True)
    assert DZLLWindow._combined_filter_func(host, custom) is True


def test_ordinary_row_unaffected():
    plain = obj("Plain")
    assert DZLLWindow._combined_filter_func(filter_host({}), plain) is True


# --- sort tiers ----------------------------------------------------------------


def sort_host(*, pin=False, show_fav=False):
    return SimpleNamespace(
        settings={"pin_favorite_servers": pin},
        cb_show_fav=SimpleNamespace(get_active=lambda: show_fav),
    )


def test_tiers_off_when_neither_pin_nor_show_favourites():
    host = sort_host()
    for o in (obj("a", fav=True), obj("b", fav=True, custom=True), obj("c")):
        assert DZLLWindow._favourite_sort_group(host, o) == 0


@pytest.mark.parametrize("pin, show_fav", [(True, False), (False, True), (True, True)])
def test_yellow_above_blue_above_rest(pin, show_fav):
    host = sort_host(pin=pin, show_fav=show_fav)
    assert DZLLWindow._favourite_sort_group(host, obj("y", fav=True)) == 0
    assert DZLLWindow._favourite_sort_group(host, obj("b", fav=True, custom=True)) == 1
    assert DZLLWindow._favourite_sort_group(host, obj("n")) == 2


def test_show_favourites_without_checkbox_is_off():
    host = SimpleNamespace(settings={"pin_favorite_servers": False})
    assert DZLLWindow._favourite_sort_group(host, obj("y", fav=True)) == 0


def comparator_host(*, pin=True, sort_key="ping", show_fav=False):
    return SimpleNamespace(
        settings={"pin_favorite_servers": pin, "prioritise_trusted_servers": False},
        cb_show_fav=SimpleNamespace(get_active=lambda: show_fav),
        sort_key=sort_key,
        sort_asc=True,
    )


def ordered(host, objs):
    import functools

    def cmp(a, b):
        result = DZLLWindow._sort_func_impl(host, a, b)
        return {window.Gtk.Ordering.SMALLER: -1, window.Gtk.Ordering.EQUAL: 0,
                window.Gtk.Ordering.LARGER: 1}[result]

    return [o.name for o in sorted(objs, key=functools.cmp_to_key(cmp))]


@pytest.mark.parametrize("sort_key", ["ping", "played"])
def test_comparator_pins_yellow_then_blue(sort_key):
    rows = [
        obj("plain-fast", ping=5, ip="10.0.0.1"),
        obj("blue-mid", fav=True, custom=True, ping=20, ip="10.0.0.2", played_days=1),
        obj("yellow-slow", fav=True, ping=90, ip="10.0.0.3", played_days=3),
    ]
    assert ordered(comparator_host(sort_key=sort_key), rows) == ["yellow-slow", "blue-mid", "plain-fast"]


def test_comparator_show_favourites_without_pin_still_tiers():
    rows = [
        obj("blue-fast", fav=True, custom=True, ping=5, ip="10.0.0.2"),
        obj("yellow-slow", fav=True, ping=90, ip="10.0.0.3"),
    ]
    assert ordered(comparator_host(pin=False, show_fav=True), rows) == ["yellow-slow", "blue-fast"]


def test_comparator_without_tiers_uses_plain_sort():
    rows = [
        obj("yellow-slow", fav=True, ping=90, ip="10.0.0.3"),
        obj("blue-fast", fav=True, custom=True, ping=5, ip="10.0.0.2"),
    ]
    assert ordered(comparator_host(pin=False), rows) == ["blue-fast", "yellow-slow"]


# --- snapshot rebuild path (the live browser list) ---------------------------


def test_rebuild_pins_yellow_then_blue_and_hides_unstarred_custom(monkeypatch):
    from test_pin_favourites_filter_priority import base_state, rebuild_host, server

    monkeypatch.setattr(window, "save_favorites", lambda _value: None)
    monkeypatch.setattr(window.GLib, "idle_add", lambda callback: callback() or 1)
    plain = server("Plain", ping=5, ip="10.0.0.5")
    blue = server("Blue", fav=True, custom=True, ping=10, ip="10.0.0.6")
    yellow = server("Yellow", fav=True, ping=90, ip="10.0.0.7")
    state = base_state(plain)
    host, visible = rebuild_host([plain, blue, yellow], pin=True, state=state)
    host.favorites = {fav_key(o.ip, o.gport): True for o in (blue, yellow)}
    host.scroller = SimpleNamespace(get_vadjustment=lambda: None)
    host._on_filter_changed = lambda **_kwargs: DZLLWindow._rebuild_column_view_store(
        host, reorder_reason="favourites"
    )
    DZLLWindow._rebuild_column_view_store(host, reorder_reason="initial")
    assert visible.rows == [yellow, blue, plain]

    DZLLWindow._toggle_favorite_for_obj(host, blue)   # un-star: hidden at once
    assert visible.rows == [yellow, plain]
    DZLLWindow._toggle_favorite_for_obj(host, blue)   # re-star: back, blue tier
    assert visible.rows == [yellow, blue, plain]
