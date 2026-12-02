#!/usr/bin/env python3
from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable

from .atomic_json import _fsync_directory_best_effort
from .config import CACHE_DIR


MOD_METADATA_PATH = os.path.join(CACHE_DIR, "mod_metadata.json")
SCHEMA_VERSION = 1
MOD_DISPLAY_NAME_MAX_CHARS = 512
_CLEARABLE_FIELDS = {"install_folder", "last_used_at"}
_MOD_METADATA_LOCK = threading.RLock()
_MOD_METADATA_TRANSACTION = threading.local()
logger = logging.getLogger(__name__)

# Explicit directional formatting can visually reorder otherwise harmless text.
# ZWJ/ZWNJ are deliberately absent: both are meaningful in scripts and emoji.
_BIDI_FORMAT_CONTROLS = frozenset(
    {
        "\u061c",  # ARABIC LETTER MARK
        "\u200e",  # LEFT-TO-RIGHT MARK
        "\u200f",  # RIGHT-TO-LEFT MARK
        *map(chr, range(0x202A, 0x202F)),  # embeddings, overrides, PDF
        *map(chr, range(0x2066, 0x206A)),  # directional isolates and PDI
        *map(chr, range(0x206A, 0x2070)),  # deprecated directional controls
    }
)
_NON_SEMANTIC_FORMAT_CONTROLS = frozenset(
    {
        "\u200b",  # ZERO WIDTH SPACE
        "\u2060",  # WORD JOINER
        "\ufeff",  # ZERO WIDTH NO-BREAK SPACE / stray BOM
    }
)


class MetadataCacheReadError(OSError):
    """Operational cache read failure that must abort metadata mutation."""


class MetadataCacheUnsupportedVersionError(RuntimeError):
    """Existing cache uses a schema that this DZLL version cannot mutate."""


class _LoadStatus(Enum):
    MISSING = "missing"
    LOADED = "loaded"
    CORRUPT = "corrupt"
    UNSUPPORTED_VERSION = "unsupported_version"
    IO_ERROR = "io_error"


@dataclass(frozen=True)
class _LoadResult:
    status: _LoadStatus
    data: dict
    error: OSError | None = None


class _LoadedMetadata(dict):
    """Dictionary-compatible public result retaining its internal load status."""

    def __init__(self, data: dict, status: _LoadStatus):
        super().__init__(data)
        self.load_status = status


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _mod_key(mod_id) -> str:
    return str(int(mod_id))


def _fallback_name(mod_id) -> str:
    return f"@Mod-ID - {int(mod_id)}"


def _is_fallback_name(name: str, mod_id=None) -> bool:
    clean = str(name or "").strip()
    if not clean:
        return True
    if mod_id is not None:
        try:
            mid = int(mod_id)
            return clean in {_fallback_name(mid), str(mid), f"@{mid}"}
        except Exception:
            pass
    return clean.startswith("@Mod-ID - ")


def normalize_mod_display_name(name) -> str:
    """Return a bounded, single-line mod name while preserving visible Unicode.

    The 512-code-point ceiling is intentionally well above realistic UI labels
    while bounding cache, model, and shaping work from pathological metadata.
    Generated filesystem components receive a separate UTF-8 byte limit.
    """
    text = str(name or "")
    out: list[str] = []
    pending_space = False

    for character in text:
        codepoint = ord(character)
        if character in _BIDI_FORMAT_CONTROLS or character in _NON_SEMANTIC_FORMAT_CONTROLS:
            continue
        if character.isspace():
            pending_space = bool(out)
            continue
        if codepoint <= 0x1F or 0x7F <= codepoint <= 0x9F:
            continue
        if pending_space and len(out) < MOD_DISPLAY_NAME_MAX_CHARS:
            out.append(" ")
        pending_space = False
        if len(out) >= MOD_DISPLAY_NAME_MAX_CHARS:
            break
        out.append(character)

    return "".join(out).rstrip(" ")


def _normalize_cached_mods(mods: dict) -> dict:
    normalized = {}
    for key, value in mods.items():
        if not isinstance(value, dict):
            normalized[key] = value
            continue
        entry = dict(value)
        if "name" in entry:
            try:
                mod_id = int(key)
            except (TypeError, ValueError):
                mod_id = None
            cleaned_name = clean_display_mod_name(
                entry.get("name"), mod_id, fallback=False,
            )
            if cleaned_name:
                entry["name"] = cleaned_name
            else:
                entry.pop("name", None)
        normalized[key] = entry
    return normalized


def _empty_mod_metadata() -> dict:
    return {"version": SCHEMA_VERSION, "mods": {}}


def _version_diagnostic(value) -> str:
    """Describe a schema value without rendering arbitrary-length content."""
    if isinstance(value, bool):
        return repr(value)
    if isinstance(value, int):
        if -999_999_999_999_999_999 <= value <= 999_999_999_999_999_999:
            return str(value)
        magnitude = abs(value)
        digits = max(1, int((magnitude.bit_length() - 1) * 0.3010299956639812) + 1)
        if magnitude >= 10**digits:
            digits += 1
        return f"<int, approximately {digits} digits>"
    if isinstance(value, str):
        if len(value) <= 32:
            return repr(value)
        return f"<str, {len(value)} characters>"
    if isinstance(value, (list, tuple, dict, set)):
        return f"<{type(value).__name__}, {len(value)} items>"
    return f"<{type(value).__name__}>"


def _load_mod_metadata_result() -> _LoadResult:
    try:
        with open(MOD_METADATA_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return _LoadResult(_LoadStatus.MISSING, _empty_mod_metadata())
    except OSError as error:
        logger.warning(
            "Could not read mod metadata cache %s: %s",
            MOD_METADATA_PATH,
            type(error).__name__,
        )
        return _LoadResult(_LoadStatus.IO_ERROR, _empty_mod_metadata(), error)
    except Exception as error:
        logger.warning(
            "Ignoring malformed mod metadata cache %s: %s",
            MOD_METADATA_PATH,
            type(error).__name__,
        )
        return _LoadResult(_LoadStatus.CORRUPT, _empty_mod_metadata())

    if not isinstance(data, dict) or not isinstance(data.get("mods"), dict):
        logger.warning(
            "Ignoring malformed mod metadata cache %s: expected object with mods object",
            MOD_METADATA_PATH,
        )
        return _LoadResult(_LoadStatus.CORRUPT, _empty_mod_metadata())

    raw_version = data.get("version")
    if raw_version is None:
        version = SCHEMA_VERSION
    else:
        try:
            version = int(raw_version)
        except (TypeError, ValueError, OverflowError):
            logger.warning(
                "Mod metadata cache %s has malformed version %s; treating valid mods as schema %s",
                MOD_METADATA_PATH,
                _version_diagnostic(raw_version),
                SCHEMA_VERSION,
            )
            version = SCHEMA_VERSION

    if version != SCHEMA_VERSION:
        logger.warning(
            "Ignoring mod metadata cache %s with unsupported schema version %s (expected %s)",
            MOD_METADATA_PATH,
            _version_diagnostic(version),
            SCHEMA_VERSION,
        )
        return _LoadResult(_LoadStatus.UNSUPPORTED_VERSION, _empty_mod_metadata())

    return _LoadResult(
        _LoadStatus.LOADED,
        {
            "version": SCHEMA_VERSION,
            "mods": _normalize_cached_mods(data["mods"]),
        },
    )


def load_mod_metadata() -> dict:
    result = _load_mod_metadata_result()
    if result.status is _LoadStatus.IO_ERROR:
        raise MetadataCacheReadError(
            f"Could not read mod metadata cache: {MOD_METADATA_PATH}"
        ) from result.error
    return _LoadedMetadata(result.data, result.status)


def save_mod_metadata(data: dict) -> None:
    clean = data if isinstance(data, dict) else {}
    mods = clean.get("mods")
    if not isinstance(mods, dict):
        mods = {}
    out = {"version": SCHEMA_VERSION, "mods": _normalize_cached_mods(mods)}
    os.makedirs(CACHE_DIR, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="mod_metadata.", suffix=".tmp", dir=CACHE_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(out, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, MOD_METADATA_PATH)
        _fsync_directory_best_effort(Path(CACHE_DIR))
    except Exception:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass
        raise


def _cleanup_stale_metadata_temps() -> None:
    """Keep only the ten newest abandoned metadata writer temporaries."""
    try:
        entries = []
        for entry in Path(CACHE_DIR).iterdir():
            if entry.name.startswith("mod_metadata.") and entry.name.endswith(".tmp"):
                try:
                    if entry.is_symlink() or not entry.is_file():
                        continue
                    entries.append((entry.stat().st_mtime_ns, entry.name, entry))
                except OSError:
                    continue
        entries.sort(key=lambda item: (-item[0], item[1]))
        for _mtime_ns, _name, entry in entries[10:]:
            try:
                if not entry.is_symlink() and entry.is_file():
                    entry.unlink()
            except OSError:
                continue
    except OSError:
        return


def _mod_metadata_lock_path() -> str:
    return f"{MOD_METADATA_PATH}.lock"


def _mutate_mod_metadata(mutate: Callable[[dict], None]) -> None:
    """Serialize a complete load/mutate/save transaction across threads and processes."""
    with _MOD_METADATA_LOCK:
        active_data = getattr(_MOD_METADATA_TRANSACTION, "data", None)
        if active_data is not None:
            mutate(active_data)
            return

        lock_path = _mod_metadata_lock_path()
        os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
        with open(lock_path, "a+b") as lock_handle:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            try:
                data = load_mod_metadata()
                if getattr(data, "load_status", None) is _LoadStatus.UNSUPPORTED_VERSION:
                    raise MetadataCacheUnsupportedVersionError(
                        f"Cannot update unsupported mod metadata cache: {MOD_METADATA_PATH}"
                    )
                _MOD_METADATA_TRANSACTION.data = data
                try:
                    mutate(data)
                    save_mod_metadata(data)
                    _cleanup_stale_metadata_temps()
                finally:
                    del _MOD_METADATA_TRANSACTION.data
            finally:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def clean_display_mod_name(name, mod_id=None, *, fallback: bool = True) -> str:
    """Normalize a display name and remove one authoritative DZLL ID suffix.

    Suffix removal is deliberately keyed to ``mod_id``.  A matching suffix is
    removed only when doing so would not reveal another identical suffix; this
    makes repeated cleaning idempotent without recursively peeling decorations.
    """
    raw = normalize_mod_display_name(name)
    if raw and mod_id is not None:
        try:
            suffix = f"__{int(mod_id)}"
        except (TypeError, ValueError):
            suffix = ""
        if suffix and raw.endswith(suffix):
            candidate = raw[:-len(suffix)].strip()
            if candidate and not candidate.endswith(suffix):
                raw = candidate
    if raw:
        return raw
    if fallback and mod_id is not None:
        try:
            return _fallback_name(mod_id)
        except Exception:
            pass
    return ""


def upsert_mod_metadata(
    mod_id,
    *,
    name=None,
    size_bytes=None,
    install_folder=None,
    subscribed=None,
    installed=None,
    updated_at=None,
    clear_fields=None,
) -> None:
    key = _mod_key(mod_id)
    mid = int(mod_id)
    now = updated_at or _utc_now()

    def mutate(data: dict) -> None:
        mods = data.setdefault("mods", {})
        existing = mods.get(key) if isinstance(mods.get(key), dict) else {}
        entry = dict(existing)
        entry["id"] = mid

        for field in clear_fields or []:
            if field in _CLEARABLE_FIELDS:
                entry[field] = None

        cleaned_name = (
            clean_display_mod_name(name, mid, fallback=False)
            if name is not None else None
        )
        if cleaned_name and not _is_fallback_name(cleaned_name, mid):
            entry["name"] = cleaned_name

        if size_bytes is not None:
            try:
                size_i = int(size_bytes)
                if size_i > 0:
                    entry["size_bytes"] = size_i
            except Exception:
                pass
        if install_folder is not None:
            folder = str(install_folder or "").strip()
            if folder:
                entry["install_folder"] = folder
        if subscribed is not None:
            entry["subscribed"] = bool(subscribed)
        if installed is not None:
            entry["installed"] = bool(installed)
        entry["updated_at"] = str(now)

        mods[key] = entry

    _mutate_mod_metadata(mutate)


def upsert_many_names(names_by_id) -> None:
    """Persist strong Workshop names atomically with one shared update timestamp.

    Empty and weak-only inputs are no-ops.  Once a transaction begins, either
    every eligible name reaches the cache together or the prior cache remains.
    """
    updates: dict[str, tuple[int, str]] = {}
    for raw_mid, name in (names_by_id or {}).items():
        mid = int(raw_mid)
        cleaned_name = clean_display_mod_name(name, mid, fallback=False)
        if not cleaned_name or _is_fallback_name(cleaned_name, mid):
            continue
        updates[str(mid)] = (mid, cleaned_name)

    if not updates:
        return

    now = _utc_now()

    def mutate(data: dict) -> None:
        mods = data.setdefault("mods", {})
        for key, (mid, cleaned_name) in updates.items():
            existing = mods.get(key) if isinstance(mods.get(key), dict) else {}
            entry = dict(existing)
            entry["id"] = mid
            entry["name"] = cleaned_name
            entry["updated_at"] = now
            mods[key] = entry

    _mutate_mod_metadata(mutate)


def upsert_many_from_ugc_state(state_by_id, *, names_by_id=None) -> None:
    names = names_by_id or {}
    now = _utc_now()

    def mutate(data: dict) -> None:
        mods = data.setdefault("mods", {})
        for raw_mid, state in (state_by_id or {}).items():
            if not isinstance(state, dict):
                continue
            try:
                mid = int(raw_mid)
            except Exception:
                try:
                    mid = int(state.get("id") or 0)
                except Exception:
                    mid = 0
            if mid <= 0:
                continue
            key = str(mid)
            existing = mods.get(key) if isinstance(mods.get(key), dict) else {}
            entry = dict(existing)
            entry["id"] = mid

            name = names.get(mid) or names.get(str(mid)) if isinstance(names, dict) else None
            cleaned_name = (
                clean_display_mod_name(name, mid, fallback=False)
                if name is not None else None
            )
            if cleaned_name and not _is_fallback_name(cleaned_name, mid):
                entry["name"] = cleaned_name

            size_bytes = 0
            for field in ("size_on_disk", "total_bytes"):
                try:
                    candidate = int(state.get(field) or 0)
                except Exception:
                    candidate = 0
                if candidate > 0:
                    size_bytes = candidate
                    break
            if size_bytes > 0:
                entry["size_bytes"] = size_bytes

            folder = str(state.get("install_folder") or "").strip()
            if folder:
                entry["install_folder"] = folder
            elif state.get("install_folder") is None and bool(state.get("installed")) is False:
                entry["install_folder"] = None
            if "subscribed" in state:
                entry["subscribed"] = bool(state.get("subscribed"))
            if "installed" in state:
                entry["installed"] = bool(state.get("installed"))
            entry["updated_at"] = now
            mods[key] = entry

    _mutate_mod_metadata(mutate)


def mark_mods_used(mod_ids: Iterable[int], *, names_by_id=None, used_at=None) -> None:
    timestamp = used_at or _utc_now()
    names = names_by_id or {}

    def mutate(data: dict) -> None:
        mods = data.setdefault("mods", {})
        for raw_mid in mod_ids or []:
            try:
                mid = int(raw_mid)
            except Exception:
                continue
            if mid <= 0:
                continue
            key = str(mid)
            existing = mods.get(key) if isinstance(mods.get(key), dict) else {}
            entry = dict(existing)
            entry["id"] = mid
            name = names.get(mid) or names.get(str(mid)) if isinstance(names, dict) else None
            cleaned_name = (
                clean_display_mod_name(name, mid, fallback=False)
                if name is not None else None
            )
            if cleaned_name and not _is_fallback_name(cleaned_name, mid):
                entry["name"] = cleaned_name
            entry["last_used_at"] = str(timestamp)
            entry["updated_at"] = str(timestamp)
            mods[key] = entry

    _mutate_mod_metadata(mutate)


def clear_mods_last_used(mod_ids: Iterable[int]) -> None:
    """Forget the "Last Used" stamp of mods that were unsubscribed or removed.

    A later resubscription then starts from "Never" instead of showing the
    previous subscription's history. Other metadata (name, size) is kept.
    """
    keys = set()
    for raw_mid in mod_ids or []:
        try:
            mid = int(raw_mid)
        except Exception:
            continue
        if mid > 0:
            keys.add(str(mid))
    if not keys:
        return

    def mutate(data: dict) -> None:
        mods = data.setdefault("mods", {})
        for key in keys:
            entry = mods.get(key)
            if isinstance(entry, dict) and "last_used_at" in entry:
                entry = dict(entry)
                entry.pop("last_used_at", None)
                mods[key] = entry

    _mutate_mod_metadata(mutate)
