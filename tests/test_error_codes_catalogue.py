"""Keep error_codes.py, docs/ERROR_CODES.md and the call sites in step."""

import logging
import re
from pathlib import Path

import pytest

from dzll_launcher import error_codes

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ERROR_CODES.md"
SRC = ROOT / "src" / "dzll_launcher"

# Append-only record of every code ever issued. A new code must be added here
# deliberately; an existing code must never change meaning or disappear
# (retire it in place instead).
ISSUED = {
    "DZLL-E0101": "DZLL could not start",
    "DZLL-E0102": "Settings file could not be read",
    "DZLL-E0103": "Settings could not be saved",
    "DZLL-E0201": "Steam is not running",
    "DZLL-E0202": "Native Steam not found",
    "DZLL-E0203": "Flatpak Steam is running",
    "DZLL-E0204": "Steam could not be started",
    "DZLL-E0205": "Steam did not become ready",
    "DZLL-E0206": "Steam could not be checked",
    "DZLL-E0207": "No mod to check Steam with",
    "DZLL-E0208": "Steam helper failed",
    "DZLL-E0209": "Steam library not compatible",
    "DZLL-E0301": "Steam did not report every required mod",
    "DZLL-E0302": "Required mods not installed",
    "DZLL-E0303": "Not enough disk space for mods",
    "DZLL-E0304": "Mod download failed",
    "DZLL-E0305": "Mod updates did not finish",
    "DZLL-E0306": "Mods missing after download",
    "DZLL-E0307": "Mod links could not be created",
    "DZLL-E0308": "Mod files not usable",
    "DZLL-E0310": "Steam preparation blocked",
    "DZLL-E0311": "Steam helper could not be tracked",
    "DZLL-E0312": "Steam start permission timed out",
    "DZLL-E0313": "Steam start permission failed",
    "DZLL-E0320": "Mod download stalled",
    "DZLL-E0321": "Mod download took too long",
    "DZLL-E0322": "Steam did not start the mod download",
    "DZLL-E0350": "Mod list could not be loaded",
    "DZLL-E0351": "Could not check mods with Steam",
    "DZLL-E0352": "Steam closed during unsubscribe",
    "DZLL-E0353": "Workshop page could not be opened",
    "DZLL-E0360": "Repair needs native Steam",
    "DZLL-E0361": "Repair could not unsubscribe the mod",
    "DZLL-E0362": "Repair timed out removing the mod",
    "DZLL-E0363": "Repair could not resubscribe the mod",
    "DZLL-E0364": "Repair could not reinstall the mod",
    "DZLL-E0365": "Repair could not confirm the mod",
    "DZLL-E0366": "Repaired mod folder missing",
    "DZLL-E0367": "Repair failed unexpectedly",
    "DZLL-E0370": "Steam state could not be confirmed for cleanup",
    "DZLL-E0371": "Cleanup check out of date",
    "DZLL-E0372": "Steam could not be closed for cleanup",
    "DZLL-E0373": "Local mod files could not be deleted",
    "DZLL-E0374": "Steam could not be restarted after cleanup",
    "DZLL-E0375": "Mod shortcuts could not be removed",
    "DZLL-E0380": "Steam switch could not check Steam",
    "DZLL-E0381": "Flatpak Steam did not close",
    "DZLL-E0382": "Steam could not be reset for the switch",
    "DZLL-E0383": "Steam started again during the switch",
    "DZLL-E0384": "Flatpak Steam opened instead of native Steam",
    "DZLL-E0385": "Native Steam could not be started for the switch",
    "DZLL-E0386": "Native Steam not ready after the switch",
    "DZLL-E0387": "Steam switch failed unexpectedly",
    "DZLL-E0401": "Server list unavailable",
    "DZLL-E0403": "Server list could not be updated",
    "DZLL-E0404": "Server list could not be shown",
    "DZLL-E0410": "Direct Connect could not reach Steam",
    "DZLL-E0411": "Server not responding",
    "DZLL-E0412": "Steam lists a different server",
    "DZLL-E0413": "Server mod list unavailable",
    "DZLL-E0414": "Server uses mods that are not on the Workshop",
    "DZLL-E0415": "Server sent an incomplete mod list",
    "DZLL-E0416": "Server did not send its mod list",
    "DZLL-E0417": "Saved server list could not be read",
    "DZLL-E0501": "Steam did not accept the launch",
    "DZLL-E0502": "Launch command could not be built",
    "DZLL-E0503": "DZLL could not watch for DayZ",
    "DZLL-E0504": "DayZ did not start",
    "DZLL-E0601": "Companion learning not saved (retrying)",
    "DZLL-E0602": "Companion learning not saved",
    "DZLL-E0603": "Companion learning unavailable",
    "DZLL-E0608": "Companion learning file recovered",
    "DZLL-E0609": "Learning blocked for this server",
    "DZLL-E0620": "Learning export failed",
    "DZLL-E0621": "Export destination is not a local file",
    "DZLL-E0631": "Selected learning file failed validation",
    "DZLL-E0632": "Learning import could not be staged",
    "DZLL-E0633": "Learning import could not be confirmed",
    "DZLL-E0634": "Learning import action failed",
    "DZLL-E0635": "Pending learning import could not be cancelled",
    "DZLL-E0636": "Pending learning import not applied",
    "DZLL-E0637": "Learning import rolled back",
    "DZLL-E0638": "Learning import rollback failed",
    "DZLL-E0640": "Learning deletion could not be staged",
    "DZLL-E0641": "Learning deletion not completed",
    "DZLL-E0642": "Learning deletion and import both pending",
    "DZLL-E0650": "No alert sound player",
    "DZLL-E0651": "Alert sound file missing",
    "DZLL-E0701": "Update check failed",
    "DZLL-E0702": "No update package for this system",
    "DZLL-E0703": "Release is incomplete or unreadable",
    "DZLL-E0704": "Update download failed",
    "DZLL-E0705": "Update could not be saved",
    "DZLL-E0706": "Release signature could not be checked",
    "DZLL-E0707": "Release signature not valid",
    "DZLL-E0708": "Downloaded update failed its checks",
    "DZLL-E0709": "Unexpected update download error",
    "DZLL-E0710": "Update changed before install",
    "DZLL-E0711": "System could not approve the update install",
    "DZLL-E0712": "Package manager reported an error",
    "DZLL-E0901": "Unexpected error while preparing mods",
}


def _doc_entries():
    return dict(re.findall(r"^### (DZLL-E\d{4}): (.+)$", DOC.read_text(encoding="utf-8"), re.M))


def test_codes_are_well_formed_and_match_their_constants():
    for code, entry in error_codes.CODES.items():
        assert re.fullmatch(r"DZLL-E0[1-9]\d{2}", code)
        assert entry.code == code
        assert entry.title and not entry.title.endswith(".")
        assert getattr(error_codes, "E" + code[-4:]) == code


def test_issued_codes_are_append_only():
    registry = {code: entry.title for code, entry in error_codes.CODES.items()}
    assert registry == ISSUED


def test_catalogue_document_matches_registry():
    entries = _doc_entries()
    registry = {code: entry.title for code, entry in error_codes.CODES.items()}
    assert entries == registry
    text = DOC.read_text(encoding="utf-8")
    for code in registry:
        section = text.split(f"### {code}:", 1)[1].split("\n### ", 1)[0]
        for label in ("**Means:**", "**Try:**", "**Source:**"):
            assert label in section, f"{code} has no {label}"


def test_every_code_is_used_in_the_source():
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in SRC.rglob("*.py")
        if path.name != "error_codes.py"
    )
    for code in error_codes.CODES:
        constant = "E" + code[-4:]
        assert re.search(rf"error_codes\.{constant}\b", source), f"{code} is never used"


def test_duplicate_code_is_refused():
    with pytest.raises(ValueError):
        error_codes._code("0101", "Duplicate")


def test_code_formatting():
    assert error_codes.with_code("Something failed.", error_codes.E0401) == (
        "Something failed.\n\nError code: DZLL-E0401"
    )
    assert error_codes.with_code_suffix("Something failed.", error_codes.E0401) == (
        "Something failed. (DZLL-E0401)"
    )


def test_log_error_names_code_title_and_detail(caplog):
    with caplog.at_level(logging.ERROR, logger="dzll_launcher.error_codes"):
        error_codes.log_error(error_codes.E0704, "HTTP 500")
        try:
            raise OSError("boom")
        except OSError as exc:
            error_codes.log_error(error_codes.E0705, exc=exc)
    messages = [record.getMessage() for record in caplog.records]
    assert "[DZLL-E0704] Update download failed: HTTP 500" in messages
    assert "[DZLL-E0705] Update could not be saved" in messages
    assert caplog.records[-1].exc_info is not None
