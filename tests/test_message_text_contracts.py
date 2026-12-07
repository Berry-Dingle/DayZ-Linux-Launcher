"""Behaviour that still depends on message text, pinned so rewording is safe.

Error-code work appends codes to messages and rewords them. These tests make
any wording change that would silently change behaviour fail here first:

- the Join popup reducer picks its WAITING_STEAM phase from the preflight
  message text ("waiting" / "starting steam") and ignores one status text;
- the Mod Manager status line clears "one-shot" statuses by prefix, so codes
  must be appended, never put in front;
- the Mod Manager's "Steam not found" path uses a structured flag, not text.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dzll_launcher import mods_ui
from dzll_launcher.preparation_contracts import PreparationProgressEvent
from dzll_launcher.preparation_presentation import PreparationPresentationReducer
from dzll_launcher.steam_native import NativeSteamLaunchResult

ROOT = Path(__file__).resolve().parents[1]
BACKEND = (ROOT / "src/dzll_launcher/steam_ugc_backend.py").read_text(encoding="utf-8")
Overlay = mods_ui.ModsManagerOverlay


def _reduce(event_type, message):
    reducer = PreparationPresentationReducer(
        operation_id=7, is_current=lambda operation_id: operation_id == 7,
    )
    event = PreparationProgressEvent.from_authoritative_payload({
        "backend": "steam_ugc", "backend_owner": "steam_client",
        "join_attempt_id": 7, "type": event_type, "message": message,
    })
    return reducer.apply(event).snapshot


# ---- Join popup reducer -------------------------------------------------

# Every plain preflight progress message the backend emits, and the phase the
# popup must show for it. A new or reworded message fails until listed here.
PREFLIGHT_PHASES = {
    "Starting Steam...": "WAITING_STEAM",
    "Waiting for Steam...": "WAITING_STEAM",
    "Waiting for Steam login...": "WAITING_STEAM",
    "Checking Steam...": "CHECKING",
}


def test_backend_preflight_messages_are_all_pinned():
    plain = set(re.findall(r'_ugc_preflight_event\(progress_cb, "([^"]+)"\)', BACKEND))
    plain |= set(re.findall(r'message = "(Waiting for Steam login\.\.\.)" if', BACKEND))
    assert plain == set(PREFLIGHT_PHASES)


@pytest.mark.parametrize(("message", "phase"), sorted(PREFLIGHT_PHASES.items()))
def test_preflight_message_selects_popup_phase(message, phase):
    snapshot = _reduce("preflight", message)
    assert snapshot is not None
    assert snapshot.phase.name == phase


def test_required_mods_status_text_is_ignored_by_the_popup():
    assert '"message": "Checking/Updating Required Mods"' in BACKEND
    assert _reduce("status", "Checking/Updating Required Mods") is None


# ---- Mod Manager status line --------------------------------------------

ONE_SHOT_EXAMPLES = (
    "Unsubscribed 3 mods",
    "Cleanup failed.",
    "Unsubscribe timed out.",
    "DZLL could not check mods with Steam.",
    "Selected mods are no longer safe to clean up.",
    "Steam issue · 2 failed",
)


@pytest.mark.parametrize("status", ONE_SHOT_EXAMPLES)
def test_one_shot_status_survives_an_appended_code(status):
    assert Overlay._is_one_shot_action_status(None, status)
    assert Overlay._is_one_shot_action_status(None, f"{status} (DZLL-E0351)")
    # A code in front would break the classification: codes go at the end.
    assert not Overlay._is_one_shot_action_status(None, f"(DZLL-E0351) {status}")


def test_transient_statuses_are_exact_and_never_coded():
    for status in ("Cleanup cancelled.", "Unsubscribe cancelled.", "Cancelled.", "Checking with Steam..."):
        assert Overlay._is_transient_action_status(None, status)
        assert not Overlay._is_transient_action_status(None, f"{status} (DZLL-E0351)")


# ---- Mod Manager "Steam not found" --------------------------------------

def _manage_host():
    statuses = []
    return SimpleNamespace(
        statuses=statuses,
        _set_mod_operation_pending=lambda _pending: None,
        _set_mod_operation_status=lambda text, running=False: statuses.append(text),
    ), statuses


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        # The flag decides, whatever the message says.
        (NativeSteamLaunchResult(False, "Reworded: Steam is missing", not_found=True),
         "Native Steam not found. (DZLL-E0202)"),
        (NativeSteamLaunchResult(False, "Native Steam executable was not found."),
         "Steam could not be started. (DZLL-E0204)"),
    ],
)
def test_steam_not_found_uses_the_flag_not_the_text(monkeypatch, result, expected):
    monkeypatch.setattr(mods_ui, "_launch_native_steam_silent", lambda: result)
    host, statuses = _manage_host()
    Overlay._start_native_steam_for_manage(host)
    assert statuses == [expected]


def test_launcher_sets_not_found_when_no_native_steam(monkeypatch):
    from dzll_launcher import steam_native

    monkeypatch.setattr(steam_native, "resolve_native_steam_cmd", lambda: None)
    result = steam_native.launch_native_steam_silent_tracked()
    assert result.ok is False and result.not_found is True
