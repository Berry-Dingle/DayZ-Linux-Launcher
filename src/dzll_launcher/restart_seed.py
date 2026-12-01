"""Restart-schedule seeds from the server database (pure, no GTK).

The DZLL-UC builder publishes, per server, the restart schedule it observed
over a 7-day window of 60 s A2S readings.  A *seed* is that schedule once it
has passed the quality gate below.

A seed is a prior, never evidence: nothing here may be fed into Server
Companion's physical events, intervals, coverage, expected windows, scoring
or learned state.  Seeds are runtime-only and never persisted.

Split of responsibilities:

* ``seed_from_row`` applies the row-level gate, which does not depend on the
  time of use (status, basis, parse, grid consistency, observations, misses,
  unscheduled share, recency relative to the restart job run).
* ``RestartSeedSnapshot.seed_for`` applies freshness at the time of use
  (``built_at`` and ``restart_computed_at`` ages), so a long-running session
  stops using seeds from a DB that has become stale.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping

from .companion_restart_phase2_scoring import CANDIDATE_PERIODS
from .server_endpoint import ServerEndpointValidationError, normalize_server_endpoint

HOUR = 3600
DAY = 24 * HOUR

SUPPORTED_RESTART_SCHEMA_VERSIONS = frozenset({"1"})
# Cycles the builder can publish.  Only CANDIDATE_PERIODS can ever confirm a
# Server Companion cycle; 5 h and 24 h seeds are display-only (D7 / scope).
KNOWN_SEED_PERIODS = frozenset(set(CANDIDATE_PERIODS) | {5 * HOUR, DAY})

SEED_DB_MAX_AGE_SECONDS = 36 * HOUR
SEED_RESTART_STATS_MAX_AGE_SECONDS = 24 * HOUR
# A timestamp this far in the future is treated as clock skew, not data.
SEED_CLOCK_SKEW_SECONDS = 5 * 60
SEED_MIN_OBSERVATIONS = 6
SEED_MAX_MISS_SHARE = 0.10
# Unscheduled restarts must be strictly fewer than this share of observations.
SEED_MAX_UNSCHEDULED_SHARE = 0.5
SEED_LAST_OBSERVED_WINDOW_SECONDS = DAY
SEED_LONG_CYCLE_SECONDS = 12 * HOUR
# Published times are rounded to the minute; the builder's next occurrence
# is to the second.  Both must sit on the phase grid within this distance.
SEED_GRID_CHECK_TOLERANCE_SECONDS = 90

RESTART_SEED_COLUMNS = (
    "restart_status",
    "restart_basis",
    "restart_cycle_s",
    "restart_phase_s",
    "restart_times",
    "restart_downtime_s",
    "next_restart_at",
    "restart_observations",
    "restart_misses",
    "restart_unscheduled",
    "restart_last_observed_at",
    "restart_jitter_s",
    "restart_schedule_since",
    "restart_previous_times",
    "restart_changed_at",
)


@dataclass(frozen=True)
class RestartSeedMetadata:
    built_at: float | None = None
    restart_computed_at: float | None = None
    restart_schema_version: str | None = None

    @property
    def schema_supported(self) -> bool:
        return self.restart_schema_version in SUPPORTED_RESTART_SCHEMA_VERSIONS


@dataclass(frozen=True)
class RestartSeed:
    server_key: str
    period_seconds: int
    phase_seconds: float
    downtime_seconds: int | None
    observations: int
    misses: int
    unscheduled: int
    last_observed_at: float
    jitter_seconds: float | None
    schedule_since: float | None
    previous_phase_seconds: float | None
    changed_at: float | None

    @property
    def sc_supported(self) -> bool:
        """True when Server Companion can hold this cycle (confirmation and
        time-change handling); otherwise the seed is display-only."""

        return self.period_seconds in CANDIDATE_PERIODS

    def next_occurrence_after(self, at: float) -> float:
        """The first scheduled restart strictly after ``at`` (UTC epoch grid)."""

        period = self.period_seconds
        offset = (at - self.phase_seconds) % period
        return at - offset + period


@dataclass(frozen=True)
class RestartSeedSnapshot:
    metadata: RestartSeedMetadata = field(default_factory=RestartSeedMetadata)
    seeds: Mapping[str, RestartSeed] = field(default_factory=dict)
    # Row-level rejection reasons for confident rows, for diagnostics only.
    rejected: Mapping[str, int] = field(default_factory=dict)

    def fresh(self, now: float) -> bool:
        meta = self.metadata
        return (
            meta.schema_supported
            and _age_ok(meta.built_at, now, SEED_DB_MAX_AGE_SECONDS)
            and _age_ok(meta.restart_computed_at, now, SEED_RESTART_STATS_MAX_AGE_SECONDS)
        )

    def seed_for(self, server_key: str | None, now: float) -> RestartSeed | None:
        """The usable seed for ``server_key`` at ``now``, or None."""

        if not server_key or not self.fresh(now):
            return None
        return self.seeds.get(server_key)


EMPTY_SNAPSHOT = RestartSeedSnapshot()


def _age_ok(value: float | None, now: float, max_age: float) -> bool:
    if value is None:
        return False
    age = now - value
    return -SEED_CLOCK_SKEW_SECONDS <= age <= max_age


def parse_iso_timestamp(value) -> float | None:
    """A timezone-aware ISO 8601 string as epoch seconds, else None."""

    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def metadata_from_mapping(values: Mapping[str, object]) -> RestartSeedMetadata:
    version = values.get("restart_schema_version")
    return RestartSeedMetadata(
        built_at=parse_iso_timestamp(values.get("built_at")),
        restart_computed_at=parse_iso_timestamp(values.get("restart_computed_at")),
        restart_schema_version=str(version).strip() if version is not None else None,
    )


def _int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _circular_distance(a: float, b: float, period: float) -> float:
    delta = (a - b) % period
    return min(delta, period - delta)


def parse_clock_times(value) -> list[int] | None:
    """``"HH:MM,HH:MM"`` as seconds after UTC midnight, or None if malformed."""

    if not isinstance(value, str) or not value.strip():
        return None
    out = []
    for part in value.split(","):
        pieces = part.strip().split(":")
        if len(pieces) != 2 or not all(p.isdigit() and len(p) == 2 for p in pieces):
            return None
        hours, minutes = int(pieces[0]), int(pieces[1])
        if hours > 23 or minutes > 59:
            return None
        out.append(hours * HOUR + minutes * 60)
    return out


def _daily_grid_matches(times: list[int], period: int, phase: float) -> bool:
    """Every listed time, and only those, lies on the period grid."""

    count = DAY // period
    if len(times) != count or len(set(times)) != count:
        return False
    return all(
        _circular_distance(t, phase, period) <= SEED_GRID_CHECK_TOLERANCE_SECONDS
        for t in times
    )


def _grid_phase(times: list[int] | None, period: int) -> float | None:
    """The phase of a uniform daily grid at ``period``, or None."""

    if times is None or DAY % period != 0 or len(times) != DAY // period:
        return None
    ordered = sorted(times)
    gaps = [
        (ordered[(i + 1) % len(ordered)] - ordered[i]) % DAY or DAY
        for i in range(len(ordered))
    ]
    if any(abs(gap - period) > SEED_GRID_CHECK_TOLERANCE_SECONDS for gap in gaps):
        return None
    return float(ordered[0] % period)


def _server_key(row: Mapping[str, object]) -> str | None:
    try:
        ip, gport, _qport = normalize_server_endpoint(
            row.get("ip"), row.get("gport"), row.get("qport"),
            allow_missing_query_port=True,
        )
    except (ServerEndpointValidationError, AttributeError):
        return None
    return f"{ip}:{gport}"


def seed_from_row(
    row: Mapping[str, object], metadata: RestartSeedMetadata
) -> tuple[RestartSeed | None, str]:
    """Apply the row-level gate.  Returns ``(seed, "ok")`` or ``(None, reason)``."""

    if row.get("restart_status") != "confident":
        return None, "not_confident"
    if row.get("restart_basis") != "offline":
        return None, "not_offline_basis"
    key = _server_key(row)
    if key is None:
        return None, "bad_endpoint"

    period = _int(row.get("restart_cycle_s"))
    if period is None or period not in KNOWN_SEED_PERIODS:
        return None, "bad_cycle"
    phase = _number(row.get("restart_phase_s"))
    if phase is None or not 0 <= phase < period:
        return None, "bad_phase"
    next_at = _number(row.get("next_restart_at"))
    if next_at is None or _circular_distance(next_at, phase, period) > SEED_GRID_CHECK_TOLERANCE_SECONDS:
        return None, "grid_inconsistent"
    times = parse_clock_times(row.get("restart_times"))
    if times is None:
        return None, "bad_times"
    if DAY % period == 0 and not _daily_grid_matches(times, period, phase):
        return None, "grid_inconsistent"

    observations = _int(row.get("restart_observations"))
    misses = _int(row.get("restart_misses"))
    unscheduled = _int(row.get("restart_unscheduled"))
    last_observed = _number(row.get("restart_last_observed_at"))
    if None in (observations, misses, unscheduled, last_observed) or min(
        observations, misses, unscheduled
    ) < 0:
        return None, "missing_quality"
    if observations < SEED_MIN_OBSERVATIONS:
        return None, "too_few_observations"
    if misses > SEED_MAX_MISS_SHARE * (observations + misses):
        return None, "too_many_misses"
    if unscheduled >= SEED_MAX_UNSCHEDULED_SHARE * observations:
        return None, "too_many_unscheduled"

    computed_at = metadata.restart_computed_at
    if computed_at is None:
        return None, "no_restart_computed_at"
    window = (
        2 * period if period >= SEED_LONG_CYCLE_SECONDS else SEED_LAST_OBSERVED_WINDOW_SECONDS
    )
    if not -SEED_CLOCK_SKEW_SECONDS <= computed_at - last_observed <= window:
        return None, "not_recently_observed"

    downtime = _int(row.get("restart_downtime_s"))
    jitter = _number(row.get("restart_jitter_s"))
    since = _number(row.get("restart_schedule_since"))
    changed = _number(row.get("restart_changed_at"))
    previous_phase = _grid_phase(parse_clock_times(row.get("restart_previous_times")), period)
    return (
        RestartSeed(
            server_key=key,
            period_seconds=period,
            phase_seconds=float(phase),
            downtime_seconds=downtime if downtime is not None and downtime >= 0 else None,
            observations=observations,
            misses=misses,
            unscheduled=unscheduled,
            last_observed_at=last_observed,
            jitter_seconds=jitter if jitter is not None and jitter >= 0 else None,
            schedule_since=since,
            previous_phase_seconds=previous_phase,
            changed_at=changed,
        ),
        "ok",
    )


def build_snapshot(
    rows, metadata: RestartSeedMetadata
) -> RestartSeedSnapshot:
    """Seeds for every row that passes the row-level gate.

    An unsupported ``restart_schema_version`` yields no seeds at all (fail
    closed), because the meaning of the columns may have changed.
    """

    if not metadata.schema_supported:
        return RestartSeedSnapshot(metadata=metadata, rejected={"unsupported_schema": 1})
    seeds: dict[str, RestartSeed] = {}
    rejected: dict[str, int] = {}
    duplicates: set[str] = set()
    for row in rows:
        seed, reason = seed_from_row(row, metadata)
        if seed is None:
            rejected[reason] = rejected.get(reason, 0) + 1
            continue
        key = seed.server_key
        if key in duplicates or key in seeds:
            # Two rows for one endpoint are ambiguous: use neither.
            rejected["duplicate_endpoint"] = rejected.get("duplicate_endpoint", 0) + 1
            seeds.pop(key, None)
            duplicates.add(key)
            continue
        seeds[key] = seed
    return RestartSeedSnapshot(metadata=metadata, seeds=seeds, rejected=rejected)


# ---------------------------------------------------------------------------
# Display layer (decision record D4, D5, D9)
# ---------------------------------------------------------------------------

SEED_PRESENTATION_KEY = "reported_cycle"
SEED_CYCLE_LABEL = "Reported Cycle:"
SEED_CONFIDENCE_LABEL = "Countdown Confidence:"
SEED_CONFIDENCE_TEXT = "Unverified"
SEED_TOOLTIP = "From DZLL server data.\nNot yet seen by Server Companion."
SEED_CONFIDENCE_TOOLTIP = (
    "These restart times come from DZLL's server monitor,\n"
    "which has watched this server for up to a week.\n"
    "Server Companion has not seen a restart here yet.\n"
    "It confirms the cycle once a restart happens on time."
)
# Same lead and tolerance as Server Companion's scheduled warning.
SEED_WARNING_LEAD_SECONDS = 300.0
SEED_WARNING_TOLERANCE_SECONDS = 30.0
# Largest wall-clock gap between polls that still counts as continuous
# monitoring (Server Companion's own sleep-gap bound while online).
SEED_MONITOR_MAX_GAP_SECONDS = 30.0
# Server Companion's learning presentations: the layer replaces only these.
SC_LEARNING_PRESENTATION_KEYS = frozenset(
    {"none", "pattern_only", "awaiting_cycle_verification"}
)
SC_LEARNING_CYCLE_TEXTS = frozenset({"Still Learning", "Learning Restart Pattern"})


def seed_phase_tolerance(period_seconds: int) -> float:
    """Server Companion's phase tolerance formula, defined for every seed
    period (``candidate_phase_tolerance`` rejects 5 h and 24 h)."""

    return max(5 * 60.0, min(15 * 60.0, 0.05 * period_seconds))


def seed_aligned(seed: RestartSeed, at: float) -> bool:
    """True when ``at`` falls on the seed's grid within tolerance."""

    return _circular_distance(at, seed.phase_seconds, seed.period_seconds) <= seed_phase_tolerance(
        seed.period_seconds
    )


def sc_summary_is_learning(summary: Mapping[str, object] | None) -> bool:
    """True when Server Companion has no established cycle to show (D9)."""

    if summary is None:
        return True
    if summary.get("presentation_key") in SC_LEARNING_PRESENTATION_KEYS:
        return True
    return (
        summary.get("cycle_period_seconds") is None
        and not summary.get("presentation_key")
        and summary.get("cycle_text") in SC_LEARNING_CYCLE_TEXTS
    )


def _hours_text(period_seconds: int) -> str:
    hours = period_seconds / HOUR
    if float(hours).is_integer():
        whole = int(hours)
        return f"Every {whole} {'Hour' if whole == 1 else 'Hours'}"
    return f"Every {hours:g} Hours"


def seed_display_occurrence(
    seed: RestartSeed, now: float, *, confirmed_offline: bool
) -> tuple[float, bool]:
    """The occurrence to show and whether the countdown is held at zero.

    While the server is confirmed offline shortly after a reported time, the
    countdown holds at 00:00 on that time (as Server Companion's own
    countdown does) instead of jumping a whole cycle ahead.
    """

    upcoming = seed.next_occurrence_after(now)
    previous = upcoming - seed.period_seconds
    hold_window = seed_phase_tolerance(seed.period_seconds) + float(
        seed.downtime_seconds or 0
    )
    if confirmed_offline and 0 <= now - previous <= hold_window:
        return previous, True
    return upcoming, False


def seed_summary(
    seed: RestartSeed, now: float, *, confirmed_offline: bool = False
) -> dict:
    """The panel summary for the Reported Cycle layer (D4)."""

    occurrence, held = seed_display_occurrence(
        seed, now, confirmed_offline=confirmed_offline
    )
    remaining = 0 if held else max(0, int(occurrence - now))
    return {
        "presentation_key": SEED_PRESENTATION_KEY,
        "cycle_label": SEED_CYCLE_LABEL,
        "cycle_text": _hours_text(seed.period_seconds),
        "cycle_tooltip": SEED_TOOLTIP,
        "next_restart_at": occurrence,
        "next_visible": True,
        "countdown_text": f"{remaining // 3600:02d}:{(remaining % 3600) // 60:02d}",
        "countdown_visible": True,
        "prediction_usable": True,
        "confidence_label": SEED_CONFIDENCE_LABEL,
        "confidence_text": SEED_CONFIDENCE_TEXT,
        "confidence_tooltip": SEED_CONFIDENCE_TOOLTIP,
        "confidence_visible": True,
        "confidence_severity": "moderate",
        "restart_seed": True,
    }


def seed_warning_occurrence(seed: RestartSeed, now: float) -> float | None:
    """The reported occurrence whose 5-minute warning is due at ``now``."""

    occurrence = seed.next_occurrence_after(now)
    warning_at = occurrence - SEED_WARNING_LEAD_SECONDS
    if abs(now - warning_at) <= SEED_WARNING_TOLERANCE_SECONDS:
        return occurrence
    return None


def seed_contradicted_by_restart(seed: RestartSeed, restart_at: float) -> bool:
    """An observed restart off the reported grid contradicts the seed (D9)."""

    return not seed_aligned(seed, restart_at)


class SeedMissWatcher:
    """Detects one continuously watched reported occurrence without a restart (D5).

    Fed with every applied poll result.  A target occurrence counts as missed
    only when the poll stream covered its whole tolerance window with
    healthy answers and no gap above ``SEED_MONITOR_MAX_GAP_SECONDS``, from
    before the window started until after it ended.  Any unhealthy result
    or gap touching the window abandons that occurrence (a restart may have
    happened, or it was not watched), which is never evidence either way;
    the watcher then moves to the next occurrence.
    """

    def __init__(self, seed: RestartSeed):
        self.seed = seed
        self._tolerance = seed_phase_tolerance(seed.period_seconds)
        self._target: float | None = None
        self._last_at: float | None = None

    def _window(self, occurrence: float) -> tuple[float, float]:
        return occurrence - self._tolerance, occurrence + self._tolerance

    def _next_target(self, at: float) -> float:
        # The first occurrence whose window starts after ``at``, so the
        # watcher sees the whole window.
        occurrence = self.seed.next_occurrence_after(at)
        while self._window(occurrence)[0] <= at:
            occurrence += self.seed.period_seconds
        return occurrence

    def observe(self, at: float, healthy: bool) -> float | None:
        """Feed one poll result.  Returns the missed occurrence, or None."""

        last = self._last_at
        self._last_at = at
        if self._target is None or last is None or at < last:
            self._target = self._next_target(at)
            return None
        start, end = self._window(self._target)
        gap_touches_window = last < end and at > start
        if gap_touches_window and (at - last > SEED_MONITOR_MAX_GAP_SECONDS or not healthy):
            self._target = self._next_target(at)
            return None
        if at >= end:
            missed = self._target
            self._target = self._next_target(at)
            return missed
        return None


# ---------------------------------------------------------------------------
# Confirmation and time changes (a layer outside Server Companion's
# learning)
# ---------------------------------------------------------------------------

# Same span as the builder's evidence window.
SEED_CONFIRMATION_WINDOW_SECONDS = 7 * DAY
SEED_CONFIRMED_ONE = 0.85
SEED_CONFIRMED_TWO = 0.95
SEED_CONFIRMED_PRESENTATION_KEY = "reported_cycle_confirmed"
SEED_TIME_CHANGE_PRESENTATION_KEY = "possible_time_change"
SEED_CONFIRMED_TOOLTIP = (
    "Confirmed by an on-time restart\n"
    "seen by Server Companion,\n"
    "using DZLL server data."
)
SEED_TIME_CHANGE_TOOLTIP = (
    "DZLL server data shows this server\n"
    "moved its restart times.\n"
    "The countdown returns once a restart\n"
    "is seen at the new time."
)


def _confirmed_tooltip(count: int) -> str:
    restarts = "restart" if count == 1 else "restarts"
    return (
        f"Server Companion saw {count} on-time {restarts}\n"
        "matching DZLL server data."
    )


@dataclass(frozen=True)
class SeedConfirmation:
    aligned_count: int
    off_grid_count: int
    confirmed: bool
    confidence: float
    observed_phase_seconds: float | None


def _offline_eligible_restart(event) -> float | None:
    """The restart time of an eligible offline restart, else None."""

    from .companion_restart_phase2_detection import EventOutcome
    from .companion_restart_phase2_scoring import event_learning_eligible

    if getattr(event, "outcome", None) not in {
        EventOutcome.CORROBORATED_OFFLINE_RESTART,
        EventOutcome.CONFIRMED_OFFLINE_RESTART,
    }:
        return None
    try:
        if not event_learning_eligible(event):
            return None
    except Exception:
        return None
    at = getattr(event, "canonical_phase_at", None)
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        return None
    return float(at)


def _signed_offset(at: float, phase: float, period: int) -> float:
    delta = (at - phase) % period
    return delta - period if delta > period / 2 else delta


def confirm_seed(seed: RestartSeed, events, now: float) -> SeedConfirmation:
    """Count Server Companion's restarts that confirm or contradict the seed.

    Only eligible offline restarts (corroborated or confirmed, complete
    observation, no lifecycle interruption) in the last 7 days count, and
    only after ``restart_changed_at`` when the builder saw a schedule change.
    Confirmed when at least one distinct occurrence is on the grid and the
    off-grid restarts are fewer than the on-time ones (R2).  The observed
    phase is the seed phase moved by the mean offset of the on-time restarts.
    """

    lower = now - SEED_CONFIRMATION_WINDOW_SECONDS
    if seed.changed_at is not None:
        lower = max(lower, seed.changed_at)
    period = seed.period_seconds
    aligned: dict[int, float] = {}
    off_grid = 0
    seen: set[str] = set()
    for event in events:
        event_id = getattr(event, "event_id", None)
        if event_id is not None:
            if event_id in seen:
                continue
            seen.add(event_id)
        at = _offline_eligible_restart(event)
        if at is None or not lower <= at <= now + SEED_CLOCK_SKEW_SECONDS:
            continue
        if seed_aligned(seed, at):
            occurrence = round((at - seed.phase_seconds) / period)
            aligned.setdefault(occurrence, _signed_offset(at, seed.phase_seconds, period))
        else:
            off_grid += 1
    count = len(aligned)
    confirmed = bool(seed.sc_supported and count >= 1 and off_grid < count)
    observed = None
    if count:
        observed = (seed.phase_seconds + sum(aligned.values()) / count) % period
    return SeedConfirmation(
        aligned_count=count,
        off_grid_count=off_grid,
        confirmed=confirmed,
        confidence=(
            (SEED_CONFIRMED_TWO if count >= 2 else SEED_CONFIRMED_ONE) if confirmed else 0.0
        ),
        observed_phase_seconds=observed,
    )


def with_phase(seed: RestartSeed, phase_seconds: float) -> RestartSeed:
    from dataclasses import replace

    return replace(seed, phase_seconds=float(phase_seconds) % seed.period_seconds)


def confirmed_seed_summary(
    seed: RestartSeed,
    confirmation: SeedConfirmation,
    now: float,
    *,
    confirmed_offline: bool = False,
) -> dict:
    """The panel summary once Server Companion has confirmed the seed.

    ``seed`` should already carry the observed phase (``with_phase``).
    """

    summary = seed_summary(seed, now, confirmed_offline=confirmed_offline)
    for name in ("confidence_text", "confidence_severity"):
        summary.pop(name, None)
    summary.update(
        presentation_key=SEED_CONFIRMED_PRESENTATION_KEY,
        cycle_label="Restart Cycle:",
        cycle_tooltip=SEED_CONFIRMED_TOOLTIP,
        confidence_label="Cycle Confidence:",
        confidence_percent=int(round(confirmation.confidence * 100)),
        confidence_tooltip=_confirmed_tooltip(confirmation.aligned_count),
        restart_seed_confirmed=True,
    )
    return summary


def time_change_pending_summary(sc_summary: Mapping[str, object]) -> dict:
    """"Possible Time Change" over an established Server Companion cycle (D8).

    Keeps SC's cycle confidence; withholds the countdown and next time.
    """

    return {
        "presentation_key": SEED_TIME_CHANGE_PRESENTATION_KEY,
        "cycle_text": "Possible Time Change",
        "cycle_tooltip": SEED_TIME_CHANGE_TOOLTIP,
        "confidence_percent": sc_summary.get("confidence_percent", 0),
        "confidence_label": "Cycle Confidence:",
        "confidence_visible": bool(sc_summary.get("confidence_visible", True)),
        "next_visible": False,
        "countdown_visible": False,
        "prediction_usable": False,
        "restart_seed": True,
    }


def sc_phase_from_summary(summary: Mapping[str, object], period: int) -> float | None:
    """Server Companion's predicted phase, from its next restart time."""

    nxt = _number(summary.get("next_restart_at"))
    return None if nxt is None else nxt % period


def last_aligned_restart(events, period: int, phase: float) -> float | None:
    """The latest eligible offline restart on a (period, phase) grid."""

    tolerance = seed_phase_tolerance(period)
    latest = None
    for event in events:
        at = _offline_eligible_restart(event)
        if at is None or _circular_distance(at, phase, period) > tolerance:
            continue
        latest = at if latest is None else max(latest, at)
    return latest


def time_change_indicated(
    seed: RestartSeed, *, sc_period: int, sc_phase: float, sc_last_aligned_at: float | None
) -> bool:
    """D8: the builder saw this server move away from SC's phase, after SC's
    last on-time restart, keeping the same cycle."""

    if not seed.sc_supported or seed.period_seconds != sc_period:
        return False
    tolerance = seed_phase_tolerance(sc_period)
    if _circular_distance(seed.phase_seconds, sc_phase, sc_period) <= tolerance:
        return False
    previous = seed.previous_phase_seconds
    if previous is None or _circular_distance(previous, sc_phase, sc_period) > tolerance:
        return False
    if seed.changed_at is None:
        return False
    return sc_last_aligned_at is None or seed.changed_at > sc_last_aligned_at
