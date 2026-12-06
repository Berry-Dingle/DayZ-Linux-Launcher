"""Server Companion alert playback and desktop notification mechanisms.

These functions only perform the side effect. The window decides whether an
alert is permitted and when it fires.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Callable

from gi.repository import Gio

from . import error_codes

# (setting value, menu label, online file, restart-warning file), in menu order.
SERVER_COMPANION_ALERT_SOUND_CHOICES = (
    ("female1", "Female Voice 1", "FemaleVoice1_Online.mp3", "FemaleVoice1_Restart.mp3"),
    ("female2", "Female Voice 2", "FemaleVoice2_Online.mp3", "FemaleVoice2_Restart.mp3"),
    ("female3", "Female Voice 3", "FemaleVoice3_Online.mp3", "FemaleVoice3_Restart.mp3"),
    ("male1", "Male Voice 1", "MaleVoice1_Online.mp3", "MaleVoice1_Restart.mp3"),
    ("male2", "Male Voice 2", "MaleVoice2_Online.mp3", "MaleVoice2_Restart.mp3"),
    ("male3", "Male Voice 3", "MaleVoice3_Online.mp3", "MaleVoice3_Restart.mp3"),
    ("beep1", "Beep Sound 1", "BeepSound1.mp3", "BeepSound1.mp3"),
    ("beep2", "Beep Sound 2", "BeepSound2.mp3", "BeepSound2.mp3"),
    ("beep3", "Beep Sound 3", "BeepSound3.mp3", "BeepSound3.mp3"),
)

DEFAULT_ALERT_SOUND = "female1"
DEFAULT_ALERT_VOLUME = 30

# Values saved by releases that offered only one female, male and beep sound.
LEGACY_ALERT_SOUND_ALIASES = {
    "female": "female1",
    "male": "male1",
    "beep": "beep1",
}

SERVER_COMPANION_ALERT_SOUNDS = {
    "online": {value: online for value, _label, online, _restart in SERVER_COMPANION_ALERT_SOUND_CHOICES},
    "restart_warning": {value: restart for value, _label, _online, restart in SERVER_COMPANION_ALERT_SOUND_CHOICES},
}


def normalize_alert_sound(value) -> str:
    """Return a valid alert sound value; legacy values map to their "1"."""
    value = str(value or "").strip()
    value = LEGACY_ALERT_SOUND_ALIASES.get(value, value)
    if value in SERVER_COMPANION_ALERT_SOUNDS["online"]:
        return value
    return DEFAULT_ALERT_SOUND


AUDIO_DIR = os.path.join(os.path.dirname(__file__), "audio")
NO_PLAYER_TEXT = error_codes.with_code_suffix(
    "Alert audio unavailable: install FFmpeg / ffplay", error_codes.E0650
)
ALERT_FILE_MISSING_TEXT = error_codes.with_code_suffix(
    "Alert audio file missing. Reinstall DZLL to restore it.", error_codes.E0651
)
BACK_ONLINE_NOTIFICATION_ID = "dzll-server-companion-back-online"


def play_alert_sound(
    event: str,
    *,
    volume,
    sound,
    debug: Callable[[str], None],
) -> tuple[bool, str | None]:
    """Launch the alert sound for ``event`` without waiting for it.

    Returns ``(ok, message)``. A zero volume counts as a successful silent
    alert. ``message`` explains a failure for the Companion panel.
    """
    try:
        volume = max(0, min(100, int(volume)))
    except Exception:
        volume = DEFAULT_ALERT_VOLUME
    if volume <= 0:
        debug(f"audio skipped: event={event!r} volume={volume}")
        return True, None
    sound = normalize_alert_sound(sound)
    event_sounds = SERVER_COMPANION_ALERT_SOUNDS.get(str(event or "online"), SERVER_COMPANION_ALERT_SOUNDS["online"])
    audio_name = event_sounds[sound]
    audio_path = os.path.join(AUDIO_DIR, audio_name)
    debug(
        f"audio selected: event={str(event or 'online')!r} sound={sound!r} "
        f"filename={audio_name!r} path={audio_path!r} exists={os.path.exists(audio_path)}"
    )
    if not os.path.exists(audio_path):
        audio_path = os.path.join(AUDIO_DIR, event_sounds[DEFAULT_ALERT_SOUND])
        debug(
            f"audio fallback selected: filename={event_sounds[DEFAULT_ALERT_SOUND]!r} "
            f"path={audio_path!r} exists={os.path.exists(audio_path)}"
        )
    if not os.path.exists(audio_path):
        debug("audio unavailable: selected/fallback file missing")
        error_codes.log_error(error_codes.E0651, f"{audio_name} and the fallback are missing")
        return False, ALERT_FILE_MISSING_TEXT
    player = shutil.which("ffplay")
    cmd = None
    if player:
        cmd = [player, "-nodisp", "-autoexit", "-loglevel", "quiet", "-af", f"volume={volume / 100:.2f}", audio_path]
    else:
        player = shutil.which("mpg123")
        if player:
            cmd = [player, "-g", str(volume), audio_path]
    if not cmd:
        debug("audio unavailable: no ffplay or mpg123 found")
        error_codes.log_error(error_codes.E0650, "neither ffplay nor mpg123 was found")
        return False, NO_PLAYER_TEXT
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        debug(f"audio process launched: player={cmd[0]!r} event={str(event or 'online')!r}")
        return True, None
    except Exception as exc:
        debug(f"audio process launch failed: {exc!r}")
        error_codes.log_error(error_codes.E0650, f"{cmd[0]} could not be started", exc=exc)
        return False, NO_PLAYER_TEXT


def send_back_online_notification(get_application: Callable[[], object], snapshot) -> None:
    """Send the "Server back online" desktop notification. Never raises."""
    try:
        app = get_application()
        if app is None:
            return
        notification = Gio.Notification.new("Server back online")
        name = str((snapshot or {}).get("name") or "").strip()
        if name:
            notification.set_body(name)
        app.send_notification(BACK_ONLINE_NOTIFICATION_ID, notification)
    except Exception:
        pass
