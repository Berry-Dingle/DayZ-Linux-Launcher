"""In-app update, install step.

Approval comes first, while DZLL is still open: DZLL starts the packaged
helper (``/usr/libexec/dzll-launcher/install-update``) through ``pkexec``,
so the system's own approval prompt appears over the DZLL window.  A
cancelled or refused prompt leaves DZLL running; nothing restarts.

Once approved, the helper prints ``ready`` and waits on its stdin.  DZLL
then shuts down fully (Server Companion saved, the Workshop helper reaped,
executors stopped) and, from ``app.main()`` between ``app.run()`` returning
and the relaunch, writes ``go``.  Only then is the package installed.  No
DZLL code runs while its package files are replaced: several modules import
lazily (Server Companion persistence among them), the Workshop helper is
started from the installed files, and sounds and icons are read from the
package folder.  If DZLL dies before ``go``, the pipe closes and the helper
exits without installing.

The outcome is written to ``result.json`` in the update cache and shown by
the relaunched DZLL.  Everything this module needs is imported before the
install runs, so the exit tail never loads code from the package being
replaced.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass

from . import update_package
from .config import APP_VERSION
from .update_check import parse_version

RESULT_FILE = "result.json"
LOG_FILE = "install.log"
HELPER_PATH = "/usr/libexec/dzll-launcher/install-update"

# Install outcomes (result.json "status").
INSTALLED = "installed"
CANCELLED = "cancelled"          # the approval prompt was dismissed or refused
NOT_AUTHORIZED = "not_authorized"  # older results only; see wait_for_approval
NO_AGENT = "no_agent"            # no approval prompt program running
NO_PKEXEC = "no_pkexec"
NO_HELPER = "no_helper"          # the packaged helper is missing
FAILED = "failed"                # the package manager reported an error
FILE_CHANGED = "file_changed"    # the package no longer matched its check
DRY_RUN = "dry_run"

# Test hooks: DZLL_TEST_UPDATE_RUNNER "dry-run" shows the real approval
# prompt but the helper installs nothing; "direct" runs the helper without
# pkexec (container tests, as root).  DZLL_TEST_UPDATE_HELPER replaces the
# helper path (a source checkout has no installed helper).
TEST_RUNNER_ENV = "DZLL_TEST_UPDATE_RUNNER"
TEST_HELPER_ENV = "DZLL_TEST_UPDATE_HELPER"

INSTALL_TIMEOUT_SECONDS = 1800
_LOG_TAIL_CHARS = 4000


def _updates_dir() -> str:
    return update_package.UPDATES_DIR


def result_path() -> str:
    return os.path.join(_updates_dir(), RESULT_FILE)


def log_path() -> str:
    return os.path.join(_updates_dir(), LOG_FILE)


def helper_path() -> str:
    return os.environ.get(TEST_HELPER_ENV, "").strip() or HELPER_PATH


@dataclass(frozen=True)
class InstallOutcome:
    status: str
    exit_code: int | None
    log_tail: str = ""


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_unchanged(prepared: update_package.PreparedUpdate) -> bool:
    """The package is still the verified file, inside the update cache."""

    try:
        root = os.path.realpath(_updates_dir())
        real = os.path.realpath(prepared.path)
        if os.path.islink(prepared.path) or not os.path.isfile(real):
            return False
        if os.path.commonpath([root, real]) != root:
            return False
        return _sha256(real) == prepared.sha256
    except (OSError, ValueError):
        return False


def _read_tail(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()[-_LOG_TAIL_CHARS:]
    except OSError:
        return ""


def _classify_refusal(code: int, tail: str) -> str:
    """pkexec exit codes: 126 prompt dismissed; 127 not authorised or no
    agent.  KDE's agent reports Cancel as 127 "Not authorized", and an admin
    who cannot authenticate sees the same, so every 127 that is not "no
    agent" counts as not approved (the user can try again)."""

    if code == 127 and "authentication agent" in tail.lower():
        return NO_AGENT
    if code in (126, 127):
        return CANCELLED
    return FAILED


class ApprovalSession:
    """One approval and install, through the helper and its pipe."""

    def __init__(self, prepared: update_package.PreparedUpdate):
        self.prepared = prepared
        self.mode = os.environ.get(TEST_RUNNER_ENV, "").strip().lower()
        self._proc: subprocess.Popen | None = None
        self._log = None
        self.approved = False

    def _argv(self) -> list[str] | InstallOutcome:
        helper = helper_path()
        if not os.path.isfile(helper) or not os.access(helper, os.X_OK):
            return InstallOutcome(NO_HELPER, None)
        kind = "dry-run" if self.mode == "dry-run" else self.prepared.kind
        args = [helper, kind, self.prepared.path, self.prepared.sha256]
        if self.mode == "direct":
            return args
        pkexec = shutil.which("pkexec")
        if pkexec is None:
            return InstallOutcome(NO_PKEXEC, None)
        return [pkexec, *args]

    def wait_for_approval(self, popen=subprocess.Popen) -> InstallOutcome | None:
        """Show the system prompt and block until it is answered.

        Returns ``None`` once approved (the helper is waiting for ``go``),
        or the outcome when nothing will be installed.  Runs on a worker
        thread.  Never raises.
        """

        if not package_unchanged(self.prepared):
            return InstallOutcome(FILE_CHANGED, None)
        argv = self._argv()
        if isinstance(argv, InstallOutcome):
            return argv
        log = log_path()
        try:
            os.makedirs(_updates_dir(), mode=0o700, exist_ok=True)
            self._log = open(log, "w", encoding="utf-8")
            self._log.write("$ " + " ".join(argv) + "\n")
            self._log.flush()
            self._proc = popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
                text=True, bufsize=1, start_new_session=False,
            )
            line = self._proc.stdout.readline()
        except Exception as exc:
            self._note(f"{type(exc).__name__}: {exc}")
            self.abort()
            return InstallOutcome(FAILED, None, _read_tail(log))
        if line.strip() == "ready":
            self.approved = True
            return None
        try:
            code = int(self._proc.wait(timeout=30))
        except Exception:
            self.abort()
            return InstallOutcome(FAILED, None, _read_tail(log))
        self._close_log()
        tail = _read_tail(log)
        if self.mode == "direct":
            return InstallOutcome(FAILED, code, tail)
        return InstallOutcome(_classify_refusal(code, tail), code, tail)

    def proceed(self) -> InstallOutcome:
        """Exit tail: DZLL has shut down; tell the helper to install."""

        proc = self._proc
        if proc is None or not self.approved:
            return InstallOutcome(FAILED, None)
        if not package_unchanged(self.prepared):
            self.abort()
            return InstallOutcome(FILE_CHANGED, None, _read_tail(log_path()))
        try:
            proc.stdin.write("go\n")
            proc.stdin.flush()
            proc.stdin.close()
            code = int(proc.wait(timeout=INSTALL_TIMEOUT_SECONDS))
        except Exception as exc:
            self._note(f"{type(exc).__name__}: {exc}")
            self.abort()
            return InstallOutcome(FAILED, None, _read_tail(log_path()))
        self._close_log()
        tail = _read_tail(log_path())
        if code == 0:
            return InstallOutcome(DRY_RUN if self.mode == "dry-run" else INSTALLED, 0, tail)
        if code == 4:
            return InstallOutcome(FILE_CHANGED, code, tail)
        return InstallOutcome(FAILED, code, tail)

    def abort(self) -> None:
        """Nothing will be installed: close the pipe (the helper exits on
        end of input) and stop a prompt still showing."""

        proc = self._proc
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.poll() is None and not self.approved:
                    proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                pass
        self.approved = False
        self._close_log()

    def _note(self, text: str) -> None:
        try:
            if self._log is not None and not self._log.closed:
                self._log.write("\n" + text + "\n")
                self._log.flush()
        except Exception:
            pass

    def _close_log(self) -> None:
        try:
            if self._log is not None and not self._log.closed:
                self._log.close()
        except Exception:
            pass


def write_result(prepared: update_package.PreparedUpdate, outcome: InstallOutcome) -> None:
    record = {
        "tag": prepared.tag,
        "kind": prepared.kind,
        "path": prepared.path,
        "sha256": prepared.sha256,
        "from_version": APP_VERSION,
        "status": outcome.status,
        "exit_code": outcome.exit_code,
        "log_path": log_path(),
        "command": prepared.manual_command,
        "finished_at": int(time.time()),
    }
    path = result_path()
    tmp = path + ".tmp"
    try:
        os.makedirs(_updates_dir(), mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def result_record(prepared: update_package.PreparedUpdate, outcome: InstallOutcome) -> dict:
    """The record shown in the card, for an outcome known without restarting."""

    return {
        "tag": prepared.tag,
        "status": outcome.status,
        "command": prepared.manual_command,
        "log_path": log_path(),
    }


def install_pending_update(session: ApprovalSession) -> None:
    """Exit-tail entry point: install and record the outcome.  Never raises,
    so the relaunch always happens."""

    try:
        outcome = session.proceed()
    except Exception:
        outcome = InstallOutcome(FAILED, None)
    write_result(session.prepared, outcome)


def take_result() -> dict | None:
    """Read and remove the last install outcome (shown once at startup)."""

    path = result_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    try:
        os.unlink(path)
    except OSError:
        pass
    if not isinstance(data, dict) or not str(data.get("tag") or "").strip():
        return None
    return data


def result_status(record: dict, current: str | None = None) -> str:
    """The status to present: an "installed" result counts only when DZLL
    now runs that version or newer."""

    status = str(record.get("status") or FAILED)
    if status == INSTALLED:
        running = parse_version(APP_VERSION if current is None else current)
        target = parse_version(record.get("tag"))
        if running is None or target is None or running < target:
            return FAILED
    return status
