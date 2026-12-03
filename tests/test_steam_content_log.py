import time
from pathlib import Path

import pytest

from dzll_launcher import steam_content_log as scl
from dzll_launcher.steam_content_log import (
    BootstrapStage,
    ContentEventKind,
    JobPhase,
    LogFollower,
    SteamBootstrapMonitor,
    SteamContentMonitor,
    parse_bootstrap_line,
    parse_content_line,
)

# Lines from the Phase 0 capture (2026-12-03): a DayZ verify, dependency
# validations, then a Workshop download.
PHASE0_VERIFY = """\
[2026-12-03 17:55:55] Start validating appID 221100 on BuildID 27029119
[2026-12-03 17:55:55] AppID 221100 state changed : Fully Installed,Update Queued,Update Running,
[2026-12-03 17:55:55] AppID 221100 App update changed : Running Update,Verifying Installed,
[2026-12-03 17:55:59] AppID 221100 state changed : Fully Installed,Update Queued,Update Running,App Running,
[2026-12-03 17:56:00] AppID 221100 update canceled : Disabled (Suspended)
[2026-12-03 17:56:00] AppID 221100 App update changed : Running Update,Verifying Installed,Stopping,
[2026-12-03 17:56:00] AppID 221100 App update changed : None
[2026-12-03 17:56:00] AppID 221100 state changed : Fully Installed,Update Queued,App Running, (Suspended)
[2026-12-03 17:56:00] AppID 221100 scheduler finished : staying in schedule (result Suspended, state 0x200c)
[2026-12-03 17:56:00] Start validating appID 4628710 on BuildID 26870980
[2026-12-03 17:56:00] AppID 4628710 App update changed : Running Update,Verifying Installed,
[2026-12-03 17:56:02] AppID 4628710 App update changed : None
[2026-12-03 17:56:02] AppID 221100 state changed : Fully Installed,Update Queued,Update Running,App Running,
[2026-12-03 17:56:04] AppID 221100 Workshop update changed : Running Update,Verifying Installed,
[2026-12-03 17:56:16] Current download rate: 0.000 Mbps
"""
PHASE0_DOWNLOAD = """\
[2026-12-03 17:56:58] AppID 221100 Workshop update changed : Running Update,Preallocating,
[2026-12-03 17:56:58] AppID 221100 update started : download 0/3154766240, store 0/0, reuse 0/3946112, delta 0/0, stage 0/3605908318
[2026-12-03 17:56:58] AppID 221100 Workshop update changed : Running Update,Downloading,Staging,
[2026-12-03 17:57:25] Current download rate: 192.225 Mbps
[2026-12-03 17:59:00] AppID 221100 Workshop update changed : Running Update,Committing,
[2026-12-03 17:59:00] AppID 221100 Workshop update changed : None
[2026-12-03 17:59:00] AppID 221100 state changed : Fully Installed,App Running,
"""

BOOT_UPDATE = """\
[2026-10-24 21:12:11] Startup - updater built Oct 21 2026 21:09:45
[2026-10-24 21:12:11] Verifying installation...
[2026-10-24 21:12:11] Verification complete
[2026-10-24 21:12:11] Downloading update...
[2026-10-24 21:12:11] Checking for available updates...
[2026-10-24 21:12:40] Downloading update (7,028 of 424,455 KB)...
[2026-10-24 21:12:53] Downloading update (272,634 of 424,455 KB)...
[2026-10-24 21:13:01] Installing update...
[2026-10-24 21:13:01] Extracting package...
[2026-10-24 21:13:14] Update complete, launching Steam...
[2026-10-24 21:13:14] Shutdown
"""


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _append(path: Path, text: str) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(text)


def _log_wall(text: str) -> float:
    return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))


# -- parsing -----------------------------------------------------------------


def test_parse_job_lines_and_phases():
    verify = parse_content_line(
        "[2026-12-03 17:56:04] AppID 221100 Workshop update changed : Running Update,Verifying Installed,"
    )
    assert verify.kind == ContentEventKind.JOB
    assert verify.app_id == 221100 and verify.workshop
    assert scl.job_phase(verify.flags) == JobPhase.VERIFYING

    expected = {
        "Running Update,Preallocating,": JobPhase.PREALLOCATING,
        "Running Update,Downloading,Staging,": JobPhase.DOWNLOADING,
        "Running Update,Staging,": JobPhase.STAGING,
        "Running Update,Committing,": JobPhase.COMMITTING,
        "Running Update,Running Script,": JobPhase.RUNNING_SCRIPT,
        "Running Update,Verifying Staged,": JobPhase.VERIFYING,
        "Running Update,Reconfiguring,": JobPhase.RUNNING,
        "Running Update,Stopping,": JobPhase.RUNNING,
    }
    for flags, phase in expected.items():
        event = parse_content_line(f"[2026-12-03 17:00:00] AppID 4628710 App update changed : {flags}")
        assert not event.workshop
        assert scl.job_phase(event.flags) == phase, flags

    none = parse_content_line("[2026-12-03 17:56:00] AppID 221100 App update changed : None")
    assert none.flags == () and scl.job_phase(none.flags) is None


def test_parse_other_recognised_lines():
    started = parse_content_line(
        "[2026-12-03 17:56:58] AppID 221100 update started : download 0/3154766240, store 0/0, stage 0/3605908318 "
    )
    assert started.kind == ContentEventKind.UPDATE_STARTED and started.total_bytes == 3154766240
    canceled = parse_content_line("[2026-12-03 17:56:00] AppID 221100 update canceled : Disabled (Suspended)")
    assert canceled.kind == ContentEventKind.UPDATE_CANCELED
    finished = parse_content_line(
        "[2026-12-03 17:56:00] AppID 221100 scheduler finished : staying in schedule (result Suspended, state 0x200c) "
    )
    assert finished.kind == ContentEventKind.SCHEDULER_FINISHED
    rate = parse_content_line("[2026-12-03 17:57:25] Current download rate: 192.225 Mbps")
    assert rate.kind == ContentEventKind.DOWNLOAD_RATE and rate.rate_mbps == pytest.approx(192.225)
    state = parse_content_line(
        "[2026-12-03 17:56:00] AppID 221100 state changed : Fully Installed,Update Queued,App Running, (Suspended)"
    )
    assert state.flags == ("Fully Installed", "Update Queued", "App Running")
    assert parse_content_line("[2026-12-03 17:56:00] Start validating appID 221100 on BuildID 1").app_id == 221100


@pytest.mark.parametrize(
    "line",
    [
        "",
        "garbage",
        "[2026-12-03 17:56:04] Detected write gap 76 MB in file \"x\"",
        "[2026-12-03 17:56:00] AppID 221100 scheduler update : Priority First, not played for 0 seconds",
        "[not a date] AppID 221100 App update changed : None",
    ],
)
def test_unknown_lines_ignored(line):
    assert parse_content_line(line) is None


# -- follower ----------------------------------------------------------------


def test_follower_reads_only_new_complete_lines(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("[2026-12-03 10:00:00] old line\n")
    follower = LogFollower(path)
    follower.start_at_end()
    assert follower.read_new_lines() == []
    _append(path, "[2026-12-03 10:00:01] one\n[2026-12-03 10:00:02] tw")
    assert follower.read_new_lines() == ["[2026-12-03 10:00:01] one"]
    _append(path, "o\n")
    assert follower.read_new_lines() == ["[2026-12-03 10:00:02] two"]


def test_follower_restarts_after_rotation(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("x" * 200 + "\n")
    follower = LogFollower(path)
    follower.start_at_end()
    # Steam renames to content_log.previous.txt and starts a new file.
    path.rename(tmp_path / "content_log.previous.txt")
    path.write_text("fresh\n")
    assert follower.read_new_lines() == ["fresh"]


def test_follower_restarts_after_truncation(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("y" * 200 + "\n")
    follower = LogFollower(path)
    follower.start_at_end()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("short\n")
    assert follower.read_new_lines() == ["short"]


def test_follower_missing_file_is_no_information(tmp_path):
    follower = LogFollower(tmp_path / "missing.txt")
    follower.start_at_end()
    assert follower.read_new_lines() == []
    assert follower.read_tail() == []


def test_follower_unreadable_file_is_no_information(tmp_path):
    path = tmp_path / "content_log.txt"
    path.mkdir()  # a directory can be stat'ed but not opened as a file
    follower = LogFollower(path)
    assert follower.read_new_lines() == []


def test_follower_caps_one_read(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("")
    follower = LogFollower(path, max_read_bytes=10)
    follower.start_at_end()
    _append(path, "aaaa\nbbbb\ncccc\n")
    assert follower.read_new_lines() == ["aaaa", "bbbb"]
    assert follower.read_new_lines() == ["cccc"]


def test_read_tail_skips_partial_first_and_last_lines(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("first line\nsecond\nthird\npartial")
    follower = LogFollower(path)
    assert follower.read_tail(max_bytes=20) == ["second", "third"]


# -- content monitor ---------------------------------------------------------


def _monitor(path, clock, names=None, wall=None):
    names = names or {}
    return SteamContentMonitor(
        path,
        clock=clock,
        wall_clock=wall or (lambda: _log_wall("2026-12-03 17:55:50")),
        name_lookup=lambda app_id: names.get(app_id),
    )


def test_monitor_follows_phase0_verify_then_download(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("")
    clock = Clock()
    monitor = _monitor(path, clock, names={221100: "DayZ", 4628710: "Proton 11.0"})
    assert not monitor.poll().busy

    _append(path, PHASE0_VERIFY)
    clock.now = 1010.0
    activity = monitor.poll()
    assert activity.busy
    assert activity.app_id == 221100 and activity.workshop
    assert activity.phase == JobPhase.VERIFYING
    assert activity.app_name == "DayZ"
    assert activity.last_activity_at == 1010.0
    assert not monitor.other_app_busy()

    _append(path, PHASE0_DOWNLOAD.splitlines(keepends=True)[0])
    _append(path, "".join(PHASE0_DOWNLOAD.splitlines(keepends=True)[1:3]))
    clock.now = 1060.0
    activity = monitor.poll()
    assert activity.phase == JobPhase.DOWNLOADING
    assert activity.total_bytes == 3154766240

    _append(path, "".join(PHASE0_DOWNLOAD.splitlines(keepends=True)[3:]))
    clock.now = 1200.0
    activity = monitor.poll()
    assert not activity.busy
    assert activity.rate_mbps == pytest.approx(192.225)
    assert activity.last_activity_at == 1200.0


def test_canceled_and_zero_rate_lines_are_neutral(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("")
    clock = Clock()
    monitor = _monitor(path, clock)
    monitor.poll()
    _append(
        path,
        "[2026-12-03 17:56:00] AppID 221100 update canceled : Disabled (Suspended)\n"
        "[2026-12-03 17:56:16] Current download rate: 0.000 Mbps\n"
        "[2026-12-03 17:56:16] AppID 221100 scheduler update : Priority First\n",
    )
    clock.now = 1050.0
    assert monitor.poll().last_activity_at is None


def test_other_app_ranks_above_dayz_workshop(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("")
    clock = Clock()
    monitor = _monitor(path, clock, names={223350: "DayZ Server"})
    monitor.poll()
    _append(
        path,
        "[2026-12-03 17:00:00] AppID 221100 Workshop update changed : Running Update,Downloading,Staging,\n"
        "[2026-12-03 17:00:01] AppID 223350 App update changed : Running Update,Downloading,Staging,\n",
    )
    activity = monitor.poll()
    assert activity.app_id == 223350 and activity.app_name == "DayZ Server"
    assert monitor.other_app_busy()


def test_seed_from_tail_maps_wall_time_onto_clock(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text(
        "[2026-12-03 17:55:55] AppID 4183110 App update changed : Running Update,Downloading,Staging,\n"
    )
    clock = Clock(5000.0)
    monitor = _monitor(path, clock, wall=lambda: _log_wall("2026-12-03 17:56:25"))
    activity = monitor.poll()
    assert activity.app_id == 4183110 and activity.phase == JobPhase.DOWNLOADING
    assert activity.last_activity_at == pytest.approx(4970.0)
    # Seeded lines are not re-read as new ones.
    clock.now = 5010.0
    assert monitor.poll().last_activity_at == pytest.approx(4970.0)


def test_monitor_without_log_is_no_information():
    monitor = SteamContentMonitor(None, clock=Clock(), name_lookup=lambda _a: None)
    activity = monitor.poll()
    assert not activity.busy and activity.last_activity_at is None


def test_monitor_missing_file_is_no_information(tmp_path):
    monitor = _monitor(tmp_path / "missing.txt", Clock())
    activity = monitor.poll()
    assert not activity.busy and activity.last_activity_at is None


def test_name_lookup_failure_falls_back_to_none(tmp_path):
    path = tmp_path / "content_log.txt"
    path.write_text("")

    def broken(_app_id):
        raise RuntimeError("boom")

    monitor = SteamContentMonitor(path, clock=Clock(), name_lookup=broken)
    monitor.poll()
    _append(path, "[2026-12-03 17:00:01] AppID 223350 App update changed : Running Update,\n")
    activity = monitor.poll()
    assert activity.app_id == 223350 and activity.app_name is None


def test_steam_app_name_reads_manifest(tmp_path):
    steamapps = tmp_path / "lib" / "steamapps"
    steamapps.mkdir(parents=True)
    (steamapps / "appmanifest_4628710.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"4628710"\n\t"name"\t\t"Proton 11.0"\n}\n'
    )
    assert scl.steam_app_name(4628710, [tmp_path / "lib"]) == "Proton 11.0"
    assert scl.steam_app_name(1, [tmp_path / "lib"]) is None


def test_steam_log_paths(tmp_path):
    content, boot = scl.steam_log_paths(tmp_path)
    assert content == tmp_path / "logs" / "content_log.txt"
    assert boot == tmp_path / "logs" / "bootstrap_log.txt"


# -- bootstrap ---------------------------------------------------------------


def test_parse_bootstrap_download_progress():
    event = parse_bootstrap_line("[2026-10-24 21:12:40] Downloading update (53,787 of 153,156 KB)...")
    assert event.stage == BootstrapStage.DOWNLOADING
    assert (event.done_kb, event.total_kb) == (53787, 153156)
    assert parse_bootstrap_line("[2026-10-24 21:12:40] Manifest download: send request") is None


def test_bootstrap_monitor_follows_self_update(tmp_path):
    path = tmp_path / "bootstrap_log.txt"
    path.write_text("[2026-10-24 21:00:00] Shutdown\n")
    clock = Clock()
    monitor = SteamBootstrapMonitor(path, clock=clock)
    status = monitor.poll()
    assert status.stage is None and status.last_activity_at is None

    lines = BOOT_UPDATE.splitlines(keepends=True)
    _append(path, "".join(lines[:7]))
    clock.now = 1030.0
    status = monitor.poll()
    assert status.stage == BootstrapStage.DOWNLOADING
    assert (status.done_kb, status.total_kb) == (272634, 424455)
    assert status.last_activity_at == 1030.0

    _append(path, "".join(lines[7:9]))
    clock.now = 1040.0
    assert monitor.poll().stage == BootstrapStage.INSTALLING
    _append(path, "".join(lines[9:]))
    clock.now = 1050.0
    assert monitor.poll().stage == BootstrapStage.SHUTDOWN


def test_bootstrap_new_startup_block_resets_progress(tmp_path):
    path = tmp_path / "bootstrap_log.txt"
    path.write_text("")
    clock = Clock()
    monitor = SteamBootstrapMonitor(path, clock=clock)
    monitor.poll()
    _append(path, "[2026-10-24 21:12:40] Downloading update (7,028 of 424,455 KB)...\n")
    monitor.poll()
    _append(path, "[2026-10-24 21:13:15] Startup - updater built Oct 21 2026 21:09:45\n")
    status = monitor.poll()
    assert status.stage == BootstrapStage.STARTING
    assert (status.done_kb, status.total_kb) == (0, 0)


def test_bootstrap_unrecognised_line_still_counts_as_activity(tmp_path):
    path = tmp_path / "bootstrap_log.txt"
    path.write_text("")
    clock = Clock()
    monitor = SteamBootstrapMonitor(path, clock=clock)
    monitor.poll()
    _append(path, "[2026-10-24 21:12:40] Manifest download: waiting for download to finish\n")
    clock.now = 1001.0
    status = monitor.poll()
    assert status.stage is None and status.last_activity_at == 1001.0


def test_bootstrap_missing_file(tmp_path):
    monitor = SteamBootstrapMonitor(tmp_path / "missing.txt", clock=Clock())
    status = monitor.poll()
    assert status.stage is None and status.last_activity_at is None


def test_modules_do_not_import_gtk():
    import sys

    import dzll_launcher.download_watchdog  # noqa: F401
    import dzll_launcher.steam_content_log as module

    source = Path(module.__file__).read_text()
    assert "gi.repository" not in source and "import gi" not in source
    watchdog_source = Path(sys.modules["dzll_launcher.download_watchdog"].__file__).read_text()
    assert "gi.repository" not in watchdog_source and "import gi" not in watchdog_source
