"""Update card: centred, reachable by the pointer, equal buttons."""

import time

import gi
import pytest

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

        # Eligible but no approval prompt (no pkexec): the manual command.
        target = update_package.InstallTarget("rpm", 45, False)
        monkeypatch.setattr(update_ui_module.update_package, "detect_install", lambda: target)
        prepared = update_package.PreparedUpdate("v9.9.9-beta", "rpm", "/c/u/v9.9.9-beta/p.rpm", "0" * 64)

        def prepare(tag, tgt, *, progress, cancel):
            assert (tag, tgt) == ("v9.9.9-beta", target)
            progress(5, 10)
            return prepared
        monkeypatch.setattr(update_ui_module.update_package, "prepare_update", prepare)
        ui.start_update()
        _settle(0.3)
        assert ui.state == "manual"
        assert _labels(ui) == ["COPY COMMAND"]
        assert ui.command_lbl.get_visible()
        assert ui.command_lbl.get_text() == "sudo dnf install /c/u/v9.9.9-beta/p.rpm"
        assert not ui.progress_bar.get_visible()
        # Showing the card again keeps that state for the same version.
        assert ui.maybe_show(ignore_suppression=True)
        assert ui.state == "manual"

        # Failure: message, retry and the release page.
        def fail(*_a, **_k):
            raise update_package.UpdateError(
                "The download failed (HTTP 500).", code=update_package.error_codes.E0704
            )
        monkeypatch.setattr(update_ui_module.update_package, "prepare_update", fail)
        ui.start_update()
        _settle(0.3)
        assert ui.state == "error"
        assert ui.update_sub_lbl.get_text() == (
            "The download failed (HTTP 500).\n\nError code: DZLL-E0704"
        )
        assert _labels(ui) == ["TRY AGAIN", "OPEN RELEASE PAGE"]
        assert not ui.command_lbl.get_visible()
    finally:
        _close_window(app, win)


class FakeSession:
    """Stands in for update_install.ApprovalSession: answers the prompt."""

    answer = None  # None = approved, else an InstallOutcome
    made = []

    def __init__(self, prepared):
        self.prepared = prepared
        self.aborted = False
        FakeSession.made.append(self)

    def wait_for_approval(self):
        return FakeSession.answer

    def abort(self):
        self.aborted = True


def _eligible(monkeypatch, ui_module, handed, answer=None):
    from dzll_launcher import update_package

    target = update_package.InstallTarget("deb", None, True)
    prepared = update_package.PreparedUpdate("v9.9.9-beta", "deb", "/c/p.deb", "0" * 64)
    monkeypatch.setattr(ui_module.update_package, "detect_install", lambda: target)
    monkeypatch.setattr(ui_module.update_package, "prepare_update", lambda *a, **k: prepared)
    monkeypatch.setattr(ui_module, "INSTALL_COUNTDOWN_TICK_MS", 10)
    FakeSession.answer = answer
    FakeSession.made = []
    monkeypatch.setattr(ui_module.update_install, "ApprovalSession", FakeSession)
    return prepared


def test_update_is_one_click_download_approve_then_install(isolated_window_state, monkeypatch):
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        handed = []
        monkeypatch.setattr(app, "request_update_install", lambda s: handed.append(s))
        ui, _opened = _sync_card(monkeypatch, win)
        prepared = _eligible(monkeypatch, update_ui_module, handed)
        assert ui.update_sub_lbl.get_text() == "Version v9.9.9-beta can be installed via the button below."
        assert _labels(ui) == ["UPDATE", "REMIND ME LATER", "SKIP THIS VERSION"]

        ticks = []
        real = ui._countdown_text
        monkeypatch.setattr(ui, "_countdown_text", lambda n: ticks.append(n) or real(n))
        monkeypatch.setattr(update_ui_module, "INSTALL_COUNTDOWN_TICK_MS", 100)
        # Queue workers so the approval is answered only after the countdown.
        queued = []
        monkeypatch.setattr(ui, "_submit", queued.append)
        ui.start_update()
        queued.pop(0)()  # the download worker
        _settle(0.03)
        assert ui.state == "installing"
        assert ui.update_title_lbl.get_text() == "Installing Update"
        assert ui.update_sub_lbl.get_text() == (
            "The install starts in 12 seconds.\n"
            "Your system will ask you to approve it, then DZLL closes, installs the update and reopens."
        )
        assert _labels(ui) == ["CANCEL"]
        _settle(1.6)
        assert ticks == list(range(12, 0, -1))
        # The system prompt is up; DZLL is still open.
        assert ui.state == "approving"
        assert ui.update_title_lbl.get_text() == "Approve The Install"
        assert _labels(ui) == []
        assert handed == []
        queued.pop(0)()  # the prompt is approved
        _settle(0.1)
        assert ui.state == "closing"
        assert len(handed) == 1 and handed[0].prepared == prepared
        ui.shutdown()  # window shutdown must not abort the handed-over session
        assert not handed[0].aborted
    finally:
        _close_window(app, win)


def test_cancelled_prompt_keeps_dzll_open(isolated_window_state, monkeypatch):
    from dzll_launcher import update_install
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        handed = []
        monkeypatch.setattr(app, "request_update_install", lambda s: handed.append(s))
        ui, _opened = _sync_card(monkeypatch, win)
        _eligible(monkeypatch, update_ui_module, handed,
                  answer=update_install.InstallOutcome(update_install.CANCELLED, 127))
        ui.start_update()
        _settle(0.5)
        assert handed == []  # no restart
        assert ui.state == "result"
        assert ui.update_title_lbl.get_text() == "Update Not Installed"
        assert "not approved" in ui.update_sub_lbl.get_text()
        assert _labels(ui) == ["TRY AGAIN", "CLOSE"]

        # TRY AGAIN goes straight to the prompt: no second countdown.
        counted = []
        monkeypatch.setattr(ui, "_countdown_text", lambda n: counted.append(n) or "")
        FakeSession.answer = update_install.InstallOutcome(update_install.NO_AGENT, 127)
        _buttons(ui.btn_row)[0].emit("clicked")  # TRY AGAIN
        _settle(0.5)
        assert counted == []
        assert ui.state == "manual"
        assert _labels(ui) == ["COPY COMMAND"]
        assert ui.command_lbl.get_text() == "sudo apt install /c/p.deb"
        assert handed == []
    finally:
        _close_window(app, win)


def test_update_waits_while_dzll_is_busy(isolated_window_state, monkeypatch):
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        handed = []
        monkeypatch.setattr(app, "request_update_install", lambda s: handed.append(s))
        ui, _opened = _sync_card(monkeypatch, win)
        prepared = _eligible(monkeypatch, update_ui_module, handed)
        busy = ["a join or mod preparation is running"]
        monkeypatch.setattr(win, "update_install_blocker", lambda: busy[0])

        ui.start_update()
        _settle(0.3)
        assert ui.state == "waiting"
        assert _labels(ui) == ["INSTALL AND RESTART"]
        assert "when a join or mod preparation is running has finished" in ui.update_sub_lbl.get_text()
        assert handed == [] and FakeSession.made == []  # no prompt while busy

        busy[0] = ""
        _buttons(ui.btn_row)[0].emit("clicked")
        _settle(0.5)
        assert len(handed) == 1 and handed[0].prepared == prepared
    finally:
        _close_window(app, win)


def test_busy_after_approval_aborts_the_helper(isolated_window_state, monkeypatch):
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        handed = []
        monkeypatch.setattr(app, "request_update_install", lambda s: handed.append(s))
        ui, _opened = _sync_card(monkeypatch, win)
        _eligible(monkeypatch, update_ui_module, handed)
        busy = [""]
        monkeypatch.setattr(win, "update_install_blocker", lambda: busy[0])
        real_approved = ui._approved

        def became_busy(session):
            busy[0] = "a Mod Manager operation is running"  # started during the prompt
            real_approved(session)
        monkeypatch.setattr(ui, "_approved", became_busy)
        ui.start_update()
        _settle(0.5)
        assert handed == []
        assert FakeSession.made[0].aborted
        assert ui.state == "waiting"
    finally:
        _close_window(app, win)


def test_update_install_can_be_cancelled_during_countdown(isolated_window_state, monkeypatch):
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        handed = []
        monkeypatch.setattr(app, "request_update_install", lambda s: handed.append(s))
        ui, _opened = _sync_card(monkeypatch, win)
        _eligible(monkeypatch, update_ui_module, handed)
        monkeypatch.setattr(update_ui_module, "INSTALL_COUNTDOWN_TICK_MS", 100)
        ui.start_update()
        _settle(0.05)
        assert ui.state == "installing"
        ui.cancel_update()
        _settle(1.6)
        assert ui.state == "offer"
        assert handed == [] and FakeSession.made == []
    finally:
        _close_window(app, win)


def test_window_shutdown_aborts_a_pending_prompt(isolated_window_state, monkeypatch):
    from dzll_launcher import update_ui as update_ui_module

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        ui, _opened = _sync_card(monkeypatch, win)
        prepared = _eligible(monkeypatch, update_ui_module, [])
        monkeypatch.setattr(ui, "_submit", lambda worker: None)  # prompt never answered
        ui.prepared = prepared
        ui._request_approval(prepared)
        assert ui.state == "approving"
        ui.shutdown()
        assert FakeSession.made[0].aborted
    finally:
        _close_window(app, win)


def test_window_update_install_blocker(isolated_window_state):
    from types import SimpleNamespace

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        assert win.update_install_blocker() == ""
        lease = window_module.preparation_operation_gate(win).try_acquire("foreground_join")
        assert win.update_install_blocker() == "a join or mod preparation is running"
        window_module.preparation_operation_gate(win).release(lease)
        assert win.update_install_blocker() == ""
        win._settings_ui._mods_mgr_overlay = SimpleNamespace(_batch_unsubscribe_running=True)
        assert win.update_install_blocker() == "a Mod Manager operation is running"
        win._settings_ui._mods_mgr_overlay = None
        win.companion_learning_transfer._busy = True
        assert win.update_install_blocker() == "a Server Companion import or delete is running"
        assert not win.begin_update_install(object())
        win.companion_learning_transfer._busy = False
    finally:
        _close_window(app, win)


@pytest.mark.parametrize("status,tag,title,labels,command", [
    ("installed", "v0.0.1", "DZLL Has Been Updated", ["OK"], False),
    ("installed", "v99.0.0", "Update Failed", ["COPY COMMAND"], True),  # still old version
    ("dry_run", "v99.0.0", "Test Install Finished", ["OK"], False),
    ("cancelled", "v99.0.0", "Update Not Installed", ["TRY AGAIN", "CLOSE"], False),
    ("file_changed", "v99.0.0", "Update Not Installed", ["TRY AGAIN", "CLOSE"], False),
    ("no_agent", "v99.0.0", "Update Not Installed", ["COPY COMMAND"], True),
    ("not_authorized", "v99.0.0", "Update Not Installed", ["COPY COMMAND"], True),
    ("no_pkexec", "v99.0.0", "Update Not Installed", ["COPY COMMAND"], True),
    ("failed", "v99.0.0", "Update Failed", ["COPY COMMAND"], True),
])
def test_install_result_is_shown_once_after_relaunch(isolated_window_state, status, tag, title, labels, command):
    import json

    updates = isolated_window_state["cache"] / "updates"
    updates.mkdir()
    (updates / "result.json").write_text(json.dumps({
        "tag": tag, "status": status, "command": "sudo apt install /p.deb",
        "log_path": "/c/install.log",
    }))
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        assert not (updates / "result.json").exists()  # read once
        assert win.update_ui.maybe_show()
        assert win.update_ui.update_title_lbl.get_text() == title
        assert _labels(win.update_ui) == labels
        assert win.update_ui.command_lbl.get_visible() is command
        assert win._update_result is None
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
        monkeypatch.setattr(app, "request_update_install", lambda p: seen.setdefault("handed", p))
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
        assert "handed" not in seen
    finally:
        _close_window(app, win)


def test_update_command_style_is_scoped_monospace():
    css = styles.get_app_css("#56575a", 220, "#717171").decode("utf-8")
    block = css.split(".dzll-app-root .update-command", 1)[1].split("}", 1)[0]
    assert "font-family: monospace;" in block


def test_every_card_button_has_the_same_size(isolated_window_state):
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.set_default_size(1200, 800)
        win.present()
        win._update_info = {"tag": "v9.9.9-beta", "url": "https://example.invalid"}
        ui = win.update_ui
        assert ui.maybe_show(ignore_suppression=True)
        _settle(0.5)
        offer = {(b.get_width(), b.get_height()) for b in _buttons(ui.btn_row)}
        assert len(offer) == 1
        ui.show_result({"tag": "v0.0.1", "status": "installed"})
        _settle(0.3)
        ok = [(b.get_width(), b.get_height()) for b in _buttons(ui.btn_row)]
        assert ok == list(offer)
        ui._show_waiting(type("P", (), {"tag": "v9.9.9-beta"})(), "x")
        _settle(0.3)
        assert [(b.get_width(), b.get_height()) for b in _buttons(ui.btn_row)] == list(offer)
    finally:
        _close_window(app, win)
