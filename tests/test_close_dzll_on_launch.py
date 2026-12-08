"""'Close DZLL on Launch': DZLL quits once DayZ is detected for a Join."""

from pathlib import Path

from dzll_launcher import settings as settings_module
from dzll_launcher import window as window_module


ROOT = Path(__file__).resolve().parents[1]
WINDOW_SOURCE = (ROOT / "src/dzll_launcher/window.py").read_text(encoding="utf-8")
SETTINGS_UI_SOURCE = (ROOT / "src/dzll_launcher/settings_ui.py").read_text(encoding="utf-8")


class FakeApp:
    def __init__(self):
        self.quit_calls = 0

    def quit(self):
        self.quit_calls += 1


class Harness:
    _CLOSE_ON_LAUNCH_MAX_TRIES = window_module.DZLLWindow._CLOSE_ON_LAUNCH_MAX_TRIES
    _close_dzll_after_dayz_launch = window_module.DZLLWindow._close_dzll_after_dayz_launch

    def __init__(self, *, enabled=True, blocker=""):
        self.settings = {"close_dzll_on_launch": enabled}
        self.blocker = blocker
        self.app = FakeApp()
        self.logs = []
        self._shutdown_cleanup_done = False

    def update_install_blocker(self):
        return self.blocker

    def get_application(self):
        return self.app

    def _join_log(self, attempt_id, event, **fields):
        self.logs.append((attempt_id, event, fields))
        return True


def test_default_is_off():
    assert settings_module.DEFAULTS["close_dzll_on_launch"] is False


def test_quits_when_enabled_and_idle():
    h = Harness()
    assert h._close_dzll_after_dayz_launch(7) is False
    assert h.app.quit_calls == 1


def test_does_nothing_when_disabled():
    h = Harness(enabled=False)
    h._close_dzll_after_dayz_launch(7)
    assert h.app.quit_calls == 0


def test_does_nothing_after_shutdown():
    h = Harness()
    h._shutdown_cleanup_done = True
    h._close_dzll_after_dayz_launch(7)
    assert h.app.quit_calls == 0


def test_busy_retries_then_gives_up(monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        window_module.GLib, "timeout_add",
        lambda ms, fn, *args: scheduled.append((ms, fn, args)) or 1,
    )
    h = Harness(blocker="a Mod Manager operation is running")
    h._close_dzll_after_dayz_launch(7, 0)
    assert h.app.quit_calls == 0
    assert scheduled and scheduled[0][0] == 1000 and scheduled[0][2] == (7, 1)

    scheduled.clear()
    h._close_dzll_after_dayz_launch(7, h._CLOSE_ON_LAUNCH_MAX_TRIES - 1)
    assert scheduled == []
    assert h.app.quit_calls == 0
    assert any(event == "close DZLL on launch skipped" for _a, event, _f in h.logs)


def test_busy_clears_then_quits(monkeypatch):
    monkeypatch.setattr(window_module.GLib, "timeout_add", lambda *a: 1)
    h = Harness(blocker="a join or mod preparation is running")
    h._close_dzll_after_dayz_launch(7, 0)
    h.blocker = ""
    h._close_dzll_after_dayz_launch(7, 1)
    assert h.app.quit_calls == 1


def test_scheduled_only_after_dayz_detected_and_join_cleanup():
    detected = WINDOW_SOURCE.index('self._join_log(attempt_id, "DayZ detected")')
    cleanup = WINDOW_SOURCE.index(
        'self._cleanup_join_attempt(attempt_id, "DayZ detected", clear_pending=False)'
    )
    schedule = WINDOW_SOURCE.index("GLib.idle_add(self._close_dzll_after_dayz_launch")
    last_played = WINDOW_SOURCE.index("GLib.idle_add(_mark_last_played)")
    direct_connect = WINDOW_SOURCE.index("GLib.idle_add(self._commit_direct_connect_join")
    assert detected < last_played < direct_connect < cleanup < schedule


def test_toggle_is_first_launch_switch():
    launch = SETTINGS_UI_SOURCE[SETTINGS_UI_SOURCE.index("def _settings_page_launch"):]
    launch = launch[:launch.index("def _settings_page_mods")]
    close_at = launch.index('"Close DZLL on Launch"')
    assert close_at < launch.index('"Start Steam Automatically on Join"')
    assert launch.index("_settings_row_switch") < close_at
    assert launch.count("_settings_row_switch") == launch[close_at - 200:].count("_settings_row_switch")
