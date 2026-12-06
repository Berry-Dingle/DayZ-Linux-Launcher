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


HELPER = os.path.join(os.path.dirname(__file__), "..", "packaging", "linux", "install-update")


def _helper(*args, stdin=""):
    return subprocess.run(["sh", HELPER, *args], input=stdin, capture_output=True, text=True, timeout=20)


def test_helper_waits_for_go_before_doing_anything(cache):
    prepared = _prepared(cache)
    ok = _helper("dry-run", prepared.path, prepared.sha256, stdin="go\n")
    assert ok.returncode == 0
    assert ok.stdout == "ready\n"  # everything after "ready" goes to stderr (the log)
    assert "dry run, nothing installed" in ok.stderr

    for stdin, code in (("", 3), ("abort\n", 3)):
        res = _helper("dry-run", prepared.path, prepared.sha256, stdin=stdin)
        assert res.returncode == code
        assert res.stdout == "ready\n"
        assert "nothing installed" in res.stderr


def test_helper_rechecks_the_package_after_go(cache):
    prepared = _prepared(cache)
    with open(prepared.path, "ab") as fh:
        fh.write(b"x")
    res = _helper("dry-run", prepared.path, prepared.sha256, stdin="go\n")
    assert res.returncode == 4
    assert "changed" in res.stderr


@pytest.mark.parametrize("args", [
    ("rpm", "/tmp/p.deb", "a" * 64),          # wrong suffix
    ("rpm", "relative.rpm", "a" * 64),        # not absolute
    ("deb", "/missing.deb", "a" * 64),        # missing
    ("snap", "/p.snap", "a" * 64),            # unknown kind
    ("dry-run", "/p", "A" * 64),              # bad checksum
    ("dry-run", "/p", "a" * 63),
    ("dry-run", "/p"),                        # wrong arg count
])
def test_helper_refuses_bad_arguments_before_ready(args):
    res = _helper(*args, stdin="go\n")
    assert res.returncode == 2
    assert res.stdout == ""


def test_helper_refuses_a_symlink(cache):
    prepared = _prepared(cache)
    link = cache / "v9.9.9-beta" / "link.pkg"
    os.symlink(prepared.path, link)
    assert _helper("dry-run", str(link), prepared.sha256, stdin="go\n").returncode == 2


def test_helper_is_executable_and_matches_the_policy():
    assert os.access(HELPER, os.X_OK)
    policy = open(os.path.join(os.path.dirname(HELPER), "com.bdingle.dzll.install-update.policy")).read()
    assert ui.HELPER_PATH in policy
    assert "auth_admin" in policy and "<allow_active>yes" not in policy


@pytest.mark.parametrize("code,tail,status", [
    (126, "", ui.CANCELLED),
    # KDE: Cancel on the prompt is 127 "Not authorized", not 126.
    (127, "Error executing command as another user: Not authorized\n\nThis incident has been reported.\n",
     ui.CANCELLED),
    (127, "Error executing command as another user: No authentication agent found.\n", ui.NO_AGENT),
    (2, "install-update: package not found\n", ui.FAILED),
])
def test_refusal_classification(code, tail, status):
    assert ui._classify_refusal(code, tail) == status


@pytest.fixture
def direct(cache, monkeypatch):
    monkeypatch.setenv(ui.TEST_HELPER_ENV, os.path.abspath(HELPER))
    monkeypatch.setenv(ui.TEST_RUNNER_ENV, "direct")


def test_session_direct_dry_run_protocol(cache, direct, monkeypatch):
    # "direct" with the dry-run kind: the real helper, no pkexec, no install.
    prepared = up.PreparedUpdate("v9.9.9-beta", "rpm", _prepared(cache).path, _prepared(cache).sha256)
    session = ui.ApprovalSession(prepared)
    monkeypatch.setattr(session, "mode", "direct")
    real_argv = session._argv
    monkeypatch.setattr(session, "_argv", lambda: [*real_argv()[:1], "dry-run", *real_argv()[2:]])
    assert session.wait_for_approval() is None
    assert session.approved
    outcome = session.proceed()
    assert outcome.status == ui.INSTALLED and outcome.exit_code == 0
    log = (cache / "install.log").read_text()
    assert log.startswith("$ ") and "dry run, nothing installed" in log


def test_session_abort_installs_nothing(cache, direct, monkeypatch):
    session = ui.ApprovalSession(_prepared(cache))
    real_argv = session._argv
    monkeypatch.setattr(session, "_argv", lambda: [*real_argv()[:1], "dry-run", *real_argv()[2:]])
    assert session.wait_for_approval() is None
    session.abort()
    assert "closed without confirming; nothing installed" in (cache / "install.log").read_text()
    assert session.proceed().status == ui.FAILED  # nothing left to proceed


def test_session_package_changed_after_approval(cache, direct, monkeypatch):
    prepared = _prepared(cache)
    session = ui.ApprovalSession(prepared)
    real_argv = session._argv
    monkeypatch.setattr(session, "_argv", lambda: [*real_argv()[:1], "dry-run", *real_argv()[2:]])
    assert session.wait_for_approval() is None
    with open(prepared.path, "ab") as fh:
        fh.write(b"x")
    assert session.proceed().status == ui.FILE_CHANGED


class FakePkexec:
    """Popen stand-in: pkexec exiting before the helper said "ready"."""

    def __init__(self, code, stderr_text=""):
        self.code, self.stderr_text, self.argv = code, stderr_text, None

    def __call__(self, argv, *, stdin, stdout, stderr, **_kw):
        import io
        self.argv = argv
        stderr.write(self.stderr_text)
        stderr.flush()
        proc = type("P", (), {})()
        proc.stdout = io.StringIO("")
        proc.stdin = io.StringIO()
        proc.wait = lambda timeout=None: self.code
        proc.poll = lambda: self.code
        return proc


@pytest.mark.parametrize("code,text,status", [
    (126, "", ui.CANCELLED),
    (127, "Error executing command as another user: Not authorized\n", ui.CANCELLED),
    (127, "Error executing command as another user: No authentication agent found.\n", ui.NO_AGENT),
])
def test_session_prompt_refused_keeps_dzll_open(cache, monkeypatch, code, text, status):
    monkeypatch.setenv(ui.TEST_HELPER_ENV, os.path.abspath(HELPER))
    prepared = _prepared(cache, "deb")
    fake = FakePkexec(code, text)
    outcome = ui.ApprovalSession(prepared).wait_for_approval(popen=fake)
    assert outcome.status == status
    assert fake.argv == ["/usr/bin/pkexec", os.path.abspath(HELPER), "deb", prepared.path, prepared.sha256]


def test_session_without_pkexec_or_helper(cache, monkeypatch):
    prepared = _prepared(cache)
    monkeypatch.setenv(ui.TEST_HELPER_ENV, str(cache / "no-such-helper"))
    assert ui.ApprovalSession(prepared).wait_for_approval().status == ui.NO_HELPER
    monkeypatch.setenv(ui.TEST_HELPER_ENV, os.path.abspath(HELPER))
    monkeypatch.setattr(ui.shutil, "which", lambda n: None)
    assert ui.ApprovalSession(prepared).wait_for_approval().status == ui.NO_PKEXEC


def test_session_refuses_a_changed_or_outside_package(cache, tmp_path, monkeypatch):
    monkeypatch.setenv(ui.TEST_HELPER_ENV, os.path.abspath(HELPER))
    prepared = _prepared(cache)
    with open(prepared.path, "ab") as fh:
        fh.write(b"x")
    assert ui.ApprovalSession(prepared).wait_for_approval().status == ui.FILE_CHANGED
    outside = tmp_path / "elsewhere.rpm"
    outside.write_bytes(b"data")
    other = up.PreparedUpdate("v9.9.9-beta", "rpm", str(outside), hashlib.sha256(b"data").hexdigest())
    assert ui.ApprovalSession(other).wait_for_approval().status == ui.FILE_CHANGED


def test_session_dry_run_uses_the_helper_dry_run_kind(cache, monkeypatch):
    monkeypatch.setenv(ui.TEST_HELPER_ENV, os.path.abspath(HELPER))
    monkeypatch.setenv(ui.TEST_RUNNER_ENV, "dry-run")
    prepared = _prepared(cache)
    fake = FakePkexec(126)
    ui.ApprovalSession(prepared).wait_for_approval(popen=fake)
    assert fake.argv[1:3] == [os.path.abspath(HELPER), "dry-run"]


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
    monkeypatch.setattr(app_module.app_log, "setup_logging", lambda **_kwargs: None)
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
    monkeypatch.setattr(app_module.app_log, "setup_logging", lambda **_kwargs: None)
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
