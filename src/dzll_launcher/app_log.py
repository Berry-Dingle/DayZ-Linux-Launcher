"""The DZLL log file: ``~/.local/state/dzll/dzll.log`` (or ``$XDG_STATE_HOME``).

Paths in the log are written with ``~`` in place of the home folder, and
other users' home folders as ``/home/<user>``, so the file can be shared
for support without exposing user names. The log rotates at about 1 MB and
keeps two older files.

``setup_logging`` is called once from ``app.main``; importing this module
changes nothing.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import sys
import threading

LOG_FILE_NAME = "dzll.log"
MAX_BYTES = 1_000_000
BACKUP_COUNT = 2
_LOGGER_NAMES = ("dzll_launcher", "a2s")
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

_active_path: str | None = None


def log_dir() -> str:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )
    return os.path.join(base, "dzll")


def _home_variants() -> list[str]:
    homes = set()
    for home in (os.environ.get("HOME"), os.path.expanduser("~")):
        if home and home not in ("/", ""):
            homes.add(home.rstrip("/"))
            try:
                homes.add(os.path.realpath(home).rstrip("/"))
            except Exception:
                pass
    # Longest first, so /var/home/name wins over /home/name.
    return sorted((h for h in homes if h), key=len, reverse=True)


_PATH_END = r"(?![^/\s'\"),:;\]}>])"
_OTHER_HOME = re.compile(r"(?<![\w.-])(/var)?/home/[^/\s'\"),:;\]}>]+")


def redact_paths(text: str) -> str:
    """Replace the home folder with ``~`` and other home folders with ``/home/<user>``."""
    text = str(text)
    for home in _home_variants():
        text = re.sub(re.escape(home) + _PATH_END, "~", text)
    return _OTHER_HOME.sub(lambda m: f"{m.group(1) or ''}/home/<user>", text)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_paths(super().format(record))


def display_path(path: str | None = None) -> str | None:
    """The active log path as shown to users (``~/...``), or ``None``."""
    path = path or _active_path
    return redact_paths(path) if path else None


def setup_logging(*, version: str = "", extra: str = "") -> str | None:
    """Send DZLL logging to the log file and warnings to stderr.

    Returns the log file path, or ``None`` when the file could not be opened
    (logging then still reaches stderr). Never raises.
    """
    global _active_path
    if _active_path is not None:
        return _active_path
    formatter = RedactingFormatter(_FORMAT)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(formatter)
    file_handler = None
    path = os.path.join(log_dir(), LOG_FILE_NAME)
    try:
        os.makedirs(log_dir(), mode=0o700, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
    except Exception as exc:
        file_handler = None
        print(f"DZLL: could not open the log file: {redact_paths(str(exc))}", file=sys.stderr)
    for name in _LOGGER_NAMES:
        log = logging.getLogger(name)
        log.setLevel(logging.INFO)
        log.propagate = False
        log.addHandler(stderr_handler)
        if file_handler is not None:
            log.addHandler(file_handler)
    _install_exception_hooks()
    if file_handler is None:
        return None
    _active_path = path
    logging.getLogger("dzll_launcher").info(
        "DZLL %s started%s", version or "(unknown version)", f" ({extra})" if extra else ""
    )
    return path


def _install_exception_hooks() -> None:
    log = logging.getLogger("dzll_launcher")
    previous = sys.excepthook

    def excepthook(exc_type, exc, tb):
        try:
            log.error("Unhandled exception", exc_info=(exc_type, exc, tb))
        except Exception:
            pass
        if previous is not None and previous is not sys.__excepthook__:
            previous(exc_type, exc, tb)

    sys.excepthook = excepthook

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        try:
            log.error(
                "Unhandled exception in thread %s",
                getattr(args.thread, "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        except Exception:
            pass

    threading.excepthook = thread_hook
