# custom_servers.py
"""Servers the user added by IP (Direct Connect), kept in their own JSON file.

A custom server is shown in the browser only while the server database has
no row for the same ``ip:gameport``: the database row wins, and the custom
record stays in the file so the server comes back if the database drops it.

The store fails closed: a file that exists but cannot be read, or that was
written by a newer schema, is never overwritten.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from .atomic_json import atomic_write_json
from .config import CUSTOM_SERVERS_PATH
from .dayz_rules import workshop_id
from .server_endpoint import ServerEndpointValidationError, normalize_server_endpoint

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
QPORT_SOURCES = frozenset({"steam", "manual"})


def server_key(ip: str, gport: int) -> str:
    """Same key as favourites and browser rows (``window.fav_key``)."""
    return f"{ip}:{int(gport)}"


def _text(value: Any, limit: int = 256) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _timestamp(value: Any) -> int:
    return value if type(value) is int and value >= 0 else 0


def _clean_mods(value: Any) -> tuple[tuple[int, str], ...] | None:
    """Validate a stored mod list; None when it is not a list of mod entries."""
    if not isinstance(value, list):
        return None
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for item in value:
        if not isinstance(item, dict):
            return None
        mid = item.get("steamWorkshopId")
        if type(mid) is not int or not workshop_id(mid):
            return None
        if mid in seen:
            continue
        seen.add(mid)
        out.append((mid, _text(item.get("name"))))
    return tuple(out)


@dataclass(frozen=True)
class CustomServer:
    ip: str
    gport: int
    qport: int
    qport_source: str
    name: str = ""
    map: str = ""
    mods: tuple[tuple[int, str], ...] = ()
    added_at: int = 0
    last_verified_at: int = 0

    @property
    def key(self) -> str:
        return server_key(self.ip, self.gport)

    @classmethod
    def create(cls, *, ip: Any, gport: Any, qport: Any, qport_source: str, name: Any = "",
               map: Any = "", mods: Iterable[tuple[int, str]] = (), added_at: int = 0,
               last_verified_at: int = 0) -> "CustomServer":
        """Build a validated record. Raises ValueError on any invalid field."""
        try:
            nip, ngport, nqport = normalize_server_endpoint(ip, gport, qport)
        except (AttributeError, ServerEndpointValidationError) as exc:
            raise ValueError(f"invalid endpoint: {exc}") from exc
        if qport_source not in QPORT_SOURCES:
            raise ValueError(f"invalid query-port source: {qport_source!r}")
        cleaned = _clean_mods([{"steamWorkshopId": mid, "name": nm} for mid, nm in mods])
        if cleaned is None:
            raise ValueError("invalid mod list")
        return cls(
            ip=nip, gport=ngport, qport=nqport, qport_source=qport_source,
            name=_text(name), map=_text(map), mods=cleaned,
            added_at=_timestamp(added_at), last_verified_at=_timestamp(last_verified_at),
        )

    @classmethod
    def from_json(cls, value: Any) -> "CustomServer":
        if not isinstance(value, dict):
            raise ValueError("record is not an object")
        mods = _clean_mods(value.get("mods"))
        if mods is None:
            raise ValueError("invalid mod list")
        return cls.create(
            ip=value.get("ip"), gport=value.get("gport"), qport=value.get("qport"),
            qport_source=value.get("qport_source"), name=value.get("name"),
            map=value.get("map"), mods=mods, added_at=value.get("added_at"),
            last_verified_at=value.get("last_verified_at"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "ip": self.ip,
            "gport": self.gport,
            "qport": self.qport,
            "qport_source": self.qport_source,
            "name": self.name,
            "map": self.map,
            "mods": [{"name": name, "steamWorkshopId": mid} for mid, name in self.mods],
            "added_at": self.added_at,
            "last_verified_at": self.last_verified_at,
        }

    def mods_json(self) -> str:
        """The mod list in the server database ``mods`` column shape."""
        return json.dumps([{"name": name, "steamWorkshopId": mid} for mid, name in self.mods])

    def to_db_row(self) -> dict[str, Any]:
        """A row in the server database shape, for the normal row builders.

        Live values (players, ping, time, password) start neutral and are
        filled in by the ordinary live refresh.
        """
        return {
            "ip": self.ip,
            "gport": self.gport,
            "qport": self.qport,
            "name": self.name or self.key,
            "map": self.map,
            "players": 0,
            "maxPlayers": 0,
            "password": 0,
            "mods": self.mods_json(),
            "modCount": len(self.mods),
            "third_person": 0,
            "timeWarp": None,
            "time": "",
            "country": "",
            "ping": -1,
            "bm_rank": 999999999,
        }


@dataclass
class CustomServerStore:
    records: dict[str, CustomServer] = field(default_factory=dict)
    writable: bool = True
    load_error: str = ""
    skipped_records: int = 0

    def get(self, key: str) -> CustomServer | None:
        return self.records.get(key)

    def upsert(self, record: CustomServer) -> None:
        self.records[record.key] = record

    def remove(self, key: str) -> bool:
        return self.records.pop(key, None) is not None


def load_custom_servers(path: str | os.PathLike[str] = CUSTOM_SERVERS_PATH) -> CustomServerStore:
    """Load the store. Invalid records are skipped, not deleted from disk.

    A missing file is an empty, writable store. An unreadable file, a
    non-object document or a newer schema gives a read-only store.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except FileNotFoundError:
        return CustomServerStore()
    except (OSError, ValueError) as exc:
        logger.warning("Custom server list could not be read; it will not be changed: %s", exc)
        return CustomServerStore(writable=False, load_error=f"unreadable: {exc}")
    if not isinstance(document, dict):
        return CustomServerStore(writable=False, load_error="not a JSON object")
    version = document.get("schema_version")
    if type(version) is not int or version < 1:
        return CustomServerStore(writable=False, load_error=f"invalid schema_version {version!r}")
    if version > SCHEMA_VERSION:
        return CustomServerStore(writable=False, load_error=f"newer schema_version {version}")
    raw_servers = document.get("servers")
    if not isinstance(raw_servers, list):
        return CustomServerStore(writable=False, load_error="servers is not a list")
    store = CustomServerStore()
    for raw in raw_servers:
        try:
            record = CustomServer.from_json(raw)
        except ValueError as exc:
            store.skipped_records += 1
            logger.warning("Skipping invalid custom server record: %s", exc)
            continue
        store.upsert(record)
    if store.skipped_records:
        # Saving would drop the skipped records; keep them on disk instead.
        store.writable = False
        store.load_error = f"{store.skipped_records} invalid record(s)"
    return store


class CustomServerStoreReadOnly(RuntimeError):
    pass


def save_custom_servers(store: CustomServerStore,
                        path: str | os.PathLike[str] = CUSTOM_SERVERS_PATH) -> None:
    if not store.writable:
        raise CustomServerStoreReadOnly(
            f"custom server list is read-only ({store.load_error or 'not loaded'})"
        )
    document = {
        "schema_version": SCHEMA_VERSION,
        "servers": [store.records[k].to_json() for k in sorted(store.records)],
    }
    atomic_write_json(path, document, indent=2, sort_keys=True)


def with_verified(record: CustomServer, *, name: str, map: str,
                  mods: Iterable[tuple[int, str]], verified_at: int) -> CustomServer:
    """A copy of ``record`` with freshly queried name, map and mods."""
    return CustomServer.create(
        ip=record.ip, gport=record.gport, qport=record.qport, qport_source=record.qport_source,
        name=name or record.name, map=map or record.map, mods=mods,
        added_at=record.added_at, last_verified_at=verified_at,
    )


def merge_custom_rows(db_keys: Iterable[str], store: CustomServerStore | None
                      ) -> tuple[list[dict[str, Any]], frozenset[str], frozenset[str]]:
    """Rows to append to the database rows.

    Returns ``(rows, injected_keys, shadowed_keys)``. A custom server whose
    key is already in the database is shadowed (not injected).
    """
    if store is None or not store.records:
        return [], frozenset(), frozenset()
    known = set(db_keys)
    rows: list[dict[str, Any]] = []
    injected: set[str] = set()
    shadowed: set[str] = set()
    for key in sorted(store.records):
        if key in known:
            shadowed.add(key)
            continue
        rows.append(store.records[key].to_db_row())
        injected.add(key)
    return rows, frozenset(injected), frozenset(shadowed)
