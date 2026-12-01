"""Restart-seed display layer: Reported Cycle presentation, alerts, removal."""

from types import SimpleNamespace

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

from dzll_launcher import restart_seed
from dzll_launcher.companion_restart_phase2_detection import EventOutcome
from dzll_launcher.restart_seed import (
    RestartSeed,
    RestartSeedMetadata,
    RestartSeedSnapshot,
    SeedMissWatcher,
    sc_summary_is_learning,
    seed_aligned,
    seed_display_occurrence,
    seed_phase_tolerance,
    seed_summary,
    seed_warning_occurrence,
)
from dzll_launcher.server_companion_ui import (
    ServerCompanionPanel,
    restart_learning_presentation,
)
from dzll_launcher.window import DZLLWindow

HOUR = 3600
KEY = "162.19.126.185:2302"
PERIOD = 4 * HOUR
PHASE = 14.0
# A reported occurrence: 2026-12-01 16:00:14 UTC.
OCCURRENCE = 1_796_140_814.0
assert (OCCURRENCE - PHASE) % PERIOD == 0
BUILT_AT = OCCURRENCE - 2 * HOUR
COMPUTED_AT = BUILT_AT - 600


def make_seed(period=PERIOD, phase=PHASE, downtime=125):
    return RestartSeed(
        server_key=KEY, period_seconds=period, phase_seconds=phase,
        downtime_seconds=downtime, observations=36, misses=2, unscheduled=8,
        last_observed_at=COMPUTED_AT - HOUR, jitter_seconds=22.0,
        schedule_since=None, previous_phase_seconds=None, changed_at=None,
    )


def make_snapshot(seed=None):
    seed = seed or make_seed()
    return RestartSeedSnapshot(
        metadata=RestartSeedMetadata(
            built_at=BUILT_AT, restart_computed_at=COMPUTED_AT, restart_schema_version="1"
        ),
        seeds={seed.server_key: seed},
    )


# ---------------------------------------------------------------------------
# Pure logic
# ---------------------------------------------------------------------------


def test_tolerance_matches_server_companion_and_covers_all_periods():
    from dzll_launcher.companion_restart_phase2_scoring import (
        CANDIDATE_PERIODS,
        candidate_phase_tolerance,
    )

    for period in CANDIDATE_PERIODS:
        assert seed_phase_tolerance(period) == candidate_phase_tolerance(period)
    assert seed_phase_tolerance(5 * HOUR) == 900.0
    assert seed_phase_tolerance(24 * HOUR) == 900.0


def test_sc_learning_states_get_the_layer_and_established_ones_do_not():
    assert sc_summary_is_learning(None)
    for key in ("none", "pattern_only", "awaiting_cycle_verification"):
        assert sc_summary_is_learning({"presentation_key": key})
    for key in (
        "likely_cycle", "confirmed_cycle", "schedule_change_suspected",
        "possible_time_change", "likely_new_cycle", "confirmed_new_cycle",
        "prediction_temporarily_suspended",
    ):
        assert not sc_summary_is_learning({"presentation_key": key})
    # Older schema-3 shape without a presentation key.
    assert sc_summary_is_learning({"cycle_text": "Learning Restart Pattern"})
    assert not sc_summary_is_learning({"cycle_text": "Every 4 Hours", "cycle_period_seconds": PERIOD})


def test_seed_summary_fields():
    summary = seed_summary(make_seed(), OCCURRENCE - (1 * HOUR + 23 * 60 + 5))
    assert summary["cycle_label"] == "Reported Cycle:"
    assert summary["cycle_text"] == "Every 4 Hours"
    assert summary["confidence_label"] == "Countdown Confidence:"
    assert summary["confidence_text"] == "Unverified"
    assert summary["next_restart_at"] == OCCURRENCE
    assert summary["countdown_text"] == "01:23"
    assert summary["countdown_visible"] and summary["next_visible"]
    assert summary["presentation_key"] == "reported_cycle"
    assert summary["cycle_tooltip"] == restart_seed.SEED_TOOLTIP


def test_countdown_holds_at_zero_while_offline_after_a_reported_time():
    seed = make_seed()
    occurrence, held = seed_display_occurrence(seed, OCCURRENCE + 60, confirmed_offline=True)
    assert (occurrence, held) == (OCCURRENCE, True)
    assert seed_summary(seed, OCCURRENCE + 60, confirmed_offline=True)["countdown_text"] == "00:00"
    # Online after the time: the next occurrence, a cycle later.
    occurrence, held = seed_display_occurrence(seed, OCCURRENCE + 60, confirmed_offline=False)
    assert (occurrence, held) == (OCCURRENCE + PERIOD, False)
    # Offline long after the time (beyond tolerance + downtime): no hold.
    late = OCCURRENCE + seed_phase_tolerance(PERIOD) + 125 + 1
    assert seed_display_occurrence(seed, late, confirmed_offline=True) == (OCCURRENCE + PERIOD, False)


def test_warning_due_five_minutes_before_within_tolerance():
    seed = make_seed()
    assert seed_warning_occurrence(seed, OCCURRENCE - 300) == OCCURRENCE
    assert seed_warning_occurrence(seed, OCCURRENCE - 330) == OCCURRENCE
    assert seed_warning_occurrence(seed, OCCURRENCE - 270) == OCCURRENCE
    assert seed_warning_occurrence(seed, OCCURRENCE - 331) is None
    assert seed_warning_occurrence(seed, OCCURRENCE - 269) is None


def test_alignment():
    seed = make_seed()
    tolerance = seed_phase_tolerance(PERIOD)
    assert seed_aligned(seed, OCCURRENCE + tolerance)
    assert seed_aligned(seed, OCCURRENCE - tolerance)
    assert not seed_aligned(seed, OCCURRENCE + tolerance + 1)
    assert seed_aligned(seed, OCCURRENCE + 3 * PERIOD)


def _feed(watcher, start, end, step=10.0, healthy=lambda t: True):
    t = start
    result = None
    while t <= end:
        missed = watcher.observe(t, healthy(t))
        if missed is not None:
            result = missed
        t += step
    return result


def test_watcher_reports_a_continuously_watched_miss():
    watcher = SeedMissWatcher(make_seed())
    tolerance = seed_phase_tolerance(PERIOD)
    missed = _feed(watcher, OCCURRENCE - tolerance - 120, OCCURRENCE + tolerance + 20)
    assert missed == OCCURRENCE


def test_watcher_ignores_an_occurrence_with_a_failed_poll():
    watcher = SeedMissWatcher(make_seed())
    tolerance = seed_phase_tolerance(PERIOD)
    missed = _feed(
        watcher, OCCURRENCE - tolerance - 120, OCCURRENCE + tolerance + 20,
        healthy=lambda t: not (OCCURRENCE <= t < OCCURRENCE + 60),
    )
    assert missed is None


def test_watcher_ignores_an_occurrence_with_a_polling_gap():
    watcher = SeedMissWatcher(make_seed())
    tolerance = seed_phase_tolerance(PERIOD)
    assert _feed(watcher, OCCURRENCE - tolerance - 120, OCCURRENCE - 60) is None
    # 40 s gap inside the window (suspend, pause, lost polls).
    assert _feed(watcher, OCCURRENCE - 20, OCCURRENCE + tolerance + 20) is None


def test_watcher_needs_to_see_the_window_start():
    watcher = SeedMissWatcher(make_seed())
    # Monitoring starts inside the window: that occurrence is not judged.
    assert _feed(watcher, OCCURRENCE - 60, OCCURRENCE + 1200) is None


def test_watcher_moves_on_to_the_next_occurrence():
    watcher = SeedMissWatcher(make_seed())
    tolerance = seed_phase_tolerance(PERIOD)
    _feed(
        watcher, OCCURRENCE - tolerance - 120, OCCURRENCE + tolerance + 20,
        healthy=lambda t: not (OCCURRENCE <= t < OCCURRENCE + 60),
    )
    nxt = OCCURRENCE + PERIOD
    assert _feed(watcher, OCCURRENCE + tolerance + 30, nxt + tolerance + 20) == nxt


# ---------------------------------------------------------------------------
# Window glue
# ---------------------------------------------------------------------------


def make_host(*, seed=None, alert_enabled=True, key=KEY):
    host = SimpleNamespace(
        _restart_seed_snapshot=make_snapshot(seed),
        _restart_seed_suppressed={},
        _restart_seed_watchers={},
        _restart_seed_fired_warnings=set(),
        _server_companion_seed_layer=None,
        _server_companion_restart_alert_enabled=alert_enabled,
        played=[],
        statuses=[],
        debug=[],
    )
    host._server_companion_restart_learning_key = lambda: key
    host._play_server_companion_restart_warning_sound = lambda: (host.played.append(1) or True, None)
    host._set_server_companion_alert_audio_status = host.statuses.append
    host._debug_server_companion_alert = host.debug.append
    return host


@pytest.fixture
def clock(monkeypatch):
    state = {"now": OCCURRENCE - HOUR}
    monkeypatch.setattr("dzll_launcher.window.time.time", lambda: state["now"])
    return state


def test_layer_replaces_learning_and_leaves_established_alone(clock):
    host = make_host()
    learning = {"presentation_key": "none", "cycle_text": "Learning Restart Pattern"}
    result = DZLLWindow._apply_restart_seed_layer(host, KEY, learning)
    assert result["presentation_key"] == "reported_cycle"
    assert host._server_companion_seed_layer[0] == KEY
    established = {"presentation_key": "confirmed_cycle", "cycle_text": "Every 4 Hours"}
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, established) is established
    assert host._server_companion_seed_layer is None
    # No SC record at all still gets the layer.
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, None)["restart_seed"]


def test_no_layer_without_a_fresh_seed(clock):
    host = make_host()
    learning = {"presentation_key": "none"}
    assert DZLLWindow._apply_restart_seed_layer(host, "1.2.3.4:2302", learning) is learning
    clock["now"] = COMPUTED_AT + 25 * HOUR  # restart statistics stale
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, learning) is learning


def test_watched_miss_hides_the_layer_until_new_restart_data(clock):
    host = make_host()
    tolerance = seed_phase_tolerance(PERIOD)
    t = OCCURRENCE - tolerance - 120
    while t <= OCCURRENCE + tolerance + 20:
        DZLLWindow._observe_restart_seed_poll(host, KEY, t, True)
        t += 10
    assert host._restart_seed_suppressed == {KEY: COMPUTED_AT}
    clock["now"] = OCCURRENCE + tolerance + 30
    learning = {"presentation_key": "none"}
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, learning) is learning
    # New restart statistics from the builder lift the suppression.
    newer = make_snapshot()
    host._restart_seed_snapshot = RestartSeedSnapshot(
        metadata=RestartSeedMetadata(
            built_at=clock["now"] - 60, restart_computed_at=clock["now"] - 120,
            restart_schema_version="1",
        ),
        seeds=newer.seeds,
    )
    assert DZLLWindow._apply_restart_seed_layer(host, KEY, learning)["restart_seed"]


def _event(outcome, at, *, eligible=True):
    return SimpleNamespace(
        outcome=outcome, canonical_phase_at=at, coverage_complete=eligible,
        lifecycle_interruption=None,
    )


def test_off_grid_offline_restart_hides_the_layer(clock):
    host = make_host()
    DZLLWindow._check_restart_seed_contradiction(
        host, KEY, _event(EventOutcome.CONFIRMED_OFFLINE_RESTART, BUILT_AT - 1800)
    )
    assert host._restart_seed_suppressed == {}  # before the DB build: ignored
    DZLLWindow._check_restart_seed_contradiction(
        host, KEY, _event(EventOutcome.CONFIRMED_OFFLINE_RESTART, OCCURRENCE)
    )
    assert host._restart_seed_suppressed == {}  # aligned: not a contradiction
    DZLLWindow._check_restart_seed_contradiction(
        host, KEY, _event(EventOutcome.STRONG_QUERY_VISIBLE_RESTART, OCCURRENCE + HOUR)
    )
    assert host._restart_seed_suppressed == {}  # query-visible: out of scope
    DZLLWindow._check_restart_seed_contradiction(
        host, KEY, _event(EventOutcome.CONFIRMED_OFFLINE_RESTART, OCCURRENCE + HOUR, eligible=False)
    )
    assert host._restart_seed_suppressed == {}  # not learning-eligible: neutral
    DZLLWindow._check_restart_seed_contradiction(
        host, KEY, _event(EventOutcome.CORROBORATED_OFFLINE_RESTART, OCCURRENCE + HOUR)
    )
    assert host._restart_seed_suppressed == {KEY: COMPUTED_AT}


def test_warning_plays_once_per_reported_restart(clock):
    host = make_host()
    DZLLWindow._apply_restart_seed_layer(host, KEY, None)
    online = {"online": True}
    clock["now"] = OCCURRENCE - 300
    DZLLWindow._maybe_play_restart_seed_warning(host, online)
    clock["now"] = OCCURRENCE - 290
    DZLLWindow._maybe_play_restart_seed_warning(host, online)
    assert host.played == [1]
    assert host.statuses == [None]
    clock["now"] = OCCURRENCE + PERIOD - 300
    DZLLWindow._maybe_play_restart_seed_warning(host, online)
    assert host.played == [1, 1]


def test_warning_conditions(clock):
    clock["now"] = OCCURRENCE - 300
    host = make_host(alert_enabled=False)
    DZLLWindow._apply_restart_seed_layer(host, KEY, None)
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host.played == []  # alerts switched off

    host = make_host()
    DZLLWindow._apply_restart_seed_layer(host, KEY, None)
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": False})
    assert host.played == []  # server not online

    host = make_host()
    DZLLWindow._apply_restart_seed_layer(host, KEY, {"presentation_key": "confirmed_cycle"})
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host.played == []  # SC established: no layer, SC owns warnings

    host = make_host()
    DZLLWindow._apply_restart_seed_layer(host, KEY, None)
    host._restart_seed_suppressed[KEY] = COMPUTED_AT
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host.played == []  # removed after a watched miss


def test_failed_playback_is_not_marked_fired(clock):
    clock["now"] = OCCURRENCE - 300
    host = make_host()
    host._play_server_companion_restart_warning_sound = lambda: (False, "no player")
    DZLLWindow._apply_restart_seed_layer(host, KEY, None)
    DZLLWindow._maybe_play_restart_seed_warning(host, {"online": True})
    assert host._restart_seed_fired_warnings == set()
    assert host.statuses == ["no player"]


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------


def test_presentation_carries_seed_fields_and_defaults_stay():
    seeded = restart_learning_presentation(seed_summary(make_seed(), OCCURRENCE - HOUR))
    assert seeded["cycle_label"] == "Reported Cycle:"
    assert seeded["confidence_text"] == "Unverified"
    assert seeded["cycle_tooltip"] == restart_seed.SEED_TOOLTIP
    assert seeded["confidence_tooltip"] == restart_seed.SEED_CONFIDENCE_TOOLTIP
    plain = restart_learning_presentation({"presentation_key": "confirmed_cycle", "confidence_percent": 90})
    assert plain["cycle_label"] == "Restart Cycle:"
    assert "confidence_text" not in plain


@pytest.fixture
def gtk_display():
    Gtk.init_check()
    if Gdk.Display.get_default() is None:
        pytest.skip("usable GTK display is unavailable")


def test_panel_renders_the_reported_cycle_layer(gtk_display):
    panel = ServerCompanionPanel()
    panel.set_server_snapshot({"name": "Fixture", "online": True, "ping": 40, "players": 1, "max_players": 60})
    panel.set_restart_learning_summary(seed_summary(make_seed(), OCCURRENCE - HOUR))
    assert panel.restart_cycle_label.get_text() == "Reported Cycle:"
    assert panel.restart_cycle_value_label.get_text() == "Every 4 Hours"
    assert panel.restart_cycle_value_label.get_tooltip_text() == restart_seed.SEED_TOOLTIP
    assert panel.restart_confidence_label.get_text() == "Countdown Confidence:"
    assert panel.restart_confidence_value_label.get_text() == "Unverified"
    assert panel.restart_confidence_value_label.get_tooltip_text() == restart_seed.SEED_CONFIDENCE_TOOLTIP
    assert panel.restart_next_row.get_visible()
    assert panel.restart_countdown_row.get_visible()
    # A normal summary afterwards restores the standard labels.
    panel.set_restart_learning_summary(
        {"presentation_key": "confirmed_cycle", "cycle_text": "Every 4 Hours", "confidence_percent": 90,
         "confidence_label": "Cycle Confidence:", "confidence_visible": True}
    )
    assert panel.restart_cycle_label.get_text() == "Restart Cycle:"
    assert panel.restart_confidence_value_label.get_text() == "90%"
    assert panel.restart_confidence_value_label.get_tooltip_text() is None


def test_seed_tooltips_are_split_into_short_lines():
    for text in (restart_seed.SEED_TOOLTIP, restart_seed.SEED_CONFIDENCE_TOOLTIP):
        lines = text.split("\n")
        assert len(lines) >= 2
        assert all(0 < len(line) <= 55 for line in lines)
