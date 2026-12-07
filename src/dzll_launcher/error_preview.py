"""Dev-only error preview: step through every error code in the real UI.

Start DZLL with ``DZLL_DEV_ERROR_PREVIEW=1``. A small panel opens next to the
main window with Previous / Show again / Next and a list of every code. Each
entry shows its message where users see it:

- Real screens, through the code that shows them: the update card, the
  Direct Connect card, the Server Companion notice, the learning
  import/export messages, the server list label and the alert sound status.
- Stand-in windows, for screens that need live state or end the app: the
  Join popup, the startup error window, the Settings update status and the
  Learning Blocked tooltip. A stand-in shows the same text, built by the same
  production code.

Safety: previews only display messages. They never start a Join, contact
Steam, download anything or touch saved data. Buttons that would act (TRY
AGAIN, FORGET, UPDATE) are replaced by CLOSE. Error log lines written while
a preview is shown are marked ``[preview]``.

Every registered code must have at least one preview
(tests/test_error_preview.py).
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from gi.repository import GLib, Gtk

from . import error_codes

logger = logging.getLogger(__name__)

ENV_FLAG = "DZLL_DEV_ERROR_PREVIEW"
PREVIEW_IP = "192.0.2.10"  # documentation range: never a real server
PREVIEW_GPORT = 2302
PREVIEW_DETAIL = "error preview: no real failure happened"


def enabled(environ=None) -> bool:
    value = str((os.environ if environ is None else environ).get(ENV_FLAG, "")).strip().lower()
    return value not in ("", "0", "false", "no", "off")


@dataclass(frozen=True)
class Shown:
    text: str
    undo: Callable[[], None] | None = None


@dataclass(frozen=True)
class Preview:
    code: str
    where: str
    show: Callable[[object], Shown]
    variant: str = ""

    @property
    def label(self) -> str:
        title = error_codes.CODES[self.code].title
        extra = f" ({self.variant})" if self.variant else ""
        return f"{self.code}  {title}{extra}"


# ---------------------------------------------------------------------------
# Log marking
# ---------------------------------------------------------------------------

class _PreviewMarker(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = f"[preview] {record.msg}"
        return True


@contextlib.contextmanager
def _marked_logs():
    target = logging.getLogger(error_codes.__name__)
    marker = _PreviewMarker()
    target.addFilter(marker)
    try:
        yield
    finally:
        target.removeFilter(marker)


# ---------------------------------------------------------------------------
# Stand-in window
# ---------------------------------------------------------------------------

def _stand_in(win, where: str, title: str, body: str) -> Shown:
    stand_in = Gtk.Window(title=f"Stand-in: {where}")
    try:
        stand_in.set_transient_for(win)
    except Exception:
        pass
    stand_in.set_default_size(480, -1)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    for side in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{side}")(20)
    note = Gtk.Label(label=f"Shown in: {where} (stand-in, same text)")
    note.add_css_class("dim-label")
    note.set_xalign(0.0)
    box.append(note)
    if title:
        heading = Gtk.Label(label=title)
        heading.add_css_class("dzll-overlay-heading")
        heading.set_xalign(0.0)
        heading.set_wrap(True)
        box.append(heading)
    if where.startswith("Join popup"):
        body = error_codes.code_on_own_line(body)
    label = Gtk.Label(label=body)
    label.set_wrap(True)
    label.set_xalign(0.0)
    label.set_max_width_chars(60)
    box.append(label)
    close = Gtk.Button(label="Close")
    close.set_halign(Gtk.Align.END)
    close.connect("clicked", lambda *_: stand_in.destroy())
    box.append(close)
    stand_in.set_child(box)
    stand_in.present()
    return Shown(f"{title}\n\n{body}" if title else body, stand_in.destroy)


# ---------------------------------------------------------------------------
# Startup, server list, settings
# ---------------------------------------------------------------------------

def _startup(win) -> Shown:
    from . import app

    return _stand_in(win, "Startup error window", "", app._startup_failure_text())


def _empty_label(text_name: str):
    def show(win) -> Shown:
        from . import window as window_module

        text = getattr(window_module, text_name)
        label = win.empty_label
        old_text, old_visible = label.get_text(), label.get_visible()
        old_warning = label.has_css_class("server-list-warning")
        window_module.show_server_list_message(label, text, warning=True)

        def undo():
            window_module.show_server_list_message(label, old_text, warning=old_warning)
            label.set_visible(old_visible)

        return Shown(text, undo)
    return show


def _update_check(win) -> Shown:
    from . import window as window_module

    return _stand_in(
        win, "Settings, Updates status line", "", window_module.UPDATE_CHECK_FAILED_TEXT
    )


# ---------------------------------------------------------------------------
# Update card
# ---------------------------------------------------------------------------

def _update_card_shown(win, saved_info) -> Shown:
    ui = win.update_ui

    def hide(*_args):
        ui._set_visible(False)

    ui._set_buttons([("CLOSE", hide, True)])
    ui._set_visible(True)
    text = ui.update_sub_lbl.get_text() if ui.update_sub_lbl else ""
    if ui.command_lbl is not None and ui.command_lbl.get_visible():
        text += "\n" + ui.command_lbl.get_text()

    def undo():
        hide()
        win._update_info = saved_info

    return Shown(text, undo)


def _update_failed(code: str, message: str):
    def show(win) -> Shown:
        saved = getattr(win, "_update_info", None)
        win.update_ui._on_failed(error_codes.with_code(message, code))
        return _update_card_shown(win, saved)
    return show


def _update_result(status_name: str, log: str = ""):
    def show(win) -> Shown:
        from . import update_install

        saved = getattr(win, "_update_info", None)
        win.update_ui.show_result({
            "tag": "v0.0.0-preview",
            "status": getattr(update_install, status_name),
            "command": "sudo dnf install ~/.cache/dzll/updates/dzll-launcher-preview.rpm",
            "log_path": log,
        })
        return _update_card_shown(win, saved)
    return show


# ---------------------------------------------------------------------------
# Direct Connect card
# ---------------------------------------------------------------------------

def _direct_connect(act):
    def show(win) -> Shown:
        ui = win.direct_connect_ui
        ui.open()
        ui._ip, ui._gport = PREVIEW_IP, PREVIEW_GPORT
        ui._qport_source = "steam"
        act(ui, win)
        ui._set_buttons([("CLOSE", ui.close, True)])
        text = ui.sub_lbl.get_text()
        if ui.detail_lbl.get_visible():
            text += "\n" + ui.detail_lbl.get_text()
        return Shown(f"{ui.title_lbl.get_text()}\n\n{text}", ui.close)
    return show


def _probe(status_name: str, *, verdict: str = "", detail: str = "", names=()):
    from . import direct_connect as dc
    from .dayz_rules import DirectConnectModVerdict

    return dc.ServerProbe(
        getattr(dc, status_name), ip=PREVIEW_IP, gport=PREVIEW_GPORT, qport=27016,
        name="Preview Server", detail=detail,
        verdict=DirectConnectModVerdict(verdict, unidentified_names=tuple(names)) if verdict else None,
    )


def _dc_steam_unreachable(ui, _win):
    from . import direct_connect as dc

    ui._on_steam_result(dc.QueryPortLookup(
        dc.LOOKUP_UNREACHABLE,
        detail="Could not reach Steam. Check your internet connection and try again.",
    ))


def _dc_probe(status_name: str, **kwargs):
    def act(ui, _win):
        ui._on_probe_result(_probe(status_name, **kwargs))
    return act


def _dc_blocked(verdict: str, names=()):
    def act(ui, _win):
        ui._show_mods_blocked(_probe("PROBE_MODS_BLOCKED", verdict=verdict, names=names))
    return act


def _dc_saved_list_unreadable(ui, win):
    record = SimpleNamespace(key=f"{PREVIEW_IP}:{PREVIEW_GPORT}", name="Preview Server")
    obj = SimpleNamespace(name="Preview Server", fav=True)
    real = getattr(win, "custom_servers", None)
    win.custom_servers = SimpleNamespace(writable=False)
    try:
        ui.ask_remove(record, obj)
    finally:
        win.custom_servers = real
    ui._remove_target = None


# ---------------------------------------------------------------------------
# Join popup (stand-in: the real popup needs a live Join)
# ---------------------------------------------------------------------------

def _join_watchdog(reason: str, **verdict_fields):
    def show(win) -> Shown:
        from . import download_watchdog as wd

        verdict = wd.WatchdogVerdict(
            kind=wd.VerdictKind.TIMEOUT, phase=wd.WatchdogPhase.DOWNLOADING,
            reason=wd.TimeoutReason(reason), **verdict_fields,
        )
        return _stand_in(win, "Join popup", "", wd.timeout_message(verdict))
    return show


def _join_steam_readiness(reason: str, text_name: str, code: str, module: str = "steam_ugc_backend"):
    """The Join popup's readiness failure, built as join_prepare builds it."""
    def show(win) -> Shown:
        import importlib

        from . import steam_ugc_backend

        events = []
        text = getattr(importlib.import_module(f"dzll_launcher.{module}"), text_name)
        steam_ugc_backend._ugc_preflight_event(
            events.append, text, ok=False, reason=reason, error=True, code=code,
            log_detail=PREVIEW_DETAIL,
        )
        message = f"{JOIN_READINESS_PREFIX}Preview Server. {events[-1]['message']}"
        return _stand_in(win, "Join popup", "", message)
    return show


def _join_text(text_name: str, code: str, where: str = "Join popup"):
    """A Join preparation failure text from join_prepare, with its code."""
    def show(win) -> Shown:
        from . import join_prepare

        text = error_codes.with_code_suffix(getattr(join_prepare, text_name), code)
        return _stand_in(win, where, "", text)
    return show


def _join_low_disk(win) -> Shown:
    from . import join_prepare

    return _stand_in(win, "Join popup", "", join_prepare.low_disk_space_text(3.2))


def _join_helper_failure(helper_code: str):
    def show(win) -> Shown:
        from . import join_prepare
        from .steam_ugc_backend import UGCSessionError

        exc = UGCSessionError(PREVIEW_DETAIL, helper_code=helper_code)
        return _stand_in(win, "Join popup", "", join_prepare._unexpected_preparation_error(exc, False))
    return show


def _join_unexpected(win) -> Shown:
    from . import window as window_module

    text = window_module.unexpected_join_error_text("error preview", RuntimeError(PREVIEW_DETAIL))
    return _stand_in(win, "Join popup", "", text)


def _reap_blocked(win) -> Shown:
    from . import window as window_module

    return _stand_in(win, "Join button status (Server Companion panel)", "",
                     window_module.REAP_BLOCKED_TEXT)


def _reap_untracked(win) -> Shown:
    return _stand_in(win, "Mod Manager repair result", "", error_codes.with_code_suffix(
        REAP_UNTRACKED_TEXT, error_codes.E0311))


def _mod_manager(title: str, text: str, code: str, *, suffix: bool = False):
    """A Mod Manager status line (suffix) or dialog (code line), as shown."""
    def show(win) -> Shown:
        body = (error_codes.with_code_suffix(text, code) if suffix
                else error_codes.with_code(text, code))
        where = "Mod Manager status line" if suffix else "Mod Manager dialog"
        return _stand_in(win, where, title, body)
    return show


def _mod_manager_const(title: str, name: str, code: str, *, suffix: bool = False):
    def show(win) -> Shown:
        from . import mods_ui

        return _mod_manager(title, getattr(mods_ui, name), code, suffix=suffix)(win)
    return show


def _join_launch(error_kind: str):
    def show(win) -> Shown:
        from . import window as window_module

        _code, text = window_module.join_launch_error_text(error_kind)
        return _stand_in(win, "Join popup", window_module.JOIN_LAUNCH_ERROR_HEADING, text)
    return show


def _join_watcher(text_name: str):
    def show(win) -> Shown:
        from . import window as window_module

        return _stand_in(win, "Join popup", "", getattr(window_module, text_name))
    return show


# ---------------------------------------------------------------------------
# Server Companion
# ---------------------------------------------------------------------------

def _show_notice(win, notice) -> Shown:
    ui = win.restart_learning_notice_ui
    ui.show(notice)
    text = f"{ui.title_label.get_text()}\n\n{ui.body_label.get_text()}"
    return Shown(text, ui.hide)


def _runtime_notice(status_name: str = "ENABLED", *, recovery=False, enabled_=True):
    def show(win) -> Shown:
        from .companion_restart_phase2_runtime import (
            Phase2RestartRuntime,
            RuntimePersistenceStatus,
        )

        fake = SimpleNamespace(
            persistence_status=getattr(RuntimePersistenceStatus, status_name),
            persistence_error=PREVIEW_DETAIL,
            migration=SimpleNamespace(
                reset_performed=False, recovery_performed=recovery,
                persistence_enabled=enabled_,
                backup_path="~/.config/dzll/companion_restart_learning.preview-backup.json"
                if recovery else None,
            ),
        )
        return _show_notice(win, Phase2RestartRuntime.pending_notice.fget(fake))
    return show


_SAMPLE_PENDING_ERROR = "Pending database replacement metadata fields are incomplete or unknown."


def _startup_import_notice(status: str):
    def show(win) -> Shown:
        from .companion_learning_transfer import StartupImportResult
        from .window import DZLLWindow

        fake = SimpleNamespace(
            _companion_import_startup_result=StartupImportResult(status, error=_SAMPLE_PENDING_ERROR),
            _companion_deletion_startup_result=None,
        )
        return _show_notice(win, DZLLWindow._server_companion_import_startup_notice(fake))
    return show


def _startup_deletion_notice(status: str):
    def show(win) -> Shown:
        from .companion_learning_deletion import StartupDeletionResult
        from .window import DZLLWindow

        fake = SimpleNamespace(
            _companion_import_startup_result=None,
            _companion_deletion_startup_result=StartupDeletionResult(
                status, error=None if status == "conflict" else "The pending deletion request is incomplete."
            ),
        )
        return _show_notice(win, DZLLWindow._server_companion_import_startup_notice(fake))
    return show


def _app_notice(builder_name: str, *args):
    def show(win) -> Shown:
        from . import app_notices

        return _show_notice(win, getattr(app_notices, builder_name)(*args))
    return show


def _settings_problem(kind: str, kept: str | None = None):
    from .settings import SettingsLoadProblem

    return SettingsLoadProblem(kind, kept)


def _learning_blocked(win) -> Shown:
    from . import server_companion_ui

    return _stand_in(
        win, "Server Companion, Learning Blocked tooltip",
        server_companion_ui.LEARNING_BLOCKED_TEXT, server_companion_ui.LEARNING_BLOCKED_TOOLTIP,
    )


def _transfer(title: str, body: str, code: str):
    def show(win) -> Shown:
        controller = win.companion_learning_transfer
        controller._show_message(title, body, error=True, code=code, detail=PREVIEW_DETAIL)
        return Shown(f"{title}\n\n{error_codes.with_code(body, code)}", controller._hide_feedback)
    return show


def _transfer_validation(win) -> Shown:
    from .companion_learning_transfer_ui import VALIDATION_FAILED_TEXT

    return _transfer(
        "Selected database validation failed", VALIDATION_FAILED_TEXT, error_codes.E0631
    )(win)


def _flatpak_card(text: str, code: str):
    """The Mod Manager Flatpak Steam card (stand-in), code on its own line."""
    def show(win) -> Shown:
        body = error_codes.code_on_own_line(error_codes.with_code_suffix(text, code))
        return _stand_in(win, "Mod Manager Flatpak Steam card", "Flatpak Steam detected", body)
    return show


def _shortcut_cleanup(win) -> Shown:
    from . import mods_ui

    return _stand_in(win, "Mod Manager status line", "",
                     f"Unsubscribed: 3 · {mods_ui.SHORTCUT_CLEANUP_FAILED_TEXT}")


def _background_consent(text: str, code: str):
    def show(win) -> Shown:
        return _stand_in(win, "Background preparation status", "",
                         error_codes.with_code_suffix(text, code))
    return show


def _alert_audio(text_name: str):
    def show(win) -> Shown:
        from . import server_companion_audio

        text = getattr(server_companion_audio, text_name)
        win._set_server_companion_alert_audio_status(text)
        return Shown(
            text + "\n\n(Server Companion panel, under the alert controls; open the panel to see it.)",
            lambda: win._set_server_companion_alert_audio_status(None),
        )
    return show


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

E = error_codes

# Literal texts copied from production code; tests/test_error_preview.py checks
# each still appears in its source file, so they cannot drift.
TRANSFER_TEXTS = (
    (E.E0620, "Export failed", "The learning data could not be exported. Nothing was changed."),
    (E.E0620, "Export failed",
     "The export file could not be written. Check that the folder "
     "is writable and has free space, then try again."),
    (E.E0621, "Export failed",
     "The selected destination is not a local file. Choose a folder on this computer."),
    (E.E0632, "Database replacement staging failed", "The replacement could not be prepared. Try again."),
    (E.E0633, "Database replacement confirmation failed",
     "The file was valid, but the confirmation could not be displayed."),
    (E.E0634, "Database replacement failed", "The selected file could not be opened."),
    (E.E0635, "Cancellation failed",
     "The pending replacement could not be cancelled. Try again, or restart DZLL."),
    (E.E0640, "Learning data deletion failed",
     "The deletion could not be prepared, so no learning data was deleted. Try again."),
)

# join_prepare.join_prepare_and_launch, readiness failure.
JOIN_READINESS_PREFIX = "DZLL could not check mods with Steam for "

# mods_ui repair completion (E0311).
REAP_UNTRACKED_TEXT = (
    "Steam helper ownership could not be registered safely. "
    "Repair failed and Steam preparation remains unavailable."
)

# Mod Manager texts copied from mods_ui / steam_ugc_backend (checked by tests).
MOD_MANAGER_TEXTS = (
    (E.E0352, "Steam went offline",
     "Steam closed or became unavailable while DZLL was unsubscribing mods. "
     "DZLL stopped the task safely. Some mods may not have been processed. "
     "Please check Steam is online and try again."),
    (E.E0353, "Could not open Steam Workshop",
     "Steam could not open the Workshop page. Make sure Steam is running, then try again."),
    (E.E0360, "Repair failed", "Start supported native Steam before repairing this mod."),
    (E.E0361, "Repair failed", "Steam could not unsubscribe the mod."),
    (E.E0362, "Repair failed",
     "Steam unsubscribed the mod but did not finish removing its local content in time."),
    (E.E0363, "Repair failed", "Steam did not resubscribe the mod."),
    (E.E0364, "Repair failed", "Steam could not reinstall the mod."),
    (E.E0365, "Repair failed", "Steam finished without returning a verifiable final mod state."),
    (E.E0366, "Repair failed",
     "Steam reports the mod ready, but its Workshop content directory is missing."),
    (E.E0367, "Repair failed", "Repair failed unexpectedly. Try Repair Mod again."),
    (E.E0372, "", "Steam could not be closed. Local files were preserved."),
)

# Flatpak Steam switch texts copied from settings_ui / mod_manager_recovery.
FLATPAK_TEXTS = (
    (E.E0380, "DZLL could not check Steam. Retry."),
    (E.E0381, "Flatpak Steam is still running. Close it, then Retry."),
    (E.E0382, "DZLL could not reset Steam. Retry."),
    (E.E0383, "Steam started again before recovery completed. Retry."),
    (E.E0384, "Native Steam could not be started.\nFlatpak Steam opened instead."),
    (E.E0385, "Native Steam could not start. Check it is installed, then Retry."),
    (E.E0386, "Native Steam is not ready. Sign in, then Retry."),
    (E.E0387, "Steam recovery failed. Close Steam, then Retry."),
)

UPDATE_TEXTS = (
    (E.E0702, "This release has no package for your system."),
    (E.E0703, "This release is not signed."),
    (E.E0704, "The download failed. Check your connection and try again."),
    (E.E0705, "The download could not be saved."),
    (E.E0706, "The release signature cannot be checked: gpgv is not installed."),
    (E.E0707, "The release signature is not valid."),
    (E.E0708, "The downloaded package does not match the release checksum."),
    (E.E0709, "The update could not be downloaded."),
)


def _build_previews() -> tuple[Preview, ...]:
    from .dayz_rules import VERDICT_INCOMPLETE, VERDICT_NO_MOD_PAYLOAD, VERDICT_TRUNCATED, VERDICT_UNIDENTIFIED

    items = [
        Preview(E.E0101, "Startup error window", _startup),
        Preview(E.E0102, "Notice card", _app_notice(
            "settings_load_notice",
            _settings_problem("damaged", str(Path.home() / ".config/dzll/settings.json.broken-20261206-101500"))),
            "copy kept"),
        Preview(E.E0102, "Notice card", _app_notice(
            "settings_load_notice", _settings_problem("damaged")), "copy not kept"),
        Preview(E.E0102, "Notice card", _app_notice(
            "settings_load_notice", _settings_problem("unreadable")), "unreadable"),
        Preview(E.E0103, "Notice card", _app_notice("settings_save_notice")),
        Preview(E.E0403, "Notice card", _app_notice("server_list_update_notice")),
        Preview(E.E0201, "Join popup", _join_steam_readiness(
            "native_steam_not_running", "STEAM_NOT_RUNNING_TEXT", E.E0201)),
        Preview(E.E0202, "Join popup", _join_steam_readiness(
            "native_steam_not_found", "STEAM_NOT_FOUND_TEXT", E.E0202)),
        Preview(E.E0203, "Join popup", _join_steam_readiness(
            "flatpak_steam_running", "FLATPAK_STEAM_RUNNING_TEXT", E.E0203)),
        Preview(E.E0204, "Join popup", _join_steam_readiness(
            "native_steam_start_failed", "STEAM_START_FAILED_TEXT", E.E0204)),
        Preview(E.E0205, "Join popup", _join_steam_readiness(
            "steam_not_ready", "STEAM_START_TIMEOUT_MESSAGE", E.E0205, "download_watchdog")),
        Preview(E.E0206, "Join popup", _join_steam_readiness(
            "steam_process_check_failed", "STEAM_CHECK_FAILED_TEXT", E.E0206)),
        Preview(E.E0207, "Join popup", _join_steam_readiness(
            "no_probe_item", "NO_PROBE_ITEM_TEXT", E.E0207)),
        Preview(E.E0208, "Join popup", _join_helper_failure("steam_init_failed")),
        Preview(E.E0209, "Join popup", _join_helper_failure("missing_symbols")),
        Preview(E.E0301, "Join popup", _join_text("MOD_STATE_INCOMPLETE_TEXT", E.E0301)),
        Preview(E.E0302, "Join popup", _join_text("MODS_NOT_INSTALLED_TEXT", E.E0302)),
        Preview(E.E0303, "Join popup", _join_low_disk),
        Preview(E.E0304, "Join popup", _join_text("MOD_DOWNLOAD_FAILED_TEXT", E.E0304)),
        Preview(E.E0305, "Join popup", _join_text("TERMINAL_FAILURE_TEXT", E.E0305)),
        Preview(E.E0306, "Join popup", _join_text("MODS_MISSING_AFTER_TEXT", E.E0306)),
        Preview(E.E0307, "Join popup", _join_text("MOD_LINKS_FAILED_TEXT", E.E0307)),
        Preview(E.E0308, "Join popup", _join_text("MOD_FILES_INVALID_TEXT", E.E0308)),
        Preview(E.E0310, "Join button status", _reap_blocked),
        Preview(E.E0311, "Mod Manager", _reap_untracked),
        Preview(E.E0320, "Join popup", _join_watchdog("stalled")),
        Preview(E.E0321, "Join popup", _join_watchdog(
            "cap_reached", known_total_bytes=12_000_000_000, rate_bps=2_500_000.0)),
        Preview(E.E0322, "Join popup", _join_watchdog("steam_not_started"), "not started"),
        Preview(E.E0322, "Join popup", _join_watchdog(
            "steam_not_started", busy_app_name="Counter-Strike 2"), "Steam busy"),
        Preview(E.E0401, "Server list", _empty_label("SERVER_LIST_UNAVAILABLE_TEXT")),
        Preview(E.E0404, "Server list", _empty_label("SERVER_LIST_BUILD_FAILED_TEXT")),
        Preview(E.E0410, "Direct Connect card", _direct_connect(_dc_steam_unreachable)),
        Preview(E.E0411, "Direct Connect card", _direct_connect(_dc_probe("PROBE_NO_ANSWER"))),
        Preview(E.E0412, "Direct Connect card", _direct_connect(_dc_probe(
            "PROBE_WRONG_SERVER", detail="the server on that query port uses game port 2402"))),
        Preview(E.E0413, "Direct Connect card", _direct_connect(_dc_probe(
            "PROBE_MODS_UNAVAILABLE", verdict=VERDICT_INCOMPLETE))),
        Preview(E.E0414, "Direct Connect card", _direct_connect(_dc_blocked(
            VERDICT_UNIDENTIFIED, names=("LocalOnlyMod", "PrivateMap"))), "not reachable today"),
        Preview(E.E0415, "Direct Connect card", _direct_connect(_dc_blocked(VERDICT_TRUNCATED))),
        Preview(E.E0416, "Direct Connect card", _direct_connect(_dc_blocked(VERDICT_NO_MOD_PAYLOAD))),
        Preview(E.E0417, "Direct Connect card", _direct_connect(_dc_saved_list_unreadable)),
        Preview(E.E0501, "Join popup", _join_launch("popen")),
        Preview(E.E0502, "Join popup", _join_launch("command")),
        Preview(E.E0503, "Join popup", _join_watcher("WATCHER_START_FAILED_TEXT")),
        Preview(E.E0504, "Join popup", _join_watcher("WATCHER_TIMEOUT_TEXT")),
        Preview(E.E0601, "Server Companion notice", _runtime_notice("DEGRADED_RETRYABLE_WRITE_FAILED")),
        Preview(E.E0602, "Server Companion notice", _runtime_notice("DISABLED_WRITE_FAILED")),
        Preview(E.E0603, "Server Companion notice", _runtime_notice(enabled_=False)),
        Preview(E.E0608, "Server Companion notice", _runtime_notice(recovery=True)),
        Preview(E.E0609, "Server Companion panel", _learning_blocked),
        Preview(E.E0631, "Learning import message", _transfer_validation),
        Preview(E.E0636, "Server Companion notice", _startup_import_notice("pending_invalid")),
        Preview(E.E0637, "Server Companion notice", _startup_import_notice("rolled_back")),
        Preview(E.E0638, "Server Companion notice", _startup_import_notice("rollback_failed")),
        Preview(E.E0641, "Server Companion notice", _startup_deletion_notice("failed")),
        Preview(E.E0642, "Server Companion notice", _startup_deletion_notice("conflict")),
        Preview(E.E0650, "Server Companion panel", _alert_audio("NO_PLAYER_TEXT")),
        Preview(E.E0651, "Server Companion panel", _alert_audio("ALERT_FILE_MISSING_TEXT")),
        Preview(E.E0701, "Settings", _update_check),
        Preview(E.E0710, "Update card", _update_result("FILE_CHANGED")),
        Preview(E.E0711, "Update card", _update_result("NO_AGENT")),
        Preview(E.E0901, "Join popup", _join_unexpected),
        Preview(E.E0712, "Update card", _update_result(
            "FAILED", log=str(Path.home() / ".cache/dzll/updates/install.log"))),
    ]
    for code, title, body in TRANSFER_TEXTS:
        where = "Learning export message" if code in (E.E0620, E.E0621) else "Learning import message"
        if code == E.E0640:
            where = "Learning deletion message"
        items.append(Preview(code, where, _transfer(title, body, code)))
    items += [
        Preview(E.E0350, "Mod Manager", _mod_manager_const(
            "Mod Manager refresh failed", "LOAD_FAILED_TEXT", E.E0350)),
        Preview(E.E0351, "Mod Manager", _mod_manager_const(
            "Could not check with Steam", "CHECK_FAILED_NOTHING_CHANGED_TEXT", E.E0351)),
        Preview(E.E0370, "Mod Manager", _mod_manager_const(
            "", "CLEANUP_STEAM_UNVERIFIED_TEXT", E.E0370, suffix=True)),
        Preview(E.E0371, "Mod Manager", _mod_manager_const(
            "", "CLEANUP_CHECK_EXPIRED_TEXT", E.E0371, suffix=True)),
        Preview(E.E0373, "Mod Manager", _mod_manager(
            "", "Steam closed · Cleaned up: 2 · Failed: 1", E.E0373, suffix=True)),
        Preview(E.E0374, "Mod Manager", _mod_manager(
            "", "Steam closed · Cleaned up: 2 · Could not restart Steam", E.E0374, suffix=True)),
    ]
    items += [
        Preview(E.E0312, "Background preparation", _background_consent(
            "Timed out waiting for Steam start permission for Example Server.", E.E0312)),
        Preview(E.E0313, "Background preparation", _background_consent(
            "Could not obtain Steam start permission for Example Server.", E.E0313)),
        Preview(E.E0375, "Mod Manager", _shortcut_cleanup),
    ]
    for code, text in FLATPAK_TEXTS:
        items.append(Preview(code, "Mod Manager", _flatpak_card(text, code)))
    for code, title, text in MOD_MANAGER_TEXTS:
        items.append(Preview(code, "Mod Manager", _mod_manager(
            title, text, code, suffix=(code == E.E0372))))
    for code, message in UPDATE_TEXTS:
        items.append(Preview(code, "Update card", _update_failed(code, message)))
    return tuple(sorted(items, key=lambda p: p.code))


PREVIEWS: tuple[Preview, ...] = _build_previews()


def run_preview(preview: Preview, win) -> Shown:
    with _marked_logs():
        return preview.show(win)


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

class ErrorPreviewPanel:
    def __init__(self, win, previews=PREVIEWS):
        self._win = win
        self._previews = tuple(previews)
        self._index = 0
        self._undo: Callable[[], None] | None = None
        self._syncing = False
        self._closed = False
        self.window = Gtk.Window(title="DZLL error preview (dev)")
        try:
            self.window.set_transient_for(win)
        except Exception:
            pass
        self.window.set_default_size(520, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(16)
        self.picker = Gtk.DropDown.new_from_strings([p.label for p in self._previews])
        self.picker.connect("notify::selected", self._on_picked)
        box.append(self.picker)
        self.position = Gtk.Label(xalign=0.0)
        self.position.add_css_class("dim-label")
        box.append(self.position)
        self.heading = Gtk.Label(xalign=0.0)
        self.heading.add_css_class("dzll-overlay-heading")
        self.heading.set_wrap(True)
        box.append(self.heading)
        self.where = Gtk.Label(xalign=0.0)
        box.append(self.where)
        self.text = Gtk.Label(xalign=0.0)
        self.text.set_wrap(True)
        self.text.set_selectable(True)
        self.text.set_max_width_chars(60)
        box.append(self.text)
        buttons = Gtk.Box(spacing=8)
        buttons.set_halign(Gtk.Align.END)
        for label, handler in (("Previous", self.previous), ("Show again", self.show_current),
                               ("Next", self.next)):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda *_a, h=handler: h())
            buttons.append(button)
        box.append(buttons)
        self.window.set_child(box)
        self.window.connect("close-request", self._on_close)
        self.window.connect("destroy", self._on_close)

    def present(self):
        self.window.present()
        self.show_current()

    def _clear(self):
        undo, self._undo = self._undo, None
        if undo is not None:
            try:
                undo()
            except Exception:
                logger.exception("error preview: undo failed")

    def show_current(self):
        self._clear()
        preview = self._previews[self._index]
        self._syncing = True
        try:
            self.picker.set_selected(self._index)
        finally:
            self._syncing = False
        self.position.set_text(f"{self._index + 1} / {len(self._previews)}")
        self.heading.set_text(preview.label)
        self.where.set_text(f"Shown in: {preview.where}")
        try:
            shown = run_preview(preview, self._win)
        except Exception as exc:
            logger.exception("error preview: %s failed", preview.code)
            self.text.set_text(f"Preview failed: {type(exc).__name__}: {exc}")
            return
        self._undo = shown.undo
        self.text.set_text(shown.text)
        # Keep the panel in front of the stand-ins and cards.
        GLib.idle_add(self._raise)

    def _raise(self):
        if not self._closed:
            self.window.present()
        return False

    def next(self):
        self._index = (self._index + 1) % len(self._previews)
        self.show_current()

    def previous(self):
        self._index = (self._index - 1) % len(self._previews)
        self.show_current()

    def _on_picked(self, *_args):
        if self._syncing:
            return
        selected = int(self.picker.get_selected())
        if 0 <= selected < len(self._previews) and selected != self._index:
            self._index = selected
            self.show_current()

    def _on_close(self, *_args):
        self._closed = True
        self._clear()
        return False

    def close(self):
        self._on_close()
        self.window.destroy()


def open_panel(win) -> ErrorPreviewPanel:
    logger.info("error preview enabled (%s); %d previews", ENV_FLAG, len(PREVIEWS))
    panel = ErrorPreviewPanel(win)
    win._error_preview_panel = panel
    panel.present()
    return panel


def open_later(win, delay_ms: int = 1500) -> None:
    def start():
        try:
            open_panel(win)
        except Exception:
            logger.exception("error preview could not open")
        return False

    GLib.timeout_add(delay_ms, start)
