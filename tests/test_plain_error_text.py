"""User-facing error text stays plain; technical detail goes to the log."""
import pytest

from dzll_launcher import error_codes
from dzll_launcher.companion_learning_deletion import StartupDeletionResult
from dzll_launcher.companion_learning_transfer import StartupImportResult

RAW = "Traceback-ish detail: [Errno 5] Input/output error: '/x/y.json'"


@pytest.mark.parametrize("status", ["pending_invalid", "apply_failed", "rolled_back", "rollback_failed"])
def test_import_notice_body_has_no_raw_error(status):
    result = StartupImportResult(status, error=RAW)
    assert result.notice_body and RAW not in result.notice_body


@pytest.mark.parametrize("status", ["pending_invalid", "failed"])
def test_deletion_notice_body_has_no_raw_error(status):
    result = StartupDeletionResult(status, error=RAW)
    assert result.notice_body and RAW not in result.notice_body


def test_trailing_code():
    assert error_codes.trailing_code("Steam is busy. (DZLL-E0205)") == "DZLL-E0205"
    assert error_codes.trailing_code("Steam is busy.") == ""
    assert error_codes.trailing_code("Error code: DZLL-E0205") == ""


def test_shortcut_fragment_is_coded():
    from dzll_launcher import mods_ui

    assert mods_ui.SHORTCUT_CLEANUP_FAILED_TEXT == "Shortcut cleanup failed (DZLL-E0375)"


def test_readiness_wait_failures_are_coded(monkeypatch):
    from dzll_launcher import mod_manager_recovery as mr

    class Cancel:
        def is_set(self):
            return False

        def wait(self, _s):
            return False

    flatpak = type("R", (), {"flatpak_process_running": True})()
    monkeypatch.setattr(mr, "resolve_steam_runtime_state", lambda: flatpak)
    monkeypatch.setattr(mr, "native_steam_ready_for_mod_manager", lambda _r: False)
    ok, message = mr.wait_for_native_mod_manager_ready(Cancel())
    assert not ok and error_codes.trailing_code(message) == error_codes.E0384
