"""Restart-schedule seeds: parsing, quality gate, freshness and DB reading."""

import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from dzll_launcher import db, restart_seed
from dzll_launcher.restart_seed import (
    EMPTY_SNAPSHOT,
    RestartSeedMetadata,
    build_snapshot,
    metadata_from_mapping,
    parse_iso_timestamp,
    seed_from_row,
)

HOUR = 3600
DAY = 86400
COMPUTED_AT = datetime(2026, 11, 30, 23, 30, 19, tzinfo=timezone.utc).timestamp()
BUILT_AT = COMPUTED_AT + 600
META = RestartSeedMetadata(
    built_at=BUILT_AT, restart_computed_at=COMPUTED_AT, restart_schema_version="1"
)


def clock(seconds: float) -> str:
    seconds = int(round(seconds / 60.0) * 60) % DAY
    return f"{seconds // HOUR:02d}:{seconds % HOUR // 60:02d}"


def daily_times(period: int, phase: float) -> str:
    return ",".join(clock(phase + i * period) for i in range(DAY // period))


def row(**overrides):
    period = overrides.pop("period", 4 * HOUR)
    phase = overrides.pop("phase", 14.0)
    next_at = COMPUTED_AT - (COMPUTED_AT - phase) % period + period
    base = {
        "ip": "162.19.126.185",
        "gport": 2302,
        "qport": 27016,
        "restart_status": "confident",
        "restart_basis": "offline",
        "restart_cycle_s": period,
        "restart_phase_s": phase,
        "restart_times": daily_times(period, phase) if DAY % period == 0 else "16:04,21:04,02:04,07:04,12:04",
        "restart_downtime_s": 125,
        "next_restart_at": int(next_at),
        "restart_observations": 36,
        "restart_misses": 2,
        "restart_unscheduled": 8,
        "restart_last_observed_at": COMPUTED_AT - 2 * HOUR,
        "restart_jitter_s": 22,
        "restart_schedule_since": COMPUTED_AT - 3 * DAY,
        "restart_previous_times": None,
        "restart_changed_at": None,
    }
    base.update(overrides)
    return base


def test_metadata_parsing():
    meta = metadata_from_mapping(
        {
            "built_at": "2026-12-01T00:09:08+00:00",
            "restart_computed_at": "2026-11-30T23:30:49+00:00",
            "restart_schema_version": "1",
        }
    )
    assert meta.built_at == parse_iso_timestamp("2026-12-01T00:09:08+00:00")
    assert meta.schema_supported
    assert parse_iso_timestamp("2026-12-01T00:09:08") is None  # naive: rejected
    assert parse_iso_timestamp("not a date") is None
    assert parse_iso_timestamp(None) is None
    assert not metadata_from_mapping({"restart_schema_version": "2"}).schema_supported


def test_good_row_becomes_seed():
    seed, reason = seed_from_row(row(), META)
    assert reason == "ok"
    assert seed.server_key == "162.19.126.185:2302"
    assert seed.period_seconds == 4 * HOUR
    assert seed.phase_seconds == 14.0
    assert seed.sc_supported
    assert seed.downtime_seconds == 125


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"restart_status": "tentative"}, "not_confident"),
        ({"restart_basis": "drain"}, "not_offline_basis"),
        ({"ip": "not-an-ip"}, "bad_endpoint"),
        ({"restart_cycle_s": 7000}, "bad_cycle"),
        ({"restart_phase_s": 4 * HOUR + 1}, "bad_phase"),
        ({"restart_phase_s": None}, "bad_phase"),
        ({"next_restart_at": None}, "grid_inconsistent"),
        ({"restart_times": "01:00,05:00,09:00,13:00,17:00,21:00"}, "grid_inconsistent"),
        ({"restart_times": "00:00,04:00"}, "grid_inconsistent"),
        ({"restart_times": "0:00,4:00"}, "bad_times"),
        ({"restart_times": ""}, "bad_times"),
        ({"restart_observations": None}, "missing_quality"),
        ({"restart_misses": -1}, "missing_quality"),
        ({"restart_observations": 5, "restart_misses": 0, "restart_unscheduled": 0}, "too_few_observations"),
        ({"restart_misses": 5}, "too_many_misses"),
        ({"restart_observations": 10, "restart_misses": 0, "restart_unscheduled": 5}, "too_many_unscheduled"),
        ({"restart_last_observed_at": COMPUTED_AT - DAY - 1}, "not_recently_observed"),
        ({"restart_last_observed_at": None}, "missing_quality"),
    ],
)
def test_row_level_gate_rejections(overrides, reason):
    assert seed_from_row(row(**overrides), META) == (None, reason)


def test_gate_boundaries_are_inclusive_where_decided():
    # Exactly 6 observations passes.
    assert seed_from_row(
        row(restart_observations=6, restart_misses=0, restart_unscheduled=2), META
    )[1] == "ok"
    # 4 misses in 40 slots is exactly 10 % and passes; 5 in 41 does not.
    assert seed_from_row(row(restart_observations=36, restart_misses=4), META)[1] == "ok"
    # Unscheduled must be strictly fewer than half the observations.
    assert seed_from_row(
        row(restart_observations=10, restart_misses=0, restart_unscheduled=4), META
    )[1] == "ok"
    # Seen exactly 24 h before the restart job ran still passes.
    assert seed_from_row(row(restart_last_observed_at=COMPUTED_AT - DAY), META)[1] == "ok"


def test_red_dawn_like_row_passes_with_two_misses():
    # Two misses in 38 slots: the case that made "0 misses" too strict.
    assert seed_from_row(row(restart_observations=36, restart_misses=2), META)[1] == "ok"


def test_long_cycles_allow_two_cycles_since_last_observation():
    # 12 h: two cycles is 24 h, the same as the default window.
    twelve = row(period=12 * HOUR, phase=300.0, restart_observations=14, restart_misses=0, restart_unscheduled=1)
    twelve["restart_last_observed_at"] = COMPUTED_AT - 24 * HOUR
    assert seed_from_row(twelve, META)[1] == "ok"
    twelve["restart_last_observed_at"] = COMPUTED_AT - 24 * HOUR - 1
    assert seed_from_row(twelve, META) == (None, "not_recently_observed")
    # 24 h: two cycles is 48 h.
    day = row(period=DAY, phase=4 * HOUR, restart_observations=7, restart_misses=0, restart_unscheduled=0)
    day["restart_last_observed_at"] = COMPUTED_AT - 47 * HOUR
    assert seed_from_row(day, META)[1] == "ok"
    day["restart_last_observed_at"] = COMPUTED_AT - 48 * HOUR - 1
    assert seed_from_row(day, META) == (None, "not_recently_observed")


def test_five_and_twenty_four_hour_cycles_are_display_only():
    five = row(period=5 * HOUR, phase=1234.0)
    seed, reason = seed_from_row(five, META)
    assert reason == "ok"  # 5 h lists the next 24 h; checked through next_restart_at
    assert not seed.sc_supported
    day = row(period=DAY, phase=4 * HOUR, restart_observations=7, restart_unscheduled=0, restart_misses=0)
    seed, reason = seed_from_row(day, META)
    assert reason == "ok"
    assert not seed.sc_supported


def test_previous_times_give_a_previous_phase():
    seed, _ = seed_from_row(
        row(restart_previous_times="01:00,05:00,09:00,13:00,17:00,21:00", restart_changed_at=COMPUTED_AT - DAY),
        META,
    )
    assert seed.previous_phase_seconds == 3600.0
    assert seed.changed_at == COMPUTED_AT - DAY
    seed, _ = seed_from_row(row(restart_previous_times="01:00,06:00"), META)
    assert seed.previous_phase_seconds is None  # not a 4 h grid


def test_next_occurrence_after():
    seed, _ = seed_from_row(row(), META)
    after = seed.next_occurrence_after(COMPUTED_AT)
    assert after > COMPUTED_AT
    assert (after - 14.0) % (4 * HOUR) == 0
    assert after - COMPUTED_AT <= 4 * HOUR


def test_snapshot_freshness_at_time_of_use():
    snapshot = build_snapshot([row()], META)
    key = "162.19.126.185:2302"
    assert snapshot.seed_for(key, BUILT_AT + HOUR) is not None
    # Restart statistics older than 24 h: the job has stalled.
    assert snapshot.seed_for(key, COMPUTED_AT + DAY + 1) is None
    # DB older than 36 h (restart job fresh but the DB is not).
    old_db = build_snapshot(
        [row()],
        RestartSeedMetadata(built_at=COMPUTED_AT - 37 * HOUR, restart_computed_at=COMPUTED_AT, restart_schema_version="1"),
    )
    assert old_db.seed_for(key, COMPUTED_AT + HOUR) is None
    # Timestamps well in the future are clock skew, not data.
    assert snapshot.seed_for(key, COMPUTED_AT - HOUR) is None
    assert snapshot.seed_for(None, BUILT_AT) is None
    assert snapshot.seed_for("1.2.3.4:2302", BUILT_AT) is None


def test_unsupported_schema_yields_no_seeds():
    snapshot = build_snapshot(
        [row()],
        RestartSeedMetadata(built_at=BUILT_AT, restart_computed_at=COMPUTED_AT, restart_schema_version="2"),
    )
    assert snapshot.seeds == {}
    assert snapshot.seed_for("162.19.126.185:2302", BUILT_AT) is None


def test_duplicate_endpoints_are_dropped():
    snapshot = build_snapshot([row(), row(), row()], META)
    assert snapshot.seeds == {}
    assert snapshot.rejected["duplicate_endpoint"] == 2


def test_rejections_are_counted():
    snapshot = build_snapshot(
        [row(), row(ip="1.2.3.4", restart_basis="drain"), row(ip="1.2.3.5", restart_misses=9)], META
    )
    assert set(snapshot.seeds) == {"162.19.126.185:2302"}
    assert snapshot.rejected == {"not_offline_basis": 1, "too_many_misses": 1}


# ---------------------------------------------------------------------------
# db.read_restart_seed_snapshot
# ---------------------------------------------------------------------------

SERVER_COLUMNS = ("ip", "gport", "qport", "name")


def _write_db(path, rows, *, metadata=None, restart_columns=True):
    columns = SERVER_COLUMNS + (restart_seed.RESTART_SEED_COLUMNS if restart_columns else ())
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE servers (" + ", ".join(columns) + ")")
    for item in rows:
        values = [item.get(c, "Fixture" if c == "name" else None) for c in columns]
        con.execute(
            "INSERT INTO servers VALUES (" + ",".join("?" for _ in columns) + ")", values
        )
    if metadata is not None:
        con.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)")
        con.executemany("INSERT INTO metadata VALUES (?, ?)", list(metadata.items()))
    con.commit()
    con.close()


GOOD_METADATA = {
    "built_at": "2026-11-30T23:40:19+00:00",
    "restart_computed_at": "2026-11-30T23:30:19+00:00",
    "restart_schema_version": "1",
    "restart_window_days": "7",
}


def test_reader_returns_seeds_from_a_current_db(tmp_path, monkeypatch):
    path = tmp_path / "servers.db"
    _write_db(path, [row(), row(ip="1.2.3.4", restart_status="none")], metadata=GOOD_METADATA)
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(path))
    snapshot = db.read_restart_seed_snapshot()
    assert set(snapshot.seeds) == {"162.19.126.185:2302"}
    assert snapshot.metadata.restart_computed_at == pytest.approx(COMPUTED_AT)
    assert snapshot.fresh(COMPUTED_AT + HOUR)


def test_reader_handles_older_producers(tmp_path, monkeypatch):
    no_metadata = tmp_path / "old.db"
    _write_db(no_metadata, [row()], metadata=None)
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(no_metadata))
    assert db.read_restart_seed_snapshot() is EMPTY_SNAPSHOT

    no_columns = tmp_path / "older.db"
    _write_db(no_columns, [{"ip": "1.2.3.4", "gport": 2302, "qport": 2303}],
              metadata={"built_at": "2026-11-30T23:40:19+00:00"}, restart_columns=False)
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(no_columns))
    snapshot = db.read_restart_seed_snapshot()
    assert snapshot.seeds == {}
    assert snapshot.metadata.built_at is not None


def test_reader_fails_closed(tmp_path, monkeypatch):
    missing = tmp_path / "missing.db"
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(missing))
    assert db.read_restart_seed_snapshot() is EMPTY_SNAPSHOT
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not a database" * 100)
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(corrupt))
    assert db.read_restart_seed_snapshot() is EMPTY_SNAPSHOT


def test_server_row_read_is_unaffected_by_restart_columns(tmp_path, monkeypatch):
    path = tmp_path / "servers.db"
    full = (
        "ip", "gport", "qport", "name", "map", "players", "maxPlayers", "password",
        "mods", "modCount", "third_person", "timeWarp", "time", "country", "ping",
        "bm_rank",
    ) + restart_seed.RESTART_SEED_COLUMNS
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE servers (" + ", ".join(full) + ")")
    values = {c: None for c in full}
    values.update(row())
    values.update(name="Fixture", players=1, maxPlayers=60, mods="[]", modCount=0)
    con.execute("INSERT INTO servers VALUES (" + ",".join("?" for _ in full) + ")", [values[c] for c in full])
    con.commit()
    con.close()
    monkeypatch.setattr(db, "DB_LOCAL_PATH", str(path))
    rows = db.read_servers_from_db()
    assert len(rows) == 1
    assert not any(key.startswith("restart_") for key in rows[0])


# ---------------------------------------------------------------------------
# Window wiring
# ---------------------------------------------------------------------------


def test_window_refresh_replaces_snapshot_and_survives_failure(monkeypatch):
    from dzll_launcher import window as window_module

    host = SimpleNamespace(_restart_seed_snapshot=EMPTY_SNAPSHOT)
    fresh = build_snapshot([row()], META)
    monkeypatch.setattr(window_module, "read_restart_seed_snapshot", lambda: fresh)
    window_module.DZLLWindow._refresh_restart_seed_snapshot(host)
    assert host._restart_seed_snapshot is fresh

    def boom():
        raise RuntimeError("injected")

    monkeypatch.setattr(window_module, "read_restart_seed_snapshot", boom)
    window_module.DZLLWindow._refresh_restart_seed_snapshot(host)
    assert host._restart_seed_snapshot is fresh
