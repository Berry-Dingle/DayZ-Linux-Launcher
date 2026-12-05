"""Selecting a server while a poll is in flight must not stop polling.

The stale poll's result is discarded by its token without clearing the
in-flight flag, so selection has to clear it; otherwise every later poll is
skipped and the panel (countdown included) freezes.
"""
from collections import deque
from types import MethodType, SimpleNamespace

from dzll_launcher import window as window_module
from dzll_launcher.ui_row import ServerObject
from dzll_launcher.window import DZLLWindow


def _server(ip="198.51.100.20", gport=2302, qport=2303):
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


def _host(monkeypatch):
    monkeypatch.setattr(window_module.GLib, "timeout_add_seconds", lambda *_a: 99)
    monkeypatch.setattr(window_module.GLib, "source_remove", lambda *_a: True)
    monkeypatch.setattr(window_module.server_companion_state, "snapshot_from_obj",
                        lambda obj: {"ip": obj.ip, "qport": obj.qport, "online": True})
    host = SimpleNamespace(
        _server_companion_poll_token=1,
        _server_companion_poll_inflight=False,
        _server_companion_poll_timer_id=0,
        _server_companion_poll_interval_secs=10,
        _server_companion_snapshot=None,
        _server_companion_obj=None,
        _server_companion_observation_samples=deque(),
        _server_companion_recovery_candidate=None,
        _server_companion_recovery_confirmation_inflight=False,
        server_companion_panel=None,
        _hi_executor=_Executor(),
        _companion_restart_phase2=None,
        _server_companion_should_poll=lambda: True,
        _server_companion_restart_learning_key=lambda: None,
        _cancel_server_companion_recovery_confirmation=lambda: None,
        _cancel_server_companion_pending_recovery_alert=lambda: None,
        _record_server_companion_monitor_ended=lambda *_a, **_k: None,
        _record_server_companion_monitor_started=lambda *_a: None,
        _refresh_server_companion_monitor_highlight=lambda: None,
        _debug_server_companion_alert=lambda *_a: None,
        _server_companion_poll_tick=lambda: True,
    )
    for name in (
        "set_server_companion_server",
        "_start_server_companion_polling",
        "_submit_server_companion_poll",
        "_set_server_companion_poll_interval",
        "_apply_server_companion_live_result",
    ):
        setattr(host, name, MethodType(getattr(DZLLWindow, name), host))
    return host


def test_selecting_a_server_during_an_inflight_poll_keeps_polling(monkeypatch):
    host = _host(monkeypatch)
    # A poll for the current token is in flight when the user picks a server.
    host._server_companion_poll_inflight = True
    stale_token = host._server_companion_poll_token

    host.set_server_companion_server(_server(), persist=False)

    # The new server is polled at once instead of waiting on the stale poll.
    assert host._server_companion_poll_token == stale_token + 1
    assert len(host._hi_executor.jobs) == 1
    assert host._server_companion_poll_inflight is True

    # The stale result is discarded by its token and leaves the new poll's
    # in-flight state alone.
    assert DZLLWindow._apply_server_companion_live_result(
        host, stale_token, {"ok": True}
    ) is False
    assert host._server_companion_poll_inflight is True
