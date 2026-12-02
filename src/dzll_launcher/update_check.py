"""GitHub release checks for the update notice.

These functions do the network and settings work and run on worker threads.
The window applies their results on the GTK thread.

The newest release is chosen from the release list, pre-releases included
(every DZLL build so far is a beta, and ``releases/latest`` ignores
pre-releases).  A release is offered only when its version is strictly newer
than the running one: never an equal or older version, because running an
older DZLL against newer learning data can damage it.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable

from .config import APP_VERSION, GITHUB_RELEASES_API, RELEASES_URL

UPDATE_CHECK_INTERVAL_SECONDS = 86400

_VERSION_RE = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)(?:[-.]?(\d+))?)?$", re.IGNORECASE
)
# A final release ranks above any pre-release of the same version.
_STAGE_RANK = {"alpha": 0, "beta": 1, "rc": 2, None: 3}


def parse_version(tag: object) -> tuple[int, int, int, int, int] | None:
    """``vX.Y.Z[-alpha|-beta|-rc[N]]`` as a sortable tuple, else ``None``."""

    match = _VERSION_RE.fullmatch(str(tag or "").strip())
    if match is None:
        return None
    major, minor, patch, stage, number = match.groups()
    stage = stage.lower() if stage else None
    return (int(major), int(minor), int(patch), _STAGE_RANK[stage], int(number or 0))


def is_newer_release(tag: object, current: object = None) -> bool:
    """True only when ``tag`` is a strictly newer version than ``current``
    (the running ``APP_VERSION`` by default).  Unparseable versions never
    count as newer."""

    candidate = parse_version(tag)
    running = parse_version(APP_VERSION if current is None else current)
    return candidate is not None and running is not None and candidate > running


def _fetch_newest_release() -> tuple[str, str]:
    """Return ``(tag, url)`` of the newest published release, or ``("", "")``
    when there is none.  Raises on any network or format failure."""

    req = urllib.request.Request(GITHUB_RELEASES_API, headers={"User-Agent": "DZLL"})
    with urllib.request.urlopen(req, timeout=3.0) as r:
        raw = r.read().decode("utf-8", "replace")
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError("unexpected release list")
    best = None
    for item in data:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        tag = str(item.get("tag_name") or "").strip()
        version = parse_version(tag)
        if version is None:
            continue
        if best is None or version > best[0]:
            url = str(item.get("html_url") or RELEASES_URL).strip() or RELEASES_URL
            best = (version, tag, url)
    if best is None:
        return "", ""
    return best[1], best[2]


def _record_release(settings: dict, save_settings: Callable[[dict], None], *, now: int, tag: str, url: str) -> None:
    try:
        settings["last_update_check_ts"] = now
        settings["latest_release_tag"] = tag
        settings["latest_release_url"] = url
        save_settings(settings)
    except Exception:
        pass


def startup_update_info(settings: dict, *, save_settings: Callable[[dict], None]) -> dict | None:
    """Automatic startup check, run before the server database fetch.

    Returns the ``{"tag", "url"}`` update info to publish when the newest
    release is newer than this build, or ``None`` to leave the current value
    unchanged. A successful network check made more than a day after the
    last one is recorded in ``settings`` and saved.
    """
    if not bool(settings.get("auto_check_updates", True)):
        return None

    test_tag = os.environ.get("DZLL_TEST_UPDATE_TAG", "").strip()
    if test_tag:
        test_url = os.environ.get("DZLL_TEST_UPDATE_URL", "").strip() or RELEASES_URL
        return {"tag": test_tag, "url": test_url}

    forced = os.environ.get("DZLL_FORCE_LATEST_TAG", "").strip()
    if forced:
        return {"tag": forced, "url": RELEASES_URL}

    now = int(time.time())
    last = int(settings.get("last_update_check_ts", 0) or 0)

    if last and (now - last) < UPDATE_CHECK_INTERVAL_SECONDS:
        tag = str(settings.get("latest_release_tag") or "").strip()
        url = str(settings.get("latest_release_url") or RELEASES_URL).strip()
        if is_newer_release(tag):
            return {"tag": tag, "url": url}
        return None

    try:
        tag, url = _fetch_newest_release()
    except Exception:
        tag = ""
        url = ""

    _record_release(settings, save_settings, now=now, tag=tag, url=url)

    if is_newer_release(tag):
        return {"tag": tag, "url": url}
    return None


def manual_update_check(settings: dict, *, save_settings: Callable[[dict], None]) -> tuple[str, str, str]:
    """User-requested check from Settings.

    Returns ``(state, tag, url)``, where state is one of ``available``,
    ``latest`` or ``failed``.
    """
    test_tag = os.environ.get("DZLL_TEST_UPDATE_TAG", "").strip()
    if test_tag:
        test_url = os.environ.get("DZLL_TEST_UPDATE_URL", "").strip() or RELEASES_URL
        return "available", test_tag, test_url

    try:
        tag, url = _fetch_newest_release()
    except Exception:
        return "failed", "", ""

    _record_release(settings, save_settings, now=int(time.time()), tag=tag, url=url)

    if is_newer_release(tag):
        return "available", tag, url
    return "latest", "", ""
