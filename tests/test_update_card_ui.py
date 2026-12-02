"""Update card: centred, reachable by the pointer, equal buttons."""

import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib, Graphene, Gtk  # noqa: E402

from test_core_startup_robustness import (  # noqa: F401
    _close_window,
    _new_app,
    isolated_window_state,
)
from dzll_launcher import styles
from dzll_launcher import window as window_module


def _settle(seconds=1.5):
    ctx = GLib.MainContext.default()
    end = time.time() + seconds
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.005)


def _button_row(widget):
    found = []

    def walk(w):
        child = w.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Box) and child.get_homogeneous():
                found.append(child)
            walk(child)
            child = child.get_next_sibling()

    walk(widget)
    assert len(found) == 1
    return found[0]


def _buttons(row):
    out = []
    child = row.get_first_child()
    while child is not None:
        out.append(child)
        child = child.get_next_sibling()
    return out


def _is_within(widget, ancestor):
    while widget is not None:
        if widget is ancestor:
            return True
        widget = widget.get_parent()
    return False


def test_update_card_buttons_receive_the_pointer_and_card_is_centred(isolated_window_state):
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.set_default_size(1200, 800)
        win.present()
        win._update_info = {"tag": "v9.9.9-beta", "url": "https://example.invalid"}
        assert win.update_ui.maybe_show(ignore_suppression=True)
        _settle()

        revealer = win.update_ui.revealer
        overlay = revealer.get_parent()
        ok, bounds = revealer.compute_bounds(overlay)
        assert ok
        above = bounds.get_y()
        below = overlay.get_height() - (bounds.get_y() + bounds.get_height())
        assert abs(above - below) <= 2  # vertically centred

        row = _button_row(revealer)
        assert row.get_margin_top() == 15
        buttons = _buttons(row)
        assert [b.get_label() for b in buttons] == ["UPDATE", "REMIND ME LATER", "SKIP THIS VERSION"]
        assert len({(b.get_width(), b.get_height()) for b in buttons}) == 1

        for button in buttons:
            ok, point = button.compute_point(
                win, Graphene.Point().init(button.get_width() / 2, button.get_height() / 2)
            )
            assert ok
            picked = win.pick(point.x, point.y, Gtk.PickFlags.DEFAULT)
            # The hidden learning-notice revealer (crossfade, full size while
            # hidden) used to sit on top and swallow hover and clicks.
            assert _is_within(picked, button), (button.get_label(), type(picked).__name__)

        assert all(b.get_tooltip_text() is None for b in buttons)
    finally:
        _close_window(app, win)


def test_learning_notice_revealer_targets_only_while_shown(isolated_window_state):
    from dzll_launcher.companion_restart_phase2_runtime import RuntimeNotice

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        notice_ui = win.restart_learning_notice_ui
        assert not notice_ui.revealer.get_can_target()
        notice = RuntimeNotice(kind="legacy_reset", title="T", body="B")
        assert notice_ui.show(notice)
        assert notice_ui.revealer.get_can_target()
        notice_ui.hide()
        assert not notice_ui.revealer.get_can_target()
    finally:
        _close_window(app, win)


def test_update_title_is_teal_larger_and_scoped():
    css = styles.get_app_css("#56575a", 220, "#717171").decode("utf-8")
    block = css.split(".dzll-app-root .update-title", 1)[1].split("}", 1)[0]
    assert "color: @dzll_mod_focus;" in block
    assert "font-size: 1.3em;" in block


def test_card_only_offers_strictly_newer_versions():
    from types import SimpleNamespace

    from dzll_launcher import config
    from dzll_launcher.update_ui import UpdateUI

    def shown(tag):
        win = SimpleNamespace(_update_info={"tag": tag}, settings={}, _update_card_dismissed=False)
        ui = UpdateUI(win)
        ui._set_visible = lambda show: None
        return ui.maybe_show(ignore_suppression=True)

    assert shown("v99.0.0-beta")
    assert not shown(config.APP_VERSION)      # same version
    assert not shown("v0.4.2-beta")           # older: never a downgrade
    assert not shown("not-a-version")


def _labels(ui):
    return [b.get_label() for b in _buttons(ui.btn_row)]


def _sync_card(monkeypatch, win):
    """Run the card's download worker inline and apply its idle callbacks."""
    ui = win.update_ui
    monkeypatch.setattr(ui, "_submit", lambda worker: worker())
    opened = []
    monkeypatch.setattr(ui, "open_update_url", lambda *_a: opened.append(True))
    win._update_info = {"tag": "v9.9.9-beta", "url": "https://example.invalid"}
    assert ui.maybe_show(ignore_suppression=True)
    return ui, opened


def test_update_card_download_states(isolated_window_state, monkeypatch):
    from dzll_launcher import update_package, update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        ui, opened = _sync_card(monkeypatch, win)
        assert ui.state == "offer"
        assert _labels(ui) == ["UPDATE", "REMIND ME LATER", "SKIP THIS VERSION"]

        # Not installed from a DZLL package: the release page opens as before.
        monkeypatch.setattr(update_ui_module.update_package, "detect_install",
                            lambda: update_package.Ineligible("not_package_installed"))
        ui.start_update()
        _settle(0.3)
        assert opened == [True]
        assert ui.state == "offer"

        # Eligible: download, then the ready state with the manual command.
        target = update_package.InstallTarget("rpm", 45, True)
        monkeypatch.setattr(update_ui_module.update_package, "detect_install", lambda: target)
        prepared = update_package.PreparedUpdate("v9.9.9-beta", "rpm", "/c/u/v9.9.9-beta/p.rpm", "0" * 64)

        def prepare(tag, tgt, *, progress, cancel):
            assert (tag, tgt) == ("v9.9.9-beta", target)
            progress(5, 10)
            return prepared
        monkeypatch.setattr(update_ui_module.update_package, "prepare_update", prepare)
        ui.start_update()
        _settle(0.3)
        assert ui.state == "ready"
        assert _labels(ui) == ["COPY COMMAND"]
        assert ui.command_lbl.get_visible()
        assert ui.command_lbl.get_text() == "sudo dnf install /c/u/v9.9.9-beta/p.rpm"
        assert not ui.progress_bar.get_visible()
        # Showing the card again keeps the ready state for the same version.
        assert ui.maybe_show(ignore_suppression=True)
        assert ui.state == "ready"

        # Failure: message, retry and the release page.
        def fail(*_a, **_k):
            raise update_package.UpdateError("The download failed (HTTP 500).")
        monkeypatch.setattr(update_ui_module.update_package, "prepare_update", fail)
        ui.start_update()
        _settle(0.3)
        assert ui.state == "error"
        assert ui.update_sub_lbl.get_text() == "The download failed (HTTP 500)."
        assert _labels(ui) == ["TRY AGAIN", "OPEN RELEASE PAGE"]
        assert not ui.command_lbl.get_visible()
    finally:
        _close_window(app, win)


def test_update_card_cancel_ignores_the_late_result(isolated_window_state, monkeypatch):
    from dzll_launcher import update_package, update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        ui, _opened = _sync_card(monkeypatch, win)
        monkeypatch.setattr(update_ui_module.update_package, "detect_install",
                            lambda: update_package.InstallTarget("deb", None, True))
        seen = {}

        def prepare(tag, tgt, *, progress, cancel):
            seen["cancel"] = cancel
            return update_package.PreparedUpdate(tag, "deb", "/p.deb", "0" * 64)
        monkeypatch.setattr(update_ui_module.update_package, "prepare_update", prepare)
        # The worker finishes, but the user cancels before its result is applied.
        ui.start_update()
        assert ui.state == "checking"
        assert _labels(ui) == ["CANCEL"]
        ui.cancel_update()
        _settle(0.3)
        assert seen["cancel"].is_set()
        assert ui.state == "offer"
        assert ui.prepared is None
    finally:
        _close_window(app, win)


def test_update_command_style_is_scoped_monospace():
    css = styles.get_app_css("#56575a", 220, "#717171").decode("utf-8")
    block = css.split(".dzll-app-root .update-command", 1)[1].split("}", 1)[0]
    assert "font-family: monospace;" in block
