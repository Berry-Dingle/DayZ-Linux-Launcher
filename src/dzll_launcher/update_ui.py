#!/usr/bin/env python3
# update_ui.py
#
# Update toast / banner UI extracted from main.py with zero behavior changes,
# except: SKIP THIS VERSION persists the current tag, REMIND is 24h persisted.

import threading
import time

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Gio, Pango

from . import app_log, error_codes, update_install, update_package
from .config import APP_VERSION, display_version
from .config import RELEASES_URL
from .update_check import is_newer_release
from .settings import save_settings
from .ui_row import attach_pointer_cursor


# Countdown before DZLL closes to install, so the text can be read and the
# install cancelled.
INSTALL_COUNTDOWN_SECONDS = 12
INSTALL_COUNTDOWN_TICK_MS = 1000
# Labels every action button is sized to fit, so all buttons in every card
# state have the same width.
_BUTTON_WIDTH_LABELS = ("SKIP THIS VERSION", "REMIND ME LATER", "INSTALL AND RESTART", "OPEN RELEASE PAGE")


class UpdateUI:
    def __init__(self, window):
        self._win = window
        self.scrim: Gtk.Widget | None = None
        self.revealer: Gtk.Revealer | None = None
        self.update_title_lbl: Gtk.Label | None = None
        self.update_sub_lbl: Gtk.Label | None = None
        self.progress_bar: Gtk.ProgressBar | None = None
        self.command_lbl: Gtk.Label | None = None
        self.btn_row: Gtk.Box | None = None
        # "offer", "checking", "downloading", "installing" (countdown),
        # "approving" (system prompt), "closing", "waiting", "manual",
        # "error" or "result".
        self.state = "offer"
        self.prepared: update_package.PreparedUpdate | None = None
        # Text the COPY COMMAND button copies.
        self._command_text = ""
        self._cancel: threading.Event | None = None
        # Bumped on every start/cancel so late worker callbacks are ignored.
        self._generation = 0
        self._last_progress_draw = 0.0
        self._uniform_button_width = 0
        # Approval waiting on the system prompt (not yet handed to the app).
        self._session = None
        # TRY AGAIN goes straight to the prompt (no second countdown).
        self._skip_countdown = False

    def build(self, overlay: Gtk.Overlay) -> Gtk.Revealer:
        scrim = Gtk.Box()
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_visible(False)
        scrim.set_can_target(True)
        scrim.add_css_class("settings-scrim")
        overlay.add_overlay(scrim)

        revealer = Gtk.Revealer()
        revealer.set_reveal_child(False)
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        revealer.set_transition_duration(180)
        revealer.set_halign(Gtk.Align.CENTER)
        # Vertically centred over the window; still slides down into place.
        revealer.set_valign(Gtk.Align.CENTER)
        revealer.set_hexpand(False)
        revealer.set_vexpand(False)

        card = self._build_update_card()
        revealer.set_child(card)
        overlay.add_overlay(revealer)

        self.scrim = scrim
        self.revealer = revealer
        return revealer

    def _build_update_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        card.add_css_class("update-card")
        card.set_margin_start(10)
        card.set_margin_end(10)
        card.set_margin_top(6)
        card.set_margin_bottom(6)
        card.set_size_request(560, -1)
        card.set_hexpand(False)
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.START)

        header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header_row.set_halign(Gtk.Align.FILL)
        header_row.set_hexpand(True)

        header_spacer = Gtk.Box()
        header_spacer.set_size_request(34, -1)
        header_row.append(header_spacer)

        self.update_title_lbl = Gtk.Label(label="")
        self.update_title_lbl.add_css_class("update-title")
        self.update_title_lbl.set_xalign(0.5)
        self.update_title_lbl.set_halign(Gtk.Align.CENTER)
        self.update_title_lbl.set_hexpand(True)
        self.update_title_lbl.set_wrap(True)
        self.update_title_lbl.set_justify(Gtk.Justification.CENTER)
        header_row.append(self.update_title_lbl)

        close_btn = Gtk.Button()
        close_btn.set_can_focus(False)
        close_btn.add_css_class("flat")
        close_btn.set_child(Gtk.Image.new_from_icon_name("window-close-symbolic"))
        close_btn.set_tooltip_text("Close")
        close_btn.set_halign(Gtk.Align.END)
        attach_pointer_cursor(close_btn)
        close_btn.connect("clicked", self.close_for_session)
        header_row.append(close_btn)
        card.append(header_row)

        self.update_sub_lbl = Gtk.Label(label="")
        self.update_sub_lbl.add_css_class("update-subtitle")
        self.update_sub_lbl.set_xalign(0.5)
        self.update_sub_lbl.set_halign(Gtk.Align.CENTER)
        self.update_sub_lbl.set_wrap(True)
        self.update_sub_lbl.set_justify(Gtk.Justification.CENTER)
        card.append(self.update_sub_lbl)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.add_css_class("update-progress")
        self.progress_bar.set_margin_start(40)
        self.progress_bar.set_margin_end(40)
        self.progress_bar.set_visible(False)
        card.append(self.progress_bar)

        self.command_lbl = Gtk.Label(label="")
        self.command_lbl.add_css_class("update-command")
        self.command_lbl.set_selectable(True)
        self.command_lbl.set_wrap(True)
        self.command_lbl.set_wrap_mode(Pango.WrapMode.CHAR)  # long paths
        self.command_lbl.set_xalign(0.5)
        self.command_lbl.set_justify(Gtk.Justification.CENTER)
        self.command_lbl.set_visible(False)
        card.append(self.command_lbl)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_row.set_halign(Gtk.Align.CENTER)
        btn_row.set_valign(Gtk.Align.CENTER)
        # Same width for every action button (the row sets the same height).
        btn_row.set_homogeneous(True)
        btn_row.set_margin_top(15)
        self.btn_row = btn_row
        card.append(btn_row)
        self._set_buttons(self._offer_buttons())
        return card

    # ----------------------------
    # Buttons per state
    # ----------------------------
    def _set_buttons(self, specs):
        row = self.btn_row
        if row is None:
            return
        child = row.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            row.remove(child)
            child = nxt
        width = self._button_width()
        for label, callback, suggested in specs:
            btn = Gtk.Button(label=label)
            if suggested:
                btn.add_css_class("suggested-action")
            btn.set_can_focus(False)
            attach_pointer_cursor(btn)
            btn.connect("clicked", callback)
            if width > 0:
                btn.set_size_request(width, -1)
            row.append(btn)

    def _button_width(self) -> int:
        """Natural width of the widest action label, so a lone OK or COPY
        COMMAND button matches the three offer buttons."""
        if self._uniform_button_width > 0 or self.btn_row is None:
            return self._uniform_button_width
        widest = 0
        for label in _BUTTON_WIDTH_LABELS:
            probe = Gtk.Button(label=label)
            probe.add_css_class("suggested-action")
            self.btn_row.append(probe)
            try:
                _minimum, natural, _mb, _nb = probe.measure(Gtk.Orientation.HORIZONTAL, -1)
                widest = max(widest, int(natural))
            finally:
                self.btn_row.remove(probe)
        if widest > 0 and self.btn_row.get_root() is not None:
            self._uniform_button_width = widest  # styles apply once rooted
        return widest

    def _offer_buttons(self):
        return [
            ("UPDATE", self.start_update, True),
            ("REMIND ME LATER", self.remind_later, False),
            ("SKIP THIS VERSION", self.skip_this_version, False),
        ]

    def _tag(self) -> str:
        return str((self._win._update_info or {}).get("tag") or "").strip()

    def _show_state(self, state: str, title: str, subtitle: str, buttons,
                    *, progress: bool = False, command: str = ""):
        self.state = state
        if self.update_title_lbl:
            self.update_title_lbl.set_text(title)
        if self.update_sub_lbl:
            self.update_sub_lbl.set_text(subtitle)
        if self.progress_bar:
            self.progress_bar.set_visible(progress)
            if progress:
                self.progress_bar.set_fraction(0.0)
        if self.command_lbl:
            self.command_lbl.set_text(command)
            self.command_lbl.set_visible(bool(command))
        self._set_buttons(buttons)

    def _show_offer(self):
        tag = self._tag()
        self._show_state(
            "offer",
            "A New Version Of DZLL Is Available:",
            f"Version {display_version(tag)} can be installed via the button below.",
            self._offer_buttons(),
        )

    # ----------------------------
    # Download
    # ----------------------------
    def start_update(self, *_args):
        """UPDATE: download and verify the package when DZLL was installed
        from its own package, otherwise open the release page."""

        tag = self._tag()
        if not tag or self.state in ("checking", "downloading"):
            return
        if _args:  # clicked UPDATE / TRY AGAIN on a download error: count down
            self._skip_countdown = False
        self._generation += 1
        generation = self._generation
        cancel = threading.Event()
        self._cancel = cancel
        self.prepared = None
        self._show_state(
            "checking",
            "Preparing Update",
            "Checking how DZLL is installed\u2026",
            [("CANCEL", self.cancel_update, False)],
            progress=True,
        )
        if self.progress_bar:
            self.progress_bar.pulse()

        def post(fn, *args):
            def apply():
                if generation == self._generation:
                    fn(*args)
                return False
            GLib.idle_add(apply)

        def on_progress(done: int, total: int):
            now = time.monotonic()
            if done < total and now - self._last_progress_draw < 0.1:
                return
            self._last_progress_draw = now
            post(self._on_progress, tag, done, total)

        def worker():
            try:
                target = update_package.detect_install()
                if isinstance(target, update_package.Ineligible):
                    post(self._on_ineligible, target.reason)
                    return
                post(self._on_downloading, tag)
                prepared = update_package.prepare_update(tag, target, progress=on_progress, cancel=cancel)
                ready = (prepared, target)
            except update_package.UpdateCancelled:
                return
            except update_package.UpdateError as exc:
                code = getattr(exc, "code", error_codes.E0709)
                error_codes.log_error(code, f"update {tag}: {exc}")
                post(self._on_failed, error_codes.with_code(str(exc), code))
                return
            except Exception as exc:
                error_codes.log_error(error_codes.E0709, f"update {tag}", exc=exc)
                post(
                    self._on_failed,
                    error_codes.with_code(
                        "The update could not be downloaded.", error_codes.E0709
                    ),
                )
                return
            post(self._on_ready, *ready)

        self._submit(worker)

    def _submit(self, worker):
        executor = getattr(self._win, "_update_executor", None)
        if executor is not None:
            executor.submit(worker)
        else:
            threading.Thread(target=worker, name="dzll-update-download", daemon=True).start()

    def cancel_update(self, *_args):
        if self._cancel is not None:
            self._cancel.set()
        self._cancel = None
        self._generation += 1
        if self.state in ("checking", "downloading", "installing"):
            self._show_offer()

    def _on_ineligible(self, _reason: str):
        # Not installed from a DZLL package: keep the old behaviour.
        self._cancel = None
        self._show_offer()
        self.open_update_url()

    def _on_downloading(self, tag: str):
        self._show_state(
            "downloading",
            "Downloading Update",
            f"Downloading version {display_version(tag)}\u2026",
            [("CANCEL", self.cancel_update, False)],
            progress=True,
        )

    def _on_progress(self, tag: str, done: int, total: int):
        if self.state != "downloading":
            return
        if self.progress_bar and total > 0:
            self.progress_bar.set_fraction(min(1.0, done / total))
        if self.update_sub_lbl:
            self.update_sub_lbl.set_text(
                f"Downloading version {display_version(tag)}: {done / 1048576:.1f} of {total / 1048576:.1f} MB"
            )

    def _on_ready(self, prepared, target):
        self._cancel = None
        self.prepared = prepared
        if not getattr(target, "pkexec_available", False):
            # No system approval prompt available: the user installs it.
            self._show_manual(
                "Update Ready To Install",
                f"Version {display_version(prepared.tag)} was downloaded and verified.\n"
                "Install it by running this command in a terminal:",
                prepared.manual_command,
            )
            return
        self.install_now()

    def install_now(self, *_args):
        """Close DZLL and install, unless something must finish first."""
        prepared = self.prepared
        if prepared is None:
            return
        blocker = self._blocker()
        if blocker:
            self._show_waiting(prepared, blocker)
            return
        if self._skip_countdown:
            # A retry: the user has already read the countdown once.
            self._skip_countdown = False
            self._request_approval(prepared)
            return
        self._generation += 1
        generation = self._generation
        remaining = [int(INSTALL_COUNTDOWN_SECONDS)]
        self._show_state(
            "installing",
            "Installing Update",
            self._countdown_text(remaining[0]),
            [("CANCEL", self.cancel_update, False)],
        )

        def tick():
            if generation != self._generation or self.state != "installing":
                return False
            remaining[0] -= 1
            if remaining[0] > 0:
                if self.update_sub_lbl:
                    self.update_sub_lbl.set_text(self._countdown_text(remaining[0]))
                return True
            hand_off()
            return False

        def hand_off():
            blocker_now = self._blocker()
            if blocker_now:
                self._show_waiting(prepared, blocker_now)
                return False
            self._request_approval(prepared)
            return False

        GLib.timeout_add(INSTALL_COUNTDOWN_TICK_MS, tick)

    @staticmethod
    def _countdown_text(seconds: int) -> str:
        unit = "second" if seconds == 1 else "seconds"
        return (
            f"The install starts in {seconds} {unit}.\n"
            "Your system will ask you to approve it, then DZLL closes, "
            "installs the update and reopens."
        )

    def _request_approval(self, prepared):
        """Show the system's approval prompt while DZLL stays open.  Only an
        approved install closes DZLL; a cancel leaves it running."""
        self._generation += 1
        generation = self._generation
        session = update_install.ApprovalSession(prepared)
        self._session = session
        self._show_state(
            "approving",
            "Approve The Install",
            "Approve the install in your system's prompt.\n"
            "DZLL then closes, installs the update and reopens.",
            [],
        )

        def answered(outcome):
            if generation != self._generation or self._session is not session:
                session.abort()
                return False
            if outcome is None:
                self._approved(session)
            else:
                self._session = None
                self.show_result(update_install.result_record(prepared, outcome))
            return False

        def worker():
            try:
                outcome = session.wait_for_approval()
            except Exception:
                outcome = update_install.InstallOutcome(update_install.FAILED, None)
            GLib.idle_add(answered, outcome)

        self._submit(worker)

    def _approved(self, session):
        prepared = session.prepared
        blocker = self._blocker()
        begin = getattr(self._win, "begin_update_install", None)
        if blocker or not callable(begin):
            self._session = None
            session.abort()
            self._show_waiting(prepared, blocker or "DZLL is busy")
            return
        self._show_state(
            "closing",
            "Installing Update",
            "Approved. DZLL is closing to install the update\u2026",
            [],
        )
        # From here the app owns the session (exit tail); window shutdown
        # must not abort it.
        self._session = None
        if not begin(session):
            session.abort()
            self._show_waiting(prepared, self._blocker() or "DZLL is busy")

    def _blocker(self) -> str:
        check = getattr(self._win, "update_install_blocker", None)
        try:
            return str(check() or "") if callable(check) else ""
        except Exception:
            return "DZLL is busy"

    def _show_waiting(self, prepared, blocker: str):
        self._show_state(
            "waiting",
            "Update Ready To Install",
            f"Version {display_version(prepared.tag)} was downloaded and verified.\n"
            f"It can be installed when {blocker} has finished.",
            [("INSTALL AND RESTART", self.install_now, True)],
        )

    def _show_manual(self, title: str, subtitle: str, command: str):
        self._command_text = command
        self._show_state(
            "manual",
            title,
            subtitle,
            [("COPY COMMAND", self.copy_install_command, True)],
            command=command,
        )

    # ----------------------------
    # Result of the last install (shown once after the relaunch)
    # ----------------------------
    def show_result(self, record: dict) -> bool:
        tag = str(record.get("tag") or "").strip()
        command = str(record.get("command") or "").strip()
        status = update_install.result_status(record)
        log = str(record.get("log_path") or "").strip()
        retry = [("TRY AGAIN", self._retry_from_result, True), ("CLOSE", self.close_for_session, False)]
        self._win._update_info = {"tag": tag, "url": RELEASES_URL}
        if status == update_install.INSTALLED:
            self._show_state(
                "result",
                "DZLL Has Been Updated",
                f"You are now running version {display_version(APP_VERSION)}.",
                [("OK", self.close_for_session, True)],
            )
        elif status == update_install.DRY_RUN:
            self._show_state(
                "result",
                "Test Install Finished",
                "Dry run: the approval prompt was shown but nothing was installed.",
                [("OK", self.close_for_session, True)],
            )
        elif status == update_install.CANCELLED:
            self._show_state(
                "result",
                "Update Not Installed",
                f"The install was not approved. You are still on version {display_version(APP_VERSION)}.",
                retry,
            )
        elif status == update_install.FILE_CHANGED:
            error_codes.log_error(error_codes.E0710, f"update {tag}")
            self._show_state(
                "result",
                "Update Not Installed",
                error_codes.with_code(
                    "The downloaded update changed before it could be installed, so it was not used.",
                    error_codes.E0710,
                ),
                retry,
            )
        elif status in (update_install.NO_AGENT, update_install.NOT_AUTHORIZED, update_install.NO_PKEXEC):
            error_codes.log_error(error_codes.E0711, f"update {tag}: install status {status!r}")
            self._show_manual(
                "Update Not Installed",
                error_codes.with_code_suffix(
                    "Your system could not approve the install.", error_codes.E0711
                )
                + "\nInstall it by running this command in a terminal:",
                command,
            )
        else:
            error_codes.log_error(
                error_codes.E0712, f"update {tag}: install status {status!r}, log {log or 'none'}"
            )
            details = f"\nDetails: {app_log.redact_paths(log)}" if log else ""
            self._show_manual(
                "Update Failed",
                error_codes.with_code_suffix(
                    "The package manager reported an error.", error_codes.E0712
                )
                + f"{details}\n"
                "You can install it by running this command in a terminal:",
                command,
            )
        return True

    def _retry_from_result(self, *_args):
        self.state = "offer"
        self._skip_countdown = True
        self.start_update()

    def _on_failed(self, message: str):
        self._cancel = None
        self._show_state(
            "error",
            "Update Failed",
            message,
            [
                ("TRY AGAIN", self.start_update, True),
                ("OPEN RELEASE PAGE", self.open_update_url, False),
            ],
        )

    def copy_install_command(self, *_args):
        if not self._command_text:
            return
        try:
            self._win.get_display().get_clipboard().set(self._command_text)
        except Exception:
            pass

    def shutdown(self):
        """Stop a running download or a pending approval (window shutdown)."""
        if self._cancel is not None:
            self._cancel.set()
        self._cancel = None
        self._generation += 1
        session = self._session
        self._session = None
        if session is not None:
            session.abort()

    def open_update_url(self, *_args):
        url = str((self._win._update_info or {}).get("url") or RELEASES_URL).strip() or RELEASES_URL
        Gio.AppInfo.launch_default_for_uri(url, None)

    def _set_visible(self, show: bool):
        if self.scrim:
            self.scrim.set_visible(bool(show))
        if self.revealer:
            self.revealer.set_reveal_child(bool(show))
        callback = getattr(self._win, "_on_update_ui_visibility_changed", None)
        if callable(callback):
            callback(bool(show))

    def close_for_session(self, *_args):
        if self.state in ("checking", "downloading", "installing"):
            self.cancel_update()
        try:
            self._win._update_card_dismissed = True
        except Exception:
            pass
        try:
            self._set_visible(False)
        except Exception:
            pass

    def remind_later(self, *_args):
        # Persist 24h suppression
        try:
            self._win.settings["update_remind_after_ts"] = int(time.time()) + 86400  # 24h
            save_settings(self._win.settings)
        except Exception:
            pass
        try:
            self._set_visible(False)
        except Exception:
            pass

    def skip_this_version(self, *_args):
        try:
            tag = str((self._win._update_info or {}).get("tag") or "").strip()
            if tag:
                self._win.settings["skipped_release_tag"] = tag
                save_settings(self._win.settings)
        except Exception:
            pass
        try:
            self._set_visible(False)
        except Exception:
            pass

    def maybe_show(self, ignore_suppression: bool = False):
        try:
            # The outcome of the previous run's install comes first, once.
            record = getattr(self._win, "_update_result", None)
            if isinstance(record, dict):
                self._win._update_result = None
                self.show_result(record)
                self._set_visible(True)
                return True

            if not isinstance(self._win._update_info, dict):
                return False

            # Session-only suppress after dismiss
            if not ignore_suppression and bool(getattr(self._win, "_update_card_dismissed", False)):
                return False

            tag = str(self._win._update_info.get("tag") or "").strip()
            if not tag:
                return False
            if not ignore_suppression and tag == str(self._win.settings.get("skipped_release_tag", "") or "").strip():
                return False

            # Only a strictly newer version: never offer an equal or older
            # release (also covers "dev" and unparseable versions).
            if not is_newer_release(tag):
                return False

            # NOTE: dismissed_release_tag is no longer used for hiding.
            # It may exist in settings.json from older runs; we intentionally ignore it.

            remind_after = int(self._win.settings.get("update_remind_after_ts", 0) or 0)
            if not ignore_suppression and remind_after and int(time.time()) < remind_after:
                return False

            # A download or a ready update for this version keeps its state.
            ready_tag = self.prepared.tag if self.prepared is not None else ""
            busy = self.state in ("checking", "downloading", "installing")
            if not busy and not (self.state in ("waiting", "manual") and ready_tag == tag):
                self._show_offer()
            self._set_visible(True)
            return True
        except Exception:
            return False
        return False
