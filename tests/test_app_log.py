"""The DZLL log file: location, rotation settings and path redaction."""

import logging
import os
import stat
import sys
import threading

import pytest

from dzll_launcher import app as app_module
from dzll_launcher import app_log


@pytest.fixture
def isolated_logging(monkeypatch, tmp_path):
    """Run setup_logging against a temporary home and undo every global change."""
    home = tmp_path / "home" / "someone"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setattr(app_log, "_active_path", None)
    saved = {}
    for name in app_log._LOGGER_NAMES:
        log = logging.getLogger(name)
        saved[name] = (list(log.handlers), log.level, log.propagate)
    hooks = (sys.excepthook, threading.excepthook)
    yield home
    for name, (handlers, level, propagate) in saved.items():
        log = logging.getLogger(name)
        for handler in list(log.handlers):
            if handler not in handlers:
                log.removeHandler(handler)
                handler.close()
        log.setLevel(level)
        log.propagate = propagate
    sys.excepthook, threading.excepthook = hooks


def test_redacts_home_and_other_user_folders(monkeypatch):
    monkeypatch.setenv("HOME", "/home/alice")
    text = (
        "open /home/alice/.config/dzll/settings.json; cwd=/home/alice; "
        "other /home/bob/x and /var/home/carol/y; keep /home/alice2/z; "
        "uri file:///home/alice/a.json"
    )
    assert app_log.redact_paths(text) == (
        "open ~/.config/dzll/settings.json; cwd=~; "
        "other /home/<user>/x and /var/home/<user>/y; keep /home/<user>/z; "
        "uri file://~/a.json"
    )


def test_setup_writes_private_log_with_redacted_paths(isolated_logging, capsys):
    home = isolated_logging
    path = app_log.setup_logging(version="v9.9.9", extra="Python 3")
    expected = home / ".local" / "state" / "dzll" / "dzll.log"
    assert path == str(expected)
    assert app_log.display_path() == "~/.local/state/dzll/dzll.log"
    assert stat.S_IMODE(os.stat(expected).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(expected.parent).st_mode) == 0o700

    logging.getLogger("dzll_launcher.window").info("read %s", home / ".config" / "dzll")
    logging.getLogger("dzll_launcher.window").warning("warned about %s", home)
    for handler in logging.getLogger("dzll_launcher").handlers:
        handler.flush()
    text = expected.read_text(encoding="utf-8")
    assert "DZLL v9.9.9 started (Python 3)" in text
    assert "read ~/.config/dzll" in text
    assert str(home) not in text
    err = capsys.readouterr().err
    assert "warned about ~" in err
    assert "read ~/.config/dzll" not in err  # INFO stays out of the terminal


def test_setup_rotates_and_is_idempotent(isolated_logging):
    path = app_log.setup_logging()
    handlers = logging.getLogger("dzll_launcher").handlers
    files = [h for h in handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(files) == 1
    assert files[0].maxBytes == app_log.MAX_BYTES and files[0].backupCount == app_log.BACKUP_COUNT
    assert app_log.setup_logging() == path
    assert len(logging.getLogger("dzll_launcher").handlers) == len(handlers)


def test_unwritable_log_folder_falls_back_to_stderr(isolated_logging, monkeypatch, capsys):
    blocker = isolated_logging / "blocked"
    blocker.write_text("not a folder")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    assert app_log.setup_logging() is None
    assert app_log.display_path() is None
    assert "could not open the log file" in capsys.readouterr().err


def test_startup_failure_text_names_the_log(monkeypatch):
    monkeypatch.setattr(app_module.app_log, "display_path", lambda: "~/.local/state/dzll/dzll.log")
    text = app_module._startup_failure_text()
    assert "written to ~/.local/state/dzll/dzll.log" in text
    assert text.endswith("Error code: DZLL-E0101")
    assert "application log" not in text


def test_startup_failure_text_without_log(monkeypatch):
    monkeypatch.setattr(app_module.app_log, "display_path", lambda: None)
    text = app_module._startup_failure_text()
    assert "from a terminal" in text
    assert text.endswith("Error code: DZLL-E0101")
