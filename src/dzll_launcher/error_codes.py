"""DZLL error codes: one registry for every code shown to users.

Each code identifies one user-meaningful failure. Codes are only shown and
logged; they never decide behaviour, and they are never written into saved
data. ``docs/ERROR_CODES.md`` explains each code for users and support, and
``tests/test_error_codes_catalogue.py`` keeps the two in step.

Rules:
- Never reuse or renumber a code. A retired code stays listed as retired.
- Add a code to the end of a message (``with_code`` / ``with_code_suffix``),
  never to the front: some message text is matched by prefix.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

PREFIX = "DZLL-E"


@dataclass(frozen=True)
class ErrorCode:
    code: str
    title: str


def _code(number: str, title: str) -> str:
    code = f"{PREFIX}{number}"
    if code in CODES:
        raise ValueError(f"duplicate error code {code}")
    CODES[code] = ErrorCode(code, title)
    return code


CODES: dict[str, ErrorCode] = {}

# E01xx: startup and configuration
E0101 = _code("0101", "DZLL could not start")
E0102 = _code("0102", "Settings file could not be read")
E0103 = _code("0103", "Settings could not be saved")

# E03xx: mod downloads for Join (download watchdog)
E0201 = _code("0201", "Steam is not running")
E0202 = _code("0202", "Native Steam not found")
E0203 = _code("0203", "Flatpak Steam is running")
E0204 = _code("0204", "Steam could not be started")
E0205 = _code("0205", "Steam did not become ready")
E0206 = _code("0206", "Steam could not be checked")
E0207 = _code("0207", "No mod to check Steam with")
E0208 = _code("0208", "Steam helper failed")
E0209 = _code("0209", "Steam library not compatible")
E0301 = _code("0301", "Steam did not report every required mod")
E0302 = _code("0302", "Required mods not installed")
E0303 = _code("0303", "Not enough disk space for mods")
E0304 = _code("0304", "Mod download failed")
E0305 = _code("0305", "Mod updates did not finish")
E0306 = _code("0306", "Mods missing after download")
E0307 = _code("0307", "Mod links could not be created")
E0308 = _code("0308", "Mod files not usable")
E0310 = _code("0310", "Steam preparation blocked")
E0311 = _code("0311", "Steam helper could not be tracked")
E0320 = _code("0320", "Mod download stalled")
E0321 = _code("0321", "Mod download took too long")
E0322 = _code("0322", "Steam did not start the mod download")

# E04xx: server list, Direct Connect and saved servers
E0312 = _code("0312", "Steam start permission timed out")
E0313 = _code("0313", "Steam start permission failed")
E0350 = _code("0350", "Mod list could not be loaded")
E0351 = _code("0351", "Could not check mods with Steam")
E0352 = _code("0352", "Steam closed during unsubscribe")
E0353 = _code("0353", "Workshop page could not be opened")
E0360 = _code("0360", "Repair needs native Steam")
E0361 = _code("0361", "Repair could not unsubscribe the mod")
E0362 = _code("0362", "Repair timed out removing the mod")
E0363 = _code("0363", "Repair could not resubscribe the mod")
E0364 = _code("0364", "Repair could not reinstall the mod")
E0365 = _code("0365", "Repair could not confirm the mod")
E0366 = _code("0366", "Repaired mod folder missing")
E0367 = _code("0367", "Repair failed unexpectedly")
E0370 = _code("0370", "Steam state could not be confirmed for cleanup")
E0371 = _code("0371", "Cleanup check out of date")
E0372 = _code("0372", "Steam could not be closed for cleanup")
E0373 = _code("0373", "Local mod files could not be deleted")
E0374 = _code("0374", "Steam could not be restarted after cleanup")
E0375 = _code("0375", "Mod shortcuts could not be removed")
E0380 = _code("0380", "Steam switch could not check Steam")
E0381 = _code("0381", "Flatpak Steam did not close")
E0382 = _code("0382", "Steam could not be reset for the switch")
E0383 = _code("0383", "Steam started again during the switch")
E0384 = _code("0384", "Flatpak Steam opened instead of native Steam")
E0385 = _code("0385", "Native Steam could not be started for the switch")
E0386 = _code("0386", "Native Steam not ready after the switch")
E0387 = _code("0387", "Steam switch failed unexpectedly")
E0401 = _code("0401", "Server list unavailable")
E0403 = _code("0403", "Server list could not be updated")
E0404 = _code("0404", "Server list could not be shown")
E0410 = _code("0410", "Direct Connect could not reach Steam")
E0411 = _code("0411", "Server not responding")
E0412 = _code("0412", "Steam lists a different server")
E0413 = _code("0413", "Server mod list unavailable")
E0414 = _code("0414", "Server uses mods that are not on the Workshop")
E0415 = _code("0415", "Server sent an incomplete mod list")
E0416 = _code("0416", "Server did not send its mod list")
E0417 = _code("0417", "Saved server list could not be read")

# E05xx: game launch
E0501 = _code("0501", "Steam did not accept the launch")
E0502 = _code("0502", "Launch command could not be built")
E0503 = _code("0503", "DZLL could not watch for DayZ")
E0504 = _code("0504", "DayZ did not start")

# E06xx: Server Companion
E0601 = _code("0601", "Companion learning not saved (retrying)")
E0602 = _code("0602", "Companion learning not saved")
E0603 = _code("0603", "Companion learning unavailable")
E0608 = _code("0608", "Companion learning file recovered")
E0609 = _code("0609", "Learning blocked for this server")
E0620 = _code("0620", "Learning export failed")
E0621 = _code("0621", "Export destination is not a local file")
E0631 = _code("0631", "Selected learning file failed validation")
E0632 = _code("0632", "Learning import could not be staged")
E0633 = _code("0633", "Learning import could not be confirmed")
E0634 = _code("0634", "Learning import action failed")
E0635 = _code("0635", "Pending learning import could not be cancelled")
E0636 = _code("0636", "Pending learning import not applied")
E0637 = _code("0637", "Learning import rolled back")
E0638 = _code("0638", "Learning import rollback failed")
E0640 = _code("0640", "Learning deletion could not be staged")
E0641 = _code("0641", "Learning deletion not completed")
E0642 = _code("0642", "Learning deletion and import both pending")
E0650 = _code("0650", "No alert sound player")
E0651 = _code("0651", "Alert sound file missing")

# E07xx: updates
E0701 = _code("0701", "Update check failed")
E0702 = _code("0702", "No update package for this system")
E0703 = _code("0703", "Release is incomplete or unreadable")
E0704 = _code("0704", "Update download failed")
E0705 = _code("0705", "Update could not be saved")
E0706 = _code("0706", "Release signature could not be checked")
E0707 = _code("0707", "Release signature not valid")
E0708 = _code("0708", "Downloaded update failed its checks")
E0709 = _code("0709", "Unexpected update download error")
E0710 = _code("0710", "Update changed before install")
E0711 = _code("0711", "System could not approve the update install")
E0712 = _code("0712", "Package manager reported an error")

E0901 = _code("0901", "Unexpected error while preparing mods")


def code_line(code: str) -> str:
    return f"Error code: {code}"


def with_code(text: str, code: str) -> str:
    """``text`` with the code on its own last line (dialogs and cards)."""
    text = str(text or "").rstrip()
    return f"{text}\n\n{code_line(code)}" if text else code_line(code)


def ensure_code_suffix(text: str, code: str) -> str:
    """Append ``code`` unless the text already ends with a DZLL code."""
    if re.search(r"\(DZLL-E\d{4}\)\s*$", str(text or "")):
        return str(text)
    return with_code_suffix(text, code)


def trailing_code(text: str) -> str:
    """The ``DZLL-E…`` code a text ends with, or ""."""
    match = re.search(r"\((DZLL-E\d{4})\)\s*$", str(text or ""))
    return match.group(1) if match else ""


def code_on_own_line(text: str) -> str:
    """Move a trailing ``(DZLL-E…)`` onto its own line, so wrapping never splits it.

    For wide-text displays like the Join popup; one-line status text keeps
    the code at the end.
    """
    return re.sub(r"[ \t]+(\(DZLL-E\d{4}\))\s*$", r"\n\1", str(text or ""))


def with_code_suffix(text: str, code: str) -> str:
    """``text`` with ``(code)`` at the end (one-line status text)."""
    text = str(text or "").rstrip()
    return f"{text} ({code})" if text else f"({code})"


def log_error(code: str, detail: str = "", *, exc: BaseException | None = None) -> None:
    """Log ``[code] title: detail`` with the exception traceback when given."""
    try:
        entry = CODES.get(code)
        title = entry.title if entry is not None else "Unknown error"
        message = f"[{code}] {title}"
        if detail:
            message += f": {detail}"
        if exc is not None:
            logger.error(message, exc_info=(type(exc), exc, exc.__traceback__))
        else:
            logger.error(message)
    except Exception:
        pass
