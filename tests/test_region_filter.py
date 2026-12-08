"""Region Filters: browser filter, sidebar control, chip layout and window height."""

import itertools
from types import SimpleNamespace

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from dzll_launcher import region_filter_ui, settings, settings_ui, sidebar_ui
from dzll_launcher.config import DISCLAIMER_COLOR, DIVIDER_COLOR, SIDEBAR_WIDTH, SIDEBAR_INNER_PADDING
from dzll_launcher.region_filter_ui import RegionChip, RegionChipArea, RegionFilterControl
from dzll_launcher.server_regions import REGIONS
from dzll_launcher.styles import get_app_css
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow, fav_key

CHIP_AREA_WIDTH = SIDEBAR_WIDTH - 2 * SIDEBAR_INNER_PADDING


# --- browser filter ------------------------------------------------------

def _server(country, *, fav=False, custom=False, ip="10.0.0.2"):
    obj = ServerObject(ip=ip, gport=2302, qport=2303, name="Server", country=country, ping=40, max_players=60)
    obj.search_blob = "server"
    obj.custom = custom
    obj.fav = fav
    return obj


def _state(regions=()):
    return {
        "live": {},
        "query": "",
        "mod_query_mode": False,
        "mod_query": (),
        "hide_test_servers": False,
        "max_players_cutoff": 0,
        "selected_map": "All Maps",
        "regions": frozenset(regions),
    }


def _matches(obj, regions=(), *, fav=False):
    state = _state(regions)
    favorites = {fav_key(obj.ip, obj.gport): True} if fav else {}
    host = SimpleNamespace(favorites=favorites, _filter_state=state, _build_filter_state=lambda: state)
    return DZLLWindow._combined_filter_func(host, obj)


def test_nothing_ticked_shows_every_region():
    for country in ("GB", "RU", "UA", "US", "BR", "", "ZZ"):
        assert _matches(_server(country)) is True


def test_ticked_regions_show_only_those_regions():
    regions = {"europe", "north_america"}
    assert _matches(_server("GB"), regions) is True
    assert _matches(_server("us"), regions) is True
    assert _matches(_server("RU"), regions) is False
    assert _matches(_server("UA"), regions) is False
    assert _matches(_server("BR"), regions) is False


def test_ukraine_has_its_own_tick():
    assert _matches(_server("UA"), {"europe"}) is False
    assert _matches(_server("UA"), {"ukraine"}) is True
    assert _matches(_server("GB"), {"ukraine"}) is False


def test_other_catches_blank_and_unknown_countries():
    assert _matches(_server(""), {"europe"}) is False
    assert _matches(_server(""), {"other"}) is True
    assert _matches(_server("ZZ"), {"other"}) is True


def test_favourites_show_whatever_region_is_ticked():
    assert _matches(_server("BR", fav=True), {"europe"}, fav=True) is True
    # A server added by IP has no country but stays visible while it is a favourite.
    assert _matches(_server("", custom=True, fav=True), {"europe"}, fav=True) is True


def test_filter_state_sanitizes_the_saved_regions():
    popover = SimpleNamespace(normal_filter_text=lambda: "", chip_query_terms=lambda: ())
    host = SimpleNamespace(
        settings={"filter_regions": ["asia", "mars", "europe", 7]},
        _mod_suggestion_popover=popover,
        live={},
    )
    state = DZLLWindow._build_filter_state(host)
    assert state["regions"] == frozenset({"asia", "europe"})
    host.settings = {"filter_regions": "europe"}
    assert DZLLWindow._build_filter_state(host)["regions"] == frozenset()


def test_default_setting_shows_all():
    assert settings.DEFAULTS["filter_regions"] == []


# --- GTK fixtures ----------------------------------------------------------

@pytest.fixture
def gtk_display():
    Gtk.init_check()
    display = Gdk.Display.get_default()
    if display is None:
        pytest.skip("usable GTK display is unavailable")
    provider = Gtk.CssProvider()
    provider.load_from_bytes(GLib.Bytes.new(get_app_css(DIVIDER_COLOR, SIDEBAR_WIDTH, DISCLAIMER_COLOR)))
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    yield
    Gtk.StyleContext.remove_provider_for_display(display, provider)


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(path))
    return path


@pytest.fixture
def save_calls(monkeypatch):
    calls = []
    original = region_filter_ui.save_settings

    def recording_save(values):
        calls.append(dict(values))
        return original(values)

    monkeypatch.setattr(region_filter_ui, "save_settings", recording_save)
    return calls


class _Store:
    def __init__(self, rows):
        self.rows = list(rows)

    def get_n_items(self):
        return len(self.rows)

    def get_item(self, index):
        return self.rows[index]


def _control(saved=None, store=None):
    host = SimpleNamespace(settings=dict(settings.DEFAULTS), store=store)
    host.settings.update(saved or {})
    changes = []
    control = RegionFilterControl(host, on_change=lambda: changes.append(True))
    return host, control, changes


def _chip_texts(control):
    return [chip.full_text for chip in control.chip_area.chips()]


# --- control ---------------------------------------------------------------

def test_new_user_has_nothing_ticked_and_no_chips(gtk_display, settings_path, save_calls):
    _host, control, changes = _control()
    assert control.selected() == ()
    assert control.chip_area.get_visible() is False
    assert changes == [] and save_calls == []


def test_saved_regions_restore_without_refresh_or_save(gtk_display, settings_path, save_calls):
    _host, control, changes = _control({"filter_regions": ["other", "europe", "mars"]})
    assert control.selected() == ("europe", "other")
    assert _chip_texts(control) == ["Europe", "Other"]
    assert control.chip_area.get_visible() is True
    assert changes == [] and save_calls == []


def test_ticking_saves_and_refreshes(gtk_display, settings_path):
    host, control, changes = _control()
    control._checks["north_america"].set_active(True)
    control._checks["europe"].set_active(True)
    assert host.settings["filter_regions"] == ["europe", "north_america"]
    assert settings.load_settings()["filter_regions"] == ["europe", "north_america"]
    assert _chip_texts(control) == ["Europe", "North America"]
    assert len(changes) == 2


def test_chip_remove_unticks_its_region(gtk_display, settings_path):
    host, control, _changes = _control({"filter_regions": ["europe", "asia"]})
    control.chip_area.chips()[0].remove()
    assert control._checks["europe"].get_active() is False
    assert host.settings["filter_regions"] == ["asia"]
    assert _chip_texts(control) == ["Asia"]


def test_show_all_clears_with_one_refresh(gtk_display, settings_path):
    host, control, changes = _control({"filter_regions": ["europe", "asia", "africa"]})
    control.set_selected(())
    assert control.selected() == ()
    assert host.settings["filter_regions"] == []
    assert control.chip_area.get_visible() is False
    assert changes == [True]


def test_set_selected_unchanged_does_nothing(gtk_display, settings_path, save_calls):
    _host, control, changes = _control({"filter_regions": ["europe"]})
    control.set_selected(["europe"])
    assert changes == [] and save_calls == []


def test_counts_cover_loaded_servers_except_added_by_ip(gtk_display, settings_path):
    store = _Store([_server("GB"), _server("DE"), _server("UA"), _server(""), _server("", custom=True)])
    _host, control, _changes = _control(store=store)
    control.refresh_counts()
    assert control._counts["europe"].get_text() == "2"
    assert control._counts["ukraine"].get_text() == "1"
    assert control._counts["other"].get_text() == "1"
    assert control._counts["asia"].get_text() == "0"


# --- sidebar integration ---------------------------------------------------

class _SidebarHost:
    def __init__(self, saved):
        self.settings = saved
        self._filter_timing = None
        self.filter_changes = []

    def _filter_refresh_is_suppressed(self):
        return False

    def _on_filter_changed(self, **kwargs):
        self.filter_changes.append(kwargs.get("reason"))

    def _apply_setting_runtime_effects(self, _key):
        pass


def _sidebar(saved=None):
    values = settings.load_settings()
    values.update(saved or {})
    host = _SidebarHost(values)
    host.frame = sidebar_ui.build_sidebar(host, include_toolbar=False)
    return host


def test_sidebar_restores_regions_quietly_and_refreshes_on_change(gtk_display, settings_path, save_calls):
    host = _sidebar({"filter_regions": ["asia"]})
    assert host.region_filter.selected() == ("asia",)
    assert host.filter_changes == [] and save_calls == []
    host.region_filter._checks["oceania"].set_active(True)
    assert host.filter_changes == ["region"]
    assert settings.load_settings()["filter_regions"] == ["asia", "oceania"]


def test_sidebar_places_button_and_chips_between_the_dividers(gtk_display, settings_path):
    host = _sidebar()
    button = host.region_filter.button
    chips = host.region_filter.chip_area
    assert button.get_next_sibling() is chips
    assert button.get_prev_sibling().has_css_class("hr")
    assert chips.get_next_sibling().has_css_class("hr")


def test_settings_reset_keeps_visible_regions_persisted(gtk_display, settings_path, monkeypatch):
    host = _sidebar()
    host.region_filter._checks["europe"].set_active(True)
    host._settings_widgets = {}
    host._obj_by_key = {}
    host._ping_cutoff_ms = 250
    host.live = {}
    host._apply_titlebar_counts = lambda: None
    owner = settings_ui.SettingsUI.__new__(settings_ui.SettingsUI)
    owner._win = host
    monkeypatch.setattr(settings_ui.SettingsUI, "_reset_entry_value", lambda *_a, **_k: None)

    owner._on_reset_settings_clicked()

    assert host.region_filter.selected() == ("europe",)
    assert host.settings["filter_regions"] == ["europe"]
    assert settings.load_settings()["filter_regions"] == ["europe"]


# --- chip layout -----------------------------------------------------------

def _laid_out(regions):
    area = RegionChipArea()
    for region in regions:
        area.append(RegionChip(region.label, region.short, lambda: None, medium=region.chip_medium))
    area.measure(Gtk.Orientation.VERTICAL, CHIP_AREA_WIDTH)
    rect = Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = 0, 0, CHIP_AREA_WIDTH, 100
    area.size_allocate(rect, -1)
    return area


def test_every_selection_fills_at_most_two_rows_in_order(gtk_display):
    for size in range(1, len(REGIONS) + 1):
        for combo in itertools.combinations(REGIONS, size):
            area = _laid_out(combo)
            rows = area.rows(CHIP_AREA_WIDTH)
            labels = [r.label for r in combo]
            assert [chip.full_text for row in rows for chip in row] == labels
            assert len(rows) == (1 if size <= 5 else 2)
            assert all(1 <= len(row) <= region_filter_ui.CHIPS_PER_ROW for row in rows)
            for row in rows:
                used = sum(chip.get_width() for chip in row)
                # Chip widths exclude their 1 px CSS border on each side.
                used += 2 * len(row) + region_filter_ui.CHIP_SPACING * (len(row) - 1)
                assert used == CHIP_AREA_WIDTH, (labels, [c.full_text for c in row])
                assert len({chip.mode for chip in row}) == 1
            area.run_dispose()


def test_names_are_only_cut_in_cut_mode_and_never_below_the_short_name(gtk_display):
    for size in range(1, len(REGIONS) + 1):
        for combo in itertools.combinations(REGIONS, size):
            area = _laid_out(combo)
            for row in area.rows(CHIP_AREA_WIDTH):
                for chip in row:
                    ellipsized = chip.visible_label().get_layout().is_ellipsized()
                    if chip.mode == "cut":
                        assert chip.get_width() + 2 >= chip.ellipsis_width(), chip.full_text
                    elif chip.mode in ("full", "medium"):
                        assert not ellipsized, (chip.mode, chip.full_text)
            area.run_dispose()


def test_three_long_names_use_medium_names_not_short(gtk_display):
    """The row takes the first form that fits the installed font's widths.

    With the usual UI fonts (Noto Sans, Adwaita Sans, Ubuntu Sans) the medium
    names fit; a wider font (DejaVu Sans) falls back to cut names. Either
    way the row never drops to short names while a cut still fits.
    """
    by_id = {r.id: r for r in REGIONS}
    area = _laid_out([by_id["europe"], by_id["north_america"], by_id["south_america"]])
    chips = area.chips()
    avail = CHIP_AREA_WIDTH - region_filter_ui.CHIP_SPACING * (len(chips) - 1)
    modes = {chip.mode for chip in chips}
    if sum(c.full_width() for c in chips) <= avail:
        assert modes == {"full"}, modes
    elif sum(c.medium_width() for c in chips) <= avail:
        assert modes == {"medium"}, modes
        assert [c.visible_label().get_text() for c in chips] == ["Europe", "N. America", "S. America"]
    elif sum(c.ellipsis_width() for c in chips) <= avail:
        assert modes == {"cut"}, modes
    else:
        assert modes == {"short"}, modes
    area.run_dispose()


def test_all_nine_use_two_rows(gtk_display):
    area = _laid_out(REGIONS)
    assert [len(row) for row in area.rows(CHIP_AREA_WIDTH)] == [5, 4]
    area.run_dispose()


# --- window height ---------------------------------------------------------

class _Window:
    def __init__(self, height, width=1200):
        self.height = height
        self.width = width
        self.default_sizes = []

    def get_height(self):
        return self.height

    def get_width(self):
        return self.width

    def set_default_size(self, width, height):
        self.default_sizes.append((width, height))

    def queue_resize(self):
        pass


def _height_control(window, monkeypatch, rows):
    _host, control, _changes = _control()
    monkeypatch.setattr(control, "_normal_window", lambda: window)
    monkeypatch.setattr(control, "_parent_spacing", lambda: 10)
    monkeypatch.setattr(control.chip_area, "row_count", lambda: rows["now"])
    monkeypatch.setattr(control.chip_area, "measure", lambda *_a: (19, 19, -1, -1))
    monkeypatch.setattr(control.chip_area, "get_width", lambda: CHIP_AREA_WIDTH)
    return control


def test_clearing_the_last_row_restores_the_height(gtk_display, settings_path, monkeypatch):
    window = _Window(801)
    rows = {"now": 1}
    control = _height_control(window, monkeypatch, rows)
    control._adjust_window_height(0, 0)
    assert control._height_stack == [801]
    window.height = 801 + 19 + 10
    rows["now"] = 0
    control._adjust_window_height(1, 19)
    assert window.default_sizes == [(1200, 801)]


def test_each_removed_row_steps_the_height_down(gtk_display, settings_path, monkeypatch):
    window = _Window(801)
    rows = {"now": 1}
    control = _height_control(window, monkeypatch, rows)
    control._adjust_window_height(0, 0)
    window.height = 830
    rows["now"] = 2
    control._adjust_window_height(1, 19)
    assert control._height_stack == [801, 830]
    window.height = 852
    rows["now"] = 1
    control._adjust_window_height(2, 41)
    assert window.default_sizes == [(1200, 830)]


def test_a_user_resize_is_kept(gtk_display, settings_path, monkeypatch):
    window = _Window(801)
    rows = {"now": 1}
    control = _height_control(window, monkeypatch, rows)
    control._adjust_window_height(0, 0)
    window.height = 950
    rows["now"] = 0
    control._adjust_window_height(1, 19)
    assert window.default_sizes == []


def test_maximized_window_is_left_alone(gtk_display, settings_path, monkeypatch):
    window = _Window(801)
    rows = {"now": 1}
    control = _height_control(window, monkeypatch, rows)
    control._adjust_window_height(0, 0)
    monkeypatch.setattr(control, "_normal_window", lambda: None)
    rows["now"] = 0
    control._adjust_window_height(1, 19)
    assert window.default_sizes == []
