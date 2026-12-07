# region_filter_ui.py
"""Sidebar Region Filters: a button with a popup of region tick boxes, and
chips under the button showing what is ticked.

Nothing ticked shows every region. Ticking regions shows only those
regions (favourites are always shown; see ``DZLLWindow._combined_filter_func``).
The ticked regions persist as the ``filter_regions`` setting.

Chip layout (operator design, 2026-12-07):
- at most five chips per row, at most two rows, fixed region order
- every row is filled edge to edge
- for two rows, the split that shows the most of the names wins
- per row, the first that fits: full names; medium names ("N. America");
  full names cut with "…", each still showing two letters more than its
  short name; short names
- the window height is put back as rows disappear, the same way
  ``StatusRefreshController`` undoes the growth of its progress line
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk, Pango

from .server_regions import REGIONS, count_by_region, sanitize_region_ids
from .settings import save_settings
from .ui_row import attach_pointer_cursor

REGION_FILTER_SETTING = "filter_regions"
REGION_BUTTON_LABEL = "Region Filters"
CHIPS_PER_ROW = 5
CHIP_SPACING = 3
CHIP_ROW_SPACING = 3
# Window growth the chip rows cannot explain beyond this is treated as a user resize.
HEIGHT_RESTORE_SLACK_PX = 4


def _rect(x: int, y: int, width: int, height: int) -> Gdk.Rectangle:
    rect = Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = int(x), int(y), max(0, int(width)), max(0, int(height))
    return rect


MODES = ("full", "medium", "cut", "short")


class RegionChip(Gtk.Widget):
    """A region chip: full, medium and short names, and a remove segment.

    The chip area picks the mode for each row (``set_mode``):
    ``full`` and ``cut`` show the full name (``cut`` is narrower, so it ends
    in "…"), ``medium`` the medium name, ``short`` the short name.
    """

    __gtype_name__ = "DzllRegionChip"

    def __init__(self, full: str, short: str, on_remove, medium: str = ""):
        super().__init__()
        self.add_css_class("region-chip")
        self.set_tooltip_text(full)
        self._full = Gtk.Label(label=full)
        self._medium = Gtk.Label(label=medium or full)
        self._short = Gtk.Label(label=short)
        for label in (self._full, self._medium, self._short):
            label.add_css_class("region-chip-name")
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_single_line_mode(True)
            label.set_width_chars(1)
            label.set_xalign(0.5)
            label.set_parent(self)

        self._close = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._close.add_css_class("mod-search-chip-close")
        self._close.set_tooltip_text(f"Remove {full}")
        attach_pointer_cursor(self._close)
        click = Gtk.GestureClick.new()
        click.set_button(0)
        self._on_remove = on_remove
        click.connect("released", lambda *_args: self.remove())
        self._close.add_controller(click)
        mark = Gtk.Label(label="×")
        mark.add_css_class("mod-search-chip-x")
        mark.set_valign(Gtk.Align.CENTER)
        mark.set_hexpand(True)
        self._close.append(mark)
        self._close.set_parent(self)

        self._mode = "full"
        self.set_mode("full")

    def do_dispose(self):
        for child in (self._full, self._medium, self._short, self._close):
            if child.get_parent() is self:
                child.unparent()

    def remove(self):
        """What the remove segment does: untick this chip's region."""
        self._on_remove()

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def full_text(self) -> str:
        return self._full.get_text()

    @property
    def medium_text(self) -> str:
        return self._medium.get_text()

    @property
    def short_text(self) -> str:
        return self._short.get_text()

    def _label_for(self, mode: str) -> Gtk.Label:
        if mode == "short":
            return self._short
        if mode == "medium":
            return self._medium
        return self._full

    def visible_label(self) -> Gtk.Label:
        return self._label_for(self._mode)

    @staticmethod
    def _natural(widget) -> int:
        return int(widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1])

    def _content(self, label) -> int:
        return self._natural(label) + self._natural(self._close)

    def _css_extra(self) -> int:
        # The chip's own border and padding, which GTK adds around do_measure.
        return max(0, int(self.measure(Gtk.Orientation.HORIZONTAL, -1)[0]) - self._content(self._short))

    def full_width(self) -> int:
        return self._content(self._full) + self._css_extra()

    def medium_width(self) -> int:
        return self._content(self._medium) + self._css_extra()

    def short_width(self) -> int:
        return self._content(self._short) + self._css_extra()

    def ellipsis_width(self) -> int:
        """Narrowest ``cut`` width: the full name cut to two letters more than the short name, plus "…".

        A cut name that shows no more than the short name ("Eur…") is pointless,
        so below this width the short name is used instead.
        """
        full_text = self.full_text
        keep = len(self.short_text) + 2
        if len(full_text) <= keep:
            return self.full_width()
        cut_w = self._full.create_pango_layout(full_text[:keep].rstrip() + "…").get_pixel_size()[0]
        text_w = self._full.create_pango_layout(full_text).get_pixel_size()[0]
        label_padding = max(0, self._natural(self._full) - text_w)
        return min(self.full_width(), cut_w + label_padding + self._natural(self._close) + self._css_extra())

    def set_mode(self, mode: str):
        self._mode = mode if mode in MODES else "full"
        shown = self._label_for(self._mode)
        for label in (self._full, self._medium, self._short):
            label.set_child_visible(label is shown)

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._content(self._short), self._content(self._full), -1, -1
        height = max(
            int(w.measure(orientation, -1)[1]) for w in (self._full, self._medium, self._short, self._close)
        )
        return height, height, -1, -1

    def do_size_allocate(self, width, height, baseline):
        close_w = min(int(width), self._natural(self._close))
        shown = self.visible_label()
        for label in (self._full, self._medium, self._short):
            if label is shown:
                label.size_allocate(_rect(0, 0, width - close_w, height), -1)
            else:
                label.size_allocate(_rect(0, 0, 0, height), -1)
        self._close.size_allocate(_rect(width - close_w, 0, close_w, height), -1)


# How readable a row is in each mode, used to pick the two-row split.
_MODE_SCORE = {"full": 3, "medium": 2, "cut": 1, "short": 1}


class RegionChipArea(Gtk.Widget):
    """Lays region chips out in up to two filled rows (see the module docstring)."""

    __gtype_name__ = "DzllRegionChipArea"

    def __init__(self):
        super().__init__()

    def append(self, child):
        child.set_parent(self)

    def chips(self) -> list:
        result = []
        child = self.get_first_child()
        while child is not None:
            if child.get_visible():
                result.append(child)
            child = child.get_next_sibling()
        return result

    def clear(self):
        child = self.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            child.unparent()
            child = following

    def do_dispose(self):
        self.clear()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    @staticmethod
    def _grow(avail: int, base: list[int], room: list[int]) -> list[int]:
        """Start from ``base`` and share the spare width in proportion to ``room``; fills ``avail``."""
        spare = max(0, avail - sum(base))
        total_room = sum(room)
        if total_room > 0:
            widths = [b + (spare * r) // total_room for b, r in zip(base, room)]
        else:
            widths = [b + spare // len(base) for b in base]
        widths[-1] += avail - sum(widths)
        return widths

    def row_layout(self, chips: list, width: int):
        """Return (mode, widths, score) for one row: the first mode that fits."""
        avail = max(0, int(width) - CHIP_SPACING * (len(chips) - 1))
        score = lambda mode: _MODE_SCORE[mode] * len(chips)  # noqa: E731
        full = [chip.full_width() for chip in chips]
        if sum(full) <= avail:
            return "full", self._grow(avail, full, full), score("full")
        medium = [chip.medium_width() for chip in chips]
        if medium != full and sum(medium) <= avail:
            return "medium", self._grow(avail, medium, medium), score("medium")
        cut = [chip.ellipsis_width() for chip in chips]
        if sum(cut) <= avail:
            # Each chip gets its narrowest sensible cut, then the rest by what it still lacks.
            lacking = [f - c for f, c in zip(full, cut)]
            return "cut", self._grow(avail, cut, lacking), score("cut")
        short = [chip.short_width() for chip in chips]
        return "short", self._grow(avail, [0] * len(chips), short), score("short")

    def rows(self, width: int = 0) -> list[list]:
        """Chips split into rows; with a width, the split showing the most of the names."""
        chips = self.chips()
        count = len(chips)
        if not count:
            return []
        if count <= CHIPS_PER_ROW:
            return [chips]
        splits = [k for k in range(1, count) if k <= CHIPS_PER_ROW and count - k <= CHIPS_PER_ROW]
        best, best_key = None, None
        for k in splits:
            candidate = [chips[:k], chips[k:]]
            score = sum(self.row_layout(row, width)[2] for row in candidate) if width > 0 else 0
            key = (score, -abs(k - (count - k)), k)
            if best_key is None or key > best_key:
                best, best_key = candidate, key
        return best

    def row_count(self) -> int:
        return len(self.rows()) if self.get_visible() else 0

    @staticmethod
    def _row_height(row) -> int:
        return max(int(chip.measure(Gtk.Orientation.VERTICAL, -1)[1]) for chip in row)

    def do_measure(self, orientation, for_size):
        rows = self.rows()
        if not rows:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            minimum = max(
                sum(int(chip.measure(orientation, -1)[0]) for chip in row) + CHIP_SPACING * (len(row) - 1)
                for row in rows
            )
            return minimum, minimum, -1, -1
        height = sum(self._row_height(row) for row in rows) + CHIP_ROW_SPACING * (len(rows) - 1)
        return height, height, -1, -1

    def do_size_allocate(self, width, height, baseline):
        y = 0
        for row in self.rows(width):
            row_h = self._row_height(row)
            mode, widths, _score = self.row_layout(row, width)
            x = 0
            for chip, chip_w in zip(row, widths):
                chip.set_mode(mode)
                chip.size_allocate(_rect(x, y, chip_w, row_h), -1)
                x += chip_w + CHIP_SPACING
            y += row_h + CHIP_ROW_SPACING


class RegionFilterControl:
    """The Region Filters button, its popup and the chip area.

    ``on_change`` runs after the ticked regions change and the setting is saved.
    Restoring the saved regions at construction does not call it.
    """

    def __init__(self, window, on_change):
        self._window = window
        self._on_change = on_change
        self._checks: dict[str, Gtk.CheckButton] = {}
        self._counts: dict[str, Gtk.Label] = {}
        self._restoring = False
        self._height_stack: list = []  # window height before chip row 1, row 2

        self.button = Gtk.Button(label=REGION_BUTTON_LABEL)
        self.button.set_tooltip_text("Show servers hosted in the regions you pick")
        self.button.connect("clicked", lambda *_args: self.popover.popup())

        self.chip_area = RegionChipArea()
        self.chip_area.set_hexpand(True)
        self.chip_area.set_halign(Gtk.Align.FILL)
        self.chip_area.set_visible(False)

        self.popover = self._build_popover()
        self.popover.set_parent(self.button)
        self.popover.connect("show", lambda *_args: self.refresh_counts())
        # A plain Gtk.Button does not unparent a popover it does not own.
        self.button.connect("destroy", lambda *_args: self.popover.unparent())

        self._restoring = True
        try:
            saved = set(sanitize_region_ids(self._settings().get(REGION_FILTER_SETTING)))
            for region_id, check in self._checks.items():
                check.set_active(region_id in saved)
        finally:
            self._restoring = False
        self._rebuild_chips(adjust_height=False)

    # --- popup -----------------------------------------------------------
    def _build_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.set_position(Gtk.PositionType.BOTTOM)
        popover.add_css_class("region-filter-popover")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(8)
        box.set_margin_end(8)

        heading = Gtk.Label(label="Server location", xalign=0)
        heading.add_css_class("heading")
        box.append(heading)
        note = Gtk.Label(label="Where the server is hosted.\nNothing ticked shows all.", xalign=0)
        note.add_css_class("region-filter-note")
        note.set_margin_bottom(4)
        box.append(note)

        for region in REGIONS:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            check = Gtk.CheckButton(label=region.label)
            check.set_hexpand(True)
            if region.indent:
                check.set_margin_start(20)
            check.connect("toggled", self._on_check_toggled)
            count = Gtk.Label(label="", xalign=1)
            count.add_css_class("region-filter-count")
            row.append(check)
            row.append(count)
            box.append(row)
            self._checks[region.id] = check
            self._counts[region.id] = count

        show_all = Gtk.Button(label="Show all")
        show_all.set_margin_top(4)
        attach_pointer_cursor(show_all)
        show_all.connect("clicked", lambda *_args: self.set_selected(()))
        box.append(show_all)

        popover.set_child(box)
        return popover

    def refresh_counts(self):
        """Count the loaded servers per region (servers added by IP excluded)."""
        store = getattr(self._window, "store", None)
        countries = []
        try:
            for index in range(int(store.get_n_items())):
                obj = store.get_item(index)
                if obj is None or bool(getattr(obj, "custom", False)):
                    continue
                countries.append(getattr(obj, "country", ""))
        except Exception:
            countries = []
        counts = count_by_region(countries)
        for region_id, label in self._counts.items():
            label.set_text(f"{counts.get(region_id, 0):,}")

    # --- selection -------------------------------------------------------
    def _settings(self) -> dict:
        settings = getattr(self._window, "settings", None)
        return settings if isinstance(settings, dict) else {}

    def selected(self) -> tuple[str, ...]:
        return tuple(region.id for region in REGIONS if self._checks[region.id].get_active())

    def set_selected(self, region_ids):
        wanted = set(sanitize_region_ids(list(region_ids)))
        if wanted == set(self.selected()):
            return
        self._restoring = True
        try:
            for region_id, check in self._checks.items():
                check.set_active(region_id in wanted)
        finally:
            self._restoring = False
        self._commit()

    def _on_check_toggled(self, _check):
        if self._restoring:
            return
        self._commit()

    def _commit(self):
        self._rebuild_chips()
        settings = getattr(self._window, "settings", None)
        selected = list(self.selected())
        if isinstance(settings, dict) and settings.get(REGION_FILTER_SETTING) != selected:
            settings[REGION_FILTER_SETTING] = selected
            try:
                save_settings(settings)
            except Exception as exc:
                print(f"[UI] Could not save {REGION_FILTER_SETTING}: {exc}", flush=True)
        try:
            self._on_change()
        except Exception as exc:
            print(f"[UI] Region filter refresh failed: {exc}", flush=True)

    # --- chips and window height ------------------------------------------
    def _normal_window(self):
        root = self.chip_area.get_root()
        if not isinstance(root, Gtk.Window):
            return None
        try:
            if root.is_maximized() or root.is_fullscreen():
                return None
        except Exception:
            return None
        return root

    def _parent_spacing(self) -> int:
        parent = self.chip_area.get_parent()
        try:
            return int(parent.get_spacing())
        except Exception:
            return 0

    def _rebuild_chips(self, adjust_height: bool = True):
        old_rows = self.chip_area.row_count()
        old_height = int(self.chip_area.get_height()) if old_rows else 0
        self.chip_area.clear()
        for region in REGIONS:
            if self._checks[region.id].get_active():
                self.chip_area.append(
                    RegionChip(
                        region.label,
                        region.short,
                        lambda rid=region.id: self._checks[rid].set_active(False),
                        medium=region.chip_medium,
                    )
                )
        self.chip_area.set_visible(bool(self.chip_area.chips()))
        self.chip_area.queue_resize()
        if adjust_height:
            self._adjust_window_height(old_rows, old_height)

    def _adjust_window_height(self, old_rows: int, old_height: int):
        """Remember the height before a chip row appears; put it back when the row goes.

        GTK never shrinks a window by itself. Only growth the removed rows can
        explain is undone; a larger difference means the user resized the window.
        Maximized and fullscreen windows are left alone.
        """
        new_rows = self.chip_area.row_count()
        window = self._normal_window()
        if new_rows > old_rows:
            height = int(window.get_height()) if window is not None else 0
            self._height_stack.extend([height if height > 0 else None] * (new_rows - old_rows))
            return
        if new_rows == old_rows:
            return
        saved = None
        for _ in range(old_rows - new_rows):
            saved = self._height_stack.pop() if self._height_stack else None
        if window is None or not saved:
            return
        area_width = max(1, int(self.chip_area.get_width()))
        new_height = int(self.chip_area.measure(Gtk.Orientation.VERTICAL, area_width)[1]) if new_rows else 0
        grown_by = old_height - new_height + (0 if new_rows else self._parent_spacing())
        width = int(window.get_width())
        height = int(window.get_height())
        if width <= 0 or height <= saved or height - saved > grown_by + HEIGHT_RESTORE_SLACK_PX:
            return
        window.set_default_size(width, int(saved))
        window.queue_resize()
