# direct_connect_ui.py
"""Direct Connect card: join a server by IP and game port.

Flow: address -> already in the list? -> query port (saved record, Steam, or
typed by the user) -> A2S identity and mod check -> confirm -> normal Join.

Rejoin (a custom row's Join): the same checks without asking for
confirmation. If the mod list is still incomplete after the retries, the
saved list (complete when it was saved) is used.
The server is saved (and favourited when ticked) only after DayZ is
detected; see ``DZLLWindow._commit_direct_connect_join``.
"""

from __future__ import annotations

import logging

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

from . import direct_connect as dc
from . import error_codes
from .dayz_rules import VERDICT_INCOMPLETE, VERDICT_NO_MOD_PAYLOAD, VERDICT_TRUNCATED, VERDICT_UNIDENTIFIED
from .ui_row import attach_pointer_cursor

logger = logging.getLogger(__name__)

_BUTTON_WIDTH_LABELS = ("LOOK UP", "TRY AGAIN", "CHECK", "JOIN", "CANCEL", "CLOSE", "HIDE", "FORGET")


def _server_key(ip: str, gport: int) -> str:
    return f"{ip}:{int(gport)}"


def _name_list(names, limit: int = 6) -> str:
    shown = ", ".join(n or "(no name)" for n in list(names)[:limit])
    more = len(names) - limit
    if more > 0:
        shown += f" and {more} more"
    return shown


def unresolved_mods_message(names) -> str:
    """Note for mods without a Workshop ID (a listed server's DB
    ``mods_unresolved``, or ID 0 mods found by a Direct Connect check).
    They are left out of the join; most servers do not need them."""
    names = tuple(names or ())
    count = len(names)
    noun = "1 mod" if count == 1 else f"{count} mods"
    return (
        f"DZLL will leave out {noun} without a Workshop ID: {_name_list(names)}. "
        "Most servers don't need them."
    )


def joinable_with_warning(probe: dc.ServerProbe) -> bool:
    """A check that found mods without a Workshop ID: joinable with the
    remaining mods (the confirm card names the ones left out)."""
    verdict = probe.verdict
    return (probe.status == dc.PROBE_MODS_BLOCKED and verdict is not None
            and verdict.status == VERDICT_UNIDENTIFIED)


def mods_blocked_message(probe: dc.ServerProbe) -> str:
    verdict = probe.verdict
    status = verdict.status if verdict is not None else ""
    if status == VERDICT_UNIDENTIFIED:
        names = _name_list(verdict.unidentified_names)
        return (
            "This server uses mods that are not on the Steam Workshop, so DZLL "
            f"cannot download them: {names}."
        )
    if status == VERDICT_TRUNCATED:
        return "The server sent an incomplete mod list, so DZLL cannot be sure which mods it needs."
    if status == VERDICT_INCOMPLETE:
        return "Part of the server's mod list did not arrive. Try again in a moment."
    if status == VERDICT_NO_MOD_PAYLOAD:
        return "The server did not send its mod list."
    return probe.detail or "The server's mod list could not be read."


def mods_blocked_code(probe: dc.ServerProbe) -> str:
    verdict = probe.verdict
    status = verdict.status if verdict is not None else ""
    if status == VERDICT_UNIDENTIFIED:
        return error_codes.E0414
    if status in (VERDICT_TRUNCATED, VERDICT_INCOMPLETE):
        return error_codes.E0415
    return error_codes.E0416


class DirectConnectUI:
    def __init__(self, window):
        self._win = window
        self.scrim: Gtk.Widget | None = None
        self.revealer: Gtk.Revealer | None = None
        self.title_lbl: Gtk.Label | None = None
        self.sub_lbl: Gtk.Label | None = None
        self.detail_lbl: Gtk.Label | None = None
        self.address_entry: Gtk.Entry | None = None
        self.qport_row: Gtk.Box | None = None
        self.qport_entry: Gtk.Entry | None = None
        self.fav_check: Gtk.CheckButton | None = None
        self.btn_row: Gtk.Box | None = None
        # "input", "checking", "need_qport", "in_list", "confirm", "error", "remove"
        self.state = "input"
        # Bumped on open/close/new step so late worker results are ignored.
        self._generation = 0
        self._ip = ""
        self._gport = 0
        self._qport_source = ""
        self._probe: dc.ServerProbe | None = None
        self._existing_obj = None
        # The custom row being rejoined; None for a Direct Connect from the button.
        self._rejoin_obj = None
        # (key, row) for the hide-or-forget question.
        self._remove_target = None
        self._uniform_button_width = 0

    # ----------------------------
    # Build
    # ----------------------------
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
        revealer.set_valign(Gtk.Align.CENTER)
        revealer.set_hexpand(False)
        revealer.set_vexpand(False)
        revealer.set_visible(False)
        revealer.set_child(self._build_card())
        overlay.add_overlay(revealer)

        self.scrim = scrim
        self.revealer = revealer
        return revealer

    def _build_card(self) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        card.add_css_class("update-card")
        card.add_css_class("direct-connect-card")
        card.set_margin_start(10)
        card.set_margin_end(10)
        card.set_margin_top(6)
        card.set_margin_bottom(6)
        card.set_size_request(560, -1)
        card.set_hexpand(False)
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.START)

        self.title_lbl = self._centred_label("update-title")
        card.append(self.title_lbl)
        self.sub_lbl = self._centred_label("update-subtitle")
        card.append(self.sub_lbl)
        self.detail_lbl = self._centred_label("update-subtitle")
        self.detail_lbl.set_visible(False)
        card.append(self.detail_lbl)

        self.address_entry = Gtk.Entry()
        self.address_entry.set_placeholder_text("IP:Port, for example 203.0.113.10:2302")
        self.address_entry.set_margin_start(40)
        self.address_entry.set_margin_end(40)
        self.address_entry.connect("activate", lambda *_: self._on_primary())
        card.append(self.address_entry)

        self.qport_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.qport_row.set_halign(Gtk.Align.CENTER)
        qport_lbl = Gtk.Label(label="Query port")
        self.qport_row.append(qport_lbl)
        self.qport_entry = Gtk.Entry()
        self.qport_entry.set_width_chars(8)
        self.qport_entry.set_max_length(5)
        self.qport_entry.set_placeholder_text("27016")
        self.qport_entry.connect("activate", lambda *_: self._on_primary())
        self.qport_row.append(self.qport_entry)
        self.qport_row.set_visible(False)
        card.append(self.qport_row)

        self.fav_check = Gtk.CheckButton(label="Add to favourites")
        self.fav_check.set_halign(Gtk.Align.CENTER)
        self.fav_check.set_active(True)
        card.append(self.fav_check)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_row.set_halign(Gtk.Align.CENTER)
        btn_row.set_homogeneous(True)
        btn_row.set_margin_top(15)
        self.btn_row = btn_row
        card.append(btn_row)
        return card

    @staticmethod
    def _centred_label(css_class: str) -> Gtk.Label:
        label = Gtk.Label(label="")
        label.add_css_class(css_class)
        label.set_xalign(0.5)
        label.set_halign(Gtk.Align.CENTER)
        label.set_wrap(True)
        label.set_max_width_chars(60)
        label.set_justify(Gtk.Justification.CENTER)
        return label

    def _set_buttons(self, specs) -> None:
        row = self.btn_row
        if row is None:
            return
        child = row.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            row.remove(child)
            child = nxt
        width = self._button_width()
        for spec in specs:
            label, callback, suggested = spec[:3]
            sensitive = spec[3] if len(spec) > 3 else True
            btn = Gtk.Button(label=label)
            if suggested:
                btn.add_css_class("suggested-action")
            btn.set_sensitive(bool(sensitive))
            btn.set_can_focus(False)
            attach_pointer_cursor(btn)
            btn.connect("clicked", lambda *_a, cb=callback: cb())
            if width > 0:
                btn.set_size_request(width, -1)
            row.append(btn)

    def _button_width(self) -> int:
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
            self._uniform_button_width = widest
        return widest

    # ----------------------------
    # Show / hide
    # ----------------------------
    def _set_visible(self, show: bool) -> None:
        if self.scrim is not None:
            self.scrim.set_visible(bool(show))
        if self.revealer is not None:
            self.revealer.set_visible(bool(show))
            self.revealer.set_reveal_child(bool(show))

    def is_open(self) -> bool:
        return bool(self.revealer is not None and self.revealer.get_reveal_child())

    def open(self, *_args) -> None:
        self._generation += 1
        self._probe = None
        self._existing_obj = None
        self._rejoin_obj = None
        self._remove_target = None
        if self.address_entry is not None:
            self.address_entry.set_text("")
        if self.qport_entry is not None:
            self.qport_entry.set_text("")
        if self.fav_check is not None:
            self.fav_check.set_active(True)
        self._show_input()
        self._set_visible(True)
        if self.address_entry is not None:
            self.address_entry.grab_focus()

    def rejoin(self, record, obj) -> None:
        """Check a saved custom server again, then join it (no confirmation)."""
        self._generation += 1
        self._probe = None
        self._existing_obj = None
        self._rejoin_obj = obj
        self._ip, self._gport = record.ip, int(record.gport)
        if self.address_entry is not None:
            self.address_entry.set_text(record.key)
        if self.qport_entry is not None:
            self.qport_entry.set_text("")
        if self.fav_check is not None:
            self.fav_check.set_active(bool(getattr(obj, "fav", False)))
        self._set_visible(True)
        self._probe_server(record.qport, record.qport_source, fallback_to_steam=True)

    def ask_remove(self, record, obj) -> None:
        """Un-starring a custom server: hide it (keep the record) or forget it."""
        self._generation += 1
        self._probe = None
        self._existing_obj = None
        self._rejoin_obj = None
        self._remove_target = (record.key, obj)
        name = str(getattr(obj, "name", "") or record.name or record.key)
        notes = []
        try:
            if self._win._is_server_companion_monitoring_obj(obj):
                notes.append("Server Companion is watching this server; forgetting it stops that.")
        except Exception:
            pass
        store = getattr(self._win, "custom_servers", None)
        writable = bool(store is not None and store.writable)
        if not writable:
            notes.append(
                error_codes.with_code_suffix(
                    "The saved server list could not be read, so it cannot be changed.",
                    error_codes.E0417,
                )
            )
        self._show(
            "remove", f"Remove {name}?",
            "Hiding keeps the server's details so Direct Connect can find it again "
            "quickly. Forgetting deletes them.",
            [("HIDE", self._on_hide, True), ("FORGET", self._on_forget, False, writable),
             ("CANCEL", self.close, False)],
            detail="\n".join(notes),
        )
        self._set_visible(True)

    def _on_hide(self) -> None:
        target, self._remove_target = self._remove_target, None
        self.close()
        if target is not None and bool(getattr(target[1], "fav", False)):
            self._win._toggle_favorite_for_obj(target[1])

    def _on_forget(self) -> None:
        target, self._remove_target = self._remove_target, None
        self.close()
        if target is not None:
            self._win._forget_custom_server(target[0])

    def _rejoin_target(self):
        """The current row for the server being rejoined (rows can be rebuilt)."""
        key = _server_key(self._ip, self._gport)
        current = getattr(self._win, "_obj_by_key", {}).get(key)
        if current is not None and key in getattr(self._win, "_custom_server_injected_keys", frozenset()):
            return current
        return self._rejoin_obj

    def close(self, *_args) -> None:
        self._generation += 1
        self._set_visible(False)

    def shutdown(self) -> None:
        self._generation += 1

    # ----------------------------
    # States
    # ----------------------------
    def _show(self, state, title, subtitle, buttons, *, detail="", address=False,
              qport=False, fav=False) -> None:
        self.state = state
        self.title_lbl.set_text(title)
        self.sub_lbl.set_text(subtitle)
        self.detail_lbl.set_text(detail)
        self.detail_lbl.set_visible(bool(detail))
        self.address_entry.set_visible(address)
        self.qport_row.set_visible(qport)
        self.fav_check.set_visible(fav)
        self._set_buttons(buttons)

    def _show_input(self, error: str = "") -> None:
        self._show(
            "input", "Direct Connect",
            "Enter the server's IP address and game port.",
            [("LOOK UP", self._on_lookup, True), ("CANCEL", self.close, False)],
            detail=error, address=True, fav=True,
        )

    def _show_checking(self, subtitle: str) -> None:
        title = "Checking Server" if self._rejoin_obj is not None else "Direct Connect"
        self._show("checking", title, subtitle, [("CANCEL", self.close, False)])

    def _show_need_qport(self, message: str, error: str = "") -> None:
        self._show(
            "need_qport", "Query Port Needed", message,
            [("CHECK", self._on_check_qport, True), ("CANCEL", self.close, False)],
            detail=error, qport=True, fav=True,
        )
        self.qport_entry.grab_focus()

    def _show_error(self, title: str, message: str, retry, code: str) -> None:
        error_codes.log_error(code, f"Direct Connect {self._ip}:{self._gport}: {message}")
        self._show(
            "error", title, error_codes.with_code(message, code),
            [("TRY AGAIN", retry, True), ("CLOSE", self.close, False)],
        )

    def _on_primary(self) -> None:
        if self.state == "input":
            self._on_lookup()
        elif self.state == "need_qport":
            self._on_check_qport()

    # ----------------------------
    # Steps
    # ----------------------------
    def _submit(self, work, done) -> None:
        """Run ``work`` off the GTK thread; ``done(result)`` runs on GTK if still current."""
        generation = self._generation

        def deliver(result):
            if generation == self._generation and not bool(getattr(self._win, "_shutdown_cleanup_done", False)):
                done(result)
            return False

        def run():
            try:
                result = work()
            except Exception as exc:  # defensive: workers return results, not raise
                logger.exception("Direct Connect worker failed")
                result = exc
            GLib.idle_add(deliver, result)

        self._win._executor.submit(run)

    def _on_lookup(self) -> None:
        parsed = dc.parse_direct_connect_address(self.address_entry.get_text())
        if parsed is None:
            self._show_input("Enter the address as IP:Port, for example 203.0.113.10:2302.")
            return
        self._generation += 1
        self._ip, self._gport = parsed
        key = _server_key(self._ip, self._gport)
        existing = getattr(self._win, "_obj_by_key", {}).get(key)
        injected = getattr(self._win, "_custom_server_injected_keys", frozenset())
        if existing is not None and key not in injected:
            self._existing_obj = existing
            detail = "This server is already listed, so DZLL uses its normal entry."
            unresolved = getattr(existing, "mods_unresolved", None)
            if unresolved:
                detail += "\n\n" + unresolved_mods_message(unresolved)
            self._show(
                "in_list", "Already In The Server List",
                str(getattr(existing, "name", "") or key),
                [("JOIN", self._on_join_existing, True), ("CANCEL", self.close, False)],
                detail=detail,
                fav=not bool(getattr(existing, "fav", False)),
            )
            return
        store = getattr(self._win, "custom_servers", None)
        record = store.get(key) if store is not None else None
        if record is not None:
            self._probe_server(record.qport, record.qport_source, fallback_to_steam=True)
            return
        self._lookup_steam()

    def _lookup_steam(self) -> None:
        ip, gport = self._ip, self._gport
        self._show_checking("Asking Steam for this server…")
        self._submit(lambda: dc.lookup_query_port(ip, gport), self._on_steam_result)

    def _on_steam_result(self, result) -> None:
        if not isinstance(result, dc.QueryPortLookup):
            result = dc.QueryPortLookup(dc.LOOKUP_UNREACHABLE, detail=str(result))
        address = _server_key(self._ip, self._gport)
        if result.status == dc.LOOKUP_FOUND:
            self._probe_server(result.qport, "steam")
        elif result.status == dc.LOOKUP_NOT_LISTED:
            self._show_need_qport(
                f"Steam has no record of {address}. Enter the server's query port "
                "to continue (the server owner can tell you)."
            )
        elif result.status == dc.LOOKUP_AMBIGUOUS:
            self._show_need_qport(f"{result.detail}. Enter the query port for {address}.")
        else:
            self._show_error("Could Not Reach Steam", result.detail or "The Steam lookup failed.",
                             self._lookup_steam, error_codes.E0410)

    def _on_check_qport(self) -> None:
        qport = dc.parse_query_port(self.qport_entry.get_text())
        if qport is None:
            self._show_need_qport(self.sub_lbl.get_text(), "Enter a port number from 1 to 65535.")
            return
        self._generation += 1
        self._probe_server(qport, "manual")

    def _probe_server(self, qport: int, source: str, *, fallback_to_steam: bool = False) -> None:
        ip, gport = self._ip, self._gport
        self._qport_source = source
        self._show_checking("Checking the server and its mods…")

        def done(probe):
            if not isinstance(probe, dc.ServerProbe):
                probe = dc.ServerProbe(dc.PROBE_NO_ANSWER, ip=ip, gport=gport, qport=qport,
                                       detail=str(probe))
            if fallback_to_steam and probe.status in (dc.PROBE_NO_ANSWER, dc.PROBE_WRONG_SERVER):
                # The saved query port may have changed; ask Steam again.
                self._lookup_steam()
                return
            self._on_probe_result(probe)

        self._submit(lambda: dc.probe_server(ip, gport, qport), done)

    def _on_probe_result(self, probe: dc.ServerProbe) -> None:
        self._probe = probe
        if self._rejoin_obj is not None:
            if probe.ok or joinable_with_warning(probe):
                obj = self._rejoin_target()
                add_fav = bool(getattr(obj, "fav", False))
                source = self._qport_source
                self.close()
                self._win._direct_connect_join(probe, source, add_fav)
                return
            if probe.status == dc.PROBE_MODS_UNAVAILABLE:
                # A missing chunk is a one-off glitch; the saved list was
                # complete when it was saved, so join with it.
                obj = self._rejoin_target()
                logger.info("Direct Connect rejoin: mod list unavailable (%s); using the saved list",
                            probe.detail or "no detail")
                self.close()
                self._win._join_server_for_obj(obj)
                return
        address = _server_key(probe.ip, probe.gport)
        manual = self._qport_source == "manual"
        if probe.status == dc.PROBE_NO_ANSWER:
            if manual:
                self._show_need_qport(
                    f"The server at {probe.ip} did not answer on query port {probe.qport}. "
                    "Check the port and try again.",
                )
            else:
                self._show_error("Server Not Responding",
                                 f"{address} did not answer. It may be offline or restarting.",
                                 self._on_lookup, error_codes.E0411)
        elif probe.status == dc.PROBE_WRONG_SERVER:
            if manual:
                self._show_need_qport(
                    f"Query port {probe.qport} belongs to a different server ({probe.detail}). "
                    f"Enter the query port for {address}.",
                )
            else:
                self._show_error("Server Mismatch", f"Steam's entry is out of date: {probe.detail}.",
                                 self._on_lookup, error_codes.E0412)
        elif probe.status == dc.PROBE_MODS_UNAVAILABLE:
            if probe.verdict is not None and probe.verdict.status == VERDICT_INCOMPLETE:
                reason = "sent an incomplete mod list"
            else:
                reason = "did not send a readable mod list"
            self._show_error("Mod List Unavailable",
                             f"{probe.name or address} {reason} after "
                             f"{dc.A2S_RULES_ATTEMPTS} tries. Try again in a moment.",
                             lambda: self._probe_server(probe.qport, self._qport_source),
                             error_codes.E0413)
        elif joinable_with_warning(probe):
            self._show_confirm(probe)
        elif probe.status == dc.PROBE_MODS_BLOCKED:
            self._show_mods_blocked(probe)
        else:
            self._show_confirm(probe)

    def _show_mods_blocked(self, probe: dc.ServerProbe) -> None:
        code = mods_blocked_code(probe)
        error_codes.log_error(code, f"Direct Connect {probe.ip}:{probe.gport}: {mods_blocked_message(probe)}")
        self._show("error", "Cannot Join This Server",
                   error_codes.with_code(mods_blocked_message(probe), code),
                   [("CLOSE", self.close, True)],
                   detail=probe.name or _server_key(probe.ip, probe.gport))

    def _show_confirm(self, probe: dc.ServerProbe) -> None:
        mods = len(probe.verdict.mods) if probe.verdict is not None else 0
        parts = []
        if probe.map:
            parts.append(probe.map)
        parts.append(f"{probe.players}/{probe.max_players} players")
        parts.append("no mods" if mods == 0 else (f"{mods} mod" if mods == 1 else f"{mods} mods"))
        if probe.password:
            parts.append("password protected")
        detail = "  ·  ".join(parts)
        buttons = [("JOIN", self._on_join_confirmed, True), ("CANCEL", self.close, False)]
        if joinable_with_warning(probe):
            detail += "\n\n" + unresolved_mods_message(probe.verdict.unidentified_names)
        store = getattr(self._win, "custom_servers", None)
        if store is not None and not store.writable:
            detail += ("\n\nThe saved server list could not be read, so this server "
                       "will not be saved.")
        self._show(
            "confirm", "Is This The Right Server?", probe.name or _server_key(probe.ip, probe.gport),
            buttons, detail=detail, fav=True,
        )

    # ----------------------------
    # Join
    # ----------------------------
    def _on_join_existing(self) -> None:
        obj = self._existing_obj
        add_fav = bool(self.fav_check.get_active()) and self.fav_check.get_visible()
        self.close()
        if obj is None:
            return
        if add_fav and not bool(getattr(obj, "fav", False)):
            self._win._toggle_favorite_for_obj(obj)
        self._win._join_server_for_obj(obj)

    def _on_join_confirmed(self) -> None:
        probe = self._probe
        add_fav = bool(self.fav_check.get_active())
        source = self._qport_source
        self.close()
        if probe is None or not (probe.ok or joinable_with_warning(probe)):
            return
        self._win._direct_connect_join(probe, source, add_fav)
