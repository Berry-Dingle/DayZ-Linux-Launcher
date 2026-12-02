"""Direct Connect custom server store and its injection into the browser rows."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dzll_launcher import config, window
from dzll_launcher.custom_servers import (
    SCHEMA_VERSION,
    CustomServer,
    CustomServerStore,
    CustomServerStoreReadOnly,
    load_custom_servers,
    merge_custom_rows,
    save_custom_servers,
    with_verified,
)
from dzll_launcher.dayz_rules import assess_direct_connect_mods
from dzll_launcher.window import DZLLWindow, fav_key
from dzll_launcher.workshop_mods import parse_mods_from_db

from test_browser_server_ingestion_validation import _BrowserHost


def record(ip="203.0.113.10", gport=2302, qport=27016, **extra):
    values = dict(ip=ip, gport=gport, qport=qport, qport_source="steam", name="My Server",
                  map="chernarusplus", mods=[(1559212036, "CF"), (1564026768, "COT")],
                  added_at=1_700_000_000, last_verified_at=1_700_000_100)
    values.update(extra)
    return CustomServer.create(**values)


def write(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")


# --- path and record ---------------------------------------------------------


def test_path_is_in_dzll_config_dir():
    assert config.CUSTOM_SERVERS_PATH.endswith("/.config/dzll/custom_servers.json")


def test_record_round_trip_and_key():
    rec = record()
    assert rec.key == "203.0.113.10:2302" == fav_key("203.0.113.10", 2302)
    assert CustomServer.from_json(rec.to_json()) == rec


@pytest.mark.parametrize("bad", [
    dict(ip="example.com"),
    dict(ip="203.0.113.10", gport=0),
    dict(qport=None),
    dict(qport=70000),
    dict(qport_source="guess"),
    dict(mods=[(1, "junk")]),
    dict(mods=[(1151700, "Livonia")]),
    dict(mods=[(0, "Unidentified")]),
])
def test_record_rejects_invalid_fields(bad):
    with pytest.raises(ValueError):
        record(**bad)


def test_record_has_no_query_port_fallback():
    with pytest.raises(ValueError):
        CustomServer.create(ip="203.0.113.10", gport=2302, qport=None, qport_source="manual")


def test_duplicate_mods_keep_first():
    rec = record(mods=[(1559212036, "CF"), (1559212036, "CF again")])
    assert rec.mods == ((1559212036, "CF"),)


def test_db_row_shape_parses_like_a_database_row():
    row = record().to_db_row()
    assert parse_mods_from_db(row["mods"]) == [(1559212036, "CF"), (1564026768, "COT")]
    assert row["modCount"] == 2 and row["ping"] == -1 and row["bm_rank"] == 999999999
    assert record(name="").to_db_row()["name"] == "203.0.113.10:2302"


def test_record_accepts_direct_connect_verdict_mods():
    decoded = {"mod_chunks": 1, "mods_complete": True, "mods_truncated": False,
               "mods": [{"workshop_id": 1559212036, "name": "CF", "hash": 1}]}
    verdict = assess_direct_connect_mods(decoded)
    assert record(mods=verdict.mods).mods_json() == verdict.mods_json()


def test_with_verified_keeps_identity_and_added_at():
    fresh = with_verified(record(), name="Renamed", map="", mods=[(1559212036, "CF")], verified_at=5)
    assert fresh.key == record().key and fresh.added_at == 1_700_000_000
    assert fresh.name == "Renamed" and fresh.map == "chernarusplus"
    assert fresh.mods == ((1559212036, "CF"),) and fresh.last_verified_at == 5


# --- load and save -----------------------------------------------------------


def test_missing_file_is_empty_and_writable(tmp_path):
    store = load_custom_servers(tmp_path / "custom_servers.json")
    assert store.records == {} and store.writable


def test_save_then_load_round_trip(tmp_path):
    path = tmp_path / "custom_servers.json"
    store = CustomServerStore()
    store.upsert(record())
    store.upsert(record(ip="198.51.100.7", gport=2402, qport=2405, qport_source="manual"))
    save_custom_servers(store, path)
    document = json.loads(path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION and len(document["servers"]) == 2
    loaded = load_custom_servers(path)
    assert loaded.writable and loaded.records == store.records


def test_upsert_replaces_and_remove(tmp_path):
    store = CustomServerStore()
    store.upsert(record(name="Old"))
    store.upsert(record(name="New"))
    assert len(store.records) == 1 and store.get("203.0.113.10:2302").name == "New"
    assert store.remove("203.0.113.10:2302") and not store.remove("203.0.113.10:2302")


@pytest.mark.parametrize("content", [
    "{not json",
    "[]",
    json.dumps({"schema_version": SCHEMA_VERSION + 1, "servers": []}),
    json.dumps({"schema_version": "1", "servers": []}),
    json.dumps({"schema_version": SCHEMA_VERSION, "servers": {}}),
])
def test_unreadable_or_foreign_file_is_read_only_and_never_overwritten(tmp_path, content):
    path = tmp_path / "custom_servers.json"
    path.write_text(content, encoding="utf-8")
    store = load_custom_servers(path)
    assert not store.writable and store.load_error
    store.upsert(record())
    with pytest.raises(CustomServerStoreReadOnly):
        save_custom_servers(store, path)
    assert path.read_text(encoding="utf-8") == content


def test_invalid_records_are_skipped_and_protect_the_file(tmp_path):
    path = tmp_path / "custom_servers.json"
    write(path, {"schema_version": SCHEMA_VERSION,
                 "servers": [record().to_json(), {"ip": "bad"}]})
    before = path.read_text()
    store = load_custom_servers(path)
    assert list(store.records) == ["203.0.113.10:2302"]
    assert store.skipped_records == 1 and not store.writable
    with pytest.raises(CustomServerStoreReadOnly):
        save_custom_servers(store, path)
    assert path.read_text() == before


# --- merge with the database ------------------------------------------------


def test_merge_injects_only_servers_missing_from_db():
    store = CustomServerStore()
    store.upsert(record())
    store.upsert(record(ip="198.51.100.7", gport=2402, qport=2405))
    rows, injected, shadowed = merge_custom_rows({"203.0.113.10:2302"}, store)
    assert [r["ip"] for r in rows] == ["198.51.100.7"]
    assert injected == {"198.51.100.7:2402"} and shadowed == {"203.0.113.10:2302"}
    assert store.get("203.0.113.10:2302") is not None  # DB wins, record kept


def test_merge_without_store():
    assert merge_custom_rows({"x"}, None) == ([], frozenset(), frozenset())


def _host(store, captured):
    return SimpleNamespace(
        custom_servers=store,
        _startup_live_generation=0,
        _server_companion_rows_loaded=False,
        _set_map_choices=lambda *_: None,
        _load_rows_into_store=lambda rows: captured.extend(rows) or True,
        _restore_server_companion_if_enabled=lambda: None,
        _set_updating=lambda *_: None,
        _auto_sort_lowest_ping_after_startup=lambda: None,
        _complete_startup_presentation=lambda: None,
    )


def test_apply_db_rows_appends_custom_servers_and_db_wins():
    store = CustomServerStore()
    store.upsert(record())                                          # also in DB
    store.upsert(record(ip="198.51.100.7", gport=2402, qport=2405))  # custom only
    db_rows = [{"ip": "203.0.113.10", "gport": 2302, "qport": 2303, "name": "DB copy"}]
    captured = []
    host = _host(store, captured)
    DZLLWindow._apply_db_rows(host, db_rows, False)
    assert [(r["ip"], r["name"]) for r in captured] == [
        ("203.0.113.10", "DB copy"), ("198.51.100.7", "My Server"),
    ]
    assert host._custom_server_injected_keys == {"198.51.100.7:2402"}


def test_apply_db_rows_shows_custom_server_again_when_db_drops_it():
    store = CustomServerStore()
    store.upsert(record())
    captured = []
    DZLLWindow._apply_db_rows(_host(store, captured), [], False)
    assert [r["ip"] for r in captured] == ["203.0.113.10"]


def test_apply_db_rows_without_store_is_unchanged():
    captured = []
    host = _host(None, captured)
    del host.custom_servers
    DZLLWindow._apply_db_rows(host, [{"ip": "10.0.0.1", "gport": 2302, "qport": 2303}], False)
    assert [r["ip"] for r in captured] == ["10.0.0.1"]
    assert host._custom_server_injected_keys == frozenset()


def test_custom_row_builds_a_joinable_server_object(monkeypatch, tmp_path):
    monkeypatch.setattr(window.GLib, "timeout_add_seconds", lambda *_args: 1)
    monkeypatch.setattr(window, "suggestion_cache_path", lambda: tmp_path / "mod_suggestions_v1.json")
    host = _BrowserHost()
    rec = record()
    assert DZLLWindow._load_rows_into_store(host, [rec.to_db_row()])
    obj = host._obj_by_key[rec.key]
    assert (obj.ip, obj.gport, obj.qport) == ("203.0.113.10", 2302, 27016)
    assert obj.name == "My Server" and obj.mod_count == 2
    assert parse_mods_from_db(obj.mods_json) == [(1559212036, "CF"), (1564026768, "COT")]
