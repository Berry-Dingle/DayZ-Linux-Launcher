"""Read-only followers for Steam's content and bootstrap logs.

Steam's ``logs/content_log.txt`` is the only live source of what Steam is
doing with app and Workshop content (app manifests do not change while
Steam works). ``logs/bootstrap_log.txt`` shows the client updating itself
during start.

Both formats are undocumented Steam internals. Everything here is
fail-safe: a missing or unreadable file, or lines that are not
recognised, give "no information", never an error. Callers must therefore
treat the result only as a reason to keep waiting while Steam visibly
works, never as a reason to wait without limit.

This module has no GTK and no Steam API calls; it only reads files.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

DAYZ_APPID = 221100

CONTENT_LOG_NAME = "content_log.txt"
BOOTSTRAP_LOG_NAME = "bootstrap_log.txt"

# Upper bound on one read, so a huge backlog can't stall a poll.
MAX_READ_BYTES = 1024 * 1024
# How much of the file end is read when a follower starts, to learn about
# a job that was already running before DZLL began watching.
SEED_TAIL_BYTES = 64 * 1024

_LINE_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.*)$")


def _parse_log_time(text: str) -> float | None:
    """Steam writes local wall time. Returns Unix time, or None."""
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


class LogFollower:
    """Returns complete lines appended to a file since the last read.

    - A missing or unreadable file returns no lines.
    - If the file shrinks or is replaced (Steam rotates it to
      ``*.previous.txt``), reading restarts at the beginning.
    - A partial last line is held until it is complete.
    """

    def __init__(self, path: Path, *, max_read_bytes: int = MAX_READ_BYTES) -> None:
        self.path = Path(path)
        self._max_read = max(1, int(max_read_bytes))
        self._offset: int | None = None
        self._identity: tuple[int, int] | None = None
        self._partial = b""

    def _stat(self):
        try:
            return os.stat(self.path)
        except OSError:
            return None

    def start_at_end(self) -> None:
        """Ignore everything already in the file."""
        st = self._stat()
        if st is None:
            self._offset = 0
            self._identity = None
        else:
            self._offset = st.st_size
            self._identity = (st.st_dev, st.st_ino)
        self._partial = b""

    def read_tail(self, max_bytes: int = SEED_TAIL_BYTES) -> list[str]:
        """Complete lines from the last ``max_bytes`` of the file.

        Does not move the follow offset.
        """
        st = self._stat()
        if st is None:
            return []
        start = max(0, st.st_size - max(0, int(max_bytes)))
        # Read one byte early, to know whether ``start`` begins a line.
        begin = max(0, start - 1)
        try:
            with open(self.path, "rb") as fh:
                fh.seek(begin)
                data = fh.read(st.st_size - begin)
        except OSError:
            return []
        if start > 0:
            cut = data.find(b"\n")
            data = data[cut + 1:] if cut >= 0 else b""
        cut = data.rfind(b"\n")
        data = data[: cut + 1] if cut >= 0 else b""
        return _decode_lines(data)

    def read_new_lines(self) -> list[str]:
        st = self._stat()
        if st is None:
            return []
        identity = (st.st_dev, st.st_ino)
        if (
            self._offset is None
            or (self._identity is not None and identity != self._identity)
            or st.st_size < self._offset
        ):
            # First read without start_at_end, a replaced file or a
            # truncated one: read it from the start.
            self._offset = 0
            self._partial = b""
        self._identity = identity
        if st.st_size == self._offset:
            return []
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self._offset)
                data = fh.read(min(self._max_read, st.st_size - self._offset))
        except OSError:
            return []
        self._offset += len(data)
        data = self._partial + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._partial = data
            return []
        self._partial = data[cut + 1:]
        return _decode_lines(data[: cut + 1])


def _decode_lines(data: bytes) -> list[str]:
    text = data.decode("utf-8", errors="replace")
    return [line.rstrip("\r") for line in text.split("\n") if line.strip()]


# ---------------------------------------------------------------------------
# Content log
# ---------------------------------------------------------------------------


class ContentEventKind(str, Enum):
    JOB = "job"                    # "AppID N App|Workshop update changed : ..."
    STATE = "state"                # "AppID N state changed : ..."
    UPDATE_STARTED = "update_started"
    UPDATE_CANCELED = "update_canceled"
    SCHEDULER_FINISHED = "scheduler_finished"
    VALIDATION_STARTED = "validation_started"
    DOWNLOAD_RATE = "download_rate"


@dataclass(frozen=True)
class ContentLogEvent:
    kind: ContentEventKind
    logged_at: float | None
    app_id: int | None = None
    workshop: bool = False
    flags: tuple[str, ...] = ()
    total_bytes: int = 0
    rate_mbps: float = 0.0


_JOB_RE = re.compile(r"^AppID (\d+) (App|Workshop) update changed : (.*)$")
_STATE_RE = re.compile(r"^AppID (\d+) state changed : (.*)$")
_UPDATE_STARTED_RE = re.compile(r"^AppID (\d+) update started : download (\d+)/(\d+)")
_UPDATE_CANCELED_RE = re.compile(r"^AppID (\d+) update canceled : ")
_SCHEDULER_FINISHED_RE = re.compile(r"^AppID (\d+) scheduler finished : ")
_VALIDATION_RE = re.compile(r"^Start validating appID (\d+)")
_RATE_RE = re.compile(r"^Current download rate: ([0-9.]+) Mbps")


def _flags(text: str) -> tuple[str, ...]:
    # "Fully Installed,Update Running, (Suspended)" -> flags before " ("
    text = text.split(" (", 1)[0]
    parts = tuple(p.strip() for p in text.split(",") if p.strip())
    return () if parts == ("None",) else parts


def parse_content_line(line: str) -> ContentLogEvent | None:
    match = _LINE_RE.match(line.strip())
    if not match:
        return None
    logged_at = _parse_log_time(match.group(1))
    body = match.group(2)
    m = _JOB_RE.match(body)
    if m:
        return ContentLogEvent(
            ContentEventKind.JOB,
            logged_at,
            app_id=int(m.group(1)),
            workshop=m.group(2) == "Workshop",
            flags=_flags(m.group(3)),
        )
    m = _STATE_RE.match(body)
    if m:
        return ContentLogEvent(
            ContentEventKind.STATE, logged_at, app_id=int(m.group(1)), flags=_flags(m.group(2))
        )
    m = _UPDATE_STARTED_RE.match(body)
    if m:
        return ContentLogEvent(
            ContentEventKind.UPDATE_STARTED,
            logged_at,
            app_id=int(m.group(1)),
            total_bytes=int(m.group(3)),
        )
    m = _UPDATE_CANCELED_RE.match(body)
    if m:
        return ContentLogEvent(ContentEventKind.UPDATE_CANCELED, logged_at, app_id=int(m.group(1)))
    m = _SCHEDULER_FINISHED_RE.match(body)
    if m:
        return ContentLogEvent(
            ContentEventKind.SCHEDULER_FINISHED, logged_at, app_id=int(m.group(1))
        )
    m = _VALIDATION_RE.match(body)
    if m:
        return ContentLogEvent(
            ContentEventKind.VALIDATION_STARTED, logged_at, app_id=int(m.group(1))
        )
    m = _RATE_RE.match(body)
    if m:
        try:
            rate = float(m.group(1))
        except ValueError:
            return None
        return ContentLogEvent(ContentEventKind.DOWNLOAD_RATE, logged_at, rate_mbps=rate)
    return None


class JobPhase(str, Enum):
    VERIFYING = "verifying"
    PREALLOCATING = "preallocating"
    DOWNLOADING = "downloading"
    STAGING = "staging"
    COMMITTING = "committing"
    RUNNING_SCRIPT = "running_script"
    RUNNING = "running"


def job_phase(flags: tuple[str, ...]) -> JobPhase | None:
    """Phase of a running job from its flags; None when not running."""
    if "Running Update" not in flags:
        return None
    names = set(flags)
    if any(name.startswith("Verifying") for name in names):
        return JobPhase.VERIFYING
    if "Preallocating" in names:
        return JobPhase.PREALLOCATING
    if "Downloading" in names:
        return JobPhase.DOWNLOADING
    if "Committing" in names:
        return JobPhase.COMMITTING
    if "Staging" in names:
        return JobPhase.STAGING
    if "Running Script" in names:
        return JobPhase.RUNNING_SCRIPT
    return JobPhase.RUNNING


@dataclass(frozen=True)
class SteamActivity:
    """What the content log says Steam is doing.

    ``app_id`` is None when no job is running. ``last_activity_at`` is on
    the caller's clock (the one passed to ``SteamContentMonitor``), or None
    when nothing has been seen.
    """

    app_id: int | None
    app_name: str | None
    phase: JobPhase | None
    workshop: bool
    last_activity_at: float | None
    total_bytes: int = 0
    rate_mbps: float = 0.0

    @property
    def busy(self) -> bool:
        return self.app_id is not None

    def is_fresh(self, now: float, window_s: float) -> bool:
        return self.last_activity_at is not None and now - self.last_activity_at <= window_s


NO_ACTIVITY = SteamActivity(None, None, None, False, None)


def _counts_as_activity(event: ContentLogEvent) -> bool:
    if event.kind == ContentEventKind.UPDATE_CANCELED:
        # "update canceled : ... (Suspended)" doesn't mean the work ended
        # or progressed (Phase 0, 2026-12-03); neutral.
        return False
    if event.kind == ContentEventKind.DOWNLOAD_RATE:
        return event.rate_mbps > 0
    if event.kind == ContentEventKind.STATE:
        return "Update Running" in event.flags
    return True


@dataclass
class _Job:
    app_id: int
    workshop: bool
    phase: JobPhase
    total_bytes: int = 0


def steam_app_name(app_id: int, library_dirs: list[Path] | None = None) -> str | None:
    """The ``name`` from an app manifest, for display only."""
    from . import steam_native

    try:
        libraries = library_dirs if library_dirs is not None else steam_native.native_steam_libraries()
    except Exception:
        return None
    for library in libraries:
        manifest = Path(library) / "steamapps" / f"appmanifest_{int(app_id)}.acf"
        try:
            text = manifest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            data = steam_native._parse_vdf(text)
        except Exception:
            data = {}
        state = data.get("AppState") if isinstance(data, dict) else None
        if isinstance(state, dict):
            name = str(state.get("name") or "").strip()
            if name:
                return name
    return None


class SteamContentMonitor:
    """Follows the content log and keeps the set of running jobs.

    ``clock`` is the caller's monotonic clock; ``wall_clock`` converts the
    log's wall timestamps when seeding from lines written before the
    monitor started.
    """

    def __init__(
        self,
        path: Path | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        name_lookup: Callable[[int], str | None] = steam_app_name,
    ) -> None:
        self._follower = LogFollower(path) if path is not None else None
        self._clock = clock
        self._wall_clock = wall_clock
        self._name_lookup = name_lookup
        self._names: dict[int, str | None] = {}
        self._jobs: dict[tuple[int, bool], _Job] = {}
        self._pending_total: dict[int, int] = {}
        self._last_activity_at: float | None = None
        self._rate_mbps = 0.0
        self._started = False

    def start(self) -> None:
        """Seed running jobs from the file end, then follow new lines."""
        self._started = True
        if self._follower is None:
            return
        tail = self._follower.read_tail()
        self._follower.start_at_end()
        now = self._clock()
        wall = self._wall_clock()
        for line in tail:
            event = parse_content_line(line)
            if event is None:
                continue
            seen_at = None
            if event.logged_at is not None:
                # Map the log's wall time onto the monotonic clock. A
                # future timestamp (clock change) is treated as "now".
                seen_at = now - max(0.0, wall - event.logged_at)
            self._apply(event, seen_at)

    def poll(self) -> SteamActivity:
        if not self._started:
            self.start()
        if self._follower is not None:
            now = self._clock()
            for line in self._follower.read_new_lines():
                event = parse_content_line(line)
                if event is not None:
                    self._apply(event, now)
        return self.activity()

    def _apply(self, event: ContentLogEvent, seen_at: float | None) -> None:
        if seen_at is not None and _counts_as_activity(event):
            if self._last_activity_at is None or seen_at > self._last_activity_at:
                self._last_activity_at = seen_at
        if event.kind == ContentEventKind.DOWNLOAD_RATE:
            self._rate_mbps = event.rate_mbps
            return
        if event.app_id is None:
            return
        if event.kind == ContentEventKind.JOB:
            key = (event.app_id, event.workshop)
            phase = job_phase(event.flags)
            if phase is None:
                self._jobs.pop(key, None)
                return
            job = self._jobs.get(key)
            if job is None:
                job = _Job(event.app_id, event.workshop, phase)
                self._jobs[key] = job
            job.phase = phase
            pending = self._pending_total.pop(event.app_id, 0)
            if pending:
                job.total_bytes = pending
        elif event.kind == ContentEventKind.UPDATE_STARTED:
            # "update started" comes between two "update changed" lines of
            # the same job.
            matched = [j for (app, _), j in self._jobs.items() if app == event.app_id]
            if matched:
                for job in matched:
                    job.total_bytes = event.total_bytes
            else:
                self._pending_total[event.app_id] = event.total_bytes
        elif event.kind == ContentEventKind.STATE:
            if "Update Running" not in event.flags:
                # The app has no update running any more.
                for key in [k for k in self._jobs if k[0] == event.app_id]:
                    self._jobs.pop(key, None)

    def _name(self, app_id: int) -> str | None:
        if app_id not in self._names:
            try:
                self._names[app_id] = self._name_lookup(app_id)
            except Exception:
                self._names[app_id] = None
        return self._names[app_id]

    def _busiest(self) -> _Job | None:
        if not self._jobs:
            return None

        def rank(job: _Job) -> tuple[int, int]:
            # Another app first, then DayZ's own app update, then DayZ
            # Workshop content (which may be our own mods).
            if job.app_id != DAYZ_APPID:
                return (0, job.app_id)
            return (1 if not job.workshop else 2, 0)

        return min(self._jobs.values(), key=rank)

    def activity(self) -> SteamActivity:
        job = self._busiest()
        if job is None:
            return SteamActivity(
                None, None, None, False, self._last_activity_at, 0, self._rate_mbps
            )
        return SteamActivity(
            job.app_id,
            self._name(job.app_id),
            job.phase,
            job.workshop,
            self._last_activity_at,
            job.total_bytes,
            self._rate_mbps,
        )

    def other_app_busy(self) -> bool:
        """A job is running that can't be our own Workshop download."""
        return any(not (app == DAYZ_APPID and workshop) for app, workshop in self._jobs)


# ---------------------------------------------------------------------------
# Bootstrap log (Steam client self-update during start)
# ---------------------------------------------------------------------------


class BootstrapStage(str, Enum):
    STARTING = "starting"            # "Startup - updater built ..."
    CHECKING = "checking"            # checking for or fetching an update manifest
    DOWNLOADING = "downloading"      # "Downloading update (x of y KB)..."
    INSTALLING = "installing"        # "Installing update..." / "Extracting package..."
    LAUNCHING = "launching"          # "Update complete, launching Steam..."
    VERIFYING = "verifying"          # "Verifying installation..."
    VERIFIED = "verified"            # "Verification complete"
    IDLE = "idle"                    # "Nothing to do"
    SHUTDOWN = "shutdown"


@dataclass(frozen=True)
class BootstrapEvent:
    stage: BootstrapStage
    logged_at: float | None
    done_kb: int = 0
    total_kb: int = 0


_BOOT_DOWNLOAD_RE = re.compile(r"^Downloading update \(([\d,]+) of ([\d,]+) KB\)")
_BOOT_SIMPLE: tuple[tuple[str, BootstrapStage], ...] = (
    ("Startup - updater built", BootstrapStage.STARTING),
    ("Checking for available updates", BootstrapStage.CHECKING),
    ("Downloading update...", BootstrapStage.CHECKING),
    ("Downloading manifest:", BootstrapStage.CHECKING),
    ("Installing update", BootstrapStage.INSTALLING),
    ("Extracting package", BootstrapStage.INSTALLING),
    ("Update complete, launching Steam", BootstrapStage.LAUNCHING),
    ("Verifying installation", BootstrapStage.VERIFYING),
    ("Verification complete", BootstrapStage.VERIFIED),
    ("Nothing to do", BootstrapStage.IDLE),
    ("Shutdown", BootstrapStage.SHUTDOWN),
)


def _kb(text: str) -> int:
    try:
        return int(text.replace(",", ""))
    except ValueError:
        return 0


def parse_bootstrap_line(line: str) -> BootstrapEvent | None:
    match = _LINE_RE.match(line.strip())
    if not match:
        return None
    logged_at = _parse_log_time(match.group(1))
    body = match.group(2)
    m = _BOOT_DOWNLOAD_RE.match(body)
    if m:
        return BootstrapEvent(
            BootstrapStage.DOWNLOADING, logged_at, _kb(m.group(1)), _kb(m.group(2))
        )
    for prefix, stage in _BOOT_SIMPLE:
        if body.startswith(prefix):
            return BootstrapEvent(stage, logged_at)
    return None


@dataclass(frozen=True)
class BootstrapStatus:
    stage: BootstrapStage | None
    last_activity_at: float | None
    done_kb: int = 0
    total_kb: int = 0


@dataclass
class SteamBootstrapMonitor:
    """Follows the bootstrap log from the moment it starts.

    Any new line counts as activity: during start the bootstrapper writes
    only while it works. A new ``Startup`` block resets the stage.
    """

    path: Path | None
    clock: Callable[[], float] = time.monotonic
    _follower: LogFollower | None = field(init=False, default=None)
    _stage: BootstrapStage | None = field(init=False, default=None)
    _done_kb: int = field(init=False, default=0)
    _total_kb: int = field(init=False, default=0)
    _last_activity_at: float | None = field(init=False, default=None)
    _started: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        self._follower = LogFollower(self.path) if self.path is not None else None

    def start(self) -> None:
        self._started = True
        if self._follower is not None:
            self._follower.start_at_end()

    def poll(self) -> BootstrapStatus:
        if not self._started:
            self.start()
        if self._follower is not None:
            lines = self._follower.read_new_lines()
            if lines:
                self._last_activity_at = self.clock()
            for line in lines:
                event = parse_bootstrap_line(line)
                if event is None:
                    continue
                if event.stage == BootstrapStage.STARTING:
                    self._done_kb = self._total_kb = 0
                if event.stage == BootstrapStage.DOWNLOADING:
                    self._done_kb, self._total_kb = event.done_kb, event.total_kb
                self._stage = event.stage
        return BootstrapStatus(self._stage, self._last_activity_at, self._done_kb, self._total_kb)


def steam_log_paths(root: Path | None = None) -> tuple[Path, Path] | None:
    """(content log, bootstrap log) for the native Steam root, or None."""
    if root is None:
        from . import steam_native

        try:
            root = steam_native.resolve_native_steam_root()
        except Exception:
            root = None
    if root is None:
        return None
    logs = Path(root) / "logs"
    return logs / CONTENT_LOG_NAME, logs / BOOTSTRAP_LOG_NAME
