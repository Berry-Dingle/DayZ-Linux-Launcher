"""A mod's "Last Used" stamp ends with its subscription."""

import json
import time

import pytest

from dzll_launcher import mod_metadata, mods_ui, steam_ugc_backend
from dzll_launcher.mods_ui import ModsManagerOverlay, _format_last_used
from dzll_launcher.steam_native import SteamClientState
from dzll_launcher.steam_ugc_backend import UGCSubscriptionSnapshot

STEAM_ID = 76561198000000001


@pytest.fixture
def metadata_path(tmp_path, monkeypatch):
    path = tmp_path / "mod_metadata.json"
    monkeypatch.setattr(mod_metadata, "MOD_METADATA_PATH", str(path))
    return path


def _stored(path):
    return json.loads(path.read_text(encoding="utf-8"))["mods"]


def _snapshot(requested=(), subscribed=(), *, valid=True, logged_on=True):
    requested = frozenset(int(mid) for mid in requested)
    subscribed = frozenset(int(mid) for mid in subscribed)
    return UGCSubscriptionSnapshot(
        valid=valid,
        requested_ids=requested,
        subscribed_ids=subscribed,
        states={mid: {"id": mid, "subscribed": mid in subscribed, "installed": True} for mid in requested},
        logged_on=logged_on,
        steam_id=STEAM_ID if logged_on else 0,
        native_attachment_verified=bool(valid and logged_on),
        created_monotonic=time.monotonic(),
    )


# --- metadata -------------------------------------------------------------

def test_clear_mods_last_used_forgets_only_the_stamp(metadata_path):
    mod_metadata.mark_mods_used([10, 20], names_by_id={10: "Ten", 20: "Twenty"})

    mod_metadata.clear_mods_last_used([10, 999, "bad", 0])

    mods = _stored(metadata_path)
    assert "last_used_at" not in mods["10"]
    assert mods["10"]["name"] == "Ten"
    assert mods["20"]["last_used_at"]
    assert "999" not in mods


def test_clear_mods_last_used_with_no_ids_does_not_write(metadata_path):
    mod_metadata.clear_mods_last_used([])
    assert not metadata_path.exists()


def test_local_cleanup_metadata_update_clears_last_used(metadata_path):
    mod_metadata.mark_mods_used([10], names_by_id={10: "Ten"})

    steam_ugc_backend._mark_metadata_deleted(10)

    entry = _stored(metadata_path)["10"]
    assert entry["last_used_at"] is None
    assert entry["subscribed"] is False
    assert entry["name"] == "Ten"
    assert _format_last_used(entry["last_used_at"]) == "Never"


# --- reconciliation predicate --------------------------------------------

STAMPED = {"last_used_at": "2026-08-01T10:00:00Z"}


def test_removed_and_unsubscribed_mod_is_reported():
    metadata = {"10": dict(STAMPED), "20": dict(STAMPED), "30": {"name": "x"}}
    snapshot = _snapshot([20], subscribed=[20])
    assert mods_ui._unsubscribed_ids_with_last_used(metadata, [20], snapshot) == [10]


@pytest.mark.parametrize(
    ("local_ids", "snapshot"),
    [
        ([], _snapshot([], subscribed=[10, 20])),  # still subscribed
        ([10], _snapshot([10], subscribed=[20])),  # still on disk
        ([], _snapshot([], subscribed=[])),  # empty list is never proof
        ([], _snapshot([], subscribed=[20], valid=False)),
        ([], _snapshot([], subscribed=[20], logged_on=False)),
        ([], None),
    ],
)
def test_reconciliation_needs_proof_of_removal(local_ids, snapshot):
    metadata = {"10": dict(STAMPED)}
    assert mods_ui._unsubscribed_ids_with_last_used(metadata, local_ids, snapshot) == []


def _patch_inventory(monkeypatch, tmp_path, ids, metadata, snapshot):
    monkeypatch.setattr(mods_ui, "_mod_manager_steam_state", lambda: SteamClientState.NATIVE)
    monkeypatch.setattr(mods_ui.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(mods_ui, "_candidate_workshop_roots", lambda **_kwargs: [tmp_path])
    monkeypatch.setattr(mods_ui, "_read_installed_mod_ids_from_roots", lambda _roots: list(ids))
    monkeypatch.setattr(mods_ui, "_name_map_from_symlinks", lambda **_kwargs: {})
    monkeypatch.setattr(mods_ui, "load_mod_metadata", lambda: {"mods": metadata})
    monkeypatch.setattr(
        mods_ui, "resolve_best_mod_names",
        lambda values, **_kwargs: {int(mid): f"Mod {mid}" for mid in values},
    )
    monkeypatch.setattr(mods_ui, "_content_folder_for_mod", lambda *_args: tmp_path)
    monkeypatch.setattr(mods_ui, "query_ugc_inventory_checked", lambda _ids, **_kwargs: snapshot)
    cleared = []
    monkeypatch.setattr(mods_ui, "clear_mods_last_used", lambda mids: cleared.append(list(mids)))
    return cleared


def test_mod_manager_load_clears_stamp_of_mod_removed_outside_dzll(monkeypatch, tmp_path):
    metadata = {"10": dict(STAMPED), "20": dict(STAMPED)}
    cleared = _patch_inventory(monkeypatch, tmp_path, [20], metadata, _snapshot([20], subscribed=[20]))

    ModsManagerOverlay.__new__(ModsManagerOverlay)._load_installed_items(
        str(tmp_path), "", steam_state=SteamClientState.NATIVE,
    )

    assert cleared == [[10]]


def test_mod_manager_load_without_valid_inventory_clears_nothing(monkeypatch, tmp_path):
    metadata = {"10": dict(STAMPED), "20": dict(STAMPED)}
    cleared = _patch_inventory(
        monkeypatch, tmp_path, [20], metadata, _snapshot([20], subscribed=[20], valid=False),
    )

    ModsManagerOverlay.__new__(ModsManagerOverlay)._load_installed_items(
        str(tmp_path), "", steam_state=SteamClientState.NATIVE,
    )

    assert cleared == []


# --- batch unsubscribe ------------------------------------------------------

def _run_batch(monkeypatch, tmp_path, ids, results):
    overlay = ModsManagerOverlay.__new__(ModsManagerOverlay)
    overlay._batch_unsubscribe_running = False
    overlay._require_supported_native_steam = lambda: True
    overlay._set_mod_operation_status = lambda *_args, **_kwargs: None
    overlay._update_batch_unsubscribe_stop_button = lambda: None
    overlay._workshop_dir = lambda: str(tmp_path)
    overlay._suppress_start_steam_manage_prompt_for_current_operation = lambda: None
    overlay._set_steam_status_pill = lambda _status: None
    overlay._selected_mod_ids = set(ids)
    overlay._update_batch_action_buttons = lambda: None
    overlay._show_batch_steam_issue_interruption = lambda: None
    overlay._show_batch_steam_offline_interruption = lambda: None
    overlay.refresh = lambda **_kwargs: None
    overlay._remove_dzll_symlinks_after_unsubscribe = lambda _mid: True
    outcome = iter(results)
    overlay._attempt_batch_unsubscribe_one = lambda _mid, _roots: next(outcome)

    class ImmediateThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(mods_ui.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(mods_ui.GLib, "idle_add", lambda fn, *args: fn(*args))
    monkeypatch.setattr(mods_ui, "_candidate_workshop_roots", lambda **_kwargs: [tmp_path])
    cleared = []
    monkeypatch.setattr(mods_ui, "clear_mods_last_used", lambda mids: cleared.append(list(mids)))
    overlay._run_batch_unsubscribe(list(ids), 0)
    return cleared


def test_confirmed_unsubscribes_clear_last_used(monkeypatch, tmp_path):
    cleared = _run_batch(
        monkeypatch, tmp_path, [10, 20, 30, 40], ["removed", "unsubscribed", "timed_out", "steam_issue"],
    )
    assert cleared == [[10, 20]]


@pytest.mark.parametrize("result", ["timed_out", "failed", "steam_issue", "steam_closed_unconfirmed"])
def test_unconfirmed_unsubscribes_keep_last_used(monkeypatch, tmp_path, result):
    assert _run_batch(monkeypatch, tmp_path, [10], [result]) == []
