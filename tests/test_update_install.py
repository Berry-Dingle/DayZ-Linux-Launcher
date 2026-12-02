"""In-app update, phase 3: the install that runs after DZLL has shut down.
No package manager or pkexec is ever run."""

import hashlib
import json
import os
import subprocess

import pytest

from dzll_launcher import app as app_module
from dzll_launcher import update_install as ui
from dzll_launcher import update_package as up


@pytest.fixture
def cache(tmp_path, monkeypatch):
    folder = tmp_path / "updates"
    (folder / "v9.9.9-beta").mkdir(parents=True)
    monkeypatch.setattr(up, "UPDATES_DIR", str(folder))
    monkeypatch.delenv(ui.TEST_RUNNER_ENV, raising=False)
    tools = {"pkexec", "dnf", "apt-get", "env", "pacman", "true"}
    monkeypatch.setattr(ui.shutil, "which", lambda n: f"/usr/bin/{n}" if n in tools else None)
    return folder


def _prepared(cache, kind="rpm", data=b"package-bytes"):
    path = cache / "v9.9.9-beta" / "p.pkg"
    path.write_bytes(data)
    return up.PreparedUpdate("v9.9.9-beta", kind, str(path), hashlib.sha256(data).hexdigest())


class FakeRun:
    def __init__(self, code=0, output=""):
        self.code, self.output, self.calls = code, output, []

    def __call__(self, argv, *, stdin, stdout, stderr, timeout, check):
        self.calls.append(argv)
        assert stdin is subprocess.DEVNULL and stderr is subprocess.STDOUT and check is False
        stdout.write(self.output)
        return subprocess.CompletedProcess(argv, self.code)


def test_install_argv_is_fixed_and_shell_free():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ui.shutil, "which", lambda n: f"/usr/bin/{n}")
        assert ui.install_argv("rpm", "/p.rpm") == ["/usr/bin/dnf", "install", "-y", "/p.rpm"]
        assert ui.install_argv("deb", "/p.deb") == [
            "/usr/bin/env", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "install", "-y", "/p.deb"]
        assert ui.install_argv("arch", "/p.zst") == ["/usr/bin/pacman", "-U", "--noconfirm", "/p.zst"]
        with pytest.raises(ValueError):
            ui.install_argv("snap", "/p")


@pytest.mark.parametrize("kind,tail", [
    ("rpm", ["/usr/bin/dnf", "install", "-y"]),
    ("deb", ["/usr/bin/env", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get", "install", "-y"]),
    ("arch", ["/usr/bin/pacman", "-U", "--noconfirm"]),
])
def test_install_runs_through_pkexec(cache, kind, tail):
    prepared = _prepared(cache, kind)
    run = FakeRun(0, "Complete!\n")
    outcome = ui.run_install(prepared, run=run, notify=lambda: None)
    assert outcome.status == ui.INSTALLED and outcome.exit_code == 0
    assert run.calls == [["/usr/bin/pkexec", *tail, prepared.path]]
    log = (cache / "install.log").read_text()
    assert log.startswith("$ /usr/bin/pkexec ") and "Complete!" in log


@pytest.mark.parametrize("code,output,status", [
    (126, "", ui.CANCELLED),
    (127, "Error executing command as another user: No authentication agent found.\n", ui.NO_AGENT),
    # KDE: Cancel on the prompt is 127 "Not authorized", not 126.
    (127, "Error executing command as another user: Not authorized\n\nThis incident has been reported.\n",
     ui.CANCELLED),
    (1, "Error: dependency problem\n", ui.FAILED),
])
def test_install_outcomes(cache, code, output, status):
    outcome = ui.run_install(_prepared(cache), run=FakeRun(code, output), notify=lambda: None)
    assert outcome.status == status
    assert outcome.exit_code == code


def test_install_refuses_a_changed_package(cache):
    prepared = _prepared(cache)
    with open(prepared.path, "ab") as fh:
        fh.write(b"x")
    run = FakeRun()
    assert ui.run_install(prepared, run=run, notify=lambda: None).status == ui.FILE_CHANGED
    assert run.calls == []


def test_install_refuses_a_package_outside_the_cache(cache, tmp_path):
    outside = tmp_path / "elsewhere.rpm"
    outside.write_bytes(b"data")
    prepared = up.PreparedUpdate("v9.9.9-beta", "rpm", str(outside), hashlib.sha256(b"data").hexdigest())
    assert ui.run_install(prepared, run=FakeRun(), notify=lambda: None).status == ui.FILE_CHANGED


def test_install_refuses_a_symlinked_package(cache, tmp_path):
    real = cache / "v9.9.9-beta" / "real.rpm"
    real.write_bytes(b"data")
    link = cache / "v9.9.9-beta" / "link.rpm"
    os.symlink(real, link)
    prepared = up.PreparedUpdate("v9.9.9-beta", "rpm", str(link), hashlib.sha256(b"data").hexdigest())
    assert ui.run_install(prepared, run=FakeRun(), notify=lambda: None).status == ui.FILE_CHANGED


def test_install_without_pkexec(cache, monkeypatch):
    monkeypatch.setattr(ui.shutil, "which", lambda n: None if n == "pkexec" else f"/usr/bin/{n}")
    run = FakeRun()
    assert ui.run_install(_prepared(cache), run=run, notify=lambda: None).status == ui.NO_PKEXEC
    assert run.calls == []


def test_dry_run_and_direct_test_runners(cache, monkeypatch):
    monkeypatch.setenv(ui.TEST_RUNNER_ENV, "dry-run")
    run = FakeRun()
    assert ui.run_install(_prepared(cache), run=run, notify=lambda: None).status == ui.DRY_RUN
    assert run.calls == [["/usr/bin/pkexec", "/usr/bin/true"]]

    monkeypatch.setenv(ui.TEST_RUNNER_ENV, "direct")
    run = FakeRun(126)
    prepared = _prepared(cache)
    assert ui.run_install(prepared, run=run, notify=lambda: None).status == ui.FAILED  # no pkexec codes
    assert run.calls == [["/usr/bin/dnf", "install", "-y", prepared.path]]


def test_install_never_raises(cache):
    def boom(*_a, **_k):
        raise subprocess.TimeoutExpired("dnf", 1)
    outcome = ui.run_install(_prepared(cache), run=boom, notify=lambda: None)
    assert outcome.status == ui.FAILED and outcome.exit_code is None
    assert "TimeoutExpired" in (cache / "install.log").read_text()


def test_result_is_written_and_taken_once(cache):
    prepared = _prepared(cache, "deb")
    ui.write_result(prepared, ui.InstallOutcome(ui.CANCELLED, 126))
    record = json.loads((cache / "result.json").read_text())
    assert record["status"] == ui.CANCELLED
    assert record["tag"] == "v9.9.9-beta"
    assert record["command"] == f"sudo apt install {prepared.path}"
    assert record["from_version"] == ui.APP_VERSION
    assert ui.take_result() == record
    assert ui.take_result() is None


def test_take_result_ignores_garbage(cache):
    (cache / "result.json").write_text("not json")
    assert ui.take_result() is None
    (cache / "result.json").write_text("[]")
    assert ui.take_result() is None


def test_installed_counts_only_when_running_the_new_version():
    record = {"status": ui.INSTALLED, "tag": "v0.7.0-beta"}
    assert ui.result_status(record, "v0.7.0-beta") == ui.INSTALLED
    assert ui.result_status(record, "v0.7.1") == ui.INSTALLED
    assert ui.result_status(record, "v0.6.0-beta") == ui.FAILED
    assert ui.result_status({"status": ui.CANCELLED, "tag": "v1.0.0"}) == ui.CANCELLED


def test_cleanup_keeps_the_result_and_log(cache):
    (cache / "result.json").write_text("{}")
    (cache / "install.log").write_text("log")
    up.cleanup_update_cache("v99.0.0")
    assert sorted(os.listdir(cache)) == ["install.log", "result.json"]


def test_main_installs_after_shutdown_and_before_relaunch(monkeypatch):
    events = []
    sentinel = object()

    class FakeApp:
        def __init__(self):
            self.restart_requested = True
            self.pending_update_install = sentinel

        def run(self, argv):
            events.append("run_returned")  # GTK shutdown is complete here
            return 0

    def execv(*args):
        events.append("execv")
        raise SystemExit(0)

    monkeypatch.setattr(app_module, "DZLLApp", FakeApp)
    monkeypatch.setattr(app_module.GLib, "set_application_name", lambda _name: None)
    monkeypatch.setattr(app_module.update_install, "install_pending_update",
                        lambda p: events.append(("install", p)))
    monkeypatch.setattr(app_module.os, "execv", execv)
    with pytest.raises(SystemExit):
        app_module.main()
    assert events == ["run_returned", ("install", sentinel), "execv"]


def test_main_plain_restart_installs_nothing(monkeypatch):
    events = []

    class FakeApp:
        restart_requested = True
        pending_update_install = None

        def run(self, argv):
            return 0

    def execv(*args):
        raise SystemExit(0)

    monkeypatch.setattr(app_module, "DZLLApp", FakeApp)
    monkeypatch.setattr(app_module.GLib, "set_application_name", lambda _name: None)
    monkeypatch.setattr(app_module.update_install, "install_pending_update",
                        lambda p: events.append(p))
    monkeypatch.setattr(app_module.os, "execv", execv)
    with pytest.raises(SystemExit):
        app_module.main()
    assert events == []


def test_request_update_install_records_and_restarts(monkeypatch):
    calls = []
    fake = type("A", (), {})()
    fake.request_restart = lambda: calls.append("restart")
    app_module.DZLLApp.request_update_install(fake, "prepared")
    assert fake.pending_update_install == "prepared"
    assert calls == ["restart"]
