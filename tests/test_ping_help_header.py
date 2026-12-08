"""The circled ? hover popup after the PING column title (column_view._attach_ping_help)."""

import pytest

from dzll_launcher import column_view as cv


def _gtk():
    from gi.repository import Gdk, Gtk

    Gtk.init()
    if Gdk.Display.get_default() is None:
        pytest.skip("GTK display unavailable")
    return Gtk


def _title_button(Gtk, text):
    button = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    box.append(Gtk.Label(label=text))
    button.set_child(box)
    return button


def test_ping_help_is_added_once_after_the_title():
    Gtk = _gtk()
    button = _title_button(Gtk, "PING")
    assert cv._attach_ping_help(button) is True
    assert cv._attach_ping_help(button) is True  # idempotent

    labels = [w for w in cv._iter_widget_children(button.get_child()) if isinstance(w, Gtk.Label)]
    assert [label.get_text() for label in labels] == ["PING", "?"]
    help_label = button._dzll_ping_help
    assert help_label.get_tooltip_text() == cv.PING_HELP_TEXT
    assert help_label.has_css_class("dzll-column-help")
    # Title lookup (first label) and the sort arrows are unaffected.
    assert cv._column_header_title_for_button(button) == "PING"


def test_help_text_never_explains_the_method():
    text = cv.PING_HELP_TEXT.lower()
    for word in ("icmp", "proxy", "proxies", "provider", "neighbour", "threshold", "a2s"):
        assert word not in text


def test_normalize_adds_help_only_to_ping():
    Gtk = _gtk()
    ping = _title_button(Gtk, "PING")
    players = _title_button(Gtk, "PLAYERS")
    cv._normalize_column_title_button(ping, 6, is_last=False)
    cv._normalize_column_title_button(players, 5, is_last=False)
    assert getattr(ping, "_dzll_ping_help", None) is not None
    assert getattr(players, "_dzll_ping_help", None) is None
