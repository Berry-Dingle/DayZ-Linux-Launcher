"""Layout of coded messages: Join popup code line, server list warning colour."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from dzll_launcher import error_codes  # noqa: E402
from dzll_launcher import window as window_module  # noqa: E402


def test_code_moves_to_its_own_line():
    assert error_codes.code_on_own_line("Mod download failed. (DZLL-E0304)") == (
        "Mod download failed.\n(DZLL-E0304)"
    )
    assert error_codes.code_on_own_line("Line one\nLine two (DZLL-E0205)") == (
        "Line one\nLine two\n(DZLL-E0205)"
    )


def test_text_without_trailing_code_is_unchanged():
    for text in ("Checking & Preparing Mods for Join...", "Error code: DZLL-E0301",
                 "Already split\n(DZLL-E0304)", ""):
        assert error_codes.code_on_own_line(text) == text


def test_server_list_failures_use_warning_colour_and_reset():
    label = Gtk.Label()
    label.add_css_class("dim-label")
    window_module.show_server_list_message(
        label, window_module.SERVER_LIST_UNAVAILABLE_TEXT, warning=True,
    )
    assert label.has_css_class("server-list-warning")
    assert not label.has_css_class("dim-label")
    assert label.get_visible()
    window_module.show_server_list_message(label, "No Servers Found.")
    assert not label.has_css_class("server-list-warning")
    assert label.has_css_class("dim-label")


def test_overlay_status_renders_code_on_own_line():
    from dzll_launcher.join_preparation_overlay_ui import JoinPreparationOverlayUI as UI

    class Fake:
        def __init__(self):
            self.join_preparation_status_label = Gtk.Label()

    fake = Fake()
    fake.join_preparation_heading = Gtk.Label()
    fake.join_preparation_detail_label = Gtk.Label()
    fake.join_preparation_spinner = Gtk.Spinner()
    fake.join_preparation_progress_bar = Gtk.ProgressBar()
    fake.set_layout_active = lambda *_: None
    fake.title = lambda: "Join"
    fake.start_progress_timer = fake.stop_progress_timer = lambda: None
    fake.get_percent_label = lambda: None
    UI.render_status(fake, "Mod download failed. (DZLL-E0304)", error=True)
    assert fake.join_preparation_status_label.get_text() == "Mod download failed.\n(DZLL-E0304)"
    UI.render_active_text(fake, "Steam is busy (DZLL-E0205)")
    assert fake.join_preparation_status_label.get_text() == "Steam is busy\n(DZLL-E0205)"
