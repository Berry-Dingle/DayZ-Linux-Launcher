"""In-app update: find how DZLL was installed, then download and verify the
matching package from the GitHub release.

Nothing here needs root or touches installed files.  The package is kept in
``~/.cache/dzll/updates/<tag>/`` until it is installed; that folder holds at
most one pending update and is cleaned automatically.

Only DZLL installed by its own system package (Fedora RPM, the universal deb,
or the Arch package) is eligible.  Anything else (source or venv runs,
Fedora Atomic, other architectures) keeps the "open the release page"
behaviour.

The functions here block (subprocesses and network) and run on worker
threads.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .config import (
    APP_VERSION,
    CACHE_DIR,
    GITHUB_RELEASE_BY_TAG_API,
    GITHUB_RELEASE_DOWNLOAD_PREFIX,
    RELEASE_SIGNING_FINGERPRINT,
)
from . import error_codes
from .update_check import is_newer_release, parse_version

UPDATES_DIR = os.path.join(CACHE_DIR, "updates")

# Files the updater keeps in UPDATES_DIR besides one pending tag folder:
# the last install outcome and its package-manager log.
_KEPT_FILES = frozenset({"result.json", "install.log"})

KIND_RPM = "rpm"
KIND_DEB = "deb"
KIND_ARCH = "arch"

# The exact package name per format (spec Name, debian/control Package,
# PKGBUILD pkgname).  Package metadata must match it before install.
PACKAGE_NAMES = {
    KIND_RPM: "dzll_launcher",
    KIND_DEB: "dzll-launcher",
    KIND_ARCH: "dzll-launcher",
}

# Release asset name contract.  "{fedora}" is the Fedora release number.
_ASSET_PATTERNS = {
    KIND_RPM: r"dzll_launcher-\d+\.\d+\.\d+-[^/]*\.fc{fedora}\.x86_64\.rpm",
    KIND_DEB: r"dzll-launcher_\d+\.\d+\.\d+[^/]*_amd64\.deb",
    KIND_ARCH: r"dzll-launcher-\d+\.\d+\.\d+[^/]*-x86_64\.pkg\.tar\.zst",
}
CHECKSUMS_ASSET = "SHA256SUMS"
SIGNATURE_ASSET = "SHA256SUMS.asc"

# The release signing public key, shipped inside the package (binary
# OpenPGP export, as gpgv requires), and its pinned fingerprint.
RELEASE_KEYRING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys", "dzll-release.gpg")
SIGNING_FINGERPRINT = RELEASE_SIGNING_FINGERPRINT
MAX_SIGNATURE_BYTES = 16 * 1024

# Downloads may only be redirected to these HTTPS hosts.
ALLOWED_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
})
MAX_PACKAGE_BYTES = 50 * 1024 * 1024
MAX_CHECKSUMS_BYTES = 64 * 1024
MAX_RELEASE_JSON_BYTES = 1024 * 1024
NETWORK_TIMEOUT_SECONDS = 20.0
_CHUNK = 64 * 1024

# Test hooks (as DZLL_TEST_UPDATE_TAG): a local release folder holding
# release.json (GitHub's release object) and the asset files, used instead
# of GitHub; and an install kind that replaces install detection.
TEST_FEED_ENV = "DZLL_TEST_UPDATE_FEED"
TEST_KIND_ENV = "DZLL_TEST_UPDATE_INSTALL_KIND"
TEST_FEDORA_ENV = "DZLL_TEST_UPDATE_FEDORA"
# Honoured only together with TEST_FEED_ENV (a local test release): a test
# signing key, so a mock release can be signed without the real key.
TEST_KEYRING_ENV = "DZLL_TEST_UPDATE_KEYRING"
TEST_FINGERPRINT_ENV = "DZLL_TEST_UPDATE_FINGERPRINT"


class UpdateError(Exception):
    """A failure with a message fit to show in the update card."""

    def __init__(self, message: str = "", code: str = error_codes.E0709):
        super().__init__(message)
        self.code = code


class UpdateCancelled(Exception):
    pass


@dataclass(frozen=True)
class InstallTarget:
    """How this DZLL was installed, when it can update itself."""

    kind: str
    fedora: int | None = None
    pkexec_available: bool = False


@dataclass(frozen=True)
class Ineligible:
    """Why this DZLL cannot update itself (the release page is used)."""

    reason: str


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int
    digest: str  # lower-case hex SHA-256 from the GitHub API


@dataclass(frozen=True)
class PreparedUpdate:
    """A downloaded package that passed every check."""

    tag: str
    kind: str
    path: str
    sha256: str

    @property
    def manual_command(self) -> str:
        return manual_install_command(self.kind, self.path)


# ---------------------------------------------------------------------------
# Install detection
# ---------------------------------------------------------------------------

def _run(argv: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["LC_ALL"] = "C"  # pacman and dpkg translate their output
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def _module_path() -> str:
    return os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "__init__.py"))


def _owner(kind: str, path: str, run: Callable) -> bool:
    """True when the package manager says DZLL's own package owns ``path``."""

    tool = {KIND_RPM: "rpm", KIND_DEB: "dpkg-query", KIND_ARCH: "pacman"}[kind]
    if shutil.which(tool) is None:
        return False
    if kind == KIND_RPM:
        argv = ["rpm", "-qf", "--qf", "%{NAME}\n", path]
    elif kind == KIND_DEB:
        argv = ["dpkg-query", "-S", path]
    else:
        argv = ["pacman", "-Qoq", path]
    try:
        result = run(argv)
    except Exception:
        return False
    if result.returncode != 0:
        return False
    names = set()
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if kind == KIND_DEB:
            # "dzll-launcher: /usr/lib/python3/dist-packages/..."
            pkgs, _, _ = line.partition(": ")
            names.update(p.strip().split(":", 1)[0] for p in pkgs.split(","))
        else:
            names.add(line)
    return PACKAGE_NAMES[kind] in names


def _fedora_release(run: Callable) -> int | None:
    try:
        result = run(["rpm", "-E", "%fedora"])
    except Exception:
        return None
    value = (result.stdout or "").strip()
    return int(value) if result.returncode == 0 and value.isdigit() else None


def detect_install(
    *,
    module_path: str | None = None,
    run: Callable = _run,
    machine: str | None = None,
    ostree_marker: str = "/run/ostree-booted",
) -> InstallTarget | Ineligible:
    """Find out whether DZLL was installed by its own system package.

    Only unprivileged, read-only package-manager queries are made.
    """

    pkexec = shutil.which("pkexec") is not None
    forced = os.environ.get(TEST_KIND_ENV, "").strip().lower()
    if forced in PACKAGE_NAMES:
        fedora = None
        if forced == KIND_RPM:
            raw = os.environ.get(TEST_FEDORA_ENV, "").strip()
            fedora = int(raw) if raw.isdigit() else _fedora_release(run)
        return InstallTarget(forced, fedora, pkexec)

    if (machine or platform.machine()) != "x86_64":
        return Ineligible("not_x86_64")
    if os.path.exists(ostree_marker):
        return Ineligible("ostree")
    path = module_path or _module_path()
    for kind in (KIND_RPM, KIND_DEB, KIND_ARCH):
        if _owner(kind, path, run):
            if kind == KIND_RPM:
                fedora = _fedora_release(run)
                if fedora is None:
                    return Ineligible("unknown_fedora_release")
                return InstallTarget(kind, fedora, pkexec)
            return InstallTarget(kind, None, pkexec)
    return Ineligible("not_package_installed")


# ---------------------------------------------------------------------------
# Release assets
# ---------------------------------------------------------------------------

def _digest_hex(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text.startswith("sha256:"):
        return ""
    hexpart = text[len("sha256:"):]
    return hexpart if re.fullmatch(r"[0-9a-f]{64}", hexpart) else ""


def _asset(item: object, tag: str) -> ReleaseAsset | None:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "")
    url = str(item.get("browser_download_url") or "")
    expected = GITHUB_RELEASE_DOWNLOAD_PREFIX + urllib.parse.quote(tag, safe="") + "/" + urllib.parse.quote(name, safe="")
    if not name or "/" in name or url != expected:
        return None
    try:
        size = int(item.get("size"))
    except (TypeError, ValueError):
        return None
    return ReleaseAsset(name, url, size, _digest_hex(item.get("digest")))


def select_assets(release: dict, target: InstallTarget) -> tuple[ReleaseAsset, ReleaseAsset, ReleaseAsset]:
    """The package for ``target``, ``SHA256SUMS`` and its signature.

    Raises ``UpdateError`` unless exactly one package matches the asset
    name contract.
    """

    tag = str(release.get("tag_name") or "")
    pattern = _ASSET_PATTERNS[target.kind].format(fedora=int(target.fedora or 0))
    packages: list[ReleaseAsset] = []
    sums: ReleaseAsset | None = None
    signature: ReleaseAsset | None = None
    for item in release.get("assets") or []:
        asset = _asset(item, tag)
        if asset is None:
            continue
        if asset.name == CHECKSUMS_ASSET:
            sums = asset
        elif asset.name == SIGNATURE_ASSET:
            signature = asset
        elif re.fullmatch(pattern, asset.name):
            packages.append(asset)
    if not packages:
        if target.kind == KIND_RPM:
            raise UpdateError(f"This release has no package for Fedora {target.fedora}.", code=error_codes.E0702)
        raise UpdateError("This release has no package for your system.", code=error_codes.E0702)
    if len(packages) > 1:
        raise UpdateError("This release has more than one matching package.", code=error_codes.E0703)
    if sums is None:
        raise UpdateError("This release has no checksum file.", code=error_codes.E0703)
    if signature is None:
        raise UpdateError("This release is not signed.", code=error_codes.E0703)
    return packages[0], sums, signature


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def _check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise UpdateError("The download was sent to an unexpected address.", code=error_codes.E0704)


class _GitHubOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_GitHubOnlyRedirects())


def _test_feed_dir() -> str:
    return os.environ.get(TEST_FEED_ENV, "").strip()


def _stream(url: str, *, max_bytes: int, sink: Callable[[bytes], None],
            cancel: threading.Event | None, progress: Callable[[int], None] | None) -> int:
    """Copy ``url`` into ``sink`` and return the byte count."""

    feed = _test_feed_dir()
    if feed:
        name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        try:
            source = open(os.path.join(feed, os.path.basename(name)), "rb")
        except OSError as exc:
            raise UpdateError(f"Test feed file missing: {name}", code=error_codes.E0703) from exc
    else:
        _check_url(url)
        req = urllib.request.Request(url, headers={"User-Agent": "DZLL"})
        try:
            source = _OPENER.open(req, timeout=NETWORK_TIMEOUT_SECONDS)
        except UpdateError:
            raise
        except urllib.error.HTTPError as exc:
            raise UpdateError(f"The download failed (HTTP {exc.code}).", code=error_codes.E0704) from exc
        except Exception as exc:
            raise UpdateError("The download failed. Check your connection and try again.", code=error_codes.E0704) from exc
        _check_url(source.geturl())
    total = 0
    try:
        with source:
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateCancelled()
                try:
                    chunk = source.read(_CHUNK)
                except Exception as exc:
                    raise UpdateError("The download was interrupted. Try again.", code=error_codes.E0704) from exc
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise UpdateError("The download is larger than expected.", code=error_codes.E0704)
                sink(chunk)
                if progress is not None:
                    progress(total)
    except OSError as exc:
        raise UpdateError("The download could not be saved.", code=error_codes.E0705) from exc
    return total


def fetch_release(tag: str) -> dict:
    """GitHub's release object for ``tag``."""

    feed = _test_feed_dir()
    if feed:
        with open(os.path.join(feed, "release.json"), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    else:
        url = GITHUB_RELEASE_BY_TAG_API.format(tag=urllib.parse.quote(tag, safe=""))
        buffer = bytearray()
        _stream(url, max_bytes=MAX_RELEASE_JSON_BYTES, sink=buffer.extend, cancel=None, progress=None)
        try:
            data = json.loads(buffer.decode("utf-8", "replace"))
        except ValueError as exc:
            raise UpdateError("GitHub sent an unreadable release.", code=error_codes.E0703) from exc
    if not isinstance(data, dict) or str(data.get("tag_name") or "") != tag or data.get("draft"):
        raise UpdateError("GitHub sent a different release than expected.", code=error_codes.E0703)
    return data


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def checksum_for(sums_text: str, name: str) -> str:
    """The SHA-256 listed for ``name`` in a ``sha256sum`` file, or ``""``."""

    found = ""
    for line in sums_text.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip())
        if match and match.group(2) == name:
            if found:
                return ""  # listed twice: ambiguous
            found = match.group(1).lower()
    return found


def _signing_key() -> tuple[str, str]:
    """(keyring path, fingerprint) used to check release signatures."""

    if _test_feed_dir():
        keyring = os.environ.get(TEST_KEYRING_ENV, "").strip()
        fingerprint = os.environ.get(TEST_FINGERPRINT_ENV, "").strip()
        if keyring and fingerprint:
            return keyring, fingerprint
    return RELEASE_KEYRING, SIGNING_FINGERPRINT


def verify_signature(sums: bytes, signature: bytes, run: Callable = _run) -> None:
    """Check that ``sums`` carries a valid signature from the DZLL release
    key.  Raises ``UpdateError`` otherwise (fails closed).

    ``gpgv`` checks the detached signature against the keyring shipped in
    the package only, with an empty temporary home; the signing key's
    primary fingerprint must equal the pinned one.
    """

    keyring, fingerprint = _signing_key()
    fingerprint = fingerprint.replace(" ", "").upper()
    if not re.fullmatch(r"[0-9A-F]{40}", fingerprint) or not os.path.isfile(keyring):
        raise UpdateError("This version of DZLL cannot check release signatures.", code=error_codes.E0706)
    gpgv = shutil.which("gpgv")
    if gpgv is None:
        raise UpdateError("The release signature cannot be checked: gpgv is not installed.", code=error_codes.E0706)
    with tempfile.TemporaryDirectory(prefix="dzll-gpgv-") as home:
        os.chmod(home, 0o700)
        sums_path = os.path.join(home, CHECKSUMS_ASSET)
        sig_path = os.path.join(home, SIGNATURE_ASSET)
        with open(sums_path, "wb") as handle:
            handle.write(sums)
        with open(sig_path, "wb") as handle:
            handle.write(signature)
        argv = [gpgv, "--homedir", home, "--status-fd", "1",
                "--keyring", os.path.abspath(keyring), sig_path, sums_path]
        try:
            result = run(argv)
        except Exception as exc:
            raise UpdateError("The release signature could not be checked.", code=error_codes.E0706) from exc
    status = [line.split() for line in (result.stdout or "").splitlines()
              if line.startswith("[GNUPG:] ")]
    if any(len(fields) > 1 and fields[1] in ("REVKEYSIG", "BADSIG", "ERRSIG") for fields in status):
        raise UpdateError("The release signature is not valid.", code=error_codes.E0707)
    signed_by = {fields[-1].upper() for fields in status if len(fields) > 2 and fields[1] == "VALIDSIG"}
    if result.returncode != 0 or fingerprint not in signed_by:
        raise UpdateError("The release signature is not valid.", code=error_codes.E0707)


def base_version(tag: str) -> str:
    """``X.Y.Z`` of a release tag."""

    version = parse_version(tag)
    if version is None:
        raise UpdateError("The release has an unreadable version.", code=error_codes.E0703)
    return f"{version[0]}.{version[1]}.{version[2]}"


def _package_base_version(raw: str) -> str:
    """``X.Y.Z`` of a package version (rpm ``0.6.0``, deb ``0.6.0~b0-1``,
    Arch ``0.6.0-1``)."""

    text = re.sub(r"^\d+:", "", raw.strip())  # epoch
    return text.split("-", 1)[0].split("~", 1)[0]


def read_package_metadata(kind: str, path: str, run: Callable = _run) -> tuple[str, str]:
    """``(name, version)`` from the package file itself (read-only)."""

    if kind == KIND_RPM:
        argv = ["rpm", "-qp", "--qf", "%{NAME}\n%{VERSION}\n", path]
    elif kind == KIND_DEB:
        argv = ["dpkg-deb", "-f", path, "Package", "Version"]
    else:
        argv = ["pacman", "-Qip", path]
    try:
        result = run(argv)
    except Exception as exc:
        raise UpdateError("The downloaded package could not be read.", code=error_codes.E0708) from exc
    if result.returncode != 0:
        raise UpdateError("The downloaded package could not be read.", code=error_codes.E0708)
    out = result.stdout or ""
    if kind == KIND_RPM:
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        if len(lines) != 2:
            raise UpdateError("The downloaded package could not be read.", code=error_codes.E0708)
        return lines[0], lines[1]
    fields = {}
    for line in out.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields.setdefault(key.strip().lower(), value.strip())
    name_key, version_key = ("package", "version") if kind == KIND_DEB else ("name", "version")
    if not fields.get(name_key) or not fields.get(version_key):
        raise UpdateError("The downloaded package could not be read.", code=error_codes.E0708)
    return fields[name_key], fields[version_key]


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_package(path: str, *, kind: str, tag: str, asset: ReleaseAsset,
                   listed_sha256: str, run: Callable = _run) -> str:
    """Check a downloaded package and return its SHA-256.

    It must match both the ``SHA256SUMS`` line and the GitHub API digest,
    have exactly the asset's size, and its own metadata must name DZLL's
    package at the release's version.
    """

    if os.path.islink(path) or not os.path.isfile(path):
        raise UpdateError("The downloaded package is missing.", code=error_codes.E0708)
    if os.path.getsize(path) != asset.size:
        raise UpdateError("The downloaded package has the wrong size.", code=error_codes.E0708)
    actual = _sha256_file(path)
    if not listed_sha256 or actual != listed_sha256:
        raise UpdateError("The downloaded package does not match the release checksum.", code=error_codes.E0708)
    if not asset.digest or actual != asset.digest:
        raise UpdateError("The downloaded package does not match GitHub's checksum.", code=error_codes.E0708)
    name, version = read_package_metadata(kind, path, run)
    if name != PACKAGE_NAMES[kind]:
        raise UpdateError("The downloaded package is not DZLL.", code=error_codes.E0708)
    if _package_base_version(version) != base_version(tag):
        raise UpdateError("The downloaded package has the wrong version.", code=error_codes.E0708)
    return actual


# ---------------------------------------------------------------------------
# Update cache
# ---------------------------------------------------------------------------

def _remove(path: str) -> None:
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def _ensure_private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.path.islink(path) or not os.path.isdir(path):
        raise UpdateError("The update folder could not be created.", code=error_codes.E0705)
    os.chmod(path, 0o700)


def cleanup_update_cache(current: str | None = None, *, keep_tag: str | None = None) -> None:
    """Remove every update package that is no longer needed.

    Keeps only one folder: ``keep_tag`` when given, otherwise the newest tag
    that is still newer than the running version (a downloaded update not
    yet installed).  Partial downloads are always removed.
    """

    current = APP_VERSION if current is None else current
    try:
        entries = list(os.scandir(UPDATES_DIR))
    except (FileNotFoundError, NotADirectoryError):
        return
    except OSError:
        return
    if keep_tag is None:
        newer = [
            e.name for e in entries
            if e.is_dir(follow_symlinks=False) and is_newer_release(e.name, current)
        ]
        keep_tag = max(newer, key=parse_version) if newer else None
    for entry in entries:
        if entry.name in _KEPT_FILES and entry.is_file(follow_symlinks=False):
            continue
        if entry.name == keep_tag and entry.is_dir(follow_symlinks=False):
            try:
                for inner in os.scandir(entry.path):
                    if inner.name.endswith(".part"):
                        _remove(inner.path)
            except OSError:
                pass
            continue
        _remove(entry.path)


# ---------------------------------------------------------------------------
# Download and verify
# ---------------------------------------------------------------------------

def manual_install_command(kind: str, path: str) -> str:
    quoted = shlex.quote(path)
    if kind == KIND_RPM:
        return f"sudo dnf install {quoted}"
    if kind == KIND_DEB:
        return f"sudo apt install {quoted}"
    return f"sudo pacman -U {quoted}"


def prepare_update(
    tag: str,
    target: InstallTarget,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
    run: Callable = _run,
) -> PreparedUpdate:
    """Download and verify the package for ``tag``.

    A package already downloaded for this tag is reused when it still
    passes every check, so a retry does not download it again.  Raises
    ``UpdateError`` or ``UpdateCancelled``; a failed or cancelled download
    leaves no file behind.
    """

    if not is_newer_release(tag):
        raise UpdateError("This version is not newer than the one you have.", code=error_codes.E0703)
    release = fetch_release(tag)
    asset, sums_asset, signature_asset = select_assets(release, target)
    if asset.size <= 0 or asset.size > MAX_PACKAGE_BYTES:
        raise UpdateError("The package is larger than expected.", code=error_codes.E0703)
    if not asset.digest:
        raise UpdateError("GitHub did not report a checksum for the package.", code=error_codes.E0703)

    sums = bytearray()
    _stream(sums_asset.url, max_bytes=MAX_CHECKSUMS_BYTES, sink=sums.extend, cancel=cancel, progress=None)
    signature = bytearray()
    _stream(signature_asset.url, max_bytes=MAX_SIGNATURE_BYTES, sink=signature.extend, cancel=cancel,
            progress=None)
    # Only checksums signed by the DZLL release key are trusted.
    verify_signature(bytes(sums), bytes(signature))
    listed = checksum_for(sums.decode("utf-8", "replace"), asset.name)
    if not listed:
        raise UpdateError("The release checksum file does not list the package.", code=error_codes.E0703)

    _ensure_private_dir(UPDATES_DIR)
    cleanup_update_cache(keep_tag=tag)
    folder = os.path.join(UPDATES_DIR, tag)
    _ensure_private_dir(folder)
    final_path = os.path.join(folder, asset.name)

    if os.path.lexists(final_path):
        try:
            sha = verify_package(final_path, kind=target.kind, tag=tag, asset=asset,
                                 listed_sha256=listed, run=run)
            if progress is not None:
                progress(asset.size, asset.size)
            return PreparedUpdate(tag, target.kind, final_path, sha)
        except UpdateError:
            _remove(final_path)

    part_path = final_path + ".part"
    _remove(part_path)
    try:
        fd = os.open(part_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            written = _stream(
                asset.url,
                max_bytes=asset.size,
                sink=handle.write,
                cancel=cancel,
                progress=(lambda n: progress(n, asset.size)) if progress is not None else None,
            )
            handle.flush()
            os.fsync(handle.fileno())
        if written != asset.size:
            raise UpdateError("The download was incomplete. Try again.", code=error_codes.E0704)
        os.replace(part_path, final_path)
    except BaseException:
        _remove(part_path)
        raise

    try:
        sha = verify_package(final_path, kind=target.kind, tag=tag, asset=asset,
                             listed_sha256=listed, run=run)
    except BaseException:
        _remove(final_path)
        raise
    return PreparedUpdate(tag, target.kind, final_path, sha)
