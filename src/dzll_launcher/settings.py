# settings.py
import json
import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from .atomic_json import atomic_write_json
from .config import CFG_DIR

SETTINGS_PATH = os.path.join(CFG_DIR, "settings.json")

logger = logging.getLogger(__name__)

DEFAULTS: Dict[str, Any] = {
    # General
    "show_server_companion": False,
    "show_background_download_buttons": False,
    "ingame_name": "",
    "high_ping_cutoff_ms": 250,
    "hide_below_max_players": 0,
    "hide_test_servers": True,
    "hide_news_ticker": False,
    "prioritise_trusted_servers": False,
    "hide_official_servers": False,
    "pin_favorite_servers": False,
    # Sidebar filter toggles (restored at startup)
    "filter_show_favourites": False,
    "filter_1pp_only": False,
    "filter_3pp_only": False,
    "filter_no_password": False,
    "filter_online_only": False,
    "filter_played_only": False,
    # Region Filters: ticked region IDs (server_regions.REGION_IDS); empty shows all
    "filter_regions": [],
    # Title bar counts
    "show_counts_in_title_bar": False,
    "show_counts_servers_loaded": True,
    "show_counts_global_players": True,

    # Server Companion
    "server_companion_restart_alert_enabled": False,
    "server_companion_alert_sound": "female1",
    "server_companion_alert_volume": 30,  # server_companion_audio.DEFAULT_ALERT_VOLUME

    # Updates
    "auto_check_updates": True,
    "last_update_check_ts": 0,
    "latest_release_tag": "",
    "latest_release_url": "",
    "update_remind_after_ts": 0,
    "skipped_release_tag": "",

    # Launch
    "steam_install_type": "auto",  # legacy: auto | native
    "skip_dayz_launcher": True,
    "close_dzll_on_launch": False,
    "start_steam_on_join": False,
    "no_splash": True,
    "windowed_mode": False,
    "additional_launch_params": "",
    "warn_on_blocked_join": True,
    "minimize_dayz_launcher": False,
    "force_fullscreen": True,

    # Mods
    "enable_steamcmd_mod_handling": True,
    "auto_install_update_mods": True,
    "auto_install_missing_mods": True,
    "workshop_dir": "",
    "workshop_dir_user_set": False,
    "additional_mod_ids": "",
    "restart_steam_after_local_cleanup": False,

    # Discord
    "discord_rich_presence": True,
    "discord_privacy_mode": False,
    "discord_detail_level": "ingame",  # menus | ingame | server

    # Discord invite (used by Settings > About)
    "discord_invite_url": "https://discord.gg/CNJ9xDTgAM",

    # Website (used by Settings > About)
    "website_url": "https://dzllauncher.uk",
}

_INT_RANGES = {
    "server_companion_alert_volume": (0, 100),
}


def _validated_persisted_value(key: str, value: Any) -> Any:
    """Return a known setting value, or its default when its JSON type is invalid."""

    default = DEFAULTS[key]
    if type(default) is bool:
        return value if type(value) is bool else default
    if type(default) is int:
        if type(value) is not int:
            return default
        bounds = _INT_RANGES.get(key)
        if bounds is not None and not bounds[0] <= value <= bounds[1]:
            return default
        return value
    if type(default) is str:
        return value if type(value) is str else default
    return value if isinstance(value, type(default)) else default

@dataclass(frozen=True)
class SettingsLoadProblem:
    """Why the settings file was not used. ``kept_path`` is the moved copy."""

    kind: str  # "damaged" (not valid settings JSON) or "unreadable" (I/O error)
    kept_path: Optional[str] = None


_load_problem: Optional[SettingsLoadProblem] = None
_save_failure_lock = threading.Lock()
_save_failure_reported = False
_save_failure_handler: Optional[Callable[[], None]] = None


def take_load_problem() -> Optional[SettingsLoadProblem]:
    """The problem found by the last load_settings(), reported once."""
    global _load_problem
    problem, _load_problem = _load_problem, None
    return problem


def set_save_failure_handler(handler: Optional[Callable[[], None]]) -> None:
    """Called once per session, from any thread, when a settings save fails."""
    global _save_failure_handler
    _save_failure_handler = handler


def clear_save_failure_handler(handler: Callable[[], None]) -> None:
    """Remove ``handler`` if it is still the registered one."""
    global _save_failure_handler
    if _save_failure_handler is handler:
        _save_failure_handler = None


def _keep_damaged_copy(path: str) -> Optional[str]:
    """Move a damaged settings file aside so the next save cannot overwrite it."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for index in range(100):
        suffix = f".{index}" if index else ""
        kept = f"{path}.broken-{stamp}{suffix}"
        if os.path.exists(kept):
            continue
        try:
            os.replace(path, kept)
        except OSError:
            return None
        return kept
    return None


def _read_json(path: str) -> Dict[str, Any]:
    global _load_problem
    try:
        if not os.path.exists(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (ValueError, UnicodeDecodeError) as exc:
        d = exc
    except OSError as exc:
        from . import error_codes

        error_codes.log_error(error_codes.E0102, "settings file could not be opened", exc=exc)
        _load_problem = SettingsLoadProblem("unreadable")
        return {}
    if isinstance(d, dict):
        return d
    from . import error_codes

    kept = _keep_damaged_copy(path)
    error_codes.log_error(
        error_codes.E0102,
        f"settings file is not valid settings JSON ({type(d).__name__}); "
        + (f"kept as {os.path.basename(kept)}" if kept else "it could not be moved aside"),
    )
    _load_problem = SettingsLoadProblem("damaged", kept)
    return {}

def _write_json(path: str, data: Dict[str, Any]) -> None:
    atomic_write_json(path, data, indent=2, sort_keys=True)

def load_settings() -> Dict[str, Any]:
    raw = _read_json(SETTINGS_PATH)
    out = dict(DEFAULTS)
    for k, v in raw.items():
        if k in DEFAULTS:
            out[k] = _validated_persisted_value(k, v)
    if (
        "auto_install_update_mods" in raw
        and "auto_install_missing_mods" not in raw
    ):
        legacy = out["auto_install_update_mods"]
        out["auto_install_missing_mods"] = legacy
    if out.get("steam_install_type") not in ("auto", "native"):
        out["steam_install_type"] = "auto"
    if bool(out.get("skip_dayz_launcher", True)) and bool(out.get("minimize_dayz_launcher", False)):
        out["minimize_dayz_launcher"] = False
    # The perspective filters are mutually exclusive in the sidebar.
    if out["filter_1pp_only"] and out["filter_3pp_only"]:
        out["filter_3pp_only"] = False
    return out

def save_settings(settings: Dict[str, Any]) -> None:
    clean = dict(DEFAULTS)
    for k, v in (settings or {}).items():
        if k in DEFAULTS:
            clean[k] = v
    if clean.get("steam_install_type") not in ("auto", "native"):
        clean["steam_install_type"] = "auto"
    try:
        _write_json(SETTINGS_PATH, clean)
    except Exception as exc:
        _report_save_failure(exc)
        raise


def _report_save_failure(exc: BaseException) -> None:
    global _save_failure_reported
    with _save_failure_lock:
        first = not _save_failure_reported
        _save_failure_reported = True
    if not first:
        logger.debug("settings save failed again: %s", exc)
        return
    from . import error_codes

    error_codes.log_error(error_codes.E0103, "settings.json could not be written", exc=exc)
    handler = _save_failure_handler
    if handler is not None:
        try:
            handler()
        except Exception:
            logger.exception("settings save failure handler failed")

def reset_settings() -> Dict[str, Any]:
    s = dict(DEFAULTS)
    save_settings(s)
    return s

def autodetect_workshop_dir() -> str:
    candidates = [
        os.path.expanduser("~/.local/share/Steam/steamapps/workshop"),
        os.path.expanduser("~/.steam/steam/steamapps/workshop"),
    ]
    for p in candidates:
        try:
            if os.path.exists(p) and os.path.isdir(p):
                return p
        except Exception:
            continue
    return ""
