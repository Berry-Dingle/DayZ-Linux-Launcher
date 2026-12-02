"""In-app update, install step.

The verified package is installed only after DZLL has fully shut down
(Server Companion saved, the Workshop helper reaped, executors stopped),
from ``app.main()`` between ``app.run()`` returning and the relaunch.  No
DZLL code runs while its package files are replaced: several modules import
lazily (Server Companion persistence among them), the Workshop helper is
started from the installed files, and sounds and icons are read from the
package folder.

Root comes from ``pkexec``: the system's own approval prompt.  The command
is one fixed argv, never a shell.  The outcome is written to
``result.json`` in the update cache and shown by the relaunched DZLL.

Everything this module needs is imported before the install runs, so the
exit tail never loads code from the package being replaced.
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

# Install outcomes (result.json "status").
INSTALLED = "installed"
CANCELLED = "cancelled"          # the approval prompt was dismissed
NOT_AUTHORIZED = "not_authorized"  # older results only; see run_install
NO_AGENT = "no_agent"            # no approval prompt program running
NO_PKEXEC = "no_pkexec"
FAILED = "failed"                # the package manager reported an error
FILE_CHANGED = "file_changed"    # the package no longer matched its check
DRY_RUN = "dry_run"

# Test hook: "dry-run" shows the real approval prompt but runs a harmless
# command; "direct" runs the package manager without pkexec (container
# tests, as root).
TEST_RUNNER_ENV = "DZLL_TEST_UPDATE_RUNNER"

INSTALL_TIMEOUT_SECONDS = 1800
_LOG_TAIL_CHARS = 4000


def _updates_dir() -> str:
    return update_package.UPDATES_DIR


def result_path() -> str:
    return os.path.join(_updates_dir(), RESULT_FILE)


def log_path() -> str:
    return os.path.join(_updates_dir(), LOG_FILE)


def _tool(name: str) -> str:
    return shutil.which(name) or f"/usr/bin/{name}"


def install_argv(kind: str, path: str) -> list[str]:
    """The package-manager command (without pkexec) for a local package."""

    if kind == update_package.KIND_RPM:
        return [_tool("dnf"), "install", "-y", path]
    if kind == update_package.KIND_DEB:
        return [_tool("env"), "DEBIAN_FRONTEND=noninteractive", _tool("apt-get"), "install", "-y", path]
    if kind == update_package.KIND_ARCH:
        return [_tool("pacman"), "-U", "--noconfirm", path]
    raise ValueError(f"unknown package kind: {kind}")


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


def _notify() -> None:
    """Desktop notification, so the approval prompt has context while no
    DZLL window is open.  Best effort."""

    tool = shutil.which("notify-send")
    if not tool:
        return
    try:
        subprocess.Popen(
            [tool, "--app-name=DZLL", "Installing DZLL update",
             "Approve the install when your system asks. DZLL reopens when it is done."],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def _read_tail(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()[-_LOG_TAIL_CHARS:]
    except OSError:
        return ""


def run_install(prepared: update_package.PreparedUpdate, *, run=subprocess.run,
                notify=_notify) -> InstallOutcome:
    """Install ``prepared`` through pkexec.  Never raises."""

    if not package_unchanged(prepared):
        return InstallOutcome(FILE_CHANGED, None)

    mode = os.environ.get(TEST_RUNNER_ENV, "").strip().lower()
    pkexec = shutil.which("pkexec")
    if mode == "direct":
        argv = install_argv(prepared.kind, prepared.path)
    elif pkexec is None:
        return InstallOutcome(NO_PKEXEC, None)
    elif mode == "dry-run":
        argv = [pkexec, _tool("true")]
    else:
        argv = [pkexec, *install_argv(prepared.kind, prepared.path)]

    notify()
    log = log_path()
    try:
        with open(log, "w", encoding="utf-8") as handle:
            handle.write("$ " + " ".join(argv) + "\n")
            handle.flush()
            completed = run(argv, stdin=subprocess.DEVNULL, stdout=handle,
                            stderr=subprocess.STDOUT, timeout=INSTALL_TIMEOUT_SECONDS, check=False)
        code = int(completed.returncode)
    except Exception as exc:
        try:
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"\n{type(exc).__name__}: {exc}\n")
        except OSError:
            pass
        return InstallOutcome(FAILED, None, _read_tail(log))

    tail = _read_tail(log)
    if code == 0:
        return InstallOutcome(DRY_RUN if mode == "dry-run" else INSTALLED, 0, tail)
    if mode != "direct":
        # pkexec: 126 = prompt dismissed; 127 = not authorised, or no agent.
        # KDE's agent reports Cancel as 127 "Not authorized", and an admin
        # who cannot authenticate sees the same, so every 127 that is not
        # "no agent" counts as "not approved" (the user can try again).
        if code == 127 and "authentication agent" in tail.lower():
            return InstallOutcome(NO_AGENT, code, tail)
        if code in (126, 127):
            return InstallOutcome(CANCELLED, code, tail)
    return InstallOutcome(FAILED, code, tail)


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


def install_pending_update(prepared: update_package.PreparedUpdate) -> None:
    """Exit-tail entry point: install and record the outcome.  Never raises,
    so the relaunch always happens."""

    try:
        outcome = run_install(prepared)
    except Exception:
        outcome = InstallOutcome(FAILED, None)
    write_result(prepared, outcome)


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
