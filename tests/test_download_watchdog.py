import pytest

from dzll_launcher.download_watchdog import (
    DownloadWatchdog,
    TimeoutReason,
    VerdictKind,
    WatchdogPhase,
    timeout_message,
    waiting_detail,
)
from dzll_launcher.steam_content_log import JobPhase, SteamActivity

A, B = 111, 222
GB = 1_000_000_000


class Clock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


class Activity:
    """Fake content-log reader: returns whatever the test sets."""

    def __init__(self):
        self.value = None
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.value

    def busy(self, clock, app_id=4628710, name="Proton 11.0", workshop=False, phase=JobPhase.DOWNLOADING):
        self.value = SteamActivity(app_id, name, phase, workshop, clock.now)

    def idle(self, last_at=None):
        self.value = SteamActivity(None, None, None, False, last_at)


def item(item_id, *, bytes_=0, total=0, disk=0, downloading=False, pending=True, ready=False, installed=False, state=0):
    return {
        "type": "item",
        "id": item_id,
        "download_bytes": bytes_,
        "total_bytes": total,
        "size_on_disk": disk,
        "downloading": downloading,
        "download_pending": pending,
        "ready": ready,
        "installed": installed,
        "state": state,
    }


def make(ids=(A,), clock=None, activity=None, **kw):
    clock = clock or Clock()
    activity = activity if activity is not None else Activity()
    wd = DownloadWatchdog(ids, clock=clock, read_steam_activity=activity, **kw)
    return wd, clock, activity


def run_until(wd, clock, end, step=1.0):
    verdict = None
    while clock.now < end:
        clock.now = min(end, clock.now + step)
        verdict = wd.tick()
        if verdict.kind == VerdictKind.TIMEOUT:
            return verdict
    return verdict


# -- not started -------------------------------------------------------------


def test_starting_without_item_events_times_out_after_ten_minutes():
    wd, clock, _ = make()
    assert wd.tick().phase == WatchdogPhase.STARTING
    verdict = run_until(wd, clock, 599)
    assert verdict.kind != VerdictKind.TIMEOUT
    verdict = run_until(wd, clock, 601)
    assert verdict.kind == VerdictKind.TIMEOUT
    assert verdict.reason == TimeoutReason.STEAM_NOT_STARTED


def test_pending_items_with_idle_steam_is_not_started():
    wd, clock, activity = make()
    activity.idle()
    wd.on_item_event(item(A))
    verdict = wd.tick()
    assert verdict.kind == VerdictKind.PHASE_CHANGED and verdict.phase == WatchdogPhase.NOT_STARTED
    assert waiting_detail(verdict) == "Steam hasn't started your mods yet."
    verdict = run_until(wd, clock, 700)
    assert verdict.reason == TimeoutReason.STEAM_NOT_STARTED
    assert verdict.busy_app_name is None
    assert "didn't start downloading your mods within 10 minutes" in timeout_message(verdict)


def test_no_activity_reader_still_times_out():
    clock = Clock()
    wd = DownloadWatchdog([A], clock=clock, read_steam_activity=None)
    wd.on_item_event(item(A))
    assert run_until(wd, clock, 601).reason == TimeoutReason.STEAM_NOT_STARTED


def test_reader_exception_is_no_information():
    clock = Clock()

    def broken():
        raise OSError("boom")

    wd = DownloadWatchdog([A], clock=clock, read_steam_activity=broken)
    wd.on_item_event(item(A))
    assert run_until(wd, clock, 601).reason == TimeoutReason.STEAM_NOT_STARTED


# -- waiting for Steam -------------------------------------------------------


def test_waits_while_another_app_keeps_progressing():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    activity.busy(clock)
    verdict = wd.tick()
    assert verdict.phase == WatchdogPhase.WAITING_FOR_STEAM
    assert waiting_detail(verdict) == "Steam is updating Proton 11.0. Your mods will download after."
    # 40 minutes of other-app activity, a new log line every 30 s.
    while clock.now < 2400:
        clock.now += 1
        if int(clock.now) % 30 == 0:
            activity.busy(clock)
        verdict = wd.tick()
        assert verdict.kind != VerdictKind.TIMEOUT
    assert verdict.phase == WatchdogPhase.WAITING_FOR_STEAM


def test_busy_app_that_goes_quiet_times_out_naming_it():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    activity.busy(clock)
    wd.tick()
    # The log goes quiet at t=0: waiting ends after the 2 min window, and
    # the not-started timer fires 10 min after the last activity.
    verdict = run_until(wd, clock, 130)
    assert verdict.phase == WatchdogPhase.NOT_STARTED
    verdict = run_until(wd, clock, 590)
    assert verdict.kind != VerdictKind.TIMEOUT
    verdict = run_until(wd, clock, 610)
    assert verdict.reason == TimeoutReason.STEAM_NOT_STARTED
    assert verdict.busy_app_name == "Proton 11.0"
    assert timeout_message(verdict).startswith("Steam was busy updating Proton 11.0")


def test_dayz_verify_detail():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    activity.busy(clock, app_id=221100, name="DayZ", workshop=True, phase=JobPhase.VERIFYING)
    verdict = wd.tick()
    assert verdict.phase == WatchdogPhase.WAITING_FOR_STEAM
    assert waiting_detail(verdict) == "Steam is verifying DayZ files…"


def test_stale_activity_from_before_start_does_not_count():
    wd, clock, activity = make(clock=Clock(1000.0))
    activity.value = SteamActivity(4628710, "Proton", JobPhase.DOWNLOADING, False, 500.0)
    wd.on_item_event(item(A))
    assert wd.tick().phase == WatchdogPhase.NOT_STARTED
    assert run_until(wd, clock, 1601).reason == TimeoutReason.STEAM_NOT_STARTED


def test_status_reemitted_when_busy_app_changes():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    activity.busy(clock)
    assert wd.tick().kind == VerdictKind.PHASE_CHANGED
    clock.now += 1
    assert wd.tick().kind == VerdictKind.CONTINUE
    clock.now += 2
    activity.busy(clock, app_id=4183110, name="Steam Linux Runtime 4.0")
    verdict = wd.tick()
    assert verdict.kind == VerdictKind.PHASE_CHANGED
    assert "Steam Linux Runtime 4.0" in waiting_detail(verdict)


def test_activity_reader_is_throttled():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    for _ in range(10):
        clock.now += 0.2
        wd.tick()
    assert activity.calls == 1
    clock.now += 2
    wd.tick()
    assert activity.calls == 2


# -- downloading and stall ---------------------------------------------------


def test_stall_after_fifteen_minutes_without_progress():
    wd, clock, _ = make()
    wd.on_item_event(item(A, total=GB))
    wd.on_item_event(item(A, bytes_=1000, total=GB, downloading=True, pending=False))
    assert wd.tick().phase == WatchdogPhase.DOWNLOADING
    assert run_until(wd, clock, 899).kind != VerdictKind.TIMEOUT
    verdict = run_until(wd, clock, 901)
    assert verdict.reason == TimeoutReason.STALLED
    assert "for 15 minutes" in timeout_message(verdict)


@pytest.mark.parametrize(
    "change",
    [
        {"bytes_": 2000},
        {"disk": 5000},
        {"ready": True, "installed": True, "downloading": False},
    ],
)
def test_progress_kinds_reset_the_stall_timer(change):
    wd, clock, _ = make(ids=(A, B))
    wd.on_item_event(item(A, bytes_=1000, total=GB, downloading=True, pending=False))
    wd.on_item_event(item(B, bytes_=1000, total=GB, downloading=True, pending=False))
    wd.tick()
    run_until(wd, clock, 800)
    fields = dict(bytes_=1000, total=GB, downloading=True, pending=False)
    fields.update(change)
    wd.on_item_event(item(A, **fields))
    assert run_until(wd, clock, 1600).kind != VerdictKind.TIMEOUT
    assert run_until(wd, clock, 1701).reason == TimeoutReason.STALLED


def test_unpacking_with_growing_disk_size_does_not_stall():
    wd, clock, _ = make()
    wd.on_item_event(item(A, bytes_=GB, total=GB, downloading=True, pending=False))
    wd.tick()
    disk = 0
    # Bytes complete, no byte progress for 28 min, but the disk size grows.
    while clock.now < 1700:
        clock.now += 60
        disk += 10_000_000
        wd.on_item_event(item(A, bytes_=GB, total=GB, disk=disk, downloading=False, pending=False))
        assert wd.tick().kind != VerdictKind.TIMEOUT


def test_first_event_already_downloading_counts_as_started():
    wd, clock, _ = make()
    wd.on_item_event(item(A, bytes_=500, total=GB, downloading=True, pending=False))
    assert wd.tick().phase == WatchdogPhase.DOWNLOADING


def test_events_for_other_ids_and_types_are_ignored():
    wd, clock, _ = make()
    wd.on_item_event({"type": "state", "id": A})
    wd.on_item_event(item(999, bytes_=10, downloading=True))
    wd.on_item_event("junk")
    assert wd.tick().phase == WatchdogPhase.STARTING


def test_all_ready_never_times_out():
    wd, clock, _ = make()
    wd.on_item_event(item(A, ready=True, installed=True, pending=False))
    assert run_until(wd, clock, 5000).kind == VerdictKind.CONTINUE


def test_timeout_latches():
    wd, clock, _ = make()
    first = run_until(wd, clock, 601)
    wd.on_item_event(item(A, bytes_=10, downloading=True, pending=False))
    clock.now += 1
    assert wd.tick() is first


# -- back to waiting mid-download -------------------------------------------


def test_returns_to_waiting_when_another_app_takes_over():
    wd, clock, activity = make(ids=(A, B))
    wd.on_item_event(item(A, bytes_=10, total=GB, downloading=True, pending=False))
    wd.on_item_event(item(B))
    wd.tick()
    # A finishes; B sits queued behind a DayZ app update.
    wd.on_item_event(item(A, bytes_=GB, total=GB, ready=True, installed=True, pending=False))
    activity.busy(clock, app_id=221100, name="DayZ", workshop=False)
    clock.now += 2
    verdict = wd.tick()
    assert verdict.phase == WatchdogPhase.WAITING_FOR_STEAM
    assert waiting_detail(verdict) == "Steam is updating DayZ. Your mods will download after."
    while clock.now < 1500:
        clock.now += 1
        if int(clock.now) % 30 == 0:
            activity.busy(clock, app_id=221100, name="DayZ", workshop=False)
        assert wd.tick().kind != VerdictKind.TIMEOUT


def test_dayz_workshop_job_mid_download_does_not_excuse_a_stall():
    wd, clock, activity = make()
    wd.on_item_event(item(A, bytes_=10, total=GB, downloading=True, pending=False))
    wd.tick()
    wd.on_item_event(item(A, bytes_=10, total=GB, downloading=False, pending=True))
    while clock.now < 905:
        clock.now += 1
        if int(clock.now) % 30 == 0:
            activity.busy(clock, app_id=221100, name="DayZ", workshop=True)
        verdict = wd.tick()
        if verdict.kind == VerdictKind.TIMEOUT:
            break
    assert verdict.reason == TimeoutReason.STALLED


# -- size-based cap ----------------------------------------------------------


def feed_steady(wd, clock, item_id, total, rate_bps, until, step=10.0, start_bytes=0):
    """Feed a steady download until ``until`` (clock time)."""
    done = start_bytes
    while clock.now < until:
        clock.now += step
        done = min(total, done + int(rate_bps * step))
        wd.on_item_event(item(item_id, bytes_=done, total=total, downloading=True, pending=False))
        verdict = wd.tick()
        if verdict.kind == VerdictKind.TIMEOUT:
            return verdict
    return None


def start_download(wd, item_id, total):
    wd.on_item_event(item(item_id, total=total))
    wd.on_item_event(item(item_id, bytes_=1, total=total, downloading=True, pending=False))
    wd.tick()


def test_only_minimum_cap_before_rate_sample():
    wd, clock, _ = make()
    start_download(wd, A, 20 * GB)
    assert wd.cap_deadline == pytest.approx(1800)
    feed_steady(wd, clock, A, 20 * GB, 2_500_000, 110)
    assert wd.rate_bps is None
    assert wd.cap_deadline == pytest.approx(1800)


@pytest.mark.parametrize(
    ("total", "mbit", "expected_cap"),
    [
        (1 * GB, 50, 1800),
        (3 * GB, 50, 1800),
        (10 * GB, 50, 3200),
        (20 * GB, 20, 16000),
    ],
)
def test_worked_examples(total, mbit, expected_cap):
    wd, clock, _ = make()
    start_download(wd, A, total)
    rate = mbit * 1_000_000 / 8
    feed_steady(wd, clock, A, total, rate, 130)
    assert wd.rate_bps == pytest.approx(rate, rel=0.02)
    assert wd.cap_deadline == pytest.approx(expected_cap, rel=0.02)


def test_rate_floor_limits_the_cap():
    wd, clock, _ = make()
    start_download(wd, A, 10 * GB)
    feed_steady(wd, clock, A, 10 * GB, 10_000, 130)  # 80 kbit/s trickle
    assert wd.rate_bps == 250_000
    assert wd.cap_deadline == pytest.approx(2 * 10 * GB / 250_000)


def test_frozen_rate_ignores_later_slowdown_and_cap_fires():
    wd, clock, _ = make()
    start_download(wd, A, 10 * GB)
    rate = 50_000_000 / 8
    feed_steady(wd, clock, A, 10 * GB, rate, 130)
    frozen, deadline = wd.rate_bps, wd.cap_deadline
    # Slows to a crawl but keeps making progress, so no stall.
    verdict = feed_steady(wd, clock, A, 10 * GB, 300_000, 5000, start_bytes=int(rate * 130))
    assert wd.rate_bps == frozen
    assert verdict is not None and verdict.reason == TimeoutReason.CAP_REACHED
    assert clock.now == pytest.approx(deadline, abs=10)
    message = timeout_message(verdict)
    assert "10.0 GB at about 50 Mbit/s" in message


def test_cap_moves_later_only_when_known_bytes_grow():
    wd, clock, _ = make(ids=(A, B))
    wd.on_item_event(item(B))
    start_download(wd, A, 10 * GB)
    rate = 50_000_000 / 8
    feed_steady(wd, clock, A, 10 * GB, rate, 130)
    first = wd.cap_deadline
    # B's size becomes known when Steam starts it.
    wd.on_item_event(item(B, bytes_=0, total=5 * GB, downloading=False, pending=True))
    assert wd.cap_deadline == pytest.approx(first + 2 * 5 * GB / rate)
    later = wd.cap_deadline
    # Sizes never shrink the cap.
    wd.on_item_event(item(B, bytes_=0, total=1, downloading=False, pending=True))
    assert wd.cap_deadline == later


def test_cap_runs_only_from_download_start():
    wd, clock, activity = make()
    wd.on_item_event(item(A))
    # 45 min waiting behind another app: no cap yet.
    while clock.now < 2700:
        clock.now += 1
        if int(clock.now) % 30 == 0:
            activity.busy(clock)
        assert wd.tick().kind != VerdictKind.TIMEOUT
    assert wd.cap_deadline is None
    wd.on_item_event(item(A, bytes_=1, total=GB, downloading=True, pending=False))
    assert wd.cap_deadline == pytest.approx(clock.now + 1800)


def test_completion_with_reset_counters_credits_remaining_bytes():
    wd, clock, _ = make(ids=(A, B))
    wd.on_item_event(item(B))
    start_download(wd, A, 1 * GB)
    clock.now += 60
    wd.on_item_event(item(A, bytes_=0, total=GB, ready=True, installed=True, pending=False))
    clock.now += 60
    wd.tick()
    # Should have measured roughly GB over 120 s, not 0.
    assert wd.rate_bps == pytest.approx(GB / 120, rel=0.05)


def test_message_fallback_for_unknown_reason():
    from dzll_launcher.download_watchdog import WatchdogVerdict

    verdict = WatchdogVerdict(VerdictKind.TIMEOUT, WatchdogPhase.DOWNLOADING)
    assert timeout_message(verdict) == "Mod download failed"
