"""The three formerly silent failures are now reported (E0102, E0103, E0403)."""

from __future__ import annotations

import json
import logging
import os
import time

import pytest
from gi.repository import GLib

from dzll_launcher import app_notices, error_codes, settings
from dzll_launcher import window as window_module
from dzll_launcher.companion_restart_phase2_runtime import RuntimeNotice
from dzll_launcher.startup_presentation import StartupPresentationCoordinator

from test_core_startup_robustness import (  # noqa: F401
    _close_window,
    _new_app,
    isolated_window_state,
)


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(path))
    monkeypatch.setattr(settings, "_load_problem", None)
    monkeypatch.setattr(settings, "_save_failure_reported", False)
    monkeypatch.setattr(settings, "_save_failure_handler", None)
    return path


# ---- E0102: damaged or unreadable settings -------------------------------

@pytest.mark.parametrize("content", ['{"ingame_name": "Survivor"', "[1, 2]", "\xff\xfe"])
def test_damaged_settings_are_kept_aside_and_reported(settings_file, content, caplog):
    settings_file.write_bytes(content.encode("latin-1"))
    with caplog.at_level(logging.ERROR, logger="dzll_launcher.error_codes"):
        loaded = settings.load_settings()
    problem = settings.take_load_problem()
    assert loaded == settings.load_settings()  # the defaults
    assert problem.kind == "damaged"
    kept = problem.kept_path
    assert kept and os.path.basename(kept).startswith("settings.json.broken-")
    assert open(kept, "rb").read() == content.encode("latin-1")
    assert not settings_file.exists()
    assert settings.take_load_problem() is None  # reported once
    assert any("[DZLL-E0102]" in r.getMessage() for r in caplog.records)
    # The next save writes a fresh file and leaves the kept copy alone.
    settings.save_settings(loaded)
    assert json.loads(settings_file.read_text())["ingame_name"] == ""
    assert open(kept, "rb").read() == content.encode("latin-1")


def test_missing_or_valid_settings_report_nothing(settings_file):
    settings.load_settings()
    assert settings.take_load_problem() is None
    settings_file.write_text('{"ingame_name": "Survivor"}')
    assert settings.load_settings()["ingame_name"] == "Survivor"
    assert settings.take_load_problem() is None


def test_unreadable_settings_are_reported_and_left_in_place(settings_file):
    settings_file.mkdir()  # opening a folder raises an OSError
    settings.load_settings()
    problem = settings.take_load_problem()
    assert problem.kind == "unreadable" and problem.kept_path is None
    assert settings_file.is_dir()


def test_settings_load_notice_texts(monkeypatch):
    monkeypatch.setenv("HOME", "/home/alice")
    kept = settings.SettingsLoadProblem("damaged", "/home/alice/.config/dzll/settings.json.broken-1")
    notice = app_notices.settings_load_notice(kept)
    assert notice.code == error_codes.E0102 and notice.kind == "app_error"
    assert "settings.json.broken-1" in notice.body
    assert notice.backup_path == "~/.config/dzll/settings.json.broken-1"
    lost = app_notices.settings_load_notice(settings.SettingsLoadProblem("damaged"))
    assert "could not be kept" in lost.body and lost.backup_path is None
    unreadable = app_notices.settings_load_notice(settings.SettingsLoadProblem("unreadable"))
    assert "could not open" in unreadable.body


# ---- E0103: settings save failure ------------------------------------------

def test_save_failure_is_reported_once_and_still_raises(settings_file, monkeypatch, caplog):
    calls = []
    settings.set_save_failure_handler(lambda: calls.append(1))

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(settings, "_write_json", fail)
    with caplog.at_level(logging.ERROR, logger="dzll_launcher.error_codes"):
        for _ in range(2):
            with pytest.raises(OSError):
                settings.save_settings({})
    assert calls == [1]
    assert sum("[DZLL-E0103]" in r.getMessage() for r in caplog.records) == 1


def test_clearing_a_save_handler_only_removes_its_own(settings_file):
    first, second = (lambda: None), (lambda: None)
    settings.set_save_failure_handler(second)
    settings.clear_save_failure_handler(first)
    assert settings._save_failure_handler is second
    settings.clear_save_failure_handler(second)
    assert settings._save_failure_handler is None


# ---- Notice queue ------------------------------------------------------------

def _notice(title):
    return RuntimeNotice(kind="app_error", title=title, body="body")


def test_queued_notices_show_one_at_a_time_after_startup():
    shown = []
    coordinator = StartupPresentationCoordinator(
        pending_notice=_notice("companion"),
        hide_startup=lambda: None,
        maybe_show_update=lambda: False,
        blockers_visible=lambda: False,
        show_notice=lambda notice: shown.append(notice.title) or True,
    )
    assert coordinator.queue_notice(_notice("settings")) is False  # startup not done
    coordinator.complete_startup()
    assert shown == ["companion"]
    assert coordinator.queue_notice(_notice("save")) is False  # one is showing
    coordinator.notice_dismissed()
    assert shown == ["companion", "settings"]
    coordinator.notice_dismissed()
    assert shown == ["companion", "settings", "save"]
    coordinator.notice_dismissed()
    assert shown == ["companion", "settings", "save"]
    coordinator.begin_shutdown()
    assert coordinator.queue_notice(_notice("late")) is False


# ---- Real window ---------------------------------------------------------------

def _settle(seconds=0.5):
    context = GLib.MainContext.default()
    end = time.time() + seconds
    while time.time() < end:
        context.iteration(False)
        time.sleep(0.005)


def test_window_reports_damaged_settings_after_startup(isolated_window_state):
    open(settings.SETTINGS_PATH, "w").write("{not json")
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.present()
        _settle(1.0)
        win._complete_startup_presentation()
        _settle()
        ui = win.restart_learning_notice_ui
        assert ui.visible()
        assert ui.title_label.get_text() == "Settings Could Not Be Read"
        assert ui.body_label.get_text().endswith("Error code: DZLL-E0102")
        assert "settings.json.broken-" in ui.path_label.get_text()
    finally:
        _close_window(app, win)


def test_window_reports_failed_manual_server_list_update(isolated_window_state, monkeypatch):
    monkeypatch.setattr(window_module, "fetch_db_overwrite_local", lambda: False)
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.present()
        _settle(1.0)
        win._complete_startup_presentation()
        win.restart_learning_notice_ui.hide()
        win._manual_update_server_database()
        deadline = time.time() + 5
        while time.time() < deadline and not win.restart_learning_notice_ui.visible():
            _settle(0.05)
        ui = win.restart_learning_notice_ui
        assert ui.title_label.get_text() == "Server List Not Updated"
        assert ui.body_label.get_text().endswith("Error code: DZLL-E0403")
        assert not win._server_db_update_inflight
    finally:
        _close_window(app, win)


def test_server_database_results_are_not_starved_by_the_updating_spinner(isolated_window_state, monkeypatch):
    # The updating spinner redraws at a higher priority than idle callbacks.
    # On a slow renderer a redraw is always due, so the worker's result must
    # come back at default priority or it never runs.
    monkeypatch.setattr(window_module, "fetch_db_overwrite_local", lambda: False)
    priorities = []
    real_idle_add = window_module.GLib.idle_add

    def recording_idle_add(fn, *args, **kwargs):
        if getattr(fn, "__name__", "") in ("finish", "finish_startup"):
            priorities.append((fn.__name__, kwargs.get("priority", GLib.PRIORITY_DEFAULT_IDLE)))
        return real_idle_add(fn, *args, **kwargs)

    monkeypatch.setattr(window_module.GLib, "idle_add", recording_idle_add)
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.present()
        _settle(1.0)
        win._complete_startup_presentation()
        win.restart_learning_notice_ui.hide()
        win._manual_update_server_database()
        deadline = time.time() + 5
        while time.time() < deadline and not any(name == "finish" for name, _ in priorities):
            _settle(0.05)
        assert ("finish", GLib.PRIORITY_DEFAULT) in priorities
        assert all(priority == GLib.PRIORITY_DEFAULT for _name, priority in priorities)
    finally:
        _close_window(app, win)


def test_window_reports_settings_save_failure_once(isolated_window_state, monkeypatch):
    monkeypatch.setattr(settings, "_save_failure_reported", False)
    app = _new_app()
    win = window_module.DZLLWindow(app)
    try:
        win.present()
        _settle(1.0)
        win._complete_startup_presentation()
        win.restart_learning_notice_ui.hide()

        def fail(*_args, **_kwargs):
            raise OSError("read-only file system")

        monkeypatch.setattr(settings, "_write_json", fail)
        for _ in range(2):
            with pytest.raises(OSError):
                settings.save_settings(win.settings)
        _settle()
        ui = win.restart_learning_notice_ui
        assert ui.visible() and ui.title_label.get_text() == "Settings Not Saved"
        ui.hide()
        _settle()
        assert not ui.visible()  # once per session
    finally:
        _close_window(app, win)
    assert settings._save_failure_handler is None
