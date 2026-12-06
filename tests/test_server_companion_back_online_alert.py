"""The Server Companion online alert must send the desktop notification.

Window-level tests stub ``_server_companion_alert_back_online``, so this
checks the real method: it plays the online sound and then always sends the
"Server back online" notification, whatever the sound result.
"""

from types import SimpleNamespace

import pytest

from dzll_launcher import server_companion_audio
from dzll_launcher.window import DZLLWindow


class FakeNotification:
    def __init__(self, title):
        self.title = title
        self.body = None

    @classmethod
    def new(cls, title):
        return cls(title)

    def set_body(self, body):
        self.body = body


class FakeApp:
    def __init__(self):
        self.sent = []

    def send_notification(self, notification_id, notification):
        self.sent.append((notification_id, notification.title, notification.body))


def alert_host(app, sound_result):
    events = []

    def play():
        events.append("sound")
        return sound_result

    host = SimpleNamespace(
        _debug_server_companion_alert=lambda _message: None,
        _server_companion_alert_server_label=lambda _snapshot=None: "'Server X'",
        _play_server_companion_online_sound=play,
        _set_server_companion_alert_audio_status=lambda message: events.append(("status", message)),
        get_application=lambda: app,
    )
    return host, events


@pytest.fixture(autouse=True)
def fake_notification(monkeypatch):
    monkeypatch.setattr(server_companion_audio.Gio, "Notification", FakeNotification)


@pytest.mark.parametrize("sound_result", [
    (True, None),
    (False, "Alert audio unavailable: install FFmpeg / ffplay"),
    (False, "Alert audio file missing"),
])
@pytest.mark.parametrize("alert_type", [
    "back online",
    "query-visible rejoin",
    "scheduled restart recovery",
])
def test_back_online_alert_sends_desktop_notification(sound_result, alert_type):
    app = FakeApp()
    host, events = alert_host(app, sound_result)

    DZLLWindow._server_companion_alert_back_online(
        host, {"name": "Server X", "online": True}, alert_type=alert_type
    )

    assert app.sent == [
        (server_companion_audio.BACK_ONLINE_NOTIFICATION_ID, "Server back online", "Server X")
    ]
    ok, message = sound_result
    assert events == ["sound", ("status", None if ok else message)]


def test_back_online_alert_without_application_does_not_raise():
    host, events = alert_host(None, (True, None))

    DZLLWindow._server_companion_alert_back_online(host, {"name": "Server X"})

    assert events == ["sound", ("status", None)]
