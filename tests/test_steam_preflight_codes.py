"""Every Steam preflight failure the user can see carries an error code."""

import ast
import logging
from pathlib import Path

from dzll_launcher import error_codes, steam_ugc_backend

BACKEND = Path(steam_ugc_backend.__file__)


def _preflight_failure_calls():
    tree = ast.parse(BACKEND.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_ugc_preflight_event"):
            keywords = {k.arg: k.value for k in node.keywords}
            error = keywords.get("error")
            if isinstance(error, ast.Constant) and error.value is True:
                yield node, keywords


def test_every_non_cancel_preflight_failure_has_a_code():
    seen = set()
    for node, keywords in _preflight_failure_calls():
        reason = keywords["reason"].value
        if reason == "cancelled":
            assert "code" not in keywords, f"line {node.lineno}: a cancel is not an error"
            continue
        assert "code" in keywords, f"line {node.lineno}: reason {reason!r} has no code"
        seen.add(reason)
    assert seen == {
        "steam_native_unavailable", "flatpak_steam_running", "steam_process_check_failed",
        "native_steam_not_running", "native_steam_not_found", "native_steam_start_failed",
        "no_probe_item", "steam_not_ready",
    }


def test_coded_event_shows_the_code_and_logs_the_detail(caplog):
    events = []
    with caplog.at_level(logging.ERROR, logger="dzll_launcher.error_codes"):
        steam_ugc_backend._ugc_preflight_event(
            events.append, steam_ugc_backend.STEAM_START_FAILED_TEXT, ok=False,
            reason="native_steam_start_failed", error=True, code=error_codes.E0204,
            log_detail="PermissionError(13, 'Permission denied')",
        )
    assert events[-1]["message"] == (
        "DZLL could not start Steam. Open Steam yourself, then try again. (DZLL-E0204)"
    )
    assert events[-1]["code"] == error_codes.E0204
    assert "Permission denied" in caplog.records[-1].getMessage()
    assert "Permission denied" not in events[-1]["message"]
