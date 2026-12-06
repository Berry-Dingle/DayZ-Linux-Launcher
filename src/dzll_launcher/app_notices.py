"""DZLL-wide notices shown on the startup notice card (not Server Companion)."""

from __future__ import annotations

import os

from . import app_log, error_codes
from .companion_restart_phase2_runtime import RuntimeNotice

APP_ERROR_KIND = "app_error"


def settings_load_notice(problem) -> RuntimeNotice:
    """E0102: settings.json was damaged or unreadable, so defaults are in use."""
    kept = str(getattr(problem, "kept_path", "") or "")
    if kept:
        body = (
            "DZLL could not read your settings file, so it started with the default "
            f"settings. Your old file was kept as {os.path.basename(kept)}, next to the "
            "new one. Check your settings before you join a server."
        )
    elif getattr(problem, "kind", "") == "damaged":
        body = (
            "DZLL could not read your settings file, so it started with the default "
            "settings. The old file could not be kept, and will be replaced the next "
            "time a setting changes. Check your settings before you join a server."
        )
    else:
        body = (
            "DZLL could not open your settings file, so it started with the default "
            "settings. Check that ~/.config/dzll can be read, then restart DZLL."
        )
    return RuntimeNotice(
        kind=APP_ERROR_KIND,
        title="Settings Could Not Be Read",
        body=body,
        backup_path=app_log.redact_paths(kept) if kept else None,
        code=error_codes.E0102,
        detail=f"settings load problem: {getattr(problem, 'kind', '')}",
    )


def settings_save_notice() -> RuntimeNotice:
    """E0103: a settings save failed; shown once per session."""
    return RuntimeNotice(
        kind=APP_ERROR_KIND,
        title="Settings Not Saved",
        body=(
            "DZLL could not save your settings, so changes you make now will be lost "
            "when DZLL closes. Check that ~/.config/dzll is writable and the disk has "
            "free space."
        ),
        code=error_codes.E0103,
        detail="settings save failed",
    )


def server_list_update_notice() -> RuntimeNotice:
    """E0403: the manual server database update failed."""
    return RuntimeNotice(
        kind=APP_ERROR_KIND,
        title="Server List Not Updated",
        body=(
            "DZLL could not update the server list. It is still showing the previous "
            "list. Check your internet connection, then try again."
        ),
        code=error_codes.E0403,
        detail="manual server database update failed",
    )
