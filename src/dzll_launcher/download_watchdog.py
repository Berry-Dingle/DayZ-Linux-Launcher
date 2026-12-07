"""Steam-aware watchdog for one Workshop ``subscribe-download`` command.

Replaces the fixed 1-hour deadline on the whole mod download with
progress-based limits that wait while Steam is visibly busy.

- WAITING_FOR_STEAM: our items haven't started and the content log shows
  Steam working on something else. No timer while that work continues.
- NOT_STARTED / STARTING: our items haven't started and Steam looks idle.
  ``not_started_s`` without activity -> ``steam_not_started``.
- DOWNLOADING: progress on our items. ``stall_s`` without progress ->
  ``stalled``; a cap sized to the download -> ``cap_reached``.

Pure logic: no GTK, no Steam calls. The clock and the Steam activity
reader are injected, so every rule is unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable

from . import error_codes
from .steam_content_log import JobPhase, SteamActivity

NOT_STARTED_TIMEOUT_S = 600
STALL_TIMEOUT_S = 900
CAP_MIN_S = 1800
CAP_FACTOR = 2.0
CAP_RATE_FLOOR_BPS = 250_000  # 2 Mbit/s
CAP_RATE_SAMPLE_S = 120
HELPER_BACKSTOP_S = 12 * 3600
CONTENT_LOG_POLL_S = 2.0
CONTENT_LOG_ACTIVE_WINDOW_S = 120


class WatchdogPhase(str, Enum):
    STARTING = "starting"
    WAITING_FOR_STEAM = "waiting_for_steam"
    NOT_STARTED = "not_started"
    DOWNLOADING = "downloading"


class TimeoutReason(str, Enum):
    STALLED = "stalled"
    STEAM_NOT_STARTED = "steam_not_started"
    CAP_REACHED = "cap_reached"


class VerdictKind(str, Enum):
    CONTINUE = "continue"
    PHASE_CHANGED = "phase_changed"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class WatchdogVerdict:
    kind: VerdictKind
    phase: WatchdogPhase
    activity: SteamActivity | None = None
    reason: TimeoutReason | None = None
    busy_app_name: str | None = None
    known_total_bytes: int = 0
    rate_bps: float | None = None


@dataclass
class _ItemState:
    download_bytes: int = 0
    size_on_disk: int = 0
    state: int = 0
    downloading: bool = False
    download_pending: bool = False
    installed: bool = False
    ready: bool = False
    total_bytes: int = 0


def _int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


class DownloadWatchdog:
    def __init__(
        self,
        item_ids: Iterable[int],
        *,
        clock: Callable[[], float],
        read_steam_activity: Callable[[], SteamActivity | None] | None = None,
        not_started_s: float = NOT_STARTED_TIMEOUT_S,
        stall_s: float = STALL_TIMEOUT_S,
        cap_min_s: float = CAP_MIN_S,
        cap_factor: float = CAP_FACTOR,
        cap_rate_floor_bps: float = CAP_RATE_FLOOR_BPS,
        cap_rate_sample_s: float = CAP_RATE_SAMPLE_S,
        poll_s: float = CONTENT_LOG_POLL_S,
        active_window_s: float = CONTENT_LOG_ACTIVE_WINDOW_S,
    ) -> None:
        self._ids = {int(i) for i in item_ids}
        self._clock = clock
        self._read_activity = read_steam_activity
        self._not_started_s = float(not_started_s)
        self._stall_s = float(stall_s)
        self._cap_min_s = float(cap_min_s)
        self._cap_factor = float(cap_factor)
        self._rate_floor = float(cap_rate_floor_bps)
        self._rate_sample_s = float(cap_rate_sample_s)
        self._poll_s = float(poll_s)
        self._active_window_s = float(active_window_s)

        now = clock()
        self._items: dict[int, _ItemState] = {}
        self._phase = WatchdogPhase.STARTING
        self._last_progress_at = now
        self._downloading_started_at: float | None = None
        self._bytes_progressed = 0
        self._bytes_at_start = 0
        self._rate_bps: float | None = None
        self._cap_deadline: float | None = None
        self._cap_total_bytes = 0
        self._activity: SteamActivity | None = None
        self._activity_seen_at: float | None = None
        self._next_poll_at = now
        self._busy_app_name: str | None = None
        self._reported: tuple | None = None
        self._timeout: WatchdogVerdict | None = None

    # -- inputs -------------------------------------------------------------

    def on_item_event(self, event: dict) -> None:
        if not isinstance(event, dict) or event.get("type") != "item":
            return
        try:
            item_id = int(event.get("id"))
        except (TypeError, ValueError):
            return
        if item_id not in self._ids or self._timeout is not None:
            return
        new = _ItemState(
            download_bytes=_int(event.get("download_bytes")),
            size_on_disk=_int(event.get("size_on_disk")),
            state=_int(event.get("state")),
            downloading=bool(event.get("downloading")),
            download_pending=bool(event.get("download_pending")),
            installed=bool(event.get("installed")),
            ready=bool(event.get("ready")),
            total_bytes=_int(event.get("total_bytes")),
        )
        old = self._items.get(item_id)
        self._items[item_id] = new
        if old is not None:
            new.total_bytes = max(new.total_bytes, old.total_bytes)
        progressed = self._is_progress(old, new)
        if old is not None:
            gained = new.download_bytes - old.download_bytes
            if gained > 0:
                self._bytes_progressed += gained
            elif new.ready and not old.ready and new.total_bytes > old.download_bytes:
                # Steam may clear the byte counters on completion; credit
                # the remainder once.
                self._bytes_progressed += new.total_bytes - old.download_bytes
        if progressed:
            self._on_progress()
        self._update_cap()

    @staticmethod
    def _is_progress(old: _ItemState | None, new: _ItemState) -> bool:
        if old is None:
            # The first event is the baseline. Only an item already being
            # downloaded counts as Steam having started on it.
            return new.downloading and not new.ready
        return (
            new.download_bytes > old.download_bytes
            or new.size_on_disk != old.size_on_disk
            or (new.installed and not old.installed)
            or (new.ready and not old.ready)
            or (new.downloading and not old.downloading)
            or (old.download_pending and not new.download_pending)
        )

    def _on_progress(self) -> None:
        now = self._clock()
        self._last_progress_at = now
        if self._downloading_started_at is None:
            self._downloading_started_at = now
            self._bytes_at_start = self._bytes_progressed
            self._cap_deadline = now + self._cap_min_s
        self._phase = WatchdogPhase.DOWNLOADING

    # -- state --------------------------------------------------------------

    @property
    def phase(self) -> WatchdogPhase:
        return self._phase

    @property
    def known_total_bytes(self) -> int:
        return sum(item.total_bytes for item in self._items.values())

    @property
    def rate_bps(self) -> float | None:
        return self._rate_bps

    @property
    def cap_deadline(self) -> float | None:
        return self._cap_deadline

    def _unfinished(self) -> list[_ItemState]:
        return [
            self._items.get(i, _ItemState())
            for i in self._ids
            if i not in self._items or not self._items[i].ready
        ]

    def _all_ready(self) -> bool:
        return bool(self._ids) and all(
            i in self._items and self._items[i].ready for i in self._ids
        )

    def _items_queued(self) -> bool:
        """No unfinished item is being downloaded."""
        return all(not item.downloading for item in self._unfinished())

    def _update_cap(self) -> None:
        if self._downloading_started_at is None or self._rate_bps is None:
            return
        total = self.known_total_bytes
        if total <= self._cap_total_bytes:
            return
        self._cap_total_bytes = total
        span = max(self._cap_min_s, self._cap_factor * total / self._rate_bps)
        deadline = self._downloading_started_at + span
        # Moves only later, and only because the known size grew.
        if self._cap_deadline is None or deadline > self._cap_deadline:
            self._cap_deadline = deadline

    def _maybe_freeze_rate(self, now: float) -> None:
        if self._rate_bps is not None or self._downloading_started_at is None:
            return
        elapsed = now - self._downloading_started_at
        if elapsed < self._rate_sample_s:
            return
        measured = (self._bytes_progressed - self._bytes_at_start) / max(elapsed, 1e-9)
        self._rate_bps = max(self._rate_floor, measured)
        self._update_cap()

    def _poll_activity(self, now: float) -> None:
        if self._read_activity is None or now < self._next_poll_at:
            return
        self._next_poll_at = now + self._poll_s
        try:
            activity = self._read_activity()
        except Exception:
            activity = None
        if activity is None:
            return
        self._activity = activity
        seen = activity.last_activity_at
        if seen is not None and (self._activity_seen_at is None or seen > self._activity_seen_at):
            first = self._activity_seen_at is None
            self._activity_seen_at = seen
            # New Steam activity counts as progress while our items wait.
            # Lines older than the window (from before we started) don't.
            if self._phase != WatchdogPhase.DOWNLOADING and (
                not first or now - seen <= self._active_window_s
            ):
                self._last_progress_at = max(self._last_progress_at, min(seen, now))
        if activity.busy and activity.app_name:
            self._busy_app_name = activity.app_name

    def _steam_busy(self, now: float, *, other_app_only: bool) -> bool:
        activity = self._activity
        if activity is None or not activity.busy:
            return False
        if not activity.is_fresh(now, self._active_window_s):
            return False
        if other_app_only:
            # Mid-download, a DayZ Workshop job may be our own mods; only
            # another app (or DayZ's own update) explains a pause.
            from .steam_content_log import DAYZ_APPID

            return not (activity.app_id == DAYZ_APPID and activity.workshop)
        return True

    def _verdict(self, kind: VerdictKind, **extra) -> WatchdogVerdict:
        return WatchdogVerdict(
            kind,
            self._phase,
            activity=self._activity,
            busy_app_name=self._busy_app_name,
            known_total_bytes=self.known_total_bytes,
            rate_bps=self._rate_bps,
            **extra,
        )

    def _fire(self, reason: TimeoutReason) -> WatchdogVerdict:
        self._timeout = self._verdict(VerdictKind.TIMEOUT, reason=reason)
        return self._timeout

    # -- tick ---------------------------------------------------------------

    def tick(self) -> WatchdogVerdict:
        if self._timeout is not None:
            return self._timeout
        now = self._clock()
        if self._all_ready():
            return self._verdict(VerdictKind.CONTINUE)

        queued = self._items_queued()
        if self._phase != WatchdogPhase.DOWNLOADING or queued:
            self._poll_activity(now)
        self._maybe_freeze_rate(now)

        started = self._downloading_started_at is not None
        if started:
            if queued and self._steam_busy(now, other_app_only=True):
                self._phase = WatchdogPhase.WAITING_FOR_STEAM
                # The pause is explained; the stall timer restarts after it.
                self._last_progress_at = now
            else:
                self._phase = WatchdogPhase.DOWNLOADING
        elif self._items:
            # Waiting has no timer of its own: each new activity line
            # resets the not-started timer, which runs again once the
            # log has been quiet for the active window.
            if self._steam_busy(now, other_app_only=False):
                self._phase = WatchdogPhase.WAITING_FOR_STEAM
            else:
                self._phase = WatchdogPhase.NOT_STARTED

        if started and self._cap_deadline is not None and now >= self._cap_deadline:
            return self._fire(TimeoutReason.CAP_REACHED)
        idle = now - self._last_progress_at
        if self._phase == WatchdogPhase.DOWNLOADING and idle >= self._stall_s:
            return self._fire(TimeoutReason.STALLED)
        if (
            self._phase in (WatchdogPhase.STARTING, WatchdogPhase.NOT_STARTED)
            and idle >= self._not_started_s
        ):
            return self._fire(TimeoutReason.STEAM_NOT_STARTED)

        key = (self._phase,)
        if self._phase == WatchdogPhase.WAITING_FOR_STEAM and self._activity is not None:
            key = (self._phase, self._activity.app_id, self._activity.workshop, self._activity.phase)
        if key != self._reported:
            self._reported = key
            return self._verdict(VerdictKind.PHASE_CHANGED)
        return self._verdict(VerdictKind.CONTINUE)


# ---------------------------------------------------------------------------
# User-facing text (design section 7)
# ---------------------------------------------------------------------------


def _format_size(num_bytes: int) -> str:
    gb = num_bytes / 1_000_000_000
    if gb >= 1:
        return f"{gb:.1f} GB"
    return f"{max(1, round(num_bytes / 1_000_000))} MB"


def _format_rate(bps: float) -> str:
    return f"{bps * 8 / 1_000_000:.0f} Mbit/s"


def _minutes(seconds: float) -> int:
    return max(1, round(seconds / 60))


def timeout_message(
    verdict: WatchdogVerdict,
    *,
    stall_s: float = STALL_TIMEOUT_S,
    not_started_s: float = NOT_STARTED_TIMEOUT_S,
) -> str:
    reason = verdict.reason
    if reason == TimeoutReason.STALLED:
        return error_codes.with_code_suffix(
            f"Steam stopped downloading your mods for {_minutes(stall_s)} minutes. "
            "Check Steam's Downloads page, then press Join again.",
            error_codes.E0320,
        )
    if reason == TimeoutReason.CAP_REACHED:
        detail = ""
        if verdict.known_total_bytes > 0 and verdict.rate_bps:
            detail = (
                f" ({_format_size(verdict.known_total_bytes)} at about "
                f"{_format_rate(verdict.rate_bps)})"
            )
        return error_codes.with_code_suffix(
            "Your mods were taking much longer than expected to download"
            f"{detail}. Check Steam's Downloads page, then press Join again.",
            error_codes.E0321,
        )
    if reason == TimeoutReason.STEAM_NOT_STARTED:
        if verdict.busy_app_name:
            return error_codes.with_code_suffix(
                f"Steam was busy updating {verdict.busy_app_name} and stopped making "
                "progress. Check Steam's Downloads page, then press Join again.",
                error_codes.E0322,
            )
        return error_codes.with_code_suffix(
            f"Steam didn't start downloading your mods within {_minutes(not_started_s)} "
            "minutes. Check Steam's Downloads page (it may be paused), then press "
            "Join again.",
            error_codes.E0322,
        )
    return error_codes.with_code_suffix("Mod download failed", error_codes.E0304)


def waiting_detail(verdict: WatchdogVerdict) -> str:
    """Detail line for the join popup's "Waiting for Steam…" phase."""
    from .steam_content_log import DAYZ_APPID

    activity = verdict.activity
    if verdict.phase == WatchdogPhase.WAITING_FOR_STEAM and activity is not None and activity.busy:
        if activity.app_id == DAYZ_APPID:
            if activity.phase == JobPhase.VERIFYING:
                return "Steam is verifying DayZ files, please wait..."
            if not activity.workshop:
                return "Steam is updating DayZ, please wait..."
            return "Steam is updating DayZ content, please wait..."
        name = activity.app_name or f"app {activity.app_id}"
        return f"Steam is updating {name}, please wait..."
    return "Steam hasn't started your mods yet."


# ---------------------------------------------------------------------------
# Stage A: waiting for Steam to start (design section 14.1; operator
# decisions 14.3, 2026-12-03)
# ---------------------------------------------------------------------------

STEAM_START_QUIET_S = 120
STEAM_START_CAP_S = 15 * 60

STEAM_START_TIMEOUT_MESSAGE = (
    "Steam didn't finish starting. If it's showing a login or update window, "
    "finish that, then press Join again."
)


class StartTimeout(str, Enum):
    QUIET = "quiet"
    CAP = "cap"


@dataclass(frozen=True)
class StartVerdict:
    timeout: StartTimeout | None
    detail: str


class SteamStartWatch:
    """Decides how long to wait for Steam to become ready.

    - Activity resets the quiet timer: a new bootstrap-log line, a new
      content-log activity line, the Steam process appearing, or the
      readiness probe's error changing.
    - While the Steam process is running, there is no quiet timeout (it may
      be waiting for the player to log in); only the cap applies.
    - Without a running Steam process, ``quiet_s`` without activity ends
      the wait.
    - ``cap_s`` from the start always ends it.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float],
        read_bootstrap: Callable[[], object] | None = None,
        read_content: Callable[[], SteamActivity | None] | None = None,
        quiet_s: float = STEAM_START_QUIET_S,
        cap_s: float = STEAM_START_CAP_S,
    ) -> None:
        self._clock = clock
        self._read_bootstrap = read_bootstrap
        self._read_content = read_content
        self._quiet_s = float(quiet_s)
        now = clock()
        self._started_at = now
        self._cap_at = now + float(cap_s)
        self._last_activity_at = now
        self._process_running: bool | None = None
        self._probe_key: object = None
        self._probe_seen = False
        self._boot_seen_at: float | None = None
        self._content_seen_at: float | None = None
        self._boot = None
        self._content: SteamActivity | None = None

    def remaining(self) -> float:
        return max(0.0, self._cap_at - self._clock())

    def _activity(self, now: float) -> None:
        self._last_activity_at = now

    def _safe(self, reader):
        if reader is None:
            return None
        try:
            return reader()
        except Exception:
            return None

    def observe(self, *, process_running: bool, probe_error: object = None) -> StartVerdict:
        now = self._clock()
        boot = self._safe(self._read_bootstrap)
        if boot is not None:
            self._boot = boot
            seen = getattr(boot, "last_activity_at", None)
            if seen is not None and (self._boot_seen_at is None or seen > self._boot_seen_at):
                self._boot_seen_at = seen
                self._activity(now)
        content = self._safe(self._read_content)
        if content is not None:
            self._content = content
            seen = content.last_activity_at
            if seen is not None and (self._content_seen_at is None or seen > self._content_seen_at):
                fresh = now - seen <= self._quiet_s
                first = self._content_seen_at is None
                self._content_seen_at = seen
                if fresh or not first:
                    self._activity(now)
        running = bool(process_running)
        if running and self._process_running is False:
            self._activity(now)
        self._process_running = running
        if self._probe_seen and probe_error != self._probe_key:
            self._activity(now)
        self._probe_key = probe_error
        self._probe_seen = True

        if now >= self._cap_at:
            return StartVerdict(StartTimeout.CAP, self._detail(now, running))
        if not running and now - self._last_activity_at >= self._quiet_s:
            return StartVerdict(StartTimeout.QUIET, self._detail(now, running))
        return StartVerdict(None, self._detail(now, running))

    def _detail(self, now: float, running: bool) -> str:
        from .steam_content_log import BootstrapStage

        boot = self._boot
        boot_fresh = (
            boot is not None
            and self._boot_seen_at is not None
            and now - self._boot_seen_at <= self._quiet_s
        )
        if boot_fresh:
            stage = getattr(boot, "stage", None)
            if stage == BootstrapStage.DOWNLOADING and getattr(boot, "total_kb", 0) > 0:
                done_mb = round(boot.done_kb / 1000)
                total_mb = round(boot.total_kb / 1000)
                return f"Steam is updating itself ({done_mb} of {total_mb} MB)…"
            if stage == BootstrapStage.INSTALLING:
                return "Steam is installing its update…"
        content = self._content
        if (
            content is not None
            and content.busy
            and content.is_fresh(now, self._quiet_s)
        ):
            name = content.app_name or f"app {content.app_id}"
            return f"Steam is updating {name}, please wait..."
        if running and now - self._last_activity_at >= self._quiet_s:
            return "If Steam is showing a login window, log in to continue."
        # Only add a line that says more than the heading ("Waiting for
        # Steam…"); "Starting Steam…" under it read as a repeat.
        return ""
