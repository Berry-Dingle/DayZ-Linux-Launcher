"""Restart seeds, step 3: confirmation, agreement and time changes (layer)."""

from types import SimpleNamespace

import pytest

from dzll_launcher import companion_restart_phase2_runtime as runtime
from dzll_launcher import restart_seed
from dzll_launcher.companion_restart_phase2_detection import EventOutcome, LifecycleMarker
from dzll_launcher.restart_seed import (
    RestartSeed,
    RestartSeedMetadata,
    RestartSeedSnapshot,
    confirm_seed,
    confirmed_seed_summary,
    last_aligned_restart,
    seed_phase_tolerance,
    time_change_indicated,
    time_change_pending_summary,
    with_phase,
)
from dzll_launcher.window import DZLLWindow

HOUR = 3600
DAY = 86400
KEY = "185.216.147.181:2517"
PERIOD = 4 * HOUR
PHASE = 7239.0  # 02:00:39 mod 4 h: grid on 22:00:39 UTC, as the real seed
# 2026-12-01 22:00:39 UTC is a grid point.
SLOT = 1_796_162_439.0
assert (SLOT - PHASE) % PERIOD == 0
NOW = SLOT + 20 * 60
BUILT_AT = SLOT - 2 * HOUR
COMPUTED_AT = BUILT_AT - 600


def make_seed(**overrides):
    values = dict(
        server_key=KEY, period_seconds=PERIOD, phase_seconds=PHASE, downtime_seconds=125,
        observations=26, misses=1, unscheduled=1, last_observed_at=COMPUTED_AT - HOUR,
        jitter_seconds=9.0, schedule_since=None, previous_phase_seconds=None, changed_at=None,
    )
    values.update(overrides)
    return RestartSeed(**values)


_ids = iter(range(10_000))


def event(at, outcome=EventOutcome.CONFIRMED_OFFLINE_RESTART, *, eligible=True, lifecycle=None):
    return SimpleNamespace(
        event_id=f"e{next(_ids)}", outcome=outcome, canonical_phase_at=at,
        coverage_complete=eligible, lifecycle_interruption=lifecycle,
    )


# ---------------------------------------------------------------------------
# confirm_seed
# ---------------------------------------------------------------------------


def test_first_monitoring_one_on_time_restart_confirms_at_85():
    # The operator's live case: no history, one restart 28 s before the slot.
    result = confirm_seed(make_seed(), [event(SLOT - 28)], NOW)
    assert result.confirmed
    assert result.aligned_count == 1 and result.off_grid_count == 0
    assert result.confidence == 0.85
    assert result.observed_phase_seconds == pytest.approx(PHASE - 28)


def test_two_on_time_restarts_confirm_at_95():
    result = confirm_seed(make_seed(), [event(SLOT - PERIOD + 5), event(SLOT - 28)], NOW)
    assert result.confirmed and result.aligned_count == 2
    assert result.confidence == 0.95


def test_one_occurrence_counts_once():
    # Two records of the same physical occurrence never count twice.
    result = confirm_seed(make_seed(), [event(SLOT - 28), event(SLOT + 30)], NOW)
    assert result.aligned_count == 1 and result.confidence == 0.85


def test_no_history_means_unverified():
    result = confirm_seed(make_seed(), [], NOW)
    assert not result.confirmed and result.confidence == 0.0
    assert result.observed_phase_seconds is None


def test_disagreeing_recent_history_blocks_confirmation():
    # R2: SC saw two restarts 48 min off the reported times this week.
    history = [event(SLOT - 2 * PERIOD + 48 * 60), event(SLOT - PERIOD + 48 * 60)]
    result = confirm_seed(make_seed(), history + [event(SLOT - 28)], NOW)
    assert result.aligned_count == 1 and result.off_grid_count == 2
    assert not result.confirmed
    # Equal counts still do not confirm (off-grid must be strictly fewer).
    result = confirm_seed(make_seed(), history[:1] + [event(SLOT - 28)], NOW)
    assert not result.confirmed
    # A second on-time restart outweighs one disagreeing restart.
    result = confirm_seed(
        make_seed(), history[:1] + [event(SLOT - PERIOD), event(SLOT - 28)], NOW
    )
    assert result.confirmed and result.confidence == 0.95


def test_only_eligible_offline_restarts_within_the_window_count():
    old = event(NOW - 7 * DAY - 60)  # outside the builder's 7-day window
    visible = event(SLOT - 28, EventOutcome.STRONG_QUERY_VISIBLE_RESTART)
    incomplete = event(SLOT - PERIOD, eligible=False)
    interrupted = event(SLOT - 2 * PERIOD, lifecycle=LifecycleMarker.SLEEP_GAP)
    ambiguous = event(SLOT - 3 * PERIOD, EventOutcome.AMBIGUOUS_DRAIN)
    result = confirm_seed(make_seed(), [old, visible, incomplete, interrupted, ambiguous], NOW)
    assert result.aligned_count == 0 and result.off_grid_count == 0
    assert not result.confirmed
    # Corroborated offline restarts count like confirmed ones.
    result = confirm_seed(
        make_seed(), [event(SLOT - 28, EventOutcome.CORROBORATED_OFFLINE_RESTART)], NOW
    )
    assert result.confirmed


def test_restarts_before_a_reported_schedule_change_do_not_count():
    seed = make_seed(changed_at=SLOT - HOUR)
    result = confirm_seed(seed, [event(SLOT - PERIOD - 10)], NOW)
    assert result.aligned_count == 0 and not result.confirmed
    assert confirm_seed(seed, [event(SLOT - 28)], NOW).confirmed


def test_display_only_cycles_never_confirm():
    day_seed = make_seed(period_seconds=DAY, phase_seconds=SLOT % DAY)
    result = confirm_seed(day_seed, [event(SLOT - 28)], NOW)
    assert result.aligned_count == 1
    assert not result.confirmed  # 24 h is outside SC's candidate periods


def test_confirmed_summary_uses_observed_phase_and_confirmed_wording():
    seed = make_seed()
    confirmation = confirm_seed(seed, [event(SLOT - 28)], NOW)
    timed = with_phase(seed, confirmation.observed_phase_seconds)
    summary = confirmed_seed_summary(timed, confirmation, NOW)
    assert summary["cycle_label"] == "Restart Cycle:"
    assert summary["cycle_text"] == "Every 4 Hours"
    assert summary["confidence_label"] == "Cycle Confidence:"
    assert summary["confidence_percent"] == 85
    assert "confidence_text" not in summary
    assert summary["next_restart_at"] == pytest.approx(SLOT + PERIOD - 28)
    assert summary["cycle_tooltip"] == restart_seed.SEED_CONFIRMED_TOOLTIP
    assert summary["confidence_tooltip"].startswith("Server Companion saw 1 on-time restart\n")
    assert summary["countdown_visible"] and summary["prediction_usable"]


def test_tooltips_are_short_lines():
    for text in (
        restart_seed.SEED_CONFIRMED_TOOLTIP,
        restart_seed.SEED_TIME_CHANGE_TOOLTIP,
        restart_seed._confirmed_tooltip(1),
        restart_seed._confirmed_tooltip(2),
    ):
        lines = text.split("\n")
        assert len(lines) >= 2 and all(0 < len(line) <= 55 for line in lines)


# ---------------------------------------------------------------------------
# Time changes (D8)
# ---------------------------------------------------------------------------

OLD_PHASE = PHASE + HOUR  # SC still predicts one hour later


def moved_seed(**overrides):
    values = dict(previous_phase_seconds=OLD_PHASE, changed_at=SLOT - 2 * PERIOD)
    values.update(overrides)
    return make_seed(**values)


def test_time_change_indicated_only_when_the_builder_saw_the_move_after_sc():
    seed = moved_seed()
    assert time_change_indicated(seed, sc_period=PERIOD, sc_phase=OLD_PHASE, sc_last_aligned_at=SLOT - 3 * PERIOD)
    assert time_change_indicated(seed, sc_period=PERIOD, sc_phase=OLD_PHASE, sc_last_aligned_at=None)
    # SC saw the old time after the builder's change: SC is newer.
    assert not time_change_indicated(seed, sc_period=PERIOD, sc_phase=OLD_PHASE, sc_last_aligned_at=SLOT - PERIOD)
    # Different cycle: not a time change.
    assert not time_change_indicated(seed, sc_period=3 * HOUR, sc_phase=OLD_PHASE, sc_last_aligned_at=None)
    # The builder's previous times are not SC's phase.
    assert not time_change_indicated(
        moved_seed(previous_phase_seconds=OLD_PHASE + 2 * HOUR), sc_period=PERIOD,
        sc_phase=OLD_PHASE, sc_last_aligned_at=None,
    )
    # No recorded change, or SC already agrees with the seed.
    assert not time_change_indicated(moved_seed(changed_at=None), sc_period=PERIOD, sc_phase=OLD_PHASE, sc_last_aligned_at=None)
    assert not time_change_indicated(seed, sc_period=PERIOD, sc_phase=PHASE + 60, sc_last_aligned_at=None)


def test_last_aligned_restart_on_sc_grid():
    events = [event(SLOT - 3 * PERIOD + HOUR), event(SLOT - 2 * PERIOD + HOUR + 30), event(SLOT - 28)]
    assert last_aligned_restart(events, PERIOD, OLD_PHASE) == SLOT - 2 * PERIOD + HOUR + 30
    assert last_aligned_restart([], PERIOD, OLD_PHASE) is None


def test_time_change_pending_summary():
    summary = time_change_pending_summary({"confidence_percent": 93, "confidence_visible": True})
    assert summary["presentation_key"] == "possible_time_change"
    assert summary["cycle_text"] == "Possible Time Change"
    assert summary["confidence_percent"] == 93
    assert not summary["countdown_visible"] and not summary["next_visible"]
    assert summary["cycle_tooltip"] == restart_seed.SEED_TIME_CHANGE_TOOLTIP


# ---------------------------------------------------------------------------
# Runtime accessor
# ---------------------------------------------------------------------------


def test_retained_restart_events_is_a_read_only_snapshot(tmp_path):
    value = runtime.Phase2RestartRuntime.initialize(
        active_path=tmp_path / "phase2.json",
        legacy_path=tmp_path / "legacy.json",
        now=NOW,
        app_session_id="app",
        generation_id="11111111-1111-4111-8111-111111111111",
    )
    assert value.retained_restart_events(KEY) == ()
    assert KEY not in value._servers  # reading never creates a server
    stored = [event(SLOT - 28)]
    value._servers[KEY] = SimpleNamespace(events=stored)
    snapshot = value.retained_restart_events(KEY)
    assert snapshot == tuple(stored)
    stored.append(event(SLOT))
    assert len(snapshot) == 1


def test_loading_placeholder_has_no_events(tmp_path):
    placeholder = runtime.Phase2RestartRuntime.loading_placeholder(active_path=tmp_path / "p.json")
    assert placeholder.retained_restart_events(KEY) == ()


# ---------------------------------------------------------------------------
# Window layer
# ---------------------------------------------------------------------------


def make_host(seed, events=(), *, alert_enabled=True):
    snapshot = RestartSeedSnapshot(
        metadata=RestartSeedMetadata(
            built_at=BUILT_AT, restart_computed_at=COMPUTED_AT, restart_schema_version="1"
        ),
        seeds={seed.server_key: seed},
    )
    host = SimpleNamespace(
        _restart_seed_snapshot=snapshot,
        _restart_seed_suppressed={},
        _restart_seed_watchers={},
        _restart_seed_fired_warnings=set(),
        _server_companion_seed_layer=None,
        _server_companion_restart_alert_enabled=alert_enabled,
        _companion_restart_phase2=SimpleNamespace(retained_restart_events=lambda key: tuple(events)),
        played=[], statuses=[], debug=[],
    )
    host._server_companion_restart_learning_key = lambda: KEY
    host._play_server_companion_restart_warning_sound = lambda: (host.played.append(1) or True, None)
    host._set_server_companion_alert_audio_status = host.statuses.append
    host._debug_server_companion_alert = host.debug.append
    return host


@pytest.fixture
def clock(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr("dzll_launcher.window.time.time", lambda: state["now"])
    return state


LEARNING = {"presentation_key": "none", "cycle_text": "Learning Restart Pattern"}


def sc_established(phase, confidence=82, presentation="confirmed_cycle"):
    return {
        "presentation_key": presentation, "cycle_text": "Every 4 Hours",
        "cycle_period_seconds": PERIOD, "confidence_percent": confidence,
        "confidence_label": "Cycle Confidence:", "confidence_visible": True,
        "next_restart_at": SLOT + PERIOD - PHASE + phase, "countdown_visible": True,
        "prediction_usable": True,
    }


def test_learning_server_shows_confirmed_cycle_from_retained_history(clock):
    host = make_host(make_seed(), [event(SLOT - 28)])
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, LEARNING)
    assert summary["presentation_key"] == "reported_cycle_confirmed"
    assert summary["confidence_percent"] == 85
    assert host._server_companion_seed_layer[2] == "confirmed"
    assert host._server_companion_seed_layer[1].phase_seconds == pytest.approx(PHASE - 28)


def test_learning_server_without_matching_history_stays_unverified(clock):
    host = make_host(make_seed(), [])
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, LEARNING)
    assert summary["confidence_text"] == "Unverified"
    assert host._server_companion_seed_layer[2] == "reported"


def test_agreeing_sc_cycle_keeps_the_higher_confidence(clock):
    # R3: layer showed 95 %, SC then established the same cycle at 82 %.
    events = [event(SLOT - PERIOD), event(SLOT - 28)]
    host = make_host(make_seed(), events)
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(PHASE + 30))
    assert summary["confidence_percent"] == 95
    assert summary["presentation_key"] == "confirmed_cycle"  # SC's presentation
    assert host._server_companion_seed_layer is None
    # SC above the layer: SC's own value stays.
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(PHASE + 30, confidence=95))
    assert summary["confidence_percent"] == 95
    stronger = sc_established(PHASE + 30, confidence=95)
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, stronger) is stronger


def test_disagreeing_sc_cycle_without_a_reported_move_keeps_sc(clock):
    host = make_host(make_seed(), [])
    established = sc_established(OLD_PHASE)
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, established) is established


def test_reported_move_withholds_sc_countdown_then_confirms_new_time(clock):
    seed = moved_seed()
    history = [event(SLOT - 3 * PERIOD + HOUR)]  # SC's last old-time restart, before the change
    host = make_host(seed, history)
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(OLD_PHASE, confidence=93))
    assert summary["presentation_key"] == "possible_time_change"
    assert summary["confidence_percent"] == 93
    assert not summary["countdown_visible"]
    assert host._server_companion_seed_layer[2] == "time_change_pending"
    # One restart at the new time confirms it.
    host = make_host(seed, history + [event(SLOT - 28)])
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(OLD_PHASE, confidence=93))
    assert summary["presentation_key"] == "reported_cycle_confirmed"
    assert summary["next_restart_at"] == pytest.approx(SLOT + PERIOD - 28)
    assert host._server_companion_seed_layer[2] == "time_change_confirmed"


def test_sc_possible_time_change_confirms_sooner_with_a_reported_move(clock):
    sc_withholding = {"presentation_key": "possible_time_change", "cycle_period_seconds": PERIOD,
                      "cycle_text": "Possible Time Change", "confidence_percent": 90}
    host = make_host(moved_seed(), [event(SLOT - 28)])
    summary = DZLLWindow._apply_restart_seed_layer(host, KEY, sc_withholding)
    assert summary["presentation_key"] == "reported_cycle_confirmed"
    # Without a reported move the seed does not override SC's withholding.
    host = make_host(make_seed(), [event(SLOT - 28)])
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, sc_withholding) is sc_withholding


def test_other_sc_states_are_left_alone(clock):
    host = make_host(moved_seed(), [event(SLOT - 28)])
    for key in ("schedule_change_suspected", "likely_new_cycle", "prediction_temporarily_suspended"):
        summary = {"presentation_key": key, "cycle_period_seconds": PERIOD, "next_restart_at": SLOT + HOUR}
        assert DZLLWindow._apply_restart_seed_layer(host, KEY, summary) is summary


def test_sc_warning_blocked_during_time_change_and_after_a_layer_warning(clock):
    host = make_host(moved_seed(), [event(SLOT - 3 * PERIOD + HOUR)])
    DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(OLD_PHASE))
    assert DZLLWindow._restart_seed_blocks_sc_warning(host, KEY, NOW)  # R5
    # R4: the layer warned for the restart five minutes ahead.
    host = make_host(make_seed(), [])
    host._restart_seed_fired_warnings.add((KEY, int(SLOT + PERIOD)))
    assert DZLLWindow._restart_seed_blocks_sc_warning(host, KEY, SLOT + PERIOD - 300)
    assert not DZLLWindow._restart_seed_blocks_sc_warning(host, KEY, SLOT + PERIOD + 60)
    assert not DZLLWindow._restart_seed_blocks_sc_warning(host, KEY, SLOT + PERIOD - 1000)
    assert not DZLLWindow._restart_seed_blocks_sc_warning(host, "1.2.3.4:2302", SLOT + PERIOD - 300)


def test_sc_warning_path_returns_early_when_blocked(clock):
    host = make_host(moved_seed(), [event(SLOT - 3 * PERIOD + HOUR)])
    DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(OLD_PHASE))
    calls = []
    host._companion_restart_phase2.decision = lambda *a, **k: calls.append("decision")
    DZLLWindow._maybe_play_server_companion_restart_warning(host, {"online": True})
    assert calls == []
    assert any("restart-seed layer owns this restart" in item for item in host.debug)


def test_confirmed_layer_warns_on_the_observed_time(clock):
    host = make_host(make_seed(), [event(SLOT - 28)])
    DZLLWindow._apply_restart_seed_layer(host, KEY, LEARNING)
    clock["now"] = SLOT + PERIOD - 28 - 300
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host.played == [1]


def test_pending_time_change_plays_no_layer_warning(clock):
    host = make_host(moved_seed(), [event(SLOT - 3 * PERIOD + HOUR)])
    DZLLWindow._apply_restart_seed_layer(host, KEY, sc_established(OLD_PHASE))
    clock["now"] = SLOT + PERIOD - 300
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host.played == []


def test_tolerance_constant_used_for_alignment():
    assert seed_phase_tolerance(PERIOD) == 720.0
