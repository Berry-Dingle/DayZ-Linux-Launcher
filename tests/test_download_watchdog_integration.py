"""Phase 2: the download watchdog and the Steam start wait in the backend."""

import io
import json
import queue
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dzll_launcher import steam_client_mods, steam_native, steam_ugc_backend
from dzll_launcher.download_watchdog import (
    HELPER_BACKSTOP_S,
    STEAM_START_TIMEOUT_MESSAGE,
    SteamStartWatch,
    StartTimeout,
    TimeoutReason,
    VerdictKind,
    WatchdogPhase,
    WatchdogVerdict,
)
from dzll_launcher.steam_content_log import BootstrapStage, BootstrapStatus, JobPhase, SteamActivity

MOD_ID = 424242


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeTime:
    """The real ``time`` module with a controllable ``monotonic``."""

    def __init__(self, clock):
        self.monotonic = clock

    def __getattr__(self, name):
        return getattr(time, name)


class ExpiringWatchdog:
    """Times out after ``after`` ticks."""

    def __init__(self, after=3):
        self.after = after
        self.ticks = 0

    def tick(self):
        self.ticks += 1
        kind = VerdictKind.TIMEOUT if self.ticks >= self.after else VerdictKind.CONTINUE
        return WatchdogVerdict(kind, WatchdogPhase.DOWNLOADING, reason=TimeoutReason.STALLED)


# -- cooperative session ------------------------------------------------------


class QueueStdout:
    def __init__(self):
        self.lines = queue.Queue()

    def push(self, event):
        self.lines.put(json.dumps(event) + "\n")

    def close(self):
        self.lines.put(None)

    def __iter__(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line


class SilentDownloadProcess:
    """Accepts subscribe_download and then says nothing until cancelled."""

    def __init__(self, temp_dir):
        self.pid = 7400
        self.returncode = None
        self.stdout = QueueStdout()
        self.stderr = io.StringIO("")
        self.commands = []
        self.stdin = SimpleNamespace(write=self.write, flush=lambda: None, close=lambda: None)
        self.stdout.push({"type": "session_starting", "request_id": None,
                          "helper_pid": self.pid, "temp_dir": str(temp_dir)})
        self.stdout.push({"type": "session_ready", "request_id": None, "helper_pid": self.pid})

    def write(self, raw):
        message = json.loads(raw)
        self.commands.append(message)
        request_id = message["request_id"]
        command = message["command"]
        if command == "subscribe_download":
            self.stdout.push({"type": "command_accepted", "request_id": request_id, "command": command})
        elif command == "cancel":
            self.stdout.push({"type": "cancellation_ack", "request_id": request_id,
                              "target_request_id": message["target_request_id"]})
            self.stdout.push({"type": "command_result", "request_id": message["target_request_id"],
                              "ok": False, "cancelled": True})
        elif command == "shutdown":
            self.stdout.push({"type": "command_accepted", "request_id": request_id, "command": command})
            self.stdout.push({"type": "shutdown_complete", "request_id": request_id, "ok": True,
                              "reason": "shutdown", "steamapi_shutdown": True, "temp_cleanup": True})
            self.returncode = 0
            self.stdout.close()
        return len(raw)

    def poll(self):
        return self.returncode

    def wait(self, timeout):
        if self.returncode is None:
            raise steam_ugc_backend.subprocess.TimeoutExpired("session", timeout)
        return self.returncode

    def terminate(self):
        self.returncode = -15
        self.stdout.close()

    def kill(self):
        self.returncode = -9
        self.stdout.close()


def test_cooperative_watchdog_timeout_sends_timeout_cancel_with_cleanup_ids(monkeypatch):
    appid_dir = Path(tempfile.mkdtemp(prefix="dzll_steam_ugc_watchdog_"))
    process = SilentDownloadProcess(appid_dir)
    monkeypatch.setattr(steam_ugc_backend.subprocess, "Popen", lambda *_a, **_k: process)
    session = steam_ugc_backend.CooperativeUGCSession()
    watchdog = ExpiringWatchdog(after=3)
    ok, _rc = session.run_command(
        "subscribe-download",
        timeout=HELPER_BACKSTOP_S,
        mod_ids=[11, 22],
        cancel_cleanup_ids=[22, 99],
        watchdog=watchdog,
    )
    assert ok is False
    request = next(m for m in process.commands if m["command"] == "subscribe_download")
    assert request["timeout"] == HELPER_BACKSTOP_S
    cancels = [m for m in process.commands if m["command"] == "cancel"]
    assert len(cancels) == 1
    assert cancels[0]["request_id"].startswith("timeout-cancel")
    assert cancels[0]["target_request_id"] == request["request_id"]
    # Same approved cleanup IDs as the old deadline path (only command IDs).
    assert cancels[0]["cleanup_item_ids"] == [22]
    assert watchdog.ticks == 3
    session.close()
    assert not appid_dir.exists()


def test_cooperative_without_watchdog_keeps_the_deadline(monkeypatch):
    appid_dir = Path(tempfile.mkdtemp(prefix="dzll_steam_ugc_watchdog_"))
    process = SilentDownloadProcess(appid_dir)
    monkeypatch.setattr(steam_ugc_backend.subprocess, "Popen", lambda *_a, **_k: process)
    session = steam_ugc_backend.CooperativeUGCSession()
    started = time.monotonic()
    ok, _rc = session.run_command("subscribe-download", timeout=0.3, mod_ids=[11])
    assert ok is False
    assert time.monotonic() - started < 3
    cancels = [m for m in process.commands if m["command"] == "cancel"]
    assert len(cancels) == 1 and cancels[0]["request_id"].startswith("timeout-cancel")
    session.close()


# -- one-shot process path ----------------------------------------------------


def test_one_shot_watchdog_timeout_stops_the_helper(monkeypatch):
    process = SilentDownloadProcess(Path(tempfile.gettempdir()))
    monkeypatch.setattr(steam_ugc_backend.subprocess, "Popen", lambda *_a, **_k: process)
    watchdog = ExpiringWatchdog(after=2)
    ok, rc = steam_ugc_backend._run_helper_json_lines(
        "subscribe-download", appid=221100, timeout=HELPER_BACKSTOP_S, mod_ids=[11],
        strict_native_environment=True, watchdog=watchdog,
    )
    assert ok is False
    assert rc == -15
    assert watchdog.ticks == 2


def test_helper_runner_passes_no_watchdog_kwarg_by_default(monkeypatch):
    seen = {}

    class Session:
        def run_command(self, command, **kwargs):
            seen.update(kwargs)
            return True, 0

    monkeypatch.setattr(steam_ugc_backend, "active_ugc_session", lambda: Session())
    steam_ugc_backend._run_helper_json_lines("state", appid=221100, timeout=5, mod_ids=[1])
    assert "watchdog" not in seen


# -- run_ugc_install ----------------------------------------------------------


def _install(monkeypatch, *, subscribe):
    calls = []
    progress = []
    clock = Clock()
    monkeypatch.setattr(steam_ugc_backend, "time", FakeTime(clock))
    monkeypatch.setattr(steam_ugc_backend, "_run_ugc_native_steam_preflight", lambda *_a, **_k: True)
    monkeypatch.setattr(steam_ugc_backend, "_cache_ugc_state", lambda *_a, **_k: None)
    monkeypatch.setattr(steam_ugc_backend, "active_ugc_session", lambda: None)
    monkeypatch.setattr(steam_ugc_backend._steam_content_log, "steam_log_paths", lambda *_a: None)
    initial = {
        "type": "item", "id": MOD_ID, "subscribed": False, "installed": False,
        "needs_update": False, "downloading": False, "download_pending": False,
        "state_names": [],
    }

    def helper(command, **kwargs):
        calls.append({"command": command, **{k: v for k, v in kwargs.items() if k != "on_event"}})
        if command == "state":
            kwargs["on_event"](dict(initial))
            return True, 0
        if command == "subscribe-download":
            kwargs["on_event"]({**initial, "type": "request", "subscribe_call_result": 1,
                                "download_requested": True})
            return subscribe(kwargs, clock, initial)
        if command == "unsubscribe":
            return True, 0
        raise AssertionError(command)

    monkeypatch.setattr(steam_ugc_backend, "_run_helper_json_lines", helper)
    result = steam_ugc_backend.run_ugc_install(
        [MOD_ID], progress_cb=progress.append, allow_start_steam=False,
        timeout=HELPER_BACKSTOP_S, download_watchdog=True,
    )
    return result, calls, progress


def test_install_stall_reports_reason_and_keeps_option_a_cleanup(monkeypatch):
    def subscribe(kwargs, clock, initial):
        watchdog = kwargs["watchdog"]
        kwargs["on_event"]({**initial, "download_pending": True, "total_bytes": 10**9})
        kwargs["on_event"]({**initial, "downloading": True, "download_bytes": 5000,
                            "total_bytes": 10**9})
        while True:
            clock.now += 30
            if watchdog.tick().kind == VerdictKind.TIMEOUT:
                return False, None

    result, calls, progress = _install(monkeypatch, subscribe=subscribe)
    assert result is False
    sub = next(c for c in calls if c["command"] == "subscribe-download")
    assert sub["timeout"] == HELPER_BACKSTOP_S
    assert sub["cancel_cleanup_ids"] == [MOD_ID]
    # Option A: the newly subscribed, unfinished mod is still unsubscribed.
    assert any(c["command"] == "unsubscribe" and c["mod_ids"] == [MOD_ID] for c in calls)
    errors = [e for e in progress if e.get("type") == "error"]
    assert len(errors) == 1
    assert errors[0]["reason"] == "stalled"
    assert errors[0]["message"].startswith("Steam stopped downloading your mods for 15 minutes")
    done_index = next(i for i, e in enumerate(progress) if e.get("type") == "done")
    assert progress.index(errors[0]) < done_index


def test_install_not_started_reports_phase_and_reason(monkeypatch):
    def subscribe(kwargs, clock, initial):
        watchdog = kwargs["watchdog"]
        kwargs["on_event"]({**initial, "download_pending": True})
        while True:
            clock.now += 30
            if watchdog.tick().kind == VerdictKind.TIMEOUT:
                return False, None

    result, _calls, progress = _install(monkeypatch, subscribe=subscribe)
    assert result is False
    busy = [e for e in progress if e.get("type") == "steam_busy"]
    assert busy and busy[0]["phase"] == "not_started"
    assert busy[0]["message"] == "Steam hasn't started your mods yet."
    error = next(e for e in progress if e.get("type") == "error")
    assert error["reason"] == "steam_not_started"
    assert "within 10 minutes" in error["message"]


def test_install_success_has_no_timeout_event(monkeypatch):
    def subscribe(kwargs, clock, initial):
        watchdog = kwargs["watchdog"]
        kwargs["on_event"]({**initial, "downloading": True, "download_bytes": 1, "total_bytes": 10})
        clock.now += 5
        watchdog.tick()
        kwargs["on_event"]({**initial, "installed": True, "install_folder": None})
        kwargs["on_event"]({"type": "done", "ok": True, "ready": [MOD_ID]})
        return True, 0

    result, calls, progress = _install(monkeypatch, subscribe=subscribe)
    assert result is True
    assert not any(e.get("type") == "error" for e in progress)
    assert not any(c["command"] == "unsubscribe" for c in calls)


def test_install_without_watchdog_passes_no_watchdog(monkeypatch):
    calls = []
    monkeypatch.setattr(steam_ugc_backend, "_run_ugc_native_steam_preflight", lambda *_a, **_k: True)
    monkeypatch.setattr(steam_ugc_backend, "_cache_ugc_state", lambda *_a, **_k: None)

    def helper(command, **kwargs):
        calls.append((command, dict(kwargs)))
        if command == "state":
            kwargs["on_event"]({"type": "item", "id": MOD_ID, "subscribed": True,
                                "installed": False, "needs_update": False,
                                "downloading": False, "download_pending": False})
            return True, 0
        return False, 1

    monkeypatch.setattr(steam_ugc_backend, "_run_helper_json_lines", helper)
    steam_ugc_backend.run_ugc_install([MOD_ID], allow_start_steam=False, timeout=50)
    sub = next(kwargs for command, kwargs in calls if command == "subscribe-download")
    assert "watchdog" not in sub and sub["timeout"] == 50


def test_steam_client_install_enables_watchdog_with_backstop(monkeypatch):
    seen = {}

    def fake_install(ids, **kwargs):
        seen.update(kwargs)
        return True

    monkeypatch.setattr(steam_client_mods, "run_ugc_install", fake_install)
    assert steam_client_mods.run_steam_client_install(workshop_dir="/x", mod_ids=[MOD_ID])
    assert seen["download_watchdog"] is True
    assert seen["timeout"] == HELPER_BACKSTOP_S == 12 * 3600
    assert not hasattr(steam_client_mods, "STEAM_CLIENT_STALL_TIMEOUT_S")


def test_timeout_message_reaches_steam_client_failure_log(monkeypatch):
    logged = []

    def fake_install(ids, **kwargs):
        kwargs["progress_cb"]({"type": "error", "reason": "stalled", "message": "Steam stopped X"})
        return False

    monkeypatch.setattr(steam_client_mods, "run_ugc_install", fake_install)
    assert not steam_client_mods.run_steam_client_install(
        workshop_dir="/x", mod_ids=[MOD_ID], log_fn=logged.append,
    )
    assert "[Steam UGC] Failed: Steam stopped X" in logged


# -- Steam start watch (stage A) ----------------------------------------------


class Boot:
    def __init__(self):
        self.status = BootstrapStatus(None, None)

    def __call__(self):
        return self.status

    def line(self, clock, stage, done=0, total=0):
        self.status = BootstrapStatus(stage, clock.now, done, total)


def test_start_watch_keeps_waiting_while_steam_updates_itself():
    clock = Clock(0.0)
    boot = Boot()
    watch = SteamStartWatch(clock=clock, read_bootstrap=boot)
    # Steam self-update for 5 minutes, process not detected, lines every 10 s.
    while clock.now < 300:
        clock.now += 10
        boot.line(clock, BootstrapStage.DOWNLOADING, int(clock.now * 500), 424455)
        verdict = watch.observe(process_running=False)
        assert verdict.timeout is None
    assert verdict.detail.startswith("Steam is updating itself (")
    boot.line(clock, BootstrapStage.INSTALLING)
    assert watch.observe(process_running=False).detail == "Steam is installing its update…"


def test_start_watch_fails_after_quiet_without_process():
    clock = Clock(0.0)
    watch = SteamStartWatch(clock=clock)
    clock.now = 119
    assert watch.observe(process_running=False).timeout is None
    clock.now = 121
    verdict = watch.observe(process_running=False)
    assert verdict.timeout == StartTimeout.QUIET


def test_start_watch_running_steam_waits_for_login_until_cap():
    clock = Clock(0.0)
    watch = SteamStartWatch(clock=clock)
    verdict = None
    while clock.now < 899:
        clock.now += 3
        verdict = watch.observe(process_running=True, probe_error=("init_failed", "x"))
        if clock.now >= 900:
            break
        assert verdict.timeout is None
    assert verdict.detail == "If Steam is showing a login window, log in to continue."
    clock.now = 900
    assert watch.observe(process_running=True).timeout == StartTimeout.CAP


def test_start_watch_activity_kinds_reset_quiet():
    clock = Clock(0.0)
    content = SteamActivity(None, None, None, False, None)
    holder = {"content": content}
    watch = SteamStartWatch(clock=clock, read_content=lambda: holder["content"])
    watch.observe(process_running=False, probe_error=("a", "1"))
    clock.now = 100
    watch.observe(process_running=False, probe_error=("b", "2"))  # probe changed
    clock.now = 200
    assert watch.observe(process_running=False, probe_error=("b", "2")).timeout is None
    holder["content"] = SteamActivity(4628710, "Proton 11.0", JobPhase.VERIFYING, False, 210.0)
    clock.now = 210
    verdict = watch.observe(process_running=False, probe_error=("b", "2"))
    assert verdict.timeout is None and verdict.detail == "Steam is updating Proton 11.0, please wait..."
    clock.now = 329
    assert watch.observe(process_running=False, probe_error=("b", "2")).timeout is None
    clock.now = 331
    assert watch.observe(process_running=False, probe_error=("b", "2")).timeout == StartTimeout.QUIET


def test_start_watch_process_appearing_counts_as_activity():
    clock = Clock(0.0)
    watch = SteamStartWatch(clock=clock)
    watch.observe(process_running=False)
    clock.now = 100
    # Activity, but nothing more specific than the heading: no detail.
    assert watch.observe(process_running=True).detail == ""


def test_start_watch_reader_errors_are_no_information():
    clock = Clock(0.0)

    def broken():
        raise OSError("boom")

    watch = SteamStartWatch(clock=clock, read_bootstrap=broken, read_content=broken)
    clock.now = 121
    assert watch.observe(process_running=False).timeout == StartTimeout.QUIET


# -- preflight with the start watch -------------------------------------------


def _preflight_env(monkeypatch, *, clock, running, probe):
    monkeypatch.setattr(steam_ugc_backend, "time", FakeTime(clock))
    monkeypatch.setattr(steam_native, "is_flatpak_steam_running", lambda: False)
    monkeypatch.setattr(steam_native, "is_native_steam_running", running)
    monkeypatch.setattr(steam_ugc_backend, "_run_helper_json_lines", probe)

    def wait(_cancel, duration):
        clock.now += duration
        return True

    monkeypatch.setattr(steam_ugc_backend, "_cancel_aware_wait", wait)


def test_preflight_ready_steam_returns_at_first_probe(monkeypatch):
    clock = Clock()
    probes = []
    _preflight_env(monkeypatch, clock=clock, running=lambda: True,
                   probe=lambda *_a, **_k: probes.append(1) or (True, 0))
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: SteamStartWatch(clock=clock))
    assert steam_ugc_backend.wait_for_ugc_ready([7], launch_policy="wait_only")
    assert probes == [1]


def test_preflight_waits_past_sixty_seconds_while_bootstrap_works(monkeypatch):
    clock = Clock()
    boot = Boot()
    events = []
    probes = []

    def probe(*_a, **kwargs):
        probes.append(clock.now)
        clock.now += 1
        boot.line(clock, BootstrapStage.DOWNLOADING, int(clock.now), 424455)
        return clock.now - 1000 > 200, 2  # ready after ~200 s

    _preflight_env(monkeypatch, clock=clock, running=lambda: False, probe=probe)
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: SteamStartWatch(clock=clock, read_bootstrap=boot))
    assert steam_ugc_backend.wait_for_ugc_ready(
        [7], launch_policy="wait_only", progress_cb=events.append,
    )
    assert clock.now - 1000 > 60
    details = [e.get("detail") for e in events if e.get("detail")]
    assert any(d.startswith("Steam is updating itself") for d in details)
    assert events[-1]["reason"] == "ready"


def test_preflight_quiet_without_steam_fails_with_start_message(monkeypatch):
    clock = Clock()
    events = []
    _preflight_env(monkeypatch, clock=clock, running=lambda: False,
                   probe=lambda *_a, **_k: (False, 2))
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: SteamStartWatch(clock=clock))
    assert not steam_ugc_backend.wait_for_ugc_ready(
        [7], launch_policy="wait_only", progress_cb=events.append,
    )
    last = events[-1]
    assert last["reason"] == "steam_not_ready" and last["start_wait"] == "quiet"
    assert last["message"].startswith(STEAM_START_TIMEOUT_MESSAGE)
    assert 120 <= clock.now - 1000 < 140


def test_preflight_running_steam_waits_until_cap(monkeypatch):
    clock = Clock()
    events = []
    _preflight_env(monkeypatch, clock=clock, running=lambda: True,
                   probe=lambda *_a, **_k: (False, 2))
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: SteamStartWatch(clock=clock))
    assert not steam_ugc_backend.wait_for_ugc_ready(
        [7], launch_policy="wait_only", progress_cb=events.append,
    )
    assert events[-1]["start_wait"] == "cap"
    assert 900 <= clock.now - 1000 < 910
    assert any(
        e.get("detail") == "If Steam is showing a login window, log in to continue."
        for e in events
    )


def test_preflight_explicit_timeout_keeps_fixed_total(monkeypatch):
    clock = Clock()
    events = []
    _preflight_env(monkeypatch, clock=clock, running=lambda: True,
                   probe=lambda *_a, **_k: (False, 2))
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: pytest.fail("a fixed timeout must not use the start watch"))
    assert not steam_ugc_backend.wait_for_ugc_ready(
        [7], launch_policy="wait_only", progress_cb=events.append, timeout_s=10,
    )
    assert "start_wait" not in events[-1]
    assert events[-1]["message"].startswith("Steam did not become ready.")


def test_preflight_cancel_during_start_wait_is_unchanged(monkeypatch):
    import threading

    clock = Clock()
    cancel = threading.Event()
    events = []

    def probe(*_a, **_k):
        cancel.set()
        return False, 2

    _preflight_env(monkeypatch, clock=clock, running=lambda: True, probe=probe)
    monkeypatch.setattr(steam_ugc_backend, "_cancel_aware_wait",
                        lambda c, _d: not c.is_set())
    monkeypatch.setattr(steam_ugc_backend, "_steam_start_watch",
                        lambda: SteamStartWatch(clock=clock))
    assert not steam_ugc_backend.wait_for_ugc_ready(
        [7], launch_policy="wait_only", cancel_event=cancel, progress_cb=events.append,
    )
    assert events[-1]["reason"] == "cancelled"


def test_reporting_watchdog_survives_an_internal_error(monkeypatch):
    watch = steam_ugc_backend._ReportingDownloadWatchdog([1], log_paths=None)

    def broken():
        raise RuntimeError("bug")

    monkeypatch.setattr(watch._watchdog, "tick", broken)
    assert watch.tick().kind == VerdictKind.CONTINUE
    assert watch.timeout_event() is None


def test_start_watch_without_steam_or_activity_adds_no_detail():
    clock = Clock(0.0)
    watch = SteamStartWatch(clock=clock)
    clock.now = 10
    # The heading already says "Waiting for Steam…"; no repeated detail.
    assert watch.observe(process_running=False).detail == ""


def test_start_watch_running_steam_adds_no_detail_until_login_hint():
    clock = Clock(0.0)
    watch = SteamStartWatch(clock=clock)
    for now in (3, 30, 90, 119):
        clock.now = now
        assert watch.observe(process_running=True).detail == ""
    clock.now = 121
    assert watch.observe(process_running=True).detail.startswith("If Steam is showing a login window")
