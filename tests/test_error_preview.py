"""The dev error preview covers every code, shows real text and acts on nothing."""

from __future__ import annotations

import ast
import logging
import socket
import subprocess
import time
from pathlib import Path

import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import GLib  # noqa: E402

from dzll_launcher import error_codes, error_preview  # noqa: E402
from dzll_launcher import window as window_module  # noqa: E402

from test_core_startup_robustness import (  # noqa: F401,E402
    _close_window,
    _new_app,
    isolated_window_state,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "dzll_launcher"


def _string_constants(name: str) -> set[str]:
    tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def test_flag_parsing():
    assert not error_preview.enabled({})
    for off in ("", "0", "false", "no", "off"):
        assert not error_preview.enabled({error_preview.ENV_FLAG: off})
    for on in ("1", "yes", "true"):
        assert error_preview.enabled({error_preview.ENV_FLAG: on})


def test_every_code_has_a_preview():
    covered = {preview.code for preview in error_preview.PREVIEWS}
    assert covered == set(error_codes.CODES)
    codes = [preview.code for preview in error_preview.PREVIEWS]
    assert codes == sorted(codes)


def test_copied_texts_still_match_production():
    transfer = _string_constants("companion_learning_transfer_ui.py")
    for _code, title, body in error_preview.TRANSFER_TEXTS:
        assert title in transfer, title
        assert body in transfer, body
    assert error_preview.JOIN_READINESS_PREFIX in _string_constants("join_prepare.py")
    assert error_preview.REAP_UNTRACKED_TEXT in _string_constants("mods_ui.py")
    mod_manager = _string_constants("mods_ui.py") | _string_constants("steam_ugc_backend.py")
    flatpak = _string_constants("settings_ui.py") | _string_constants("mod_manager_recovery.py")
    for _code, text in error_preview.FLATPAK_TEXTS:
        assert text in flatpak, text
    background = _string_constants("background_prepare.py")
    assert any(s.startswith("Timed out waiting for Steam start permission for ") for s in background)
    assert any(s.startswith("Could not obtain Steam start permission for ") for s in background)
    for _code, title, text in error_preview.MOD_MANAGER_TEXTS:
        assert text in mod_manager, text
        assert not title or title in mod_manager, title
    update = _string_constants("update_package.py") | _string_constants("update_ui.py")
    for _code, message in error_preview.UPDATE_TEXTS:
        assert message in update, message


def test_preview_logs_are_marked(caplog):
    with caplog.at_level(logging.ERROR, logger="dzll_launcher.error_codes"):
        with error_preview._marked_logs():
            error_codes.log_error(error_codes.E0704, "x")
        error_codes.log_error(error_codes.E0705, "y")
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["[preview] [DZLL-E0704] Update download failed: x",
                        "[DZLL-E0705] Update could not be saved: y"]


def _settle(seconds=0.3):
    context = GLib.MainContext.default()
    end = time.time() + seconds
    while time.time() < end:
        context.iteration(False)
        time.sleep(0.005)


def test_every_preview_renders_and_undoes_in_the_real_window(isolated_window_state, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("an error preview tried to act")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)

    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.set_default_size(1200, 800)
        win.present()
        _settle(1.0)
        label_before = (win.empty_label.get_text(), win.empty_label.get_visible())
        store_before = win.custom_servers
        info_before = getattr(win, "_update_info", None)
        for preview in error_preview.PREVIEWS:
            shown = error_preview.run_preview(preview, win)
            _settle(0.02)
            assert preview.code in shown.text, preview.label
            assert "Traceback" not in shown.text
            if shown.undo is not None:
                shown.undo()
        _settle()
        assert (win.empty_label.get_text(), win.empty_label.get_visible()) == label_before
        assert win.custom_servers is store_before
        assert getattr(win, "_update_info", None) == info_before
        assert not win.direct_connect_ui.is_open()
        assert not win.update_ui.revealer.get_reveal_child()
        assert not win.restart_learning_notice_ui.revealer.get_reveal_child()
    finally:
        _close_window(app, win)


def test_panel_steps_through_previews(isolated_window_state):
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.present()
        _settle(1.0)
        previews = [p for p in error_preview.PREVIEWS if p.where == "Update card"][:3]
        panel = error_preview.ErrorPreviewPanel(win, previews)
        panel.present()
        _settle()
        assert previews[0].code in panel.text.get_text()
        assert win.update_ui.revealer.get_reveal_child()
        panel.next()
        assert panel.position.get_text() == "2 / 3"
        assert previews[1].code in panel.text.get_text()
        panel.previous()
        panel.previous()
        assert panel.position.get_text() == "3 / 3"
        panel.picker.set_selected(0)
        assert panel.position.get_text() == "1 / 3"
        panel.close()
        _settle()
        assert not win.update_ui.revealer.get_reveal_child()
        assert not panel.window.get_visible()
    finally:
        _close_window(app, win)


@pytest.mark.parametrize("value", ["", "1"])
def test_app_opens_the_panel_only_with_the_flag(monkeypatch, value):
    from dzll_launcher import app as app_module

    opened = []
    monkeypatch.setenv(error_preview.ENV_FLAG, value)
    monkeypatch.setattr(error_preview, "open_later", lambda win: opened.append(win))
    app_module.DZLLApp._maybe_open_error_preview("window")
    assert opened == (["window"] if value else [])
