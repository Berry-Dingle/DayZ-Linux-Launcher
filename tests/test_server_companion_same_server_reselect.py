"""Re-selecting the server that is already being polled keeps its session.

DayZ starting after a Join re-selects the join target. When that is the
monitored server, a new poll generation used to start a new monitoring
session, which ended a restart still in progress as ``SERVER_SWITCH``
(learning-ineligible) and lost its DB-seed confirmation.
"""

from collections import deque
from types import MethodType, SimpleNamespace

import pytest

from dzll_launcher import companion_restart_phase2_detection as detection
from dzll_launcher import companion_restart_phase2_runtime as runtime
from dzll_launcher import window as window_module
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow

A_IP, A_GPORT, A_QPORT = "198.51.100.20", 2302, 2303
A = f"{A_IP}:{A_GPORT}"
BASE = 1_780_000_000.0


def _server(ip=A_IP, gport=A_GPORT, qport=A_QPORT):
    obj = ServerObject()
    obj.ip = ip
    obj.gport = gport
    obj.qport = qport
    return obj


class _Executor:
    def __init__(self):
        self.jobs = []

    def submit(self, job):
        self.jobs.append(job)


@pytest.fixture
def host(monkeypatch, tmp_path):
    monkeypatch.setattr(window_module.GLib, "timeout_add_seconds", lambda *_a: 99)
    monkeypatch.setattr(window_module.GLib, "source_remove", lambda *_a: True)
    monkeypatch.setattr(
        window_module.server_companion_state, "snapshot_from_obj",
        lambda obj: {"ip": obj.ip, "qport": obj.qport, "online": True},
    )
    saved = []
    monkeypatch.setattr(window_module, "save_last_companion_server", saved.append)
    monkeypatch.setattr(
        DZLLWindow, "_surface_restart_learning_persistence_notice",
        lambda _self: False,
    )
    monkeypatch.setattr(
        DZLLWindow, "_close_server_companion_connectivity_incident",
        lambda _self, _reason: None,
    )
    learning = runtime.Phase2RestartRuntime.initialize(
        active_path=tmp_path / "phase2.json",
        legacy_path=tmp_path / "legacy.json",
        now=BASE,
        app_session_id="app",
        generation_id="11111111-1111-4111-8111-111111111111",
    )
    ended = []
    host = SimpleNamespace(
        settings={"show_server_companion": True},
        saved=saved,
        ended=ended,
        _server_companion_poll_token=1,
        _server_companion_poll_inflight=False,
        _server_companion_poll_paused=False,
        _server_companion_poll_timer_id=0,
        _server_companion_poll_interval_secs=10,
        _server_companion_snapshot=None,
        _server_companion_obj=None,
        _last_server_companion_saved={},
        _server_companion_observation_samples=deque(),
        _server_companion_recovery_candidate=None,
        _server_companion_recovery_confirmation_inflight=False,
        server_companion_panel=None,
        _hi_executor=_Executor(),
        _companion_restart_phase2=learning,
        _server_companion_should_poll=lambda: True,
        _cancel_server_companion_recovery_confirmation=lambda: None,
        _cancel_server_companion_pending_recovery_alert=lambda: None,
        _record_server_companion_monitor_ended=(
            lambda reason, *_a, **_k: ended.append(reason)
        ),
        _refresh_server_companion_monitor_highlight=lambda: None,
        _debug_server_companion_alert=lambda *_a: None,
        _server_companion_poll_tick=lambda: True,
    )
    for name in (
        "set_server_companion_server",
        "_start_server_companion_polling",
        "_submit_server_companion_poll",
        "_set_server_companion_poll_interval",
        "_server_companion_restart_learning_key",
        "_record_server_companion_monitor_started",
        "_safe_positive_int",
    ):
        setattr(host, name, MethodType(getattr(DZLLWindow, name), host))
    return host


def _ingest(host, at, info):
    return host._companion_restart_phase2.ingest_live_result(
        A,
        poll_generation=host._server_companion_poll_token,
        info=info,
        wall_at=BASE + at,
        monotonic_at=at,
    )


def _start_outage(host):
    for at in (0, 10):
        assert _ingest(host, at, {"ok": True, "players": 12, "max_players": 60, "queue": 0}).accepted
    for at in (20, 23):
        assert _ingest(host, at, {"ok": False, "err": "timeout"}).accepted
    episode = host._companion_restart_phase2._servers[A].engine.active_episode
    assert episode is not None
    return episode


def test_reselecting_the_polled_server_keeps_session_and_restart(host):
    host.set_server_companion_server(_server(), persist=False)
    token = host._server_companion_poll_token
    learning = host._companion_restart_phase2
    session = learning.active_monitoring_session_id(A)
    sessions = len(learning._servers[A].monitoring_sessions)
    episode = _start_outage(host)
    jobs = len(host._hi_executor.jobs)

    # DayZ started after joining the monitored server.
    rejoined = _server()
    host.set_server_companion_server(rejoined)

    assert host._server_companion_poll_token == token
    assert learning.active_monitoring_session_id(A) == session
    assert len(learning._servers[A].monitoring_sessions) == sessions
    assert learning._servers[A].engine.active_episode is episode
    assert not any(
        event.lifecycle_interruption is detection.LifecycleMarker.SERVER_SWITCH
        for event in learning._servers[A].events
    )
    assert host.ended == []
    assert host._server_companion_obj is rejoined
    assert host.saved and host._last_server_companion_saved == host.saved[-1]
    assert len(host._hi_executor.jobs) == jobs
    # Polling continues on the same generation.
    assert _ingest(host, 26, {"ok": False, "err": "timeout"}).accepted


def test_reselecting_a_paused_server_still_starts_a_new_session(host):
    host.set_server_companion_server(_server(), persist=False)
    token = host._server_companion_poll_token
    learning = host._companion_restart_phase2
    first = learning.active_monitoring_session_id(A)
    # The play/pause button records a pause and stops polling.
    learning.end_monitoring(
        A, marker=detection.LifecycleMarker.PAUSE, wall_at=BASE + 5, monotonic_at=5
    )
    host._server_companion_poll_paused = True

    host.set_server_companion_server(_server(), persist=False)

    assert host._server_companion_poll_token == token + 1
    assert host._server_companion_poll_paused is False
    second = learning.active_monitoring_session_id(A)
    assert second and second != first


def test_selecting_a_different_server_still_switches(host):
    host.set_server_companion_server(_server(), persist=False)
    token = host._server_companion_poll_token

    host.set_server_companion_server(_server(ip="198.51.100.21"), persist=False)

    assert host._server_companion_poll_token == token + 1
    assert host.ended == ["server_switch"]
    assert host._companion_restart_phase2.active_monitoring_session_id("198.51.100.21:2302")
