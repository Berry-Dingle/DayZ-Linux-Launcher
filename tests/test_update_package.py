"""In-app update, phase 2: install detection, asset choice, download,
verification and the update cache.  No network, no package manager."""

import hashlib
import json
import os
import subprocess
import threading
import urllib.parse

import pytest

from dzll_launcher import update_package as up

TAG = "v9.9.9-beta"
PREFIX = up.GITHUB_RELEASE_DOWNLOAD_PREFIX


def _done(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


def _asset(name, data=b"", *, tag=TAG, digest=None, url=None):
    return {
        "name": name,
        "size": len(data),
        "digest": digest if digest is not None else "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": url or PREFIX + urllib.parse.quote(tag, safe="") + "/" + name,
    }


RELEASE_NAMES = [
    "dzll-launcher_9.9.9.b0-1_amd64.deb",
    "dzll_launcher-9.9.9-0.beta.fc44.x86_64.rpm",
    "dzll_launcher-9.9.9-0.beta.fc45.x86_64.rpm",
    "dzll_launcher-9.9.9-0.beta.fc44.src.rpm",
    "dzll-launcher-9.9.9-1-x86_64.pkg.tar.zst",
    "SHA256SUMS",
    "SHA256SUMS.asc",
]


def _release(names=RELEASE_NAMES, tag=TAG):
    return {"tag_name": tag, "draft": False, "assets": [_asset(n, tag=tag) for n in names]}


# ---------------------------------------------------------------------------
# Install detection
# ---------------------------------------------------------------------------

@pytest.fixture
def tools(monkeypatch):
    monkeypatch.delenv(up.TEST_KIND_ENV, raising=False)
    present = {"rpm", "dpkg-query", "pacman", "pkexec"}
    monkeypatch.setattr(up.shutil, "which", lambda name: f"/usr/bin/{name}" if name in present else None)
    return present


def _fake_run(owners, fedora="45"):
    def run(argv):
        if argv[:2] == ["rpm", "-E"]:
            return _done(fedora + "\n")
        if argv[0] == "rpm":
            return _done("dzll_launcher\n") if owners.get("rpm") else _done("", 1)
        if argv[0] == "dpkg-query":
            if owners.get("deb"):
                return _done("dzll-launcher: /usr/lib/python3/dist-packages/dzll_launcher/__init__.py\n")
            return _done("", 1)
        if argv[0] == "pacman":
            return _done("dzll-launcher\n") if owners.get("arch") else _done("", 1)
        raise AssertionError(argv)
    return run


@pytest.mark.parametrize("owner,kind,fedora", [("rpm", "rpm", 45), ("deb", "deb", None), ("arch", "arch", None)])
def test_detect_install_by_package_owner(tools, tmp_path, owner, kind, fedora):
    target = up.detect_install(module_path="/x/__init__.py", run=_fake_run({owner: True}),
                               machine="x86_64", ostree_marker=str(tmp_path / "none"))
    assert target == up.InstallTarget(kind, fedora, True)


def test_detect_install_source_or_venv_is_ineligible(tools, tmp_path):
    target = up.detect_install(module_path="/x/__init__.py", run=_fake_run({}),
                               machine="x86_64", ostree_marker=str(tmp_path / "none"))
    assert target == up.Ineligible("not_package_installed")


def test_detect_install_other_package_owner_is_ineligible(tools, tmp_path):
    def run(argv):
        if argv[0] == "rpm" and argv[1] == "-qf":
            return _done("some-other-package\n")
        return _done("", 1)
    target = up.detect_install(module_path="/x/__init__.py", run=run,
                               machine="x86_64", ostree_marker=str(tmp_path / "none"))
    assert target == up.Ineligible("not_package_installed")


def test_detect_install_atomic_and_arch_are_ineligible(tools, tmp_path):
    marker = tmp_path / "ostree-booted"
    marker.write_text("")
    run = _fake_run({"rpm": True})
    assert up.detect_install(run=run, machine="x86_64", ostree_marker=str(marker)) == up.Ineligible("ostree")
    assert up.detect_install(run=run, machine="aarch64", ostree_marker=str(tmp_path / "n")) == up.Ineligible("not_x86_64")


def test_detect_install_rpm_without_fedora_number(tools, tmp_path):
    target = up.detect_install(module_path="/x", run=_fake_run({"rpm": True}, fedora="%fedora"),
                               machine="x86_64", ostree_marker=str(tmp_path / "n"))
    assert target == up.Ineligible("unknown_fedora_release")


def test_detect_install_test_override(tools, monkeypatch):
    monkeypatch.setenv(up.TEST_KIND_ENV, "rpm")
    monkeypatch.setenv(up.TEST_FEDORA_ENV, "44")
    assert up.detect_install(run=_fake_run({})) == up.InstallTarget("rpm", 44, True)


# ---------------------------------------------------------------------------
# Asset selection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("target,name", [
    (up.InstallTarget("rpm", 44), "dzll_launcher-9.9.9-0.beta.fc44.x86_64.rpm"),
    (up.InstallTarget("rpm", 45), "dzll_launcher-9.9.9-0.beta.fc45.x86_64.rpm"),
    (up.InstallTarget("deb"), "dzll-launcher_9.9.9.b0-1_amd64.deb"),
    (up.InstallTarget("arch"), "dzll-launcher-9.9.9-1-x86_64.pkg.tar.zst"),
])
def test_select_assets_per_install(target, name):
    package, sums, signature = up.select_assets(_release(), target)
    assert package.name == name
    assert sums.name == "SHA256SUMS"
    assert signature.name == "SHA256SUMS.asc"


def test_select_assets_never_picks_the_source_rpm():
    names = ["dzll_launcher-9.9.9-0.beta.fc44.src.rpm", "SHA256SUMS"]
    with pytest.raises(up.UpdateError, match="Fedora 44"):
        up.select_assets(_release(names), up.InstallTarget("rpm", 44))


def test_select_assets_missing_fedora_build():
    with pytest.raises(up.UpdateError, match="Fedora 46"):
        up.select_assets(_release(), up.InstallTarget("rpm", 46))


def test_select_assets_requires_checksums_signature_and_one_match():
    with pytest.raises(up.UpdateError, match="checksum"):
        up.select_assets(_release([n for n in RELEASE_NAMES if n != "SHA256SUMS"]), up.InstallTarget("deb"))
    with pytest.raises(up.UpdateError, match="not signed"):
        up.select_assets(_release(RELEASE_NAMES[:-1]), up.InstallTarget("deb"))
    names = RELEASE_NAMES + ["dzll-launcher_9.9.9.b1-1_amd64.deb"]
    with pytest.raises(up.UpdateError, match="more than one"):
        up.select_assets(_release(names), up.InstallTarget("deb"))


def test_select_assets_ignores_foreign_urls():
    release = _release()
    for item in release["assets"]:
        if item["name"].endswith(".deb"):
            item["browser_download_url"] = "https://evil.example/dzll-launcher_9.9.9.b0-1_amd64.deb"
    with pytest.raises(up.UpdateError):
        up.select_assets(release, up.InstallTarget("deb"))


def test_url_allowlist():
    up._check_url("https://github.com/x")
    up._check_url("https://release-assets.githubusercontent.com/x")
    for bad in ("http://github.com/x", "https://evil.example/x", "https://github.com.evil.example/x"):
        with pytest.raises(up.UpdateError):
            up._check_url(bad)


def test_redirect_to_foreign_host_is_refused():
    import urllib.request
    handler = up._GitHubOnlyRedirects()
    req = urllib.request.Request("https://github.com/a")
    with pytest.raises(up.UpdateError):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/pkg")
    assert handler.redirect_request(req, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/p") is not None


# ---------------------------------------------------------------------------
# Verification helpers
# ---------------------------------------------------------------------------

def test_checksum_for():
    a, b = "a" * 64, "B" * 64
    text = f"{a}  one.deb\n{b} *two.rpm\n"
    assert up.checksum_for(text, "one.deb") == a
    assert up.checksum_for(text, "two.rpm") == b.lower()
    assert up.checksum_for(text, "three") == ""
    assert up.checksum_for(text + f"{b}  one.deb\n", "one.deb") == ""  # listed twice


@pytest.mark.parametrize("raw,base", [
    ("0.6.0", "0.6.0"), ("0.6.0~b0-1", "0.6.0"), ("0.6.0-1", "0.6.0"), ("1:0.6.0-1", "0.6.0"),
])
def test_package_base_version(raw, base):
    assert up._package_base_version(raw) == base


def test_read_package_metadata_parsing():
    assert up.read_package_metadata("rpm", "p", lambda a: _done("dzll_launcher\n9.9.9\n")) == ("dzll_launcher", "9.9.9")
    deb = "Package: dzll-launcher\nVersion: 9.9.9~b0-1\n"
    assert up.read_package_metadata("deb", "p", lambda a: _done(deb)) == ("dzll-launcher", "9.9.9~b0-1")
    arch = "Name            : dzll-launcher\nVersion         : 9.9.9-1\nDescription     : x: y\n"
    assert up.read_package_metadata("arch", "p", lambda a: _done(arch)) == ("dzll-launcher", "9.9.9-1")
    with pytest.raises(up.UpdateError):
        up.read_package_metadata("rpm", "p", lambda a: _done("", 1))


# ---------------------------------------------------------------------------
# Download and verify (local test feed)
# ---------------------------------------------------------------------------

DEB = "dzll-launcher_9.9.9.b0-1_amd64.deb"


def _meta_run(name="dzll-launcher", version="9.9.9~b0-1"):
    calls = []

    def run(argv):
        calls.append(argv)
        return _done(f"Package: {name}\nVersion: {version}\n")
    run.calls = calls
    return run


class _TestKey:
    """A throwaway OpenPGP signing key in its own temporary GnuPG home."""

    def __init__(self, home, name):
        self.home = home
        self.env = {**os.environ, "GNUPGHOME": str(home)}
        self._gpg("--quick-generate-key", f"{name} <test@example.invalid>", "ed25519", "sign", "never")
        listing = self._gpg("--with-colons", "--list-keys").stdout.decode()
        self.fingerprint = next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:"))
        self.keyring = home / "release.gpg"
        self.keyring.write_bytes(self._gpg("--export", self.fingerprint).stdout)

    def _gpg(self, *args, data=None):
        return subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", *args],
                              input=data, env=self.env, capture_output=True, check=True, timeout=60)

    def sign(self, data: bytes) -> bytes:
        return self._gpg("--detach-sign", "--armor", "-u", self.fingerprint, data=data).stdout

    def close(self):
        subprocess.run(["gpgconf", "--homedir", str(self.home), "--kill", "all"], capture_output=True)


@pytest.fixture(scope="session")
def keys(tmp_path_factory):
    made = []
    for name in ("DZLL Test Release", "Someone Else"):
        home = tmp_path_factory.mktemp("gnupg")
        os.chmod(home, 0o700)
        made.append(_TestKey(home, name))
    yield {"release": made[0], "other": made[1]}
    for key in made:
        key.close()


@pytest.fixture
def release_key(keys, monkeypatch):
    key = keys["release"]
    monkeypatch.setattr(up, "RELEASE_KEYRING", str(key.keyring))
    monkeypatch.setattr(up, "SIGNING_FINGERPRINT", key.fingerprint)
    monkeypatch.delenv(up.TEST_KEYRING_ENV, raising=False)
    monkeypatch.delenv(up.TEST_FINGERPRINT_ENV, raising=False)
    return key


@pytest.fixture
def feed(tmp_path, monkeypatch, release_key):
    folder = tmp_path / "feed"
    folder.mkdir()
    cache = tmp_path / "cache" / "updates"
    monkeypatch.setattr(up, "UPDATES_DIR", str(cache))
    monkeypatch.setenv(up.TEST_FEED_ENV, str(folder))
    data = os.urandom(300_000)

    def write(*, package=data, sums_hash=None, digest=None, tag=TAG, signer=release_key, signature=None):
        (folder / DEB).write_bytes(package)
        sha = hashlib.sha256(data).hexdigest()
        (folder / "SHA256SUMS").write_text(f"{sums_hash or sha}  {DEB}\n")
        sums = (folder / "SHA256SUMS").read_bytes()
        (folder / "SHA256SUMS.asc").write_bytes(signature if signature is not None else signer.sign(sums))
        release = {"tag_name": tag, "draft": False, "assets": [
            _asset(DEB, data, tag=tag, digest=digest),
            _asset("SHA256SUMS", sums, tag=tag),
            _asset("SHA256SUMS.asc", (folder / "SHA256SUMS.asc").read_bytes(), tag=tag),
        ]}
        (folder / "release.json").write_text(json.dumps(release))
    write()
    return {"folder": folder, "cache": cache, "data": data, "write": write}


def test_prepare_update_downloads_and_verifies(feed):
    progress = []
    run = _meta_run()
    prepared = up.prepare_update(TAG, up.InstallTarget("deb"), progress=lambda d, t: progress.append((d, t)), run=run)
    assert prepared.path == str(feed["cache"] / TAG / DEB)
    with open(prepared.path, "rb") as fh:
        assert fh.read() == feed["data"]
    assert prepared.sha256 == hashlib.sha256(feed["data"]).hexdigest()
    assert progress[-1] == (len(feed["data"]), len(feed["data"]))
    assert run.calls == [["dpkg-deb", "-f", prepared.path, "Package", "Version"]]
    assert oct(os.stat(feed["cache"]).st_mode & 0o777) == "0o700"
    assert os.listdir(feed["cache"] / TAG) == [DEB]
    assert prepared.manual_command == f"sudo apt install {prepared.path}"


def test_prepare_update_reuses_a_verified_download(feed):
    up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    os.unlink(feed["folder"] / DEB)  # a second download would now fail
    again = up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    assert os.path.exists(again.path)


@pytest.mark.parametrize("kwargs,message", [
    ({"sums_hash": "0" * 64}, "release checksum"),
    ({"digest": "sha256:" + "0" * 64}, "GitHub's checksum"),
    ({"digest": ""}, "did not report"),
])
def test_prepare_update_refuses_checksum_mismatch(feed, kwargs, message):
    feed["write"](**kwargs)
    with pytest.raises(up.UpdateError, match=message):
        up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    assert not any(p.is_file() for p in feed["cache"].rglob("*"))


def test_prepare_update_refuses_tampered_download(feed):
    tampered = bytearray(feed["data"])
    tampered[0] ^= 0xFF
    feed["write"](package=bytes(tampered))
    with pytest.raises(up.UpdateError, match="release checksum"):
        up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    assert not any(p.is_file() for p in feed["cache"].rglob("*"))


@pytest.mark.parametrize("name,version,message", [
    ("evil-package", "9.9.9~b0-1", "not DZLL"),
    ("dzll-launcher", "9.9.8~b0-1", "wrong version"),
])
def test_prepare_update_checks_package_metadata(feed, name, version, message):
    with pytest.raises(up.UpdateError, match=message):
        up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run(name, version))
    assert not any(p.is_file() for p in feed["cache"].rglob("*"))


def test_prepare_update_cancel_leaves_nothing(feed):
    cancel = threading.Event()

    def progress(done, total):
        cancel.set()
    with pytest.raises(up.UpdateCancelled):
        up.prepare_update(TAG, up.InstallTarget("deb"), progress=progress, cancel=cancel, run=_meta_run())
    assert not any(p.is_file() for p in feed["cache"].rglob("*"))


def test_prepare_update_refuses_older_or_equal(feed):
    with pytest.raises(up.UpdateError, match="not newer"):
        up.prepare_update(up.APP_VERSION, up.InstallTarget("deb"), run=_meta_run())


def test_prepare_update_replaces_an_older_pending_update(feed):
    old = feed["cache"] / "v9.9.8-beta"
    old.mkdir(parents=True)
    (old / "old.deb").write_bytes(b"x")
    up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    assert sorted(os.listdir(feed["cache"])) == [TAG]


def test_fetch_release_rejects_a_different_tag(feed):
    feed["write"](tag="v9.9.8-beta")
    with pytest.raises(up.UpdateError, match="different release"):
        up.fetch_release(TAG)


# ---------------------------------------------------------------------------
# Cache cleanup
# ---------------------------------------------------------------------------

def test_cleanup_keeps_only_the_newest_pending_update(tmp_path, monkeypatch):
    cache = tmp_path / "updates"
    monkeypatch.setattr(up, "UPDATES_DIR", str(cache))
    for tag in ("v0.5.0-beta", "v0.6.0-beta", "v0.6.1-beta", "v0.7.0-beta", "junk"):
        (cache / tag).mkdir(parents=True)
        (cache / tag / "pkg").write_bytes(b"x")
    (cache / "v0.7.0-beta" / "pkg.part").write_bytes(b"x")
    (cache / "result.json").write_text("{}")
    (cache / "stray.txt").write_text("x")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    os.symlink(outside, cache / "v0.8.0-beta")

    up.cleanup_update_cache("v0.6.0-beta")

    assert sorted(os.listdir(cache)) == ["result.json", "v0.7.0-beta"]
    assert os.listdir(cache / "v0.7.0-beta") == ["pkg"]
    assert (outside / "keep").exists()  # the symlink was removed, not followed


def test_cleanup_after_install_removes_the_installed_package(tmp_path, monkeypatch):
    cache = tmp_path / "updates"
    monkeypatch.setattr(up, "UPDATES_DIR", str(cache))
    (cache / "v0.7.0-beta").mkdir(parents=True)
    up.cleanup_update_cache("v0.7.0-beta")  # now running the installed version
    assert os.listdir(cache) == []


def test_cleanup_without_cache_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(up, "UPDATES_DIR", str(tmp_path / "missing"))
    up.cleanup_update_cache()


def test_manual_install_commands_quote_the_path():
    path = "/home/a b/.cache/dzll/updates/v1.0.0/x.rpm"
    assert up.manual_install_command("rpm", path) == "sudo dnf install '/home/a b/.cache/dzll/updates/v1.0.0/x.rpm'"
    assert up.manual_install_command("deb", "/p.deb") == "sudo apt install /p.deb"
    assert up.manual_install_command("arch", "/p.zst") == "sudo pacman -U /p.zst"


# ---------------------------------------------------------------------------
# Release signature (phase 4)
# ---------------------------------------------------------------------------

def test_signature_from_the_release_key_is_accepted(release_key):
    sums = b"a" * 64 + b"  pkg.deb\n"
    up.verify_signature(sums, release_key.sign(sums))


def test_signature_from_another_key_is_refused(release_key, keys):
    sums = b"a" * 64 + b"  pkg.deb\n"
    with pytest.raises(up.UpdateError, match="not valid"):
        up.verify_signature(sums, keys["other"].sign(sums))


def test_changed_checksums_break_the_signature(release_key):
    sums = b"a" * 64 + b"  pkg.deb\n"
    signature = release_key.sign(sums)
    with pytest.raises(up.UpdateError, match="not valid"):
        up.verify_signature(b"b" * 64 + b"  pkg.deb\n", signature)


def test_garbage_signature_is_refused(release_key):
    with pytest.raises(up.UpdateError, match="not valid"):
        up.verify_signature(b"x\n", b"-----BEGIN PGP SIGNATURE-----\nnope\n-----END PGP SIGNATURE-----\n")


def test_fingerprint_must_match_the_pinned_one(release_key, keys, monkeypatch):
    # The keyring holds the release key, but a different fingerprint is pinned.
    monkeypatch.setattr(up, "SIGNING_FINGERPRINT", keys["other"].fingerprint)
    sums = b"a" * 64 + b"  pkg.deb\n"
    with pytest.raises(up.UpdateError, match="not valid"):
        up.verify_signature(sums, release_key.sign(sums))


def test_no_key_configured_fails_closed(release_key, monkeypatch, tmp_path):
    sums = b"a" * 64 + b"  pkg.deb\n"
    signature = release_key.sign(sums)
    monkeypatch.setattr(up, "SIGNING_FINGERPRINT", "")
    with pytest.raises(up.UpdateError, match="cannot check release signatures"):
        up.verify_signature(sums, signature)
    monkeypatch.setattr(up, "SIGNING_FINGERPRINT", release_key.fingerprint)
    monkeypatch.setattr(up, "RELEASE_KEYRING", str(tmp_path / "missing.gpg"))
    with pytest.raises(up.UpdateError, match="cannot check release signatures"):
        up.verify_signature(sums, signature)


def test_missing_gpgv_fails_closed(release_key, monkeypatch):
    monkeypatch.setattr(up.shutil, "which", lambda name: None)
    with pytest.raises(up.UpdateError, match="gpgv is not installed"):
        up.verify_signature(b"x\n", b"sig")


def test_shipped_configuration_until_the_key_exists():
    # Without the real key, every in-app install is refused (fails closed).
    from dzll_launcher import config
    if not config.RELEASE_SIGNING_FINGERPRINT:
        assert up.SIGNING_FINGERPRINT == ""
    else:
        assert len(config.RELEASE_SIGNING_FINGERPRINT.replace(" ", "")) == 40
        assert os.path.isfile(up.RELEASE_KEYRING)


def test_test_key_override_needs_a_test_feed(release_key, keys, monkeypatch, tmp_path):
    monkeypatch.setenv(up.TEST_KEYRING_ENV, str(keys["other"].keyring))
    monkeypatch.setenv(up.TEST_FINGERPRINT_ENV, keys["other"].fingerprint)
    monkeypatch.delenv(up.TEST_FEED_ENV, raising=False)
    sums = b"a" * 64 + b"  pkg.deb\n"
    with pytest.raises(up.UpdateError):
        up.verify_signature(sums, keys["other"].sign(sums))  # ignored without a feed
    monkeypatch.setenv(up.TEST_FEED_ENV, str(tmp_path))
    up.verify_signature(sums, keys["other"].sign(sums))


def test_prepare_update_refuses_an_unsigned_or_foreign_signed_release(feed, keys):
    feed["write"](signer=keys["other"])
    with pytest.raises(up.UpdateError, match="signature is not valid"):
        up.prepare_update(TAG, up.InstallTarget("deb"), run=_meta_run())
    assert not any(p.is_file() for p in feed["cache"].rglob("*"))
