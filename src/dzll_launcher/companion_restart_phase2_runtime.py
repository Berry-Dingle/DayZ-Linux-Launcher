from __future__ import annotations

import collections
import copy
import logging
import math
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable

from . import companion_restart_phase2_detection as detection_module
from . import error_codes
from .companion_restart_phase2_authority import RegimeState
from .companion_restart_phase2_consumers import (
    CONSUMER_ADAPTER_VERSION,
    AlertKeyKind,
    BlockReason,
    CompatibilitySummary,
    ConsumerDecision,
    ConsumerModelStatus,
    ConsumerPolicyInput,
    EventPolicyContext,
    PredictionStatus,
    RecoveryAction,
    ScheduledEventClassification,
    SuppressionKey,
    compatibility_summary,
    evaluate_consumers,
)
from .companion_restart_phase2_detection import (
    DetectionConfig,
    DrainSummary,
    EpisodeState,
    EventOutcome,
    FieldStatus,
    InfoStatus,
    LifecycleMarker,
    ObservationSample,
    OutageSummary,
    PhysicalEpisodeEngine,
    PhysicalRestartEvent,
    QueryHealthSummary,
    RecoverySummary,
    SignalSource,
)
from .companion_restart_phase2_continuity import (
    CONTINUITY_PROVENANCE_VERSION,
    continuity_span_terminates_chain,
    deterministic_continuity_chain_id,
    span_from_observations,
)
from .a2s_status_diagnostics import result_classification
from .companion_restart_phase2_scoring import (
    AGGREGATE_SEMANTICS_VERSION,
    CANDIDATE_PERIODS,
    SCORING_SEMANTICS_VERSION,
    CandidateAggregate,
    CoveredExpectedMiss,
    CoverageKind,
    CoverageSegment,
    CoverageTimeline,
    GATES,
    LongTermAggregate,
    PhaseRecencyPolicy,
    RegimeSummary,
    RegimeStatus,
    RestartScheduleScorer,
    ScheduleScore,
    candidate_phase_tolerance,
    event_learning_eligible,
    expected_window_unobservable,
)
from .companion_restart_phase2_storage import (
    PHASE2_SCHEMA_VERSION,
    PHASE2_SCORING_ALGORITHM_VERSION,
    Phase2InitializationStatus,
    Phase2MigrationResult,
    atomic_write_phase2_state,
    initialize_phase2_state,
    normalize_phase2_state,
    new_phase2_state,
)


RUNTIME_STATE_VERSION = 1
ACTIVE_EPISODE_SNAPSHOT_VERSION = 1
MAX_FINALIZED_EVENTS = 80
MAX_COVERAGE_SEGMENTS = 120
MAX_FIRED_KEYS = 200
MAX_ROUTED_FINGERPRINTS = 160
MAX_INCOMPLETE_EPISODES = 30
MAX_MONITORING_SESSIONS = 120
PLAYER_OBSERVATION_RETENTION_SECONDS = 40 * 60.0
PERSIST_HEARTBEAT_SECONDS = 60.0
COVERAGE_MAX_AGE_SECONDS = 60 * 24 * 3600
PERSISTED_FUTURE_SKEW_SECONDS = 5 * 60
RECOVERY_ALERT_EXPECTED_WINDOW_SECONDS = 10 * 60.0
RECOVERY_ALERT_OUT_OF_WINDOW_HOLD_SECONDS = 45.0
MAX_FULL_DETAIL_SERVERS = 32
MAX_COMPACT_DETAIL_SERVERS = 250
COMPACT_EVENT_LIMIT = 12
COLD_EVENT_LIMIT = 2
# R8: ordered per-server authority work (rebuilds and the owner-thread work
# that must observe them).  Poll handling keeps this to a handful of entries
# in practice.  R8a: the owner thread never waits for the worker because of
# queue depth.  At the pause mark the server's learning intake is paused (new
# polls, new monitoring sessions and window work are refused; evaluations
# coalesce); it resumes at the resume mark.  While paused only bounded
# mandatory work can still be queued (one session end, alert bookkeeping), so
# the queue stays below the hard bound without dropping mandatory work.
MAX_AUTHORITY_QUEUE_OPS = 256
AUTHORITY_INTAKE_PAUSE_OPS = 192
AUTHORITY_INTAKE_RESUME_OPS = 64
# Owner-thread time slice for draining queued ordered work after a rebuild
# is installed; the remainder continues in a later main-loop callback.
AUTHORITY_DRAIN_SLICE_SECONDS = 0.008


from .companion_restart_phase2_schema4 import canonical_json_bytes


logger = logging.getLogger(__name__)


# Preserve the existing runtime patch/test seam while making every production
# runtime save pass through the schema-aware mixed-version guard.
def atomic_write_json(path: str | Path, state: object) -> None:
    atomic_write_phase2_state(path, state)


def _startup_failure_kind(exc: BaseException) -> str:
    current = exc
    seen: set[int] = set()
    while (
        getattr(current, "__cause__", None) is not None
        and id(current) not in seen
    ):
        seen.add(id(current))
        current = current.__cause__  # type: ignore[assignment]
    if isinstance(current, PermissionError):
        return "permission"
    if isinstance(current, OSError):
        return "io"
    names = {type(exc).__name__, type(current).__name__}
    if "Schema4WriterLockError" in names:
        return "writer_lock"
    if "Schema4VersionError" in names:
        return "schema_version"
    if "Schema4ValidationError" in names:
        return "validation"
    if "Schema4RuntimeError" in names:
        return "schema4_runtime"
    return type(current).__name__


class RuntimePersistenceStatus(str, Enum):
    ENABLED = "enabled"
    DEGRADED_RETRYABLE_WRITE_FAILED = "degraded_retryable_write_failed"
    DISABLED_INITIALIZATION_FAILED = "disabled_initialization_failed"
    DISABLED_WRITE_FAILED = "disabled_write_failed"
    # R7: the real runtime is still being loaded off the GTK thread.
    LOADING = "loading"


class LiveResultDisposition(str, Enum):
    HEALTHY = "healthy"
    NEUTRAL = "neutral"
    QUALIFYING_FAILURE = "qualifying_failure"
    PROTOCOL_FAILURE = "protocol_failure"


class RecoveryAlertWindowStatus(str, Enum):
    NO_SAFE_EXPECTATION = "no_safe_expectation"
    INSIDE_WINDOW = "inside_window"
    OUTSIDE_WINDOW = "outside_window"


@dataclass(frozen=True)
class RecoveryAlertExpectedWindow:
    status: RecoveryAlertWindowStatus
    event_id: str | None = None
    restart_started_at: float | None = None
    candidate_period_seconds: int | None = None
    nearest_expected_restart_at: float | None = None
    residual_seconds: float | None = None


def classify_recovery_alert_expected_window(
    *,
    event_id: str | None,
    restart_started_at: float | None,
    safe_prediction: bool,
    candidate_period_seconds: int | None,
    predicted_occurrence_at: float | None,
) -> RecoveryAlertExpectedWindow:
    """Classify one provisional restart start against a safe phase lattice."""

    base = RecoveryAlertExpectedWindow(
        status=RecoveryAlertWindowStatus.NO_SAFE_EXPECTATION,
        event_id=str(event_id) if event_id else None,
        restart_started_at=restart_started_at,
    )
    if not safe_prediction or not event_id:
        return base
    if (
        restart_started_at is None
        or not math.isfinite(restart_started_at)
        or restart_started_at < 0
        or type(candidate_period_seconds) is not int
        or candidate_period_seconds <= 0
        or predicted_occurrence_at is None
        or not math.isfinite(predicted_occurrence_at)
        or predicted_occurrence_at < 0
    ):
        return base
    period = candidate_period_seconds
    cycle = math.floor((restart_started_at - predicted_occurrence_at) / period)
    before = predicted_occurrence_at + cycle * period
    after = before + period
    nearest = min((before, after), key=lambda value: abs(restart_started_at - value))
    residual = abs(restart_started_at - nearest)
    return RecoveryAlertExpectedWindow(
        status=(
            RecoveryAlertWindowStatus.INSIDE_WINDOW
            if residual <= RECOVERY_ALERT_EXPECTED_WINDOW_SECONDS
            else RecoveryAlertWindowStatus.OUTSIDE_WINDOW
        ),
        event_id=str(event_id),
        restart_started_at=float(restart_started_at),
        candidate_period_seconds=period,
        nearest_expected_restart_at=float(nearest),
        residual_seconds=float(residual),
    )


@dataclass(frozen=True)
class RuntimeUpdate:
    accepted: bool
    finalized_events: tuple[PhysicalRestartEvent, ...] = ()
    query_visible_repopulation_event_id: str | None = None
    decision: ConsumerDecision | None = None
    compatibility: CompatibilitySummary | None = None
    state_changed: bool = False
    persisted: bool = False
    rejected_reason: str | None = None


@dataclass(frozen=True)
class RuntimeNotice:
    kind: str
    title: str
    body: str
    backup_path: str | None = None
    # Presentation only (``error_codes``); never persisted.
    code: str = ""
    detail: str = ""


@dataclass(frozen=True)
class ServerPersistenceBlock:
    """Why one server's learning is not being saved; other servers are unaffected."""

    server_key: str
    reason_code: str
    detail: str
    validation_codes: tuple[str, ...]
    blocked_at: float


@dataclass(frozen=True)
class AuthorityConsumerActionResult:
    attempted: bool
    emitted: bool
    source: str
    key: str | None
    persistence_generation: int | None
    reason_codes: tuple[str, ...]


@dataclass
class _ServerRuntime:
    key: str
    engine: PhysicalEpisodeEngine
    events: list[PhysicalRestartEvent]
    coverage: list[CoverageSegment]
    fired_keys: set[SuppressionKey]
    routed_fingerprints: set[str]
    incumbent_period_seconds: int | None
    regime_generation: str
    aggregate: LongTermAggregate
    event_seq: int = 0
    folded_through_event_seq: int = 0
    prior_regimes: tuple[RegimeSummary, ...] = ()
    score: ScheduleScore | None = None
    decision: ConsumerDecision | None = None
    previous_sample: ObservationSample | None = None
    app_session_id: str = ""
    monitoring_session_id: str = ""
    # Session-local gate used when startup must durably retire a restored
    # boot-local episode before observations from the new boot are accepted.
    # This is intentionally not persisted: the session record and episode
    # closure are committed atomically by the existing persistence layer.
    monitoring_session_durable: bool = True
    poll_generation: int = 0
    continuity_chain_id: str = ""
    dirty: bool = False
    last_saved_at: float = 0.0
    last_expected_miss_signature: tuple[tuple[int, int], ...] = ()
    incomplete_episodes: list[dict] | None = None
    extra_fields: dict = field(default_factory=dict)
    expected_misses: list[CoveredExpectedMiss] = field(default_factory=list)
    monitoring_sessions: list[dict] = field(default_factory=list)
    # Deliberately session-local: schema-4 persists physical evidence, while raw
    # occupancy samples only decide whether a live query-visible miss was observable.
    player_observations: list[tuple[float, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.incomplete_episodes is None:
            self.incomplete_episodes = []


class AuthorityBacklogFull(RuntimeError):
    """R8a: a server's ordered learning work reached its hard bound."""


@dataclass
class _AuthorityOp:
    """One entry of a server's ordered authority queue (R8).

    ``rebuild`` entries carry a detached schema-3 record captured at the
    logical save point; ``owner`` entries are owner-thread callables that
    must observe every earlier rebuild of the same server (authority-reading
    consumer evaluation, alert dispatch, presentation, window continuations).
    ``external`` marks window-supplied callables, which never run once the
    runtime is shutting down.
    """

    kind: str
    run: Callable[[], object] | None = None
    schema3_record: dict | None = None
    updated_at: float = 0.0
    durable_reason: str = ""
    external: bool = False
    enqueued_at: float = 0.0
    coalesce: str | None = None


class Phase2RestartRuntime:
    """Application-facing coordinator for the pure Phase 2 components.

    Paths and clocks are explicit so integration tests never resolve or touch a
    user's real configuration.  The GTK window owns presentation and audio;
    this coordinator owns only restart state, evidence, and pure policy output.
    """

    def __init__(
        self,
        migration: Phase2MigrationResult,
        *,
        now: float | None = None,
        app_session_id: str | None = None,
        detection_config: DetectionConfig | None = None,
        authoritative_schema4_runtime_enabled: bool = False,
        schema4_authority_consumer_shadow_enabled: bool = False,
        schema4_authority_production_cutover_enabled: bool = False,
        _authoritative_schema4_backend: object | None = None,
        _schema4_startup_preparation: object | None = None,
    ) -> None:
        self.migration = migration
        self.active_path = Path(migration.active_path)
        self.state = normalize_phase2_state(migration.state)
        self.app_session_id = app_session_id or str(uuid.uuid4())
        self.detection_config = detection_config or DetectionConfig()
        self.scorer = RestartScheduleScorer()
        self.authoritative_schema4_runtime_enabled = bool(
            authoritative_schema4_runtime_enabled
        )
        self._authoritative_schema4_backend = _authoritative_schema4_backend
        self.schema4_startup_preparation = _schema4_startup_preparation
        self.schema4_authority_consumer_shadow_enabled = bool(
            schema4_authority_consumer_shadow_enabled
        )
        self.schema4_authority_production_cutover_enabled = bool(
            schema4_authority_production_cutover_enabled
        )
        self._authority_consumer_shadow_decisions: dict[str, object] = {}
        self._authority_consumer_comparisons: dict[str, object] = {}
        self._authority_consumer_resolutions: dict[str, object] = {}
        self._authority_consumer_logged_ids: set[str] = set()
        self.persistence_status = (
            RuntimePersistenceStatus.ENABLED
            if migration.persistence_enabled
            else RuntimePersistenceStatus.DISABLED_INITIALIZATION_FAILED
        )
        self.persistence_error: str | None = migration.error
        # Runtime servers staged into schema 4 and not yet known durable,
        # with the canonical bytes of the staged schema-3 record.
        self._schema4_staged_runtime_server_keys: dict[str, bytes] = {}
        self._server_persistence_blocks: dict[str, ServerPersistenceBlock] = {}
        self._persistence_listener: Callable[[], None] | None = None
        # R8: per-server ordered authority work.  At most one rebuild per
        # server is in flight; queued entries wait behind it in order.
        self._authority_queues: dict[str, collections.deque] = {}
        self._authority_inflight: dict[str, object] = {}
        self._authority_draining: set[str] = set()
        self._authority_continuations: set[str] = set()
        self._post_to_owner: Callable[[Callable[[], object]], object] | None = None
        self._authority_stats = {
            "max_queue_depth": 0,
            "deferred_owner_ops": 0,
            "background_rebuilds": 0,
            "max_rebuild_latency_seconds": 0.0,
            "intake_pauses": 0,
            "hard_bound_exceeded": 0,
            "coalesced_evaluations": 0,
            "external_refused": 0,
            "drain_continuations": 0,
        }
        self._authority_intake_paused: set[str] = set()
        self._authority_detached_depth: dict[str, int] = {}
        # Servers whose session start was refused while intake was paused;
        # the window re-ensures them on the next rejected poll.
        self._intake_refused_sessions: set[str] = set()
        self._authority_settled_listener: Callable[[str], None] | None = None
        self._servers: dict[str, _ServerRuntime] = {}
        self._shutdown = False
        self._load_servers(float(time.time() if now is None else now))

    @classmethod
    def initialize(
        cls,
        *,
        active_path: str | Path,
        legacy_path: str | Path,
        now: float | None = None,
        app_session_id: str | None = None,
        generation_id: str | None = None,
        detection_config: DetectionConfig | None = None,
        authoritative_schema4_runtime_enabled: bool = False,
        schema4_authority_consumer_shadow_enabled: bool = False,
        schema4_authority_production_cutover_enabled: bool = False,
    ) -> "Phase2RestartRuntime":
        schema4_backend = None
        schema4_startup_preparation = None
        if authoritative_schema4_runtime_enabled:
            from .companion_restart_phase2_schema4 import (
                Schema4StartupPreparationStatus,
                prepare_schema4_state_for_startup,
            )
            from .companion_restart_phase2_schema4_runtime import (
                AuthoritativeSchema4Runtime,
            )

            schema4_startup_preparation = prepare_schema4_state_for_startup(
                active_path=active_path,
                legacy_path=legacy_path,
                now=now,
                generation_id=generation_id,
            )
            schema4_backend = AuthoritativeSchema4Runtime.open(
                active_path, enabled=True
            )
            fresh_created = (
                schema4_startup_preparation.status
                is Schema4StartupPreparationStatus.FRESH_CREATED
            )
            migration = Phase2MigrationResult(
                state=schema4_backend.schema3_projection(),
                status=(
                    Phase2InitializationStatus.FRESH_CREATED
                    if fresh_created
                    else Phase2InitializationStatus.ACTIVE_LOADED
                ),
                reset_performed=bool(
                    schema4_startup_preparation.legacy_reset_performed
                ),
                recovery_performed=False,
                active_path=Path(active_path),
                backup_path=(
                    schema4_startup_preparation.legacy_backup_path
                    or schema4_startup_preparation.backup_path
                ),
                legacy_checksum=None,
                persistence_enabled=True,
            )
        else:
            migration = initialize_phase2_state(
                active_path=active_path,
                legacy_path=legacy_path,
                now=now,
                generation_id=generation_id,
            )
        try:
            return cls(
                migration,
                now=now,
                app_session_id=app_session_id,
                detection_config=detection_config,
                authoritative_schema4_runtime_enabled=(
                    authoritative_schema4_runtime_enabled
                ),
                schema4_authority_consumer_shadow_enabled=(
                    schema4_authority_consumer_shadow_enabled
                ),
                schema4_authority_production_cutover_enabled=(
                    schema4_authority_production_cutover_enabled
                ),
                _authoritative_schema4_backend=schema4_backend,
                _schema4_startup_preparation=schema4_startup_preparation,
            )
        except Exception:
            if schema4_backend is not None:
                schema4_backend.close(flush=False)
            raise

    @classmethod
    def initialize_with_startup_fallback(
        cls,
        *,
        active_path: str | Path,
        legacy_path: str | Path,
        **kwargs: object,
    ) -> "Phase2RestartRuntime":
        """Keep the application usable when persistent startup fails safely."""

        try:
            return cls.initialize(
                active_path=active_path,
                legacy_path=legacy_path,
                **kwargs,
            )
        except Exception as exc:
            logger.exception(
                "Server Companion restart-learning initialization failed; "
                "continuing with persistence disabled"
            )
            return cls.disabled_for_startup_failure(
                active_path=active_path,
                error=f"{type(exc).__name__}: {exc}",
                error_kind=_startup_failure_kind(exc),
            )

    @classmethod
    def disabled_for_startup_failure(
        cls,
        *,
        active_path: str | Path,
        error: str,
        error_kind: str = "startup_initialization_failure",
    ) -> "Phase2RestartRuntime":
        """Create a non-persisting learner without reading or writing disk."""

        migration = Phase2MigrationResult(
            state=new_phase2_state(now=0),
            status=Phase2InitializationStatus.FAILED,
            reset_performed=False,
            recovery_performed=False,
            active_path=Path(active_path),
            backup_path=None,
            legacy_checksum=None,
            persistence_enabled=False,
            error_kind=str(error_kind),
            error=str(error),
        )
        return cls(migration, now=0)

    @classmethod
    def loading_placeholder(cls, *, active_path: str | Path) -> "Phase2RestartRuntime":
        """A non-learning stand-in while the real runtime loads in the background.

        It reads and writes nothing, learns nothing (``persistence_enabled``
        is False) and raises no notice.
        """

        value = cls.disabled_for_startup_failure(
            active_path=active_path,
            error="Server Companion learning is still loading",
            error_kind="startup_loading",
        )
        value.persistence_status = RuntimePersistenceStatus.LOADING
        value.persistence_error = None
        return value

    @property
    def loading(self) -> bool:
        return self.persistence_status is RuntimePersistenceStatus.LOADING

    @property
    def persistence_enabled(self) -> bool:
        return self.persistence_status in {
            RuntimePersistenceStatus.ENABLED,
            RuntimePersistenceStatus.DEGRADED_RETRYABLE_WRITE_FAILED,
        }

    @property
    def server_persistence_blocks(self) -> dict[str, ServerPersistenceBlock]:
        """Per-server persistence isolation diagnostics (copy)."""

        return dict(self._server_persistence_blocks)

    def has_learning_for(self, server_key: str) -> bool:
        """Read-only: whether any learning exists for ``server_key``.

        True for an in-session server or a stored record (valid or
        quarantined).  Used only to offer deleting it; it starts nothing.
        """

        key = str(server_key or "").strip()
        if not key:
            return False
        if key in self._servers:
            return True
        backend = self._authoritative_schema4_backend
        if backend is None or not self.authoritative_schema4_runtime_enabled:
            return key in (self.state.get("servers") or {})
        try:
            return bool(backend.has_server_record(key))
        except Exception:
            return False

    def server_persistence_block(self, server_key: str) -> ServerPersistenceBlock | None:
        """Return why ``server_key`` cannot be saved, consulting the backend once."""

        key = str(server_key or "").strip()
        block = self._server_persistence_blocks.get(key)
        if block is not None or not key:
            return block
        backend = self._authoritative_schema4_backend
        if backend is None or not self.authoritative_schema4_runtime_enabled:
            return None
        try:
            found = backend.server_write_block(key)
        except Exception:
            return None
        if found is None:
            return None
        reason, codes = found
        return self._block_server_persistence(
            key,
            reason_code=reason,
            detail="stored learning record is preserved but cannot be used or updated",
            validation_codes=codes,
            now=time.time(),
        )

    def _block_server_persistence(
        self,
        server_key: str,
        *,
        reason_code: str,
        detail: str,
        validation_codes: tuple[str, ...] = (),
        now: float,
    ) -> ServerPersistenceBlock:
        existing = self._server_persistence_blocks.get(server_key)
        if existing is not None:
            return existing
        block = ServerPersistenceBlock(
            server_key=server_key,
            reason_code=str(reason_code),
            detail=str(detail),
            validation_codes=tuple(validation_codes),
            blocked_at=float(now),
        )
        self._server_persistence_blocks[server_key] = block
        self._schema4_staged_runtime_server_keys.pop(server_key, None)
        logger.warning(
            "Server Companion learning for server %s is not being saved "
            "(%s%s): %s. Other servers continue to learn and save.",
            server_key,
            block.reason_code,
            (
                "; validation: " + ",".join(block.validation_codes)
                if block.validation_codes
                else ""
            ),
            block.detail,
        )
        return block

    def _isolate_server_write_rejection(
        self, exc: BaseException, *, now: float
    ) -> bool:
        """Record a server-specific rejection without disabling persistence."""

        from .companion_restart_phase2_schema4_runtime import (
            Schema4ServerWriteRejected,
        )

        if not isinstance(exc, Schema4ServerWriteRejected):
            return False
        self._block_server_persistence(
            exc.server_key,
            reason_code=exc.reason_code,
            detail=exc.detail,
            validation_codes=exc.validation_codes,
            now=now,
        )
        return True

    @property
    def pending_notice(self) -> RuntimeNotice | None:
        if self.persistence_status is RuntimePersistenceStatus.LOADING:
            return None
        result = self.migration
        if self.persistence_status in {
            RuntimePersistenceStatus.DEGRADED_RETRYABLE_WRITE_FAILED,
            RuntimePersistenceStatus.DISABLED_WRITE_FAILED,
        }:
            detail = str(self.persistence_error or "unknown persistence failure")
            retryable = (
                self.persistence_status
                is RuntimePersistenceStatus.DEGRADED_RETRYABLE_WRITE_FAILED
            )
            return RuntimeNotice(
                kind="persistence_write_failed",
                title="Server Companion Learning Is Not Being Saved",
                body=(
                    "Current Server Companion information remains available. "
                    + (
                        "DZLL retained the pending learning changes and will retry "
                        "them at the next safe save point. "
                        if retryable
                        else
                        "New restart-learning changes cannot be saved or retained "
                        "after this launch. "
                    )
                    + "Existing learning files were not reset or deleted."
                ),
                code=error_codes.E0601 if retryable else error_codes.E0602,
                detail=detail,
            )
        if result.reset_performed:
            return RuntimeNotice(
                kind="legacy_reset",
                title="Server Companion Restart Learning Reset",
                body=(
                    "DZLL has started fresh restart-cycle learning for Server Companion "
                    "because the previous learning format could produce unreliable "
                    "schedules. Your settings, favourites, alerts, and monitored-server "
                    "choice were not changed. The previous restart-learning data was "
                    "preserved in a backup."
                ),
                backup_path=str(result.backup_path) if result.backup_path else None,
            )
        if result.recovery_performed:
            return RuntimeNotice(
                kind="corrupt_state_recovered",
                title="Server Companion Restart Learning Recovered",
                body=(
                    "DZLL could not read the Phase 2 restart-learning file. The damaged "
                    "file was preserved for diagnosis and fresh learning was started."
                ),
                backup_path=str(result.backup_path) if result.backup_path else None,
                code=error_codes.E0608,
            )
        if not result.persistence_enabled:
            return RuntimeNotice(
                kind="initialization_failed",
                title="Server Companion Restart Learning Unavailable",
                body=(
                    "DZLL could not safely initialize restart learning. Server browsing "
                    "and joining remain available, but restart learning is disabled for "
                    "this launch. Existing learning files were not used or deleted."
                ),
                backup_path=str(result.backup_path) if result.backup_path else None,
                code=error_codes.E0603,
                detail=str(self.persistence_error or ""),
            )
        return None

    def begin_monitoring(
        self,
        server_key: str,
        *,
        wall_at: float,
        monotonic_at: float,
        poll_generation: int,
    ) -> str:
        if not self.persistence_enabled:
            return ""
        if self.server_persistence_block(server_key) is not None:
            # A quarantined or rejected server never starts a learning
            # session: its stored record is neither trusted nor replaced.
            return ""
        if str(server_key) in self._authority_intake_paused:
            # R8a: no new session while the backlog drains; the window
            # re-ensures it on the next rejected poll after intake resumes.
            self._intake_refused_sessions.add(str(server_key))
            return ""
        self._intake_refused_sessions.discard(str(server_key))
        server = self._server(server_key)
        if (
            server.monitoring_session_id
            and not server.monitoring_session_durable
        ):
            # A confirmed pre-commit failure leaves the combined stale-episode
            # closure and replacement session staged in the schema-4 backend.
            # Retry that exact state before exposing or replacing the session.
            self._persist_server(server, force=True, now=wall_at)
            if not self._server_state_is_durable(server):
                return ""
            server.monitoring_session_durable = True
            if server.poll_generation == _nonnegative_int(poll_generation, 0):
                return server.monitoring_session_id
        if server.monitoring_session_id:
            self.end_monitoring(
                server_key,
                marker=LifecycleMarker.SERVER_SWITCH,
                wall_at=wall_at,
                monotonic_at=monotonic_at,
            )
            if not self.persistence_enabled:
                return ""
        monotonic_discontinuity = False
        if server.engine.active_episode is None:
            server.engine = PhysicalEpisodeEngine(self.detection_config)
        else:
            episode = server.engine.active_episode
            watermark = _active_episode_monotonic_watermark(episode)
            monotonic_discontinuity = bool(
                server.engine.state is EpisodeState.RECOVERING
                and watermark is not None
                and monotonic_at < watermark
            )
            if monotonic_discontinuity:
                # Boot-local references cannot safely resume in the new
                # monotonic epoch. Reuse the detector's lifecycle-neutral flush
                # and route the ledger event internally; begin_monitoring never
                # exposes finalized events to live alert dispatch.
                finalized = server.engine.flush(
                    monotonic_at,
                    wall_at,
                    reason="monotonic_clock_discontinuity_on_resume",
                )
                self._route_finalized(server, finalized, now=wall_at)
                self._evaluate(server, now=wall_at)
            else:
                # A confirmed durable episode may span an application restart.
                # Keep its immutable event identity and semantic state, while
                # explicitly breaking high-authority continuity across the
                # process boundary.
                episode.coverage_complete = False
                episode.reason_codes.add(
                    "application_restart_episode_resumed"
                )
        server.app_session_id = self.app_session_id
        server.monitoring_session_id = str(uuid.uuid4())
        server.monitoring_session_durable = not monotonic_discontinuity
        server.poll_generation = _nonnegative_int(poll_generation, 0)
        server.continuity_chain_id = deterministic_continuity_chain_id(
            server.key,
            server.app_session_id,
            server.monitoring_session_id,
            server.poll_generation,
            wall_at,
        )
        server.previous_sample = None
        server.player_observations.clear()
        server.monitoring_sessions.append({
            "session_id": server.monitoring_session_id,
            "app_session_id": server.app_session_id,
            "poll_generation": server.poll_generation,
            "continuity_chain_id": server.continuity_chain_id,
            "continuity_chain_ids": [server.continuity_chain_id],
            "provenance_version": CONTINUITY_PROVENANCE_VERSION,
            "started_at": wall_at,
            "ended_at": None,
            "reason": None,
        })
        server.monitoring_sessions[:] = server.monitoring_sessions[-MAX_MONITORING_SESSIONS:]
        server.dirty = True
        session_id = server.monitoring_session_id
        self._persist_server(server, force=True, now=wall_at)
        if monotonic_discontinuity:
            if not self._server_state_is_durable(server):
                return ""
            server.monitoring_session_durable = True
        if (
            not self.persistence_enabled
            or server.key in self._server_persistence_blocks
        ):
            server.monitoring_sessions[:] = [
                item for item in server.monitoring_sessions
                if item.get("session_id") != session_id
            ]
            server.monitoring_session_id = ""
            server.monitoring_session_durable = True
            server.continuity_chain_id = ""
            server.previous_sample = None
            server.player_observations.clear()
            return ""
        return session_id

    def ensure_monitoring_session(
        self,
        server_key: str,
        *,
        wall_at: float,
        monotonic_at: float,
        poll_generation: int,
    ) -> tuple[str, bool]:
        """Return a matching active session, creating one only when required."""

        if not self.persistence_enabled:
            return "", False
        if self.server_persistence_block(server_key) is not None:
            return "", False
        server = self._servers.get(str(server_key))
        generation = _nonnegative_int(poll_generation, 0)
        if (
            server is not None
            and server.monitoring_session_id
            and server.monitoring_session_durable
            and server.poll_generation == generation
        ):
            return server.monitoring_session_id, False
        return (
            self.begin_monitoring(
                server_key,
                wall_at=wall_at,
                monotonic_at=monotonic_at,
                poll_generation=generation,
            ),
            True,
        )

    def monitoring_session_pending_durability(self, server_key: str) -> bool:
        """A session was created but its start is not yet known durable."""

        server = self._servers.get(str(server_key))
        if (
            str(server_key) in self._intake_refused_sessions
            and self.persistence_enabled
            and str(server_key) not in self._server_persistence_blocks
        ):
            return True
        return bool(
            server is not None
            and server.monitoring_session_id
            and not server.monitoring_session_durable
            and self.persistence_enabled
            and server.key not in self._server_persistence_blocks
        )

    def active_monitoring_session_id(self, server_key: str) -> str:
        server = self._servers.get(str(server_key))
        if server is None or not server.monitoring_session_durable:
            return ""
        return server.monitoring_session_id

    def end_monitoring_if_current(
        self,
        server_key: str,
        *,
        marker: LifecycleMarker,
        wall_at: float,
        monotonic_at: float,
        expected_session_id: str,
        expected_poll_generation: int,
    ) -> RuntimeUpdate:
        """End only the exact session/generation that requested the lifecycle."""

        server = self._servers.get(str(server_key))
        if (
            server is None
            or not server.monitoring_session_id
            or not server.monitoring_session_durable
        ):
            return RuntimeUpdate(
                accepted=False,
                rejected_reason="no_active_monitoring_session",
            )
        if (
            server.monitoring_session_id != str(expected_session_id)
            or server.poll_generation
            != _nonnegative_int(expected_poll_generation, 0)
        ):
            return RuntimeUpdate(
                accepted=False,
                rejected_reason="stale_monitoring_lifecycle",
            )
        return self.end_monitoring(
            server_key,
            marker=marker,
            wall_at=wall_at,
            monotonic_at=monotonic_at,
        )

    def end_monitoring(
        self,
        server_key: str,
        *,
        marker: LifecycleMarker,
        wall_at: float,
        monotonic_at: float,
    ) -> RuntimeUpdate:
        server = self._servers.get(str(server_key))
        if (
            server is None
            or not server.monitoring_session_id
            or not server.monitoring_session_durable
        ):
            return RuntimeUpdate(accepted=False, rejected_reason="no_active_monitoring_session")
        sample = ObservationSample(
            wall_at=wall_at,
            monotonic_at=monotonic_at,
            app_session_id=server.app_session_id,
            monitoring_session_id=server.monitoring_session_id,
            poll_generation=server.poll_generation,
            server_key=server.key,
            info_status=InfoStatus.MISSING,
            player_status=FieldStatus.MISSING,
            queue_status=FieldStatus.MISSING,
            lifecycle=marker,
            continuity_chain_id=server.continuity_chain_id,
            provenance_version=CONTINUITY_PROVENANCE_VERSION,
        )
        update = self._ingest_sample(server, sample, persist_immediately=True)
        for session in reversed(server.monitoring_sessions):
            if session.get("session_id") == server.monitoring_session_id:
                session["ended_at"] = wall_at
                session["reason"] = marker.value
                break
        server.monitoring_session_id = ""
        server.monitoring_session_durable = True
        server.continuity_chain_id = ""
        server.previous_sample = None
        server.player_observations.clear()
        server.dirty = True
        persisted = self._persist_server(server, force=True, now=wall_at)
        return replace(update, persisted=update.persisted or persisted)

    def ingest_live_result(
        self,
        server_key: str,
        *,
        poll_generation: int,
        info: object,
        wall_at: float,
        monotonic_at: float,
    ) -> RuntimeUpdate:
        if not self.persistence_enabled:
            return RuntimeUpdate(accepted=False, rejected_reason="learning_disabled")
        if str(server_key) in self._server_persistence_blocks:
            return RuntimeUpdate(
                accepted=False, rejected_reason="server_persistence_blocked"
            )
        if str(server_key) in self._authority_intake_paused:
            # R8a: an unobserved poll is neither positive nor negative evidence.
            return RuntimeUpdate(accepted=False, rejected_reason="learning_intake_paused")
        server = self._servers.get(str(server_key))
        if (
            server is None
            or not server.monitoring_session_id
            or not server.monitoring_session_durable
        ):
            return RuntimeUpdate(accepted=False, rejected_reason="no_active_monitoring_session")
        if poll_generation != server.poll_generation:
            return RuntimeUpdate(accepted=False, rejected_reason="stale_poll_generation")
        sample = observation_from_live_result(
            info,
            wall_at=wall_at,
            monotonic_at=monotonic_at,
            app_session_id=server.app_session_id,
            monitoring_session_id=server.monitoring_session_id,
            poll_generation=poll_generation,
            server_key=server.key,
            continuity_chain_id=server.continuity_chain_id,
            provenance_version=CONTINUITY_PROVENANCE_VERSION,
        )
        return self._ingest_sample(server, sample)

    def ingest_sample(self, sample: ObservationSample) -> RuntimeUpdate:
        if not self.persistence_enabled:
            return RuntimeUpdate(accepted=False, rejected_reason="learning_disabled")
        if sample.server_key in self._server_persistence_blocks:
            return RuntimeUpdate(
                accepted=False, rejected_reason="server_persistence_blocked"
            )
        if sample.server_key in self._authority_intake_paused:
            return RuntimeUpdate(accepted=False, rejected_reason="learning_intake_paused")
        server = self._servers.get(sample.server_key)
        if (
            server is None
            or not server.monitoring_session_id
            or not server.monitoring_session_durable
        ):
            return RuntimeUpdate(accepted=False, rejected_reason="no_active_monitoring_session")
        if (
            sample.app_session_id != server.app_session_id
            or sample.monitoring_session_id != server.monitoring_session_id
            or sample.poll_generation != server.poll_generation
        ):
            return RuntimeUpdate(accepted=False, rejected_reason="stale_sample_continuity")
        if sample.continuity_chain_id is None:
            sample = replace(
                sample,
                continuity_chain_id=server.continuity_chain_id,
                provenance_version=CONTINUITY_PROVENANCE_VERSION,
            )
        return self._ingest_sample(server, sample)

    def tick(self, server_key: str, *, wall_at: float, monotonic_at: float) -> RuntimeUpdate:
        server = self._servers.get(str(server_key))
        if server is None:
            return RuntimeUpdate(accepted=False, rejected_reason="unknown_server")
        events = server.engine.tick(monotonic_at, wall_at)
        changed = bool(events)
        if events:
            events = self._route_finalized(server, events, now=wall_at)
        self._evaluate_expected_windows(server, now=wall_at)
        decision = self._evaluate(server, now=wall_at)
        persisted = self._persist_server(server, force=changed, now=wall_at)
        return RuntimeUpdate(
            accepted=True,
            finalized_events=events,
            decision=decision,
            compatibility=compatibility_summary(decision),
            state_changed=changed,
            persisted=persisted,
        )

    def decision(
        self,
        server_key: str,
        *,
        now: float,
        server_online_healthy: bool = True,
        restart_alert_enabled: bool = True,
        event: PhysicalRestartEvent | None = None,
        generic_duration_ok: bool = True,
    ) -> ConsumerDecision:
        server = self._server(server_key)
        return self._evaluate(
            server,
            now=now,
            server_online_healthy=server_online_healthy,
            restart_alert_enabled=restart_alert_enabled,
            event=event,
            generic_duration_ok=generic_duration_ok,
        )

    def compatibility(self, server_key: str, *, now: float) -> CompatibilitySummary:
        return compatibility_summary(self.decision(server_key, now=now))

    def presentation_period_candidate(
        self, server_key: str, *, period_seconds: int | None = None
    ) -> tuple[int, float] | None:
        """Read a scored exact-period candidate for the Companion display only."""

        server = self._servers.get(str(server_key))
        score = server.score if server is not None else None
        return presentation_period_candidate(score, period_seconds=period_seconds)

    def retained_restart_events(self, server_key: str) -> tuple[PhysicalRestartEvent, ...]:
        """Read-only: the retained finalized events of ``server_key``.

        For the restart-seed display layer only (outside learning).  Returns
        an immutable snapshot of the bounded ring; never creates a server or
        changes any state.  Empty while loading or for an unknown server.
        """

        server = self._servers.get(str(server_key))
        return tuple(server.events) if server is not None else ()

    def mark_fired(self, server_key: str, key: SuppressionKey, *, now: float) -> bool:
        server = self._server(server_key)
        if key in server.fired_keys:
            return False
        server.fired_keys.add(key)
        if len(server.fired_keys) > MAX_FIRED_KEYS:
            server.fired_keys = set(
                sorted(server.fired_keys, key=lambda item: item.serialize())[-MAX_FIRED_KEYS:]
            )
        server.dirty = True
        self._persist_server(server, force=True, now=now)
        return True

    def event_suppression_key(
        self,
        server_key: str,
        *,
        kind: AlertKeyKind,
        event_id: str,
    ) -> SuppressionKey:
        server = self._server(server_key)
        selected = server.score.selected_period_seconds if server.score is not None else None
        return SuppressionKey(
            kind=kind,
            server_key=server.key,
            event_id=event_id,
            candidate_period_seconds=selected,
            regime_generation=server.regime_generation,
        )

    def provisional_event_id(self, server_key: str) -> str | None:
        server = self._servers.get(str(server_key))
        episode = server.engine.active_episode if server is not None else None
        return str(episode.event_id) if episode is not None else None

    def recovery_alert_expected_window(
        self, server_key: str
    ) -> RecoveryAlertExpectedWindow:
        """Return transient alert-window policy for the active physical episode."""

        server = self._servers.get(str(server_key))
        episode = server.engine.active_episode if server is not None else None
        event_id = str(episode.event_id) if episode is not None else None
        restart_started_at = (
            float(episode.first_failure_wall)
            if episode is not None and episode.first_failure_wall is not None
            else None
        )
        resolution = self._authority_consumer_resolutions.get(str(server_key))
        if resolution is None:
            return classify_recovery_alert_expected_window(
                event_id=event_id,
                restart_started_at=restart_started_at,
                safe_prediction=False,
                candidate_period_seconds=None,
                predicted_occurrence_at=None,
            )

        from .companion_restart_phase2_authority_consumers import (
            AuthorityConsumerDecision,
            CutoverSource,
        )

        selected = resolution.selected_output
        safe = False
        period = None
        prediction = None
        if resolution.source is CutoverSource.SCHEMA4 and isinstance(
            selected, AuthorityConsumerDecision
        ):
            backend = self._authoritative_schema4_backend
            authority = (
                backend.authority_decision(str(server_key))
                if backend is not None
                else None
            )
            safe = bool(
                authority is not None
                and authority.state
                in {RegimeState.ESTABLISHED, RegimeState.NEW_REGIME_ESTABLISHED}
                and selected.countdown_visible
                and selected.countdown_safe
                and not selected.prediction_suspended
            )
            period = selected.cycle_period_seconds
            prediction = selected.next_expected_restart_at
        elif isinstance(selected, ConsumerDecision):
            safe = bool(
                selected.prediction_usable
                and selected.countdown_usable
                and selected.regime_status is RegimeStatus.STABLE
                and selected.model_status is ConsumerModelStatus.CONFIRMED_PERIOD
            )
            period = selected.selected_period_seconds
            prediction = selected.prediction_at

        return classify_recovery_alert_expected_window(
            event_id=event_id,
            restart_started_at=restart_started_at,
            safe_prediction=safe,
            candidate_period_seconds=period,
            predicted_occurrence_at=prediction,
        )

    def shutdown(self, *, wall_at: float, monotonic_at: float) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        backend = self._authoritative_schema4_backend
        note_shutdown = getattr(backend, "note_shutdown_started", None)
        if callable(note_shutdown):
            # R8a: shutdown waits give up after the shorter no-progress limit.
            note_shutdown()
        # R8: finish every queued and in-flight per-server rebuild, in order,
        # so mandatory finalized events are staged.  Queued window work is
        # skipped from now on; queued alert dispatches are never started.
        self._drain_authority_work_for_shutdown()
        # Background writes: apply every outstanding completion first so the
        # shutdown save point sees the true persistence status (a retryable
        # failure is retried below, an ambiguous one is not).
        self._drain_background_writes()
        for key in tuple(self._servers):
            server = self._servers[key]
            if server.monitoring_session_id:
                self.end_monitoring(
                    key,
                    marker=LifecycleMarker.SHUTDOWN,
                    wall_at=wall_at,
                    monotonic_at=monotonic_at,
                )
            self._persist_server(server, force=True, now=wall_at)
        self._drain_authority_work_for_shutdown()
        backend = self._authoritative_schema4_backend
        if backend is not None:
            self._drain_background_writes()
            flush_on_close = (
                self.persistence_status
                is not RuntimePersistenceStatus.DISABLED_WRITE_FAILED
            )
            try:
                result = backend.close(flush=flush_on_close)
            except Exception as exc:
                self._record_schema4_persistence_failure(exc)
                raise
            if result is not None:
                self._record_schema4_persistence_success(result, now=wall_at)

    def authoritative_schema4_snapshot(self) -> object | None:
        """Read-only backend diagnostics; never consumed by Stage 3A policy."""

        backend = self._authoritative_schema4_backend
        if not self.authoritative_schema4_runtime_enabled or backend is None:
            return None
        return backend.snapshot()

    def export_authoritative_schema4_snapshot(self) -> object:
        """Expose the backend's locked, validated export without lifecycle changes."""

        backend = self._authoritative_schema4_backend
        if not self.authoritative_schema4_runtime_enabled or backend is None:
            raise RuntimeError("authoritative schema-4 learning export is unavailable")
        if self.authority_work_pending_any:
            # R8: export what the synchronous path would have: every save
            # point so far rebuilt and installed.
            self.wait_for_authority_idle()
        return backend.export_snapshot()

    def export_authoritative_schema4_snapshot_async(
        self, callback: Callable[[object | None, BaseException | None], None]
    ) -> None:
        """Serialize and validate an export off the owner thread.

        ``callback(snapshot, error)`` runs on the owner thread (immediately
        with inline persistence).
        """

        backend = self._authoritative_schema4_backend
        if not self.authoritative_schema4_runtime_enabled or backend is None:
            raise RuntimeError("authoritative schema-4 learning export is unavailable")
        # R8: start the export only once every queued rebuild is installed.
        self._when_all_authority_current(
            lambda: backend.export_snapshot_async(callback)
        )

    def _when_all_authority_current(self, callback: Callable[[], object]) -> None:
        pending = sorted(
            key
            for key in set(self._authority_queues) | set(self._authority_inflight)
            if not self._authority_current(key)
        )
        if not pending:
            callback()
            return
        self._schedule_owner_op(
            pending[0], lambda: self._when_all_authority_current(callback)
        )

    def authority_consumer_shadow_snapshot(self, server_key: str) -> object | None:
        """Return an in-memory Stage 3B1 comparison; never a production input."""

        if not (
            self.schema4_authority_consumer_shadow_enabled
            or self.schema4_authority_production_cutover_enabled
        ):
            return None
        return self._authority_consumer_comparisons.get(str(server_key))

    def authority_consumer_resolution(self, server_key: str) -> object | None:
        """Expose the gated future resolver without changing ``decision()``."""

        return self._authority_consumer_resolutions.get(str(server_key))

    def authority_consumer_cutover_summary(
        self, server_key: str, *, now: float
    ) -> dict | None:
        """Return schema-4 presentation only when the explicit resolver selected it."""

        if not self.schema4_authority_production_cutover_enabled:
            return None
        from .companion_restart_phase2_authority_consumers import (
            AuthorityConsumerDecision,
            CutoverSource,
            authority_consumer_summary,
        )

        resolution = self._authority_consumer_resolutions.get(str(server_key))
        if resolution is None or resolution.source is not CutoverSource.SCHEMA4:
            return None
        if not isinstance(resolution.selected_output, AuthorityConsumerDecision):
            return None
        summary = authority_consumer_summary(resolution.selected_output, now=now)
        return {
            **summary,
            "cycle_period_seconds": resolution.selected_output.cycle_period_seconds,
        }

    def dispatch_authority_consumer_action(
        self,
        server_key: str,
        *,
        kind: str,
        now: float,
        action: Callable[[], bool],
        after_reservation: Callable[[], None] | None = None,
        after_dispatch: Callable[[], None] | None = None,
        on_result: Callable[[AuthorityConsumerActionResult], None] | None = None,
        still_wanted: Callable[[], bool] | None = None,
    ) -> AuthorityConsumerActionResult:
        """Reserve durably, then invoke one existing external action at most once.

        With inline persistence the reservation is durable before this
        returns and the action runs synchronously.  With background
        persistence this returns at once (``reservation_pending_durable_commit``)
        and the action runs on the owner thread only after the reservation's
        write has been committed; ``on_result`` receives the final result.
        A reservation whose write fails is never dispatched; it still
        suppresses the key (at-most-once).
        """

        from .companion_restart_phase2_authority_consumers import (
            AuthorityConsumerDecision,
            CutoverSource,
        )

        def finish(result: AuthorityConsumerActionResult) -> AuthorityConsumerActionResult:
            if on_result is not None:
                try:
                    on_result(result)
                except Exception:
                    logger.exception("Server Companion alert result callback failed")
            return result

        if not self.schema4_authority_production_cutover_enabled:
            return finish(AuthorityConsumerActionResult(
                False, False, "schema3", None, None, ("production_cutover_disabled",)
            ))
        server_key = str(server_key)
        stalled_backend = self._authoritative_schema4_backend
        if getattr(stalled_backend, "worker_stalled", None) is not None:
            # R8a: no reservation can be committed, so nothing is dispatched.
            return finish(AuthorityConsumerActionResult(
                False,
                False,
                "schema4",
                None,
                None,
                ("persistence_worker_stalled_action_not_dispatched", "at_most_once_delivery"),
            ))
        if not self._authority_current(server_key):
            if kind not in {"scheduled_warning", "generic_recovery"}:
                raise ValueError("unsupported authority consumer action kind")
            # R8: a rebuild of this server is pending, so its consumer
            # resolution and record are not yet those the synchronous path
            # would read here.  Dispatch in order once they are; the final
            # result (and any fallback decision) goes to ``on_result``.
            requested = self._servers.get(server_key)
            session_at_request = (
                requested.monitoring_session_id if requested is not None else ""
            )

            def not_dispatched(reason: str) -> None:
                finish(AuthorityConsumerActionResult(
                    False, False, "schema4", None, None, (reason, "at_most_once_delivery")
                ))

            def dispatch_when_current() -> None:
                if self._shutdown:
                    not_dispatched("shutdown_before_dispatch")
                    return
                current = self._servers.get(server_key)
                if (
                    current.monitoring_session_id if current is not None else ""
                ) != session_at_request:
                    # Stopped, switched away or restarted: never dispatch a
                    # request from an earlier monitoring session.
                    not_dispatched("monitoring_session_changed_before_dispatch")
                    return
                if still_wanted is not None:
                    try:
                        wanted = bool(still_wanted())
                    except Exception:
                        wanted = False
                    if not wanted:
                        not_dispatched("no_longer_wanted_before_reservation")
                        return
                self.dispatch_authority_consumer_action(
                    server_key,
                    kind=kind,
                    now=now,
                    action=action,
                    after_reservation=after_reservation,
                    after_dispatch=after_dispatch,
                    on_result=on_result,
                    still_wanted=still_wanted,
                )

            if self._authority_depth(server_key) >= MAX_AUTHORITY_QUEUE_OPS:
                # R8a: bounded; never reserved, so never dispatched.
                return finish(AuthorityConsumerActionResult(
                    False,
                    False,
                    "schema4",
                    None,
                    None,
                    ("learning_backlog_full_action_not_dispatched", "at_most_once_delivery"),
                ))
            self._schedule_owner_op(server_key, dispatch_when_current)
            return AuthorityConsumerActionResult(
                False,
                False,
                "schema4",
                None,
                None,
                ("authority_rebuild_pending", "at_most_once_delivery"),
            )
        resolution = self._authority_consumer_resolutions.get(str(server_key))
        if resolution is None or resolution.source is not CutoverSource.SCHEMA4:
            return finish(AuthorityConsumerActionResult(
                False,
                False,
                "schema3_safe_fallback",
                None,
                None,
                ("schema4_consumer_not_selected",),
            ))
        decision = resolution.selected_output
        if not isinstance(decision, AuthorityConsumerDecision):
            return finish(AuthorityConsumerActionResult(
                False, False, "schema3_safe_fallback", None, None, ("invalid_consumer_output",)
            ))
        if kind == "scheduled_warning":
            eligible = decision.scheduled_pre_restart_alert_eligible
            key = decision.scheduled_warning_suppression_key
        elif kind == "generic_recovery":
            eligible = decision.generic_recovery_alert_eligible
            key = decision.generic_recovery_suppression_key
        else:
            raise ValueError("unsupported authority consumer action kind")
        if not eligible or key is None:
            return finish(AuthorityConsumerActionResult(
                False,
                False,
                "schema4",
                None if key is None else key.serialize(),
                None,
                ("schema4_action_not_eligible",),
            ))
        backend = self._authoritative_schema4_backend
        if backend is None or not self.authoritative_schema4_runtime_enabled:
            return finish(AuthorityConsumerActionResult(
                False, False, "schema3_safe_fallback", None, None, ("schema4_backend_unavailable",)
            ))
        try:
            reservation = backend.stage_consumer_alert_reservation(
                decision=decision,
                key=key,
                created_at=now,
            )
        except Exception as exc:
            if self._isolate_server_write_rejection(exc, now=now):
                return finish(AuthorityConsumerActionResult(
                    False,
                    False,
                    "schema4",
                    key.serialize(),
                    None,
                    ("server_persistence_blocked", "at_most_once_delivery"),
                ))
            self._record_schema4_persistence_failure(exc)
            self._notify_persistence_listener()
            raise
        if not reservation.reserved:
            return finish(AuthorityConsumerActionResult(
                False,
                False,
                "schema4",
                key.serialize(),
                None,
                reservation.reason_codes,
            ))

        def dispatch_after_durable_reservation() -> AuthorityConsumerActionResult:
            wanted = True
            if still_wanted is not None:
                try:
                    wanted = bool(still_wanted())
                except Exception:
                    wanted = False
            if after_reservation is not None:
                after_reservation()
            succeeded = False
            if wanted:
                try:
                    succeeded = bool(action())
                    if after_dispatch is not None:
                        after_dispatch()
                except Exception:
                    succeeded = False
            backend.stage_consumer_alert_completion(
                decision=decision,
                reservation=reservation,
                completed_at=now,
                action_succeeded=succeeded,
            )
            return AuthorityConsumerActionResult(
                True,
                succeeded,
                "schema4",
                key.serialize(),
                None,
                (
                    "external_action_emitted_once"
                    if succeeded
                    else (
                        "external_action_failed_after_reservation"
                        if wanted
                        else "external_action_no_longer_wanted_after_reservation"
                    ),
                    "at_most_once_delivery",
                ),
            )

        ticket = backend.flush_async()
        if ticket.done:
            # Inline persistence: identical to the pre-R7 synchronous path.
            if ticket.error is not None:
                self._record_schema4_persistence_failure(ticket.error)
                self._notify_persistence_listener()
                raise ticket.error
            self._record_schema4_persistence_success(ticket.result, now=now)
            staged = dispatch_after_durable_reservation()
            try:
                completed = backend.flush()
            except Exception as exc:
                self._record_schema4_persistence_failure(exc)
                self._notify_persistence_listener()
                raise
            self._record_schema4_persistence_success(completed, now=now)
            return finish(replace(staged, persistence_generation=completed.generation))

        def reservation_durable(done) -> None:
            self._on_schema4_write_complete(done, now=now)
            if done.error is not None:
                finish(AuthorityConsumerActionResult(
                    True,
                    False,
                    "schema4",
                    key.serialize(),
                    None,
                    ("reservation_not_durable_action_not_dispatched", "at_most_once_delivery"),
                ))
                return
            if self._shutdown:
                # Shutting down: never start an external action now.  The
                # durable reservation keeps the key suppressed.
                finish(AuthorityConsumerActionResult(
                    True,
                    False,
                    "schema4",
                    key.serialize(),
                    done.result.generation if done.result is not None else None,
                    ("shutdown_before_dispatch", "at_most_once_delivery"),
                ))
                return
            try:
                result = dispatch_after_durable_reservation()
            except Exception as exc:
                if not self._isolate_server_write_rejection(exc, now=now):
                    self._record_schema4_persistence_failure(exc)
                    self._notify_persistence_listener()
                finish(AuthorityConsumerActionResult(
                    True,
                    False,
                    "schema4",
                    key.serialize(),
                    None,
                    ("completion_staging_failed", "at_most_once_delivery"),
                ))
                return
            try:
                backend.flush_async(
                    lambda completed: self._on_schema4_write_complete(completed, now=now)
                )
            except Exception as exc:
                self._record_schema4_persistence_failure(exc)
                self._notify_persistence_listener()
            finish(replace(
                result,
                persistence_generation=(
                    done.result.generation if done.result is not None else None
                ),
            ))

        # R8: the completion staging mutates this server's record, so it is
        # ordered behind any rebuild of the server queued meanwhile.
        ticket.add_callback(
            lambda done: self._schedule_owner_op(
                server_key, lambda: reservation_durable(done)
            )
        )
        return AuthorityConsumerActionResult(
            True,
            False,
            "schema4",
            key.serialize(),
            None,
            ("reservation_pending_durable_commit", "at_most_once_delivery"),
        )

    def _ingest_sample(
        self,
        server: _ServerRuntime,
        sample: ObservationSample,
        *,
        persist_immediately: bool = False,
    ) -> RuntimeUpdate:
        previous_sample = server.previous_sample
        if (
            previous_sample is not None
            and sample.lifecycle is LifecycleMarker.NORMAL
        ):
            edge = span_from_observations(
                previous_sample,
                sample,
                config=self.detection_config,
            )
            if continuity_span_terminates_chain(edge):
                prior_chain_id = server.continuity_chain_id
                server.continuity_chain_id = deterministic_continuity_chain_id(
                    server.key,
                    server.app_session_id,
                    server.monitoring_session_id,
                    server.poll_generation,
                    sample.wall_at,
                )
                sample = replace(
                    sample,
                    continuity_chain_id=server.continuity_chain_id,
                    provenance_version=CONTINUITY_PROVENANCE_VERSION,
                )
                for session in reversed(server.monitoring_sessions):
                    if session.get("session_id") != server.monitoring_session_id:
                        continue
                    chain_ids = [
                        str(item)
                        for item in session.get("continuity_chain_ids", ())
                        if isinstance(item, str) and item
                    ]
                    if prior_chain_id and prior_chain_id not in chain_ids:
                        chain_ids.append(prior_chain_id)
                    if server.continuity_chain_id not in chain_ids:
                        chain_ids.append(server.continuity_chain_id)
                    session["continuity_chain_ids"] = chain_ids
                    break
                server.dirty = True
        previous_state = server.engine.state
        previous_active_episode = server.engine.active_episode
        previous_episode = _active_episode_persistence_signature(
            server.engine.active_episode,
            config=self.detection_config,
        )
        events = server.engine.ingest(sample)
        active_episode = server.engine.active_episode
        query_visible_repopulation_event_id = None
        if (
            previous_active_episode is None
            and active_episode is not None
            and sample.info_status is InfoStatus.HEALTHY
            and sample.player_status is FieldStatus.PRESENT
            and sample.players is not None
            and sample.players > 0
            # Stage 8.6: a sustained-zero promotion on one returning player
            # or a queued player alerts only once the restart is confirmed
            # (finalized); the early first-repopulation alert keeps its
            # existing above-low-population scope.
            and sample.players
            > detection_module._low_limit(active_episode.baseline_players)
            and "standalone_query_visible_drain_promoted"
            in active_episode.reason_codes
            and active_episode.first_failure_mono is None
            and active_episode.confirmed_offline_mono is None
        ):
            query_visible_repopulation_event_id = active_episode.event_id
        self._record_player_observation(server, sample)
        self._extend_coverage(
            server,
            sample,
            previous_engine_state=previous_state,
            current_engine_state=server.engine.state,
        )
        state_changed = (
            server.engine.state is not previous_state
            or _active_episode_persistence_signature(
                server.engine.active_episode,
                config=self.detection_config,
            )
            != previous_episode
            or bool(events)
            or sample.lifecycle is not LifecycleMarker.NORMAL
        )
        server.previous_sample = sample if sample.lifecycle is LifecycleMarker.NORMAL else None
        if events:
            events = self._route_finalized(server, events, now=sample.wall_at)
        if state_changed:
            server.dirty = True
        self._evaluate_expected_windows(server, now=sample.wall_at)
        decision = self._evaluate(
            server,
            now=sample.wall_at,
            server_online_healthy=sample.info_status is InfoStatus.HEALTHY,
        )
        current_misses = tuple(
            (item.period_seconds, item.covered_miss_count) for item in decision_score(server).candidates
        )
        misses_changed = (
            current_misses != server.last_expected_miss_signature
            and any(count > 0 for _period, count in current_misses)
        )
        if misses_changed:
            server.last_expected_miss_signature = current_misses
            server.dirty = True
        persisted = self._persist_server(
            server,
            force=persist_immediately or state_changed or misses_changed,
            now=sample.wall_at,
        )
        return RuntimeUpdate(
            accepted=True,
            finalized_events=events,
            query_visible_repopulation_event_id=(
                query_visible_repopulation_event_id
            ),
            decision=decision,
            compatibility=compatibility_summary(decision),
            state_changed=state_changed or misses_changed,
            persisted=persisted,
        )

    def _extend_coverage(
        self,
        server: _ServerRuntime,
        sample: ObservationSample,
        *,
        previous_engine_state: EpisodeState,
        current_engine_state: EpisodeState,
    ) -> None:
        previous = server.previous_sample
        if previous is None or sample.lifecycle is not LifecycleMarker.NORMAL:
            return
        if (
            sample.app_session_id != previous.app_session_id
            or sample.monitoring_session_id != previous.monitoring_session_id
            or sample.poll_generation != previous.poll_generation
            or sample.server_key != previous.server_key
            or sample.wall_at <= previous.wall_at
        ):
            return
        elapsed = sample.wall_at - previous.wall_at
        previous_confirmed_offline = previous_engine_state is EpisodeState.OFFLINE
        threshold = (
            max(12.0, 4.0 * self.detection_config.offline_poll_interval)
            if previous_confirmed_offline
            else max(30.0, 3.0 * self.detection_config.online_poll_interval)
        )
        if elapsed > threshold:
            kind = CoverageKind.SLEEP_GAP
        elif previous.info_status is InfoStatus.HEALTHY and sample.info_status is InfoStatus.HEALTHY:
            if previous.player_status is FieldStatus.PRESENT and sample.player_status is FieldStatus.PRESENT:
                kind = CoverageKind.ONLINE_HEALTHY
            else:
                kind = CoverageKind.MISSING_PLAYERS
        elif previous.info_status in {InfoStatus.NEUTRAL, InfoStatus.ERROR, InfoStatus.MISSING} or sample.info_status in {
            InfoStatus.NEUTRAL,
            InfoStatus.ERROR,
            InfoStatus.MISSING,
        }:
            kind = CoverageKind.QUERY_HEALTH_GAP
        elif (
            previous_engine_state is EpisodeState.OFFLINE
            and current_engine_state is EpisodeState.OFFLINE
            and previous.info_status in {InfoStatus.TIMEOUT, InfoStatus.NETWORK_ERROR}
            and sample.info_status in {InfoStatus.TIMEOUT, InfoStatus.NETWORK_ERROR}
        ):
            kind = CoverageKind.OFFLINE_OBSERVED
        else:
            # A healthy/failure boundary is timestamped by two real polls. Leave
            # the short edge unfilled so CoverageTimeline applies its cadence
            # gap limit; labelling the whole edge unhealthy would make every
            # genuine observed outage destroy otherwise continuous coverage.
            return
        cadence = (
            self.detection_config.offline_poll_interval
            if previous_confirmed_offline
            else self.detection_config.online_poll_interval
        )
        segment = CoverageSegment(
            previous.wall_at,
            sample.wall_at,
            kind,
            cadence,
            server_key=server.key,
            app_session_id=sample.app_session_id,
            monitoring_session_id=sample.monitoring_session_id,
            poll_generation=sample.poll_generation,
            continuity_chain_id=sample.continuity_chain_id,
            provenance_version=sample.provenance_version,
        )
        if (
            server.coverage
            and server.coverage[-1].kind is segment.kind
            and server.coverage[-1].end_at == segment.start_at
            and server.coverage[-1].cadence == segment.cadence
            and server.coverage[-1].continuity_chain_id
            == segment.continuity_chain_id
        ):
            prior = server.coverage[-1]
            server.coverage[-1] = replace(prior, end_at=segment.end_at)
        else:
            server.coverage.append(segment)
        cutoff = sample.wall_at - COVERAGE_MAX_AGE_SECONDS
        server.coverage = [item for item in server.coverage if item.end_at >= cutoff][
            -MAX_COVERAGE_SEGMENTS:
        ]
        server.dirty = True

    def _route_finalized(
        self,
        server: _ServerRuntime,
        events: Iterable[PhysicalRestartEvent],
        *,
        now: float,
    ) -> tuple[PhysicalRestartEvent, ...]:
        accepted: list[PhysicalRestartEvent] = []
        for event in events:
            if event.fingerprint in server.routed_fingerprints:
                continue
            server.event_seq += 1
            event = replace(event, sequence=server.event_seq)
            server.routed_fingerprints.add(event.fingerprint)
            server.events.append(event)
            accepted.append(event)
            if (
                event.outcome in {EventOutcome.INCOMPLETE, EventOutcome.EXPIRED}
                or event.lifecycle_interruption is not None
            ):
                server.incomplete_episodes.append(_event_diagnostic(event))
                server.incomplete_episodes[:] = server.incomplete_episodes[-MAX_INCOMPLETE_EPISODES:]
        if len(server.routed_fingerprints) > MAX_ROUTED_FINGERPRINTS:
            retained = {event.fingerprint for event in server.events[-MAX_FINALIZED_EVENTS:]}
            server.routed_fingerprints = retained
        if len(server.events) > MAX_FINALIZED_EVENTS:
            self._fold_old_events(server, now=now)
        if accepted:
            server.dirty = True
        return tuple(accepted)

    def _fold_old_events(
        self,
        server: _ServerRuntime,
        *,
        now: float,
        target_limit: int = MAX_FINALIZED_EVENTS,
    ) -> None:
        trim = len(server.events) - max(0, int(target_limit))
        if trim <= 0:
            return
        # Fold one boundary pair at a time. Scoring only the removed prefix loses
        # the adjacent interval from its last event to the first retained event;
        # feeding the existing aggregate back into that score can also compound
        # already-folded evidence. A two-event, aggregate-free score captures the
        # one semantic relationship that disappears at each trim exactly once.
        for _index in range(trim):
            removed = server.events[0]
            boundary = server.events[1] if len(server.events) > 1 else None
            pair_events = (removed, boundary) if boundary is not None else (removed,)
            pair_score = self.scorer.score(
                pair_events,
                CoverageTimeline(tuple(server.coverage)),
                now=now,
                phase_recency_policy=PhaseRecencyPolicy.INACTIVITY_NEUTRAL,
            )
            candidates = []
            removed_at = _event_at(removed)
            for scored in pair_score.candidates:
                prior = server.aggregate.candidate(scored.period_seconds)
                has_hint = scored.hints.event_count > 0 and removed_at is not None
                # Each endpoint eventually becomes the removed endpoint. Retain
                # only this endpoint's share now so the boundary is not counted
                # again on the next trim.
                hint_share = (
                    scored.hints.weighted_alignment / scored.hints.event_count
                    if has_hint
                    else 0.0
                )
                candidates.append(
                    CandidateAggregate(
                        period_seconds=scored.period_seconds,
                        direct_count=prior.direct_count + scored.strict_direct_interval_count,
                        direct_weight=prior.direct_weight + scored.direct_support,
                        miss_count=prior.miss_count + scored.covered_miss_count,
                        miss_penalty=prior.miss_penalty + scored.covered_miss_penalty,
                        off_grid_count=prior.off_grid_count + scored.off_grid_event_count,
                        off_grid_penalty=prior.off_grid_penalty + scored.off_grid_penalty,
                        hint_count=prior.hint_count + int(has_hint),
                        hint_weight=prior.hint_weight + hint_share,
                        first_hint_at=_minimum_optional(
                            prior.first_hint_at, removed_at if has_hint else None
                        ),
                        last_hint_at=_maximum_optional(
                            prior.last_hint_at, removed_at if has_hint else None
                        ),
                        phase_vector_sin=prior.phase_vector_sin,
                        phase_vector_cos=prior.phase_vector_cos,
                        divisor_resolution_count=(
                            prior.divisor_resolution_count
                            + sum(
                                item.covered_window_count
                                for item in scored.divisor_resolution
                            )
                        ),
                    )
                )
            source_counts = dict(server.aggregate.source_quality_counts)
            source_counts[removed.outcome.value] = (
                source_counts.get(removed.outcome.value, 0) + 1
            )
            server.aggregate = LongTermAggregate(
                semantics_version=AGGREGATE_SEMANTICS_VERSION,
                candidates=tuple(candidates),
                source_quality_counts=tuple(sorted(source_counts.items())),
                first_observation_at=_minimum_optional(
                    server.aggregate.first_observation_at, removed_at
                ),
                last_observation_at=_maximum_optional(
                    server.aggregate.last_observation_at, removed_at
                ),
                anomaly_count=server.aggregate.anomaly_count
                + int(
                    removed.outcome
                    in {
                        EventOutcome.AMBIGUOUS_DRAIN,
                        EventOutcome.UNCERTAIN_A2S_INTERRUPTION,
                    }
                ),
                prior_regimes=server.aggregate.prior_regimes,
            )
            server.folded_through_event_seq = max(
                server.folded_through_event_seq, removed.sequence
            )
            server.events.pop(0)

    def _evaluate(
        self,
        server: _ServerRuntime,
        *,
        now: float,
        server_online_healthy: bool = True,
        restart_alert_enabled: bool = True,
        event: PhysicalRestartEvent | None = None,
        generic_duration_ok: bool = True,
    ) -> ConsumerDecision:
        previous = server.score
        score = self.scorer.score(
            server.events,
            CoverageTimeline(tuple(server.coverage)),
            now=now,
            phase_recency_policy=PhaseRecencyPolicy.INACTIVITY_NEUTRAL,
            previous=previous,
            incumbent_period_seconds=server.incumbent_period_seconds,
            aggregate=server.aggregate,
            expected_misses=server.expected_misses,
            regime_boundaries=(item.ended_at for item in server.prior_regimes),
        )
        if server.prior_regimes and not score.prior_regimes:
            score = replace(score, prior_regimes=server.prior_regimes)
        elif score.prior_regimes != server.prior_regimes:
            server.prior_regimes = score.prior_regimes
            server.dirty = True
        if score.selected_period_seconds != server.incumbent_period_seconds:
            if server.incumbent_period_seconds is not None:
                server.regime_generation = str(uuid.uuid4())
            server.incumbent_period_seconds = score.selected_period_seconds
            server.dirty = True
        server.score = score
        predicted = _next_prediction(score, now)
        context = (
            EventPolicyContext(event, server.regime_generation, generic_duration_ok)
            if event is not None
            else None
        )
        selected = None
        if score.selected_period_seconds is not None:
            selected = score.candidate(score.selected_period_seconds)
        decision = evaluate_consumers(
            ConsumerPolicyInput(
                score=score,
                server_key=server.key,
                regime_generation=server.regime_generation,
                now=now,
                independent_authentic_event_count=sum(
                    event_learning_eligible(item)
                    and item.authenticity >= 0.50
                    and item.outcome not in {
                        EventOutcome.AMBIGUOUS_DRAIN,
                        EventOutcome.UNCERTAIN_A2S_INTERRUPTION,
                        EventOutcome.INCOMPLETE,
                        EventOutcome.EXPIRED,
                        EventOutcome.SERVICE_INTERRUPTION,
                    }
                    for item in server.events
                ),
                predicted_restart_at=predicted,
                recent_covered_confirmation_count=(
                    selected.strict_direct_interval_count if selected is not None else 0
                ),
                server_online_healthy=server_online_healthy,
                restart_alert_enabled=restart_alert_enabled,
                fired_keys=frozenset(server.fired_keys),
                event_context=context,
                scorer_version=SCORING_SEMANTICS_VERSION,
                schema_version=PHASE2_SCHEMA_VERSION,
            )
        )
        server.decision = decision
        if (
            self.schema4_authority_consumer_shadow_enabled
            or self.schema4_authority_production_cutover_enabled
        ):
            # R8: the schema-4 consumer reads the backend authority, so it
            # must observe every earlier rebuild of this server.  Its inputs
            # are captured now (the logical evaluation point); it runs at
            # once when no rebuild is pending, else in order after them.
            self._schedule_owner_op(
                server.key,
                coalesce="authority_consumer_evaluation",
                callback=lambda: self._evaluate_authority_consumer_shadow(
                    server,
                    schema3_decision=decision,
                    score=score,
                    now=now,
                    server_online_healthy=server_online_healthy,
                    restart_alert_enabled=restart_alert_enabled,
                    event=event,
                ),
            )
        return decision

    def _evaluate_authority_consumer_shadow(
        self,
        server: _ServerRuntime,
        *,
        schema3_decision: ConsumerDecision,
        score: ScheduleScore | None,
        now: float,
        server_online_healthy: bool,
        restart_alert_enabled: bool,
        event: PhysicalRestartEvent | None,
    ) -> None:
        from .companion_restart_phase2_authority_consumers import (
            AuthorityConsumerPolicyInput,
            NormalPredictionEvidence,
            compare_authority_consumers,
            evaluate_authority_consumers,
            resolve_authority_consumer_cutover,
        )

        backend = self._authoritative_schema4_backend
        authority_decision = None
        valid = False
        if self.authoritative_schema4_runtime_enabled and backend is not None:
            valid = bool(backend.server_authority_valid(server.key))
            if valid:
                authority_decision = backend.authority_decision(server.key)
        if authority_decision is None:
            # No valid backend authority: no schema-4 consumer decision, so the
            # resolver selects the whole schema-3 decision (SCHEMA3_SAFE_FALLBACK).
            # No other authority source may substitute here.
            valid = False

        consumer = None
        if authority_decision is not None:
            fired_keys = (
                backend.consumer_fired_keys(server.key)
                if self.authoritative_schema4_runtime_enabled
                and backend is not None
                and valid
                else frozenset()
            )
            selected = None
            if score is not None and score.selected_period_seconds is not None:
                selected = score.candidate(score.selected_period_seconds)
            unresolved_required_divisor = bool(
                selected is not None
                and GATES[selected.period_seconds].require_divisors
                and (
                    not selected.divisor_resolution
                    or not all(
                        item.established_resolved
                        for item in selected.divisor_resolution
                    )
                )
            )
            normal_prediction_evidence = (
                NormalPredictionEvidence(
                    selected_period_seconds=score.selected_period_seconds,
                    incumbent_period_seconds=score.incumbent_period_seconds,
                    schedule_existence_confidence=(
                        score.schedule_existence_confidence
                    ),
                    fundamental_period_confidence=(
                        selected.fundamental_period_confidence
                    ),
                    phase_confidence=selected.phase_confidence,
                    candidate_established=selected.establishment_gates_passed,
                    strict_direct_relationship_count=(
                        selected.strict_direct_interval_count
                    ),
                    unresolved_competitor=bool(
                        score.unresolved_competitors
                    ),
                    unresolved_divisor_or_harmonic=(
                        unresolved_required_divisor
                    ),
                    regime_stable=(
                        score.regime_status is RegimeStatus.STABLE
                    ),
                    latest_aligned_phase_at=(
                        selected.recent_phase_observation_at
                    ),
                    raw_predicted_occurrence_at=_next_prediction(
                        score, now
                    ),
                    recent_strong_anomaly=bool(
                        selected.strong_covered_contradiction
                        or BlockReason.RECENT_STRONG_ANOMALY
                        in schema3_decision.prediction_reasons
                    ),
                )
                if score is not None and selected is not None
                else None
            )
            consumer = evaluate_authority_consumers(
                AuthorityConsumerPolicyInput(
                    authority_decision=authority_decision,
                    now=now,
                    server_online_healthy=server_online_healthy,
                    restart_alert_enabled=restart_alert_enabled,
                    physical_recovery_event_id=(event.event_id if event else None),
                    physical_recovery_eligible=schema3_decision.generic_recovery_eligible,
                    fired_keys=fired_keys,
                    normal_pattern_supported=(
                        schema3_decision.model_status is not ConsumerModelStatus.NO_PATTERN
                    ),
                    normal_pattern_confidence=(
                        schema3_decision.schedule_existence_confidence
                    ),
                    normal_prediction_evidence=normal_prediction_evidence,
                )
            )
            self._authority_consumer_shadow_decisions[server.key] = consumer
            if (
                self.schema4_authority_production_cutover_enabled
                and self.authoritative_schema4_runtime_enabled
                and backend is not None
                and valid
                and server_online_healthy
                and server.key not in self._server_persistence_blocks
            ):
                try:
                    backend.record_consumer_decision(consumer, created_at=now)
                except Exception as exc:
                    if not self._isolate_server_write_rejection(exc, now=now):
                        raise
            comparison = compare_authority_consumers(schema3_decision, consumer)
            self._authority_consumer_comparisons[server.key] = comparison
            if (
                comparison.significant_difference
                and comparison.comparison_id not in self._authority_consumer_logged_ids
            ):
                self._authority_consumer_logged_ids.add(comparison.comparison_id)
                logger.debug(
                    "restart authority consumer shadow server=%s comparison=%s "
                    "schema3=%s schema4=%s differences=%s",
                    server.key,
                    comparison.comparison_id,
                    comparison.schema3_presentation_key,
                    comparison.schema4_presentation_key,
                    ",".join(comparison.reason_code_differences),
                )
        self._authority_consumer_resolutions[server.key] = (
            resolve_authority_consumer_cutover(
                schema3_decision=schema3_decision,
                schema4_decision=consumer,
                production_cutover_enabled=(
                    self.schema4_authority_production_cutover_enabled
                ),
                authoritative_schema4_runtime_enabled=(
                    self.authoritative_schema4_runtime_enabled
                ),
                schema4_server_valid=valid,
            )
        )

    @staticmethod
    def _record_player_observation(
        server: _ServerRuntime, sample: ObservationSample
    ) -> None:
        if (
            sample.lifecycle is not LifecycleMarker.NORMAL
            or sample.info_status is not InfoStatus.HEALTHY
            or sample.player_status is not FieldStatus.PRESENT
            or sample.players is None
        ):
            return
        cutoff = sample.wall_at - PLAYER_OBSERVATION_RETENTION_SECONDS
        server.player_observations[:] = [
            item for item in server.player_observations if item[0] >= cutoff
        ]
        server.player_observations.append((sample.wall_at, sample.players))

    def _evaluate_expected_windows(self, server: _ServerRuntime, *, now: float) -> None:
        score = server.score
        if score is None or not server.coverage:
            return
        timeline = CoverageTimeline(tuple(server.coverage))
        existing = {(item.period_seconds, item.key) for item in server.expected_misses}
        coverage_start = min(item.start_at for item in server.coverage)
        added = False
        for candidate in score.candidates:
            if (
                candidate.fundamental_relationship_count < 2
                or candidate.phase_offset is None
                or candidate.phase_confidence <= 0
            ):
                continue
            period = candidate.period_seconds
            tolerance = candidate_phase_tolerance(period)
            start = max(coverage_start, now - 7 * 24 * 3600)
            multiplier = math.ceil((start - candidate.phase_offset) / period)
            expected = candidate.phase_offset + multiplier * period
            checked = 0
            while expected + tolerance <= now and checked < 64:
                checked += 1
                key = f"{period}:{int(round(expected))}"
                identity = (period, key)
                if identity not in existing:
                    window_start = max(0.0, expected - tolerance)
                    window_end = expected + tolerance
                    assessment = timeline.assess(window_start, window_end)
                    events_inside = [
                        item for item in server.events
                        if _event_at(item) is not None
                        and window_start <= _event_at(item) <= window_end
                    ]
                    blocked = any(
                        item.outcome in {
                            EventOutcome.AMBIGUOUS_DRAIN,
                            EventOutcome.INCOMPLETE,
                            EventOutcome.EXPIRED,
                        }
                        for item in events_inside
                    )
                    active_episode = server.engine.active_episode
                    if (
                        active_episode is not None
                        and _active_episode_earliest_wall(active_episode)
                        <= window_end
                    ):
                        # The episode is still open, so it extends to now and
                        # overlaps every closed window it started before or
                        # inside.  A restart there could not be observed.
                        blocked = True
                    if expected_window_unobservable(
                        server.events,
                        server.coverage,
                        window_start,
                        window_end,
                    ):
                        # Any finalized episode overlapping the window (any
                        # outcome or eligibility), or offline observation
                        # inside it, leaves the window neutral: no miss and
                        # no positive observation.
                        blocked = True
                    observed = any(
                        item.outcome not in {
                            EventOutcome.AMBIGUOUS_DRAIN,
                            EventOutcome.UNCERTAIN_A2S_INTERRUPTION,
                            EventOutcome.INCOMPLETE,
                            EventOutcome.EXPIRED,
                            EventOutcome.SERVICE_INTERRUPTION,
                        }
                        and item.authenticity >= 0.50
                        for item in events_inside
                    )
                    population_observable = (
                        _query_visible_population_transition_observable(
                            server,
                            candidate,
                            window_start=window_start,
                            window_end=window_end,
                        )
                    )
                    if (
                        assessment.fully_covered
                        and assessment.query_health_adequate
                        and not assessment.unresolved_episode
                        and not blocked
                        and not observed
                        and population_observable is not False
                    ):
                        server.expected_misses.append(
                            CoveredExpectedMiss(period, expected, key)
                        )
                        existing.add(identity)
                        added = True
                expected += period
        if added:
            ordered = sorted(
                server.expected_misses,
                key=lambda item: (item.expected_at, item.period_seconds, item.key),
            )
            if len(ordered) > 60:
                self._fold_expected_misses(server, ordered[:-60])
            server.expected_misses[:] = ordered[-60:]
            server.dirty = True

    def _fold_expected_misses(
        self, server: _ServerRuntime, misses: list[CoveredExpectedMiss]
    ) -> None:
        by_period: dict[int, list[CoveredExpectedMiss]] = {}
        for item in misses:
            by_period.setdefault(item.period_seconds, []).append(item)
        candidates = []
        for period in CANDIDATE_PERIODS:
            prior = server.aggregate.candidate(period)
            values = by_period.get(period, ())
            candidates.append(replace(
                prior,
                miss_count=prior.miss_count + len(values),
                miss_penalty=prior.miss_penalty + sum(item.weight for item in values),
            ))
        server.aggregate = replace(
            server.aggregate,
            candidates=tuple(candidates),
            last_observation_at=_maximum_optional(
                server.aggregate.last_observation_at,
                max((item.expected_at for item in misses), default=None),
            ),
        )

    def enable_background_persistence(
        self, *, post_to_owner: Callable[[Callable[[], object]], object]
    ) -> bool:
        """Move schema-4 writes off the caller (GTK) thread.

        ``post_to_owner`` schedules a callable on the owner thread
        (production: the main-loop idle scheduler); every completion, status
        change and alert dispatch then runs there.  Returns False when there
        is nothing to persist (schema 4 disabled or persistence unavailable).
        """

        backend = self._authoritative_schema4_backend
        if (
            backend is None
            or not self.authoritative_schema4_runtime_enabled
            or not self.persistence_enabled
            or self._shutdown
        ):
            return False
        backend.enable_background_writes(post_to_owner)
        self._post_to_owner = post_to_owner
        backend.set_worker_stall_listener(self._on_persistence_worker_stalled)
        return True

    def _on_persistence_worker_stalled(self, error: BaseException) -> None:
        """Owner thread (R8a): the worker stopped progressing; stop saving visibly."""

        before = (self.persistence_status, self.persistence_error)
        self._record_schema4_persistence_failure(error)
        if (self.persistence_status, self.persistence_error) != before:
            self._notify_persistence_listener()

    def persistence_worker_liveness(self) -> dict | None:
        """Diagnostics: the persistence worker's liveness assessment (R8a)."""

        backend = self._authoritative_schema4_backend
        probe = getattr(backend, "worker_liveness", None)
        if not callable(probe):
            return None
        return probe()

    def _drain_authority_work_for_shutdown(self) -> None:
        if not self.authority_work_pending_any:
            return
        try:
            self.wait_for_authority_idle()
        except Exception:
            logger.exception("Server Companion learning rebuild drain failed")

    def _drain_background_writes(self) -> None:
        backend = self._authoritative_schema4_backend
        if backend is None or not getattr(backend, "background_writes_enabled", False):
            return
        try:
            backend.wait_idle()
        except Exception:
            logger.exception("Server Companion persistence drain failed")

    @property
    def persistence_busy(self) -> bool:
        """True while a schema-4 write is queued or running."""

        backend = self._authoritative_schema4_backend
        return bool(
            (backend is not None and backend.write_in_progress)
            or self.authority_work_pending_any
        )

    def set_persistence_status_listener(
        self, listener: Callable[[], None] | None
    ) -> None:
        """Called on the owner thread after an asynchronous status change."""

        self._persistence_listener = listener

    def _notify_persistence_listener(self) -> None:
        listener = self._persistence_listener
        if listener is None:
            return
        try:
            listener()
        except Exception:
            logger.exception("Server Companion persistence status listener failed")

    def _on_schema4_write_complete(self, ticket, *, now: float) -> None:
        before = (self.persistence_status, self.persistence_error)
        if ticket.error is not None:
            self._record_schema4_persistence_failure(ticket.error)
            # Not durable: make sure the next save point stages them again.
            for key in tuple(self._schema4_staged_runtime_server_keys):
                item = self._servers.get(key)
                if item is not None:
                    item.dirty = True
        elif ticket.result is not None:
            self._record_schema4_persistence_success(ticket.result, now=now)
        if (self.persistence_status, self.persistence_error) != before:
            self._notify_persistence_listener()

    def _record_schema4_persistence_failure(self, exc: BaseException) -> None:
        from .companion_restart_phase2_schema4_runtime import (
            Schema4WriteFailure,
            Schema4WriteFailurePhase,
        )

        if (
            self.persistence_status
            is RuntimePersistenceStatus.DISABLED_WRITE_FAILED
        ):
            return
        retryable = bool(
            isinstance(exc, Schema4WriteFailure)
            and exc.phase is Schema4WriteFailurePhase.CONFIRMED_PRE_COMMIT
        )
        self.persistence_status = (
            RuntimePersistenceStatus.DEGRADED_RETRYABLE_WRITE_FAILED
            if retryable
            else RuntimePersistenceStatus.DISABLED_WRITE_FAILED
        )
        detail = exc.cause if isinstance(exc, Schema4WriteFailure) else exc
        self.persistence_error = f"{type(detail).__name__}: {detail}"

    def _record_schema4_persistence_success(self, result, *, now: float) -> None:
        backend = self._authoritative_schema4_backend
        if backend is None:
            return
        if backend.dirty or self.authority_work_pending_any:
            # R8: a queued or in-flight rebuild is a save point not yet
            # staged; its own later write completes the bookkeeping.
            return
        durable_runtime_keys = dict(self._schema4_staged_runtime_server_keys)
        self._schema4_staged_runtime_server_keys.clear()
        for key, staged in durable_runtime_keys.items():
            item = self._servers.get(key)
            if item is None or not item.dirty:
                continue
            # Only a server whose runtime state is still exactly what was
            # staged is now durable; a later change must still be staged.
            if canonical_json_bytes(_serialize_server(item)) == staged:
                item.dirty = False
                item.last_saved_at = now
        if (
            self.persistence_status
            is RuntimePersistenceStatus.DEGRADED_RETRYABLE_WRITE_FAILED
        ):
            self.persistence_status = RuntimePersistenceStatus.ENABLED
            self.persistence_error = None

    def _server_state_is_durable(self, server: _ServerRuntime) -> bool:
        """Return true only after the current staged server state is durable."""

        if self.persistence_status is not RuntimePersistenceStatus.ENABLED:
            return False
        backend = self._authoritative_schema4_backend
        return bool(
            not server.dirty
            and self._authority_current(server.key)
            and (backend is None or not backend.dirty)
        )

    def _persist_server(self, server: _ServerRuntime, *, force: bool, now: float) -> bool:
        if not self.persistence_enabled or not server.dirty:
            return False
        if server.key in self._server_persistence_blocks:
            # Known-rejected: never retry writing this server this session.
            return False
        backend = self._authoritative_schema4_backend
        # Schema 4 persists completed durable evidence, not a growing healthy
        # poll edge.  A later event, lifecycle close, expected-window result,
        # regime change, compaction, or shutdown captures the coalesced span.
        if backend is not None and not force:
            return False
        if not force and now - server.last_saved_at < PERSIST_HEARTBEAT_SECONDS:
            return False
        if backend is not None and self._background_rebuilds_enabled():
            return self._persist_server_background(server, force=force, now=now)
        if backend is not None:
            schema3_record = _serialize_server(server)
            try:
                changed = backend.update_server_from_schema3(
                    server.key,
                    schema3_record,
                    updated_at=now,
                    durable_reason=(
                        "schema4_chain_or_event_durable_update"
                        if force
                        else "schema4_coalesced_runtime_update"
                    ),
                )
            except Exception as exc:
                if not self._isolate_server_write_rejection(exc, now=now):
                    self._record_schema4_persistence_failure(exc)
                return False
            self._schema4_staged_runtime_server_keys[server.key] = (
                canonical_json_bytes(schema3_record)
            )
            try:
                ticket = backend.flush_async(
                    lambda done: self._on_schema4_write_complete(done, now=now)
                )
            except Exception as exc:
                self._record_schema4_persistence_failure(exc)
                self._notify_persistence_listener()
                return False
            if ticket.done:
                if ticket.error is not None:
                    return False
                server.dirty = False
                server.last_saved_at = now
                result = ticket.result
                return bool(changed and result is not None and result.wrote)
            # Background write: the backend holds the staged state and tracks
            # its durability; a failure re-marks this server dirty.
            server.dirty = False
            server.last_saved_at = now
            return bool(changed)
        servers = self.state.setdefault("servers", {})
        servers[server.key] = _serialize_server(server)
        self._compact_global_history(active_key=server.key, now=now)
        self.state["updated_at"] = max(int(now), int(self.state.get("created_at", 0) or 0))
        try:
            atomic_write_json(self.active_path, self.state)
        except Exception as exc:
            self.persistence_status = RuntimePersistenceStatus.DISABLED_WRITE_FAILED
            self.persistence_error = f"{type(exc).__name__}: {exc}"
            return False
        server.dirty = False
        server.last_saved_at = now
        return True

    # ------------------------------------------------------------------
    # R8: per-server learning rebuilds off the owner (GTK) thread
    # ------------------------------------------------------------------
    #
    # Synchronous reference: every save point rebuilt the server's schema-4
    # record before returning, so any later authority read (consumer
    # evaluation, alert dispatch, presentation) observed it.  In background
    # mode a save point instead appends a rebuild to the server's ordered
    # queue; owner-thread work that reads authority is appended behind it
    # and runs only after every earlier rebuild of that server has been
    # installed.  The sequence of record mutations per server is therefore
    # identical to the synchronous one, only later.  Inline mode never
    # queues and is unchanged.

    def _background_rebuilds_enabled(self) -> bool:
        backend = self._authoritative_schema4_backend
        return bool(
            backend is not None
            and self.authoritative_schema4_runtime_enabled
            and getattr(backend, "background_writes_enabled", False)
        )

    def _authority_current(self, server_key: str) -> bool:
        return (
            server_key not in self._authority_inflight
            and not self._authority_queues.get(server_key)
        )

    def authority_work_pending(self, server_key: str) -> bool:
        """True while a rebuild or ordered authority work for the server is queued."""

        return not self._authority_current(str(server_key))

    @property
    def authority_work_pending_any(self) -> bool:
        return bool(self._authority_inflight) or any(
            bool(queue) for queue in self._authority_queues.values()
        )

    def authority_queue_stats(self) -> dict:
        stats = dict(self._authority_stats)
        stats["pending_servers"] = sorted(
            key
            for key in set(self._authority_queues) | set(self._authority_inflight)
            if not self._authority_current(key)
        )
        stats["queued_ops"] = sum(len(item) for item in self._authority_queues.values())
        return stats

    def when_authority_current(
        self, server_key: str, callback: Callable[[], object]
    ) -> bool:
        """Run ``callback`` on the owner thread once the server's authority is current.

        Runs it immediately (returning True) when no rebuild or ordered
        work is pending for ``server_key``; otherwise queues it behind that
        work and returns False.  Queued window callbacks never run once the
        runtime is shutting down.  Raises ``AuthorityBacklogFull`` (R8a)
        instead of queueing past the hard bound; the callback never runs.
        """

        return self._schedule_owner_op(str(server_key), callback, external=True)

    def _schedule_owner_op(
        self,
        server_key: str,
        callback: Callable[[], object],
        *,
        external: bool = False,
        coalesce: str | None = None,
    ) -> bool:
        if self._authority_current(server_key):
            callback()
            return True
        queue = self._authority_queues.get(server_key)
        if (
            coalesce is not None
            and server_key in self._authority_intake_paused
            and queue
            and queue[-1].kind == "owner"
            and queue[-1].coalesce == coalesce
        ):
            # R8a: while intake is paused, consecutive evaluations collapse
            # into the newest one (it reads authority when it runs).
            queue[-1].run = callback
            self._authority_stats["coalesced_evaluations"] += 1
            return False
        if external and (
            server_key in self._authority_intake_paused
            or self._authority_depth(server_key) >= MAX_AUTHORITY_QUEUE_OPS
        ):
            # R8a: while intake is paused, window work is refused (the caller
            # drops it like a lost poll) rather than run against stale
            # authority; the remaining headroom is kept for mandatory work.
            self._authority_stats["external_refused"] += 1
            raise AuthorityBacklogFull(
                f"ordered learning work for {server_key} is at its bound"
            )
        self._enqueue_authority_op(
            server_key,
            _AuthorityOp(
                "owner",
                run=callback,
                external=external,
                enqueued_at=time.perf_counter(),
                coalesce=coalesce,
            ),
        )
        self._authority_stats["deferred_owner_ops"] += 1
        return False

    def _authority_depth(self, server_key: str) -> int:
        return len(self._authority_queues.get(server_key) or ()) + int(
            self._authority_detached_depth.get(server_key, 0)
        )

    def authority_intake_paused(self, server_key: str) -> bool:
        """R8a: True while this server's learning intake is paused for capacity."""

        return str(server_key) in self._authority_intake_paused

    def _enqueue_authority_op(self, server_key: str, op: _AuthorityOp) -> None:
        queue = self._authority_queues.setdefault(server_key, collections.deque())
        queue.append(op)
        depth = self._authority_depth(server_key)
        if depth > self._authority_stats["max_queue_depth"]:
            self._authority_stats["max_queue_depth"] = depth
        if (
            depth >= AUTHORITY_INTAKE_PAUSE_OPS
            and server_key not in self._authority_intake_paused
        ):
            # R8a: never wait on the owner thread; stop taking new polls and
            # sessions for this server until the backlog has drained.
            self._authority_intake_paused.add(server_key)
            self._authority_stats["intake_pauses"] += 1
            logger.warning(
                "Server Companion learning intake paused for %s: %d queued "
                "learning updates are waiting for the persistence worker",
                server_key,
                depth,
            )
        if depth > MAX_AUTHORITY_QUEUE_OPS:
            self._authority_stats["hard_bound_exceeded"] += 1
            logger.error(
                "Server Companion ordered learning work exceeded its bound for %s (%d)",
                server_key,
                depth,
            )

    def _maybe_resume_authority_intake(self, server_key: str) -> None:
        if (
            server_key in self._authority_intake_paused
            and self._authority_depth(server_key) <= AUTHORITY_INTAKE_RESUME_OPS
        ):
            self._authority_intake_paused.discard(server_key)
            logger.info("Server Companion learning intake resumed for %s", server_key)

    def _persist_server_background(
        self, server: _ServerRuntime, *, force: bool, now: float
    ) -> bool:
        backend = self._authoritative_schema4_backend
        assert backend is not None
        try:
            block = backend.server_write_block(server.key)
        except Exception as exc:
            self._record_schema4_persistence_failure(exc)
            self._notify_persistence_listener()
            return False
        if block is not None:
            # Quarantined/unavailable: refused synchronously, as before R8.
            self._block_server_persistence(
                server.key,
                reason_code=block[0],
                detail=f"schema-4 server {server.key!r} is unavailable or quarantined",
                validation_codes=block[1],
                now=now,
            )
            return False
        # Detached copy: the job owns it, and later in-place runtime
        # mutations (session dicts, diagnostics) can never reach the worker.
        schema3_record = copy.deepcopy(_serialize_server(server))
        op = _AuthorityOp(
            "rebuild",
            schema3_record=schema3_record,
            updated_at=float(now),
            durable_reason=(
                "schema4_chain_or_event_durable_update"
                if force
                else "schema4_coalesced_runtime_update"
            ),
            enqueued_at=time.perf_counter(),
        )
        # The backend now tracks this state's durability; a failure re-marks
        # the server dirty (as R7 background writes do).
        server.dirty = False
        server.last_saved_at = now
        if self._authority_current(server.key):
            self._start_authority_rebuild(server.key, op)
        else:
            self._enqueue_authority_op(server.key, op)
        return True

    def _start_authority_rebuild(self, server_key: str, op: _AuthorityOp) -> None:
        """Submit one queued rebuild; at most one per server is in flight."""

        backend = self._authoritative_schema4_backend
        if (
            backend is None
            or not self.persistence_enabled
            or server_key in self._server_persistence_blocks
        ):
            # Persistence stopped, or this server became known-rejected
            # after the save point was queued: as in the synchronous path,
            # a known-rejected server is never retried.
            return
        self._authority_inflight[server_key] = op
        self._authority_stats["background_rebuilds"] += 1
        try:
            backend.submit_server_rebuild(
                server_key,
                op.schema3_record,
                updated_at=op.updated_at,
                durable_reason=op.durable_reason,
                callback=lambda done: self._on_authority_rebuild_complete(
                    server_key, op, done
                ),
            )
        except Exception as exc:
            if self._authority_inflight.get(server_key) is op:
                del self._authority_inflight[server_key]
            self._handle_authority_rebuild_failure(server_key, exc, now=op.updated_at)

    def _handle_authority_rebuild_failure(
        self, server_key: str, exc: BaseException, *, now: float
    ) -> None:
        before = (self.persistence_status, self.persistence_error)
        if not self._isolate_server_write_rejection(exc, now=now):
            self._record_schema4_persistence_failure(exc)
        item = self._servers.get(server_key)
        if item is not None:
            # Not staged: exactly as a failed synchronous save point.
            item.dirty = True
        if (self.persistence_status, self.persistence_error) != before:
            self._notify_persistence_listener()

    def _on_authority_rebuild_complete(
        self, server_key: str, op: _AuthorityOp, done
    ) -> None:
        """Owner thread: the rebuilt record is installed (or failed)."""

        if self._authority_inflight.get(server_key) is op:
            del self._authority_inflight[server_key]
        try:
            latency = time.perf_counter() - op.enqueued_at
            if latency > self._authority_stats["max_rebuild_latency_seconds"]:
                self._authority_stats["max_rebuild_latency_seconds"] = latency
            if done.error is not None:
                self._handle_authority_rebuild_failure(
                    server_key, done.error, now=op.updated_at
                )
            elif server_key not in self._server_persistence_blocks:
                backend = self._authoritative_schema4_backend
                result = done.result
                self._schema4_staged_runtime_server_keys[server_key] = (
                    result.staged_schema3_bytes
                )
                try:
                    backend.flush_async(
                        lambda written: self._on_schema4_write_complete(
                            written, now=op.updated_at
                        )
                    )
                except Exception as exc:
                    self._record_schema4_persistence_failure(exc)
                    self._notify_persistence_listener()
        finally:
            self._drain_authority_queue(
                server_key, budget=AUTHORITY_DRAIN_SLICE_SECONDS
            )

    def _continue_authority_drain(self, server_key: str) -> bool:
        self._authority_continuations.discard(server_key)
        self._drain_authority_queue(server_key, budget=AUTHORITY_DRAIN_SLICE_SECONDS)
        return False

    def _drain_authority_queue(
        self, server_key: str, *, budget: float | None = None
    ) -> None:
        """Run queued work in order until a rebuild is in flight or none is left.

        With ``budget`` (seconds) and an owner-thread scheduler, the drain
        yields after the slice and continues in a later main-loop callback,
        so a backlog never becomes one long GTK callback.  The server stays
        not-current meanwhile, so new work still queues behind it in order.
        """

        if server_key in self._authority_draining:
            return
        self._authority_draining.add(server_key)
        started = time.perf_counter()
        progressed = False
        try:
            while server_key not in self._authority_inflight:
                queue = self._authority_queues.get(server_key)
                if not queue:
                    break
                if (
                    budget is not None
                    and progressed
                    and self._post_to_owner is not None
                    and not self._shutdown
                    and time.perf_counter() - started >= budget
                ):
                    if server_key not in self._authority_continuations:
                        self._authority_continuations.add(server_key)
                        self._authority_stats["drain_continuations"] += 1
                        try:
                            self._post_to_owner(
                                lambda: self._continue_authority_drain(server_key)
                            )
                        except Exception:
                            # No scheduler: finish the drain now instead.
                            self._authority_continuations.discard(server_key)
                            budget = None
                            continue
                    break
                op = queue.popleft()
                progressed = True
                if op.kind == "rebuild":
                    self._start_authority_rebuild(server_key, op)
                    continue
                # Work scheduled while this entry runs belongs to it, so it
                # must precede the remaining (logically later) entries.
                self._authority_queues[server_key] = collections.deque()
                detached_before = self._authority_detached_depth.get(server_key, 0)
                self._authority_detached_depth[server_key] = detached_before + len(queue)
                try:
                    if not (op.external and self._shutdown):
                        op.run()
                except Exception:
                    logger.exception("Server Companion ordered learning work failed")
                finally:
                    if detached_before:
                        self._authority_detached_depth[server_key] = detached_before
                    else:
                        self._authority_detached_depth.pop(server_key, None)
                    nested = self._authority_queues.get(server_key)
                    if nested is None:
                        nested = collections.deque()
                    nested.extend(queue)
                    self._authority_queues[server_key] = nested
                self._maybe_resume_authority_intake(server_key)
            if not self._authority_queues.get(server_key):
                self._authority_queues.pop(server_key, None)
            self._maybe_resume_authority_intake(server_key)
        finally:
            self._authority_draining.discard(server_key)
        if (
            self._authority_settled_listener is not None
            and server_key not in self._authority_draining
            and self._authority_current(server_key)
        ):
            try:
                self._authority_settled_listener(server_key)
            except Exception:
                logger.exception("Server Companion authority-settled listener failed")

    def set_authority_settled_listener(
        self, listener: Callable[[str], None] | None
    ) -> None:
        """Called on the owner thread when a server's ordered work has all run."""

        self._authority_settled_listener = listener

    def _wait_for_authority_work(
        self, done: Callable[[], bool], timeout: float | None = None
    ) -> bool:
        """Owner thread: pump completions until ``done()`` (shutdown/tests only)."""

        backend = self._authoritative_schema4_backend
        deadline = None if timeout is None else time.monotonic() + timeout
        while not done():
            if backend is None:
                return False
            inflight = tuple(self._authority_inflight)
            if not inflight:
                # Nothing in flight but work queued: drain it now.
                for key in tuple(self._authority_queues):
                    self._drain_authority_queue(key)
                if not self._authority_inflight:
                    if done():
                        return True
                    if not any(self._authority_queues.values()):
                        return done()
                continue
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return False
            backend.wait_idle(
                0.05 if remaining is None else min(0.05, max(0.0, remaining))
            )
            if (
                getattr(backend, "_worker", None) is not None
                and not backend._worker.alive
                and self._authority_inflight
                and not backend.rebuild_in_progress
            ):
                # A dead worker never reports: fail the in-flight rebuilds.
                for key, op in tuple(self._authority_inflight.items()):
                    del self._authority_inflight[key]
                    self._handle_authority_rebuild_failure(
                        key,
                        RuntimeError("persistence worker is not running"),
                        now=op.updated_at,
                    )
                    self._drain_authority_queue(key)
        return True

    def wait_for_authority_idle(self, timeout: float | None = None) -> bool:
        """Owner thread: block until no rebuild or ordered work is pending."""

        return self._wait_for_authority_work(
            lambda: not self.authority_work_pending_any, timeout
        )

    def _compact_global_history(self, *, active_key: str, now: float) -> None:
        """Bound total state while retaining compact knowledge for old identities."""

        ranked = sorted(
            self._servers.values(),
            key=lambda item: (_server_activity_at(item), item.key),
            reverse=True,
        )
        full_keys = {active_key}
        for item in ranked:
            if len(full_keys) >= MAX_FULL_DETAIL_SERVERS:
                break
            full_keys.add(item.key)
        remaining = [item for item in ranked if item.key not in full_keys]
        compact_keys = {
            item.key
            for item in remaining[: max(0, MAX_COMPACT_DETAIL_SERVERS - len(full_keys))]
        }
        serialized = self.state.setdefault("servers", {})
        for item in ranked:
            if item.key in full_keys:
                continue
            compact = item.key in compact_keys
            event_limit = COMPACT_EVENT_LIMIT if compact else COLD_EVENT_LIMIT
            coverage_limit = 24 if compact else 4
            session_limit = 24 if compact else 4
            miss_limit = 12 if compact else 0
            incomplete_limit = 10 if compact else 3
            fired_limit = 50 if compact else 10
            changed = False
            if len(item.events) > event_limit:
                self._fold_old_events(item, now=now, target_limit=event_limit)
                changed = True
            without_samples = [
                event if not event.samples else replace(event, samples=())
                for event in item.events
            ]
            if without_samples != item.events:
                item.events = without_samples
                changed = True
            if len(item.coverage) > coverage_limit:
                item.coverage = item.coverage[-coverage_limit:]
                changed = True
            if len(item.monitoring_sessions) > session_limit:
                item.monitoring_sessions = item.monitoring_sessions[-session_limit:]
                changed = True
            if len(item.expected_misses) > miss_limit:
                fold_count = len(item.expected_misses) - miss_limit
                self._fold_expected_misses(item, item.expected_misses[:fold_count])
                item.expected_misses = item.expected_misses[fold_count:]
                changed = True
            if len(item.incomplete_episodes) > incomplete_limit:
                item.incomplete_episodes = item.incomplete_episodes[-incomplete_limit:]
                changed = True
            if len(item.fired_keys) > fired_limit:
                item.fired_keys = set(
                    sorted(item.fired_keys, key=lambda value: value.serialize())[-fired_limit:]
                )
                changed = True
            retained_fingerprints = {event.fingerprint for event in item.events}
            if item.routed_fingerprints != retained_fingerprints:
                item.routed_fingerprints = retained_fingerprints
                changed = True
            if changed:
                item.dirty = True
                serialized[item.key] = _serialize_server(item)

    def _server(self, key: str) -> _ServerRuntime:
        key = str(key or "").strip()
        if not key:
            raise ValueError("server key must be non-empty")
        if key not in self._servers:
            self._servers[key] = _new_server_runtime(key, self.detection_config)
        return self._servers[key]

    def _load_servers(self, now: float) -> None:
        raw_servers = self.state.get("servers")
        if not isinstance(raw_servers, dict):
            self.state["servers"] = {}
            return
        clean: dict[str, dict] = {}
        for raw_key, raw_record in raw_servers.items():
            key = str(raw_key or "").strip()
            if not key:
                continue
            try:
                server = _deserialize_server(key, raw_record, self.detection_config)
                future_cutoff = now + PERSISTED_FUTURE_SKEW_SECONDS
                retained_events = [
                    item
                    for item in server.events
                    if _persisted_event_not_in_future(item, future_cutoff)
                ]
                retained_coverage = [
                    item for item in server.coverage if item.end_at <= future_cutoff
                ]
                retained_misses = [
                    item
                    for item in server.expected_misses
                    if item.expected_at <= future_cutoff
                ]
                if (
                    len(retained_events) != len(server.events)
                    or len(retained_coverage) != len(server.coverage)
                    or len(retained_misses) != len(server.expected_misses)
                ):
                    server.events = retained_events
                    server.coverage = retained_coverage
                    server.expected_misses = retained_misses
                    server.routed_fingerprints = {
                        item.fingerprint for item in retained_events
                    }
                    server.dirty = True
                server.score = self.scorer.score(
                    server.events,
                    CoverageTimeline(tuple(server.coverage)),
                    now=now,
                    phase_recency_policy=PhaseRecencyPolicy.INACTIVITY_NEUTRAL,
                    incumbent_period_seconds=server.incumbent_period_seconds,
                    aggregate=server.aggregate,
                    expected_misses=server.expected_misses,
                    regime_boundaries=(
                        item.ended_at for item in server.prior_regimes
                    ),
                )
                if server.prior_regimes and not server.score.prior_regimes:
                    server.score = replace(
                        server.score, prior_regimes=server.prior_regimes
                    )
                self._servers[key] = server
                clean[key] = _serialize_server(server)
            except Exception:
                # One malformed identity fails closed without discarding other
                # servers or exposing any persisted confidence as established.
                fallback = _new_server_runtime(key, self.detection_config)
                fallback.dirty = True
                self._servers[key] = fallback
                clean[key] = _serialize_server(fallback)
        self.state["servers"] = clean


def observation_from_live_result(
    info: object,
    *,
    wall_at: float,
    monotonic_at: float,
    app_session_id: str,
    monitoring_session_id: str,
    poll_generation: int,
    server_key: str,
    continuity_chain_id: str | None = None,
    provenance_version: int = 0,
) -> ObservationSample:
    payload = info if isinstance(info, dict) else {}
    disposition = live_result_disposition(payload)
    healthy = disposition is LiveResultDisposition.HEALTHY
    if disposition is LiveResultDisposition.HEALTHY:
        info_status = InfoStatus.HEALTHY
    elif disposition is LiveResultDisposition.NEUTRAL:
        info_status = InfoStatus.NEUTRAL
    elif disposition is LiveResultDisposition.QUALIFYING_FAILURE:
        classification = _live_result_classification(payload)
        info_status = (
            InfoStatus.TIMEOUT
            if classification in {"timeout", "explicit-offline"}
            else InfoStatus.NETWORK_ERROR
        )
    else:
        info_status = InfoStatus.ERROR

    player_status, players = _field_from_payload(payload, "players", healthy=healthy)
    queue_status, queue = _field_from_payload(payload, "queue", healthy=healthy)
    max_players = _optional_count(payload.get("max_players")) if healthy else None
    latency = None
    if healthy:
        latency_ms = _finite_number(payload.get("ping_ms"))
        if latency_ms is not None and latency_ms >= 0:
            latency = latency_ms / 1000.0
    return ObservationSample(
        wall_at=wall_at,
        monotonic_at=monotonic_at,
        app_session_id=app_session_id,
        monitoring_session_id=monitoring_session_id,
        poll_generation=poll_generation,
        server_key=server_key,
        info_status=info_status,
        info_latency=latency,
        player_status=player_status,
        players=players,
        max_players=max_players,
        queue_status=queue_status,
        queue=queue,
        continuity_chain_id=continuity_chain_id,
        provenance_version=provenance_version,
    )


def live_result_disposition(info: object) -> LiveResultDisposition:
    payload = info if isinstance(info, dict) else {}
    if payload.get("ok") is True:
        return LiveResultDisposition.HEALTHY
    if payload.get("neutral") is True or payload.get("outcome") == "alive-but-info-unavailable":
        return LiveResultDisposition.NEUTRAL
    classification = _live_result_classification(payload)
    if classification == "alive-but-info-unavailable":
        return LiveResultDisposition.NEUTRAL
    if classification in {"timeout", "socket-error", "explicit-offline"}:
        return LiveResultDisposition.QUALIFYING_FAILURE
    return LiveResultDisposition.PROTOCOL_FAILURE


def _live_result_classification(payload: dict) -> str:
    structured = str(payload.get("a2s_classification") or "").strip().lower()
    if not structured:
        diagnostics = payload.get("_a2s_diag")
        if isinstance(diagnostics, dict):
            structured = str(diagnostics.get("classification") or "").strip().lower()
    if structured:
        return structured
    error = payload.get("err") or payload.get("error")
    return result_classification(error)


def _new_server_runtime(key: str, config: DetectionConfig) -> _ServerRuntime:
    return _ServerRuntime(
        key=key,
        engine=PhysicalEpisodeEngine(config),
        events=[],
        coverage=[],
        fired_keys=set(),
        routed_fingerprints=set(),
        incumbent_period_seconds=None,
        regime_generation=str(uuid.uuid4()),
        aggregate=LongTermAggregate(),
    )


def _serialize_server(server: _ServerRuntime) -> dict:
    active = server.engine.active_episode
    retained_events = server.events[-MAX_FINALIZED_EVENTS:]
    return {
        **server.extra_fields,
        "runtime_state_version": RUNTIME_STATE_VERSION,
        "scoring_semantics_version": SCORING_SEMANTICS_VERSION,
        "aggregate_semantics_version": AGGREGATE_SEMANTICS_VERSION,
        "events": [
            _serialize_event(item, include_samples=index >= max(0, len(retained_events) - 12))
            for index, item in enumerate(retained_events)
        ],
        "event_seq": server.event_seq,
        "folded_through_event_seq": server.folded_through_event_seq,
        "coverage_segments": [_serialize_coverage(item) for item in server.coverage[-MAX_COVERAGE_SEGMENTS:]],
        "monitoring_sessions": list(server.monitoring_sessions[-MAX_MONITORING_SESSIONS:]),
        "expected_window_misses": [
            {
                "period_seconds": item.period_seconds,
                "expected_at": item.expected_at,
                "key": item.key,
                "weight": item.weight,
            }
            for item in server.expected_misses[-60:]
        ],
        "fired_keys": sorted(item.serialize() for item in server.fired_keys)[-MAX_FIRED_KEYS:],
        "routed_fingerprints": sorted(server.routed_fingerprints)[-MAX_ROUTED_FINGERPRINTS:],
        "incumbent_period_seconds": server.incumbent_period_seconds,
        "regime_generation": server.regime_generation,
        "aggregate": _serialize_aggregate(server.aggregate),
        "prior_regimes": [asdict(item) for item in server.prior_regimes],
        "active_episode": (
            _serialize_active_episode(active, state=server.engine.state)
            if active is not None
            else None
        ),
        "incomplete_episodes": list(server.incomplete_episodes[-MAX_INCOMPLETE_EPISODES:]),
        "candidate_diagnostics": _serialize_score(server.score),
        "consumer_adapter_version": CONSUMER_ADAPTER_VERSION,
    }


def _serialize_active_episode(
    episode: object,
    *,
    state: EpisodeState,
) -> dict:
    """Serialize the last meaningful episode boundary for crash-safe recovery."""

    return {
        "snapshot_version": ACTIVE_EPISODE_SNAPSHOT_VERSION,
        "state": state.value,
        "sequence": episode.sequence,
        "server_key": episode.server_key,
        "app_session_id": episode.app_session_id,
        "monitoring_session_id": episode.monitoring_session_id,
        "poll_generation": episode.poll_generation,
        "started_wall": episode.started_wall,
        "started_mono": episode.started_mono,
        "fingerprint": episode.fingerprint,
        "event_id": episode.event_id,
        "continuity_chain_id": episode.continuity_chain_id,
        "provenance_version": episode.provenance_version,
        "baseline_players": episode.baseline_players,
        "baseline_wall": episode.baseline_wall,
        "baseline_mono": episode.baseline_mono,
        "last_positive_wall": episode.last_positive_wall,
        "last_positive_mono": episode.last_positive_mono,
        "drain_wall": episode.drain_wall,
        "drain_mono": episode.drain_mono,
        "low_start_wall": episode.low_start_wall,
        "low_start_mono": episode.low_start_mono,
        "zero_reached": episode.zero_reached,
        "minimum_players": episode.minimum_players,
        "drop_fraction": episode.drop_fraction,
        "abrupt_drain": episode.abrupt_drain,
        "drain_inherited": episode.drain_inherited,
        "low_samples": list(episode.low_samples),
        "low_sample_count": episode.low_sample_count,
        "first_failure_wall": episode.first_failure_wall,
        "first_failure_mono": episode.first_failure_mono,
        "last_failure_mono": episode.last_failure_mono,
        "failure_count": episode.failure_count,
        "failure_statuses": [item.value for item in episode.failure_statuses],
        "confirmed_offline_wall": episode.confirmed_offline_wall,
        "confirmed_offline_mono": episode.confirmed_offline_mono,
        "info_return_wall": episode.info_return_wall,
        "info_return_mono": episode.info_return_mono,
        "first_queue_wall": episode.first_queue_wall,
        "first_queue_mono": episode.first_queue_mono,
        "first_player_wall": episode.first_player_wall,
        "first_player_mono": episode.first_player_mono,
        "recovery_positive_times": list(episode.recovery_positive_times),
        "recovery_positive_count": episode.recovery_positive_count,
        "stable_recovery_wall": episode.stable_recovery_wall,
        "stable_recovery_mono": episode.stable_recovery_mono,
        "recovery_bounced": episode.recovery_bounced,
        "healthy_samples": episode.healthy_samples,
        "failed_samples": episode.failed_samples,
        "missing_player_samples": episode.missing_player_samples,
        "coverage_complete": episode.coverage_complete,
        "lifecycle_interruption": (
            episode.lifecycle_interruption.value
            if episode.lifecycle_interruption is not None
            else None
        ),
        "sources": sorted(item.value for item in episode.sources),
        "samples": [_serialize_sample(item) for item in episode.samples],
        "reason_codes": sorted(episode.reason_codes),
        "recovery_snapshot_unchanged": episode.recovery_snapshot_unchanged,
    }


def _deserialize_active_episode(
    server_key: str,
    raw: dict,
    config: DetectionConfig,
) -> PhysicalEpisodeEngine | None:
    """Restore versioned semantic episode state; legacy summaries stay incomplete."""

    if raw.get("snapshot_version") != ACTIVE_EPISODE_SNAPSHOT_VERSION:
        return None
    try:
        if _required_string(raw.get("server_key")) != server_key:
            raise ValueError("active episode server key mismatch")
        episode = detection_module._Episode(
            sequence=_nonnegative_int(raw.get("sequence"), 0),
            server_key=server_key,
            app_session_id=_required_string(raw.get("app_session_id")),
            monitoring_session_id=_required_string(
                raw.get("monitoring_session_id")
            ),
            poll_generation=_nonnegative_int(raw.get("poll_generation"), 0),
            started_wall=_safe_nonnegative_float(raw.get("started_wall"), 0.0),
            started_mono=_safe_nonnegative_float(raw.get("started_mono"), 0.0),
            fingerprint=_required_string(raw.get("fingerprint")),
            event_id=_required_string(raw.get("event_id")),
            continuity_chain_id=_optional_string(
                raw.get("continuity_chain_id")
            ),
            provenance_version=_nonnegative_int(
                raw.get("provenance_version"), 0
            ),
            baseline_players=_optional_count(raw.get("baseline_players")),
            baseline_wall=_optional_nonnegative_float(raw.get("baseline_wall")),
            baseline_mono=_optional_nonnegative_float(raw.get("baseline_mono")),
            last_positive_wall=_optional_nonnegative_float(
                raw.get("last_positive_wall")
            ),
            last_positive_mono=_optional_nonnegative_float(
                raw.get("last_positive_mono")
            ),
            drain_wall=_optional_nonnegative_float(raw.get("drain_wall")),
            drain_mono=_optional_nonnegative_float(raw.get("drain_mono")),
            low_start_wall=_optional_nonnegative_float(
                raw.get("low_start_wall")
            ),
            low_start_mono=_optional_nonnegative_float(
                raw.get("low_start_mono")
            ),
            zero_reached=bool(raw.get("zero_reached", False)),
            minimum_players=_optional_count(raw.get("minimum_players")),
            drop_fraction=_optional_unit_float(raw.get("drop_fraction")),
            abrupt_drain=bool(raw.get("abrupt_drain", False)),
            drain_inherited=bool(raw.get("drain_inherited", False)),
            low_samples=_finite_nonnegative_float_list(raw.get("low_samples"), 16),
            low_sample_count=_nonnegative_int(raw.get("low_sample_count"), 0),
            first_failure_wall=_optional_nonnegative_float(
                raw.get("first_failure_wall")
            ),
            first_failure_mono=_optional_nonnegative_float(
                raw.get("first_failure_mono")
            ),
            last_failure_mono=_optional_nonnegative_float(
                raw.get("last_failure_mono")
            ),
            failure_count=_nonnegative_int(raw.get("failure_count"), 0),
            failure_statuses=[
                InfoStatus(item)
                for item in raw.get("failure_statuses", ())
                if isinstance(item, str)
            ][-16:],
            confirmed_offline_wall=_optional_nonnegative_float(
                raw.get("confirmed_offline_wall")
            ),
            confirmed_offline_mono=_optional_nonnegative_float(
                raw.get("confirmed_offline_mono")
            ),
            info_return_wall=_optional_nonnegative_float(
                raw.get("info_return_wall")
            ),
            info_return_mono=_optional_nonnegative_float(
                raw.get("info_return_mono")
            ),
            first_queue_wall=_optional_nonnegative_float(
                raw.get("first_queue_wall")
            ),
            first_queue_mono=_optional_nonnegative_float(
                raw.get("first_queue_mono")
            ),
            first_player_wall=_optional_nonnegative_float(
                raw.get("first_player_wall")
            ),
            first_player_mono=_optional_nonnegative_float(
                raw.get("first_player_mono")
            ),
            recovery_positive_times=_finite_nonnegative_float_list(
                raw.get("recovery_positive_times"), 8
            ),
            recovery_positive_count=_nonnegative_int(
                raw.get("recovery_positive_count"), 0
            ),
            stable_recovery_wall=_optional_nonnegative_float(
                raw.get("stable_recovery_wall")
            ),
            stable_recovery_mono=_optional_nonnegative_float(
                raw.get("stable_recovery_mono")
            ),
            recovery_bounced=bool(raw.get("recovery_bounced", False)),
            healthy_samples=_nonnegative_int(raw.get("healthy_samples"), 0),
            failed_samples=_nonnegative_int(raw.get("failed_samples"), 0),
            missing_player_samples=_nonnegative_int(
                raw.get("missing_player_samples"), 0
            ),
            coverage_complete=bool(raw.get("coverage_complete", False)),
            lifecycle_interruption=(
                LifecycleMarker(raw.get("lifecycle_interruption"))
                if raw.get("lifecycle_interruption") is not None
                else None
            ),
            sources={
                SignalSource(item)
                for item in raw.get("sources", ())
                if isinstance(item, str)
            },
            samples=[
                sample
                for item in raw.get("samples", ())
                for sample in (_deserialize_sample(item),)
                if sample.server_key == server_key
            ],
            reason_codes={
                str(item)
                for item in raw.get("reason_codes", ())
                if isinstance(item, str) and item
            },
            recovery_snapshot_unchanged=bool(
                raw.get("recovery_snapshot_unchanged", False)
            ),
        )
        state = EpisodeState(raw.get("state"))
        if (
            state is EpisodeState.IDLE
            or episode.sequence < 1
            or (
                state is EpisodeState.OFFLINE
                and episode.confirmed_offline_mono is None
            )
        ):
            raise ValueError("active episode semantic state is inconsistent")
        engine = PhysicalEpisodeEngine(config)
        engine._episode = episode
        engine._sequence = episode.sequence
        engine.state = state
        return engine
    except (TypeError, ValueError):
        return None


def _deserialize_server(key: str, raw: object, config: DetectionConfig) -> _ServerRuntime:
    if not isinstance(raw, dict):
        raise ValueError("server record must be a mapping")
    events = []
    sanitized_events = False
    for item in raw.get("events") if isinstance(raw.get("events"), list) else []:
        try:
            event = _deserialize_event(item)
            if event.server_key != key:
                sanitized_events = True
                continue
            events.append(event)
        except Exception:
            sanitized_events = True
            continue
    events = sorted(events, key=lambda item: (item.canonical_phase_at or item.episode_started_at, item.sequence))
    unique_events = []
    seen_ids: set[str] = set()
    seen_fingerprints: set[str] = set()
    seen_sequences: set[int] = set()
    for event in events:
        if event.event_id in seen_ids or event.fingerprint in seen_fingerprints:
            sanitized_events = True
            continue
        if event.sequence in seen_sequences:
            raise ValueError("conflicting persisted event sequence")
        seen_ids.add(event.event_id)
        seen_fingerprints.add(event.fingerprint)
        seen_sequences.add(event.sequence)
        unique_events.append(event)
    events = unique_events
    coverage = []
    for item in raw.get("coverage_segments") if isinstance(raw.get("coverage_segments"), list) else []:
        try:
            coverage.append(_deserialize_coverage(item))
        except Exception:
            continue
    fired = set()
    for item in raw.get("fired_keys") if isinstance(raw.get("fired_keys"), list) else []:
        try:
            fired.add(_deserialize_suppression_key(item))
        except Exception:
            continue
    fingerprints = {
        str(item) for item in (raw.get("routed_fingerprints") or [])
        if isinstance(item, str) and item
    }
    fingerprints.update(item.fingerprint for item in events)
    incumbent = raw.get("incumbent_period_seconds")
    if type(incumbent) is not int or incumbent not in CANDIDATE_PERIODS:
        incumbent = None
    generation = str(raw.get("regime_generation") or "").strip()
    if not generation:
        generation = str(uuid.uuid4())
    incomplete = raw.get("incomplete_episodes")
    if not isinstance(incomplete, list):
        incomplete = []
    known = {
        "runtime_state_version", "scoring_semantics_version", "aggregate_semantics_version",
        "events", "event_seq", "folded_through_event_seq", "coverage_segments",
        "expected_window_misses", "monitoring_sessions",
        "fired_keys", "routed_fingerprints", "incumbent_period_seconds",
        "regime_generation", "aggregate", "active_episode", "incomplete_episodes",
        "candidate_diagnostics", "consumer_adapter_version", "prior_regimes",
    }
    misses = []
    for item in raw.get("expected_window_misses") if isinstance(raw.get("expected_window_misses"), list) else []:
        if not isinstance(item, dict):
            continue
        try:
            misses.append(CoveredExpectedMiss(
                period_seconds=item.get("period_seconds"),
                expected_at=item.get("expected_at"),
                key=item.get("key"),
                weight=item.get("weight", 1.0),
            ))
        except Exception:
            continue
    sessions = []
    for item in raw.get("monitoring_sessions") if isinstance(raw.get("monitoring_sessions"), list) else []:
        if not isinstance(item, dict):
            continue
        session_id = str(item.get("session_id") or "").strip()
        app_id = str(item.get("app_session_id") or "").strip()
        if not session_id or not app_id:
            continue
        sessions.append({
            "session_id": session_id,
            "app_session_id": app_id,
            "poll_generation": _nonnegative_int(item.get("poll_generation"), 0),
            "continuity_chain_id": _optional_string(
                item.get("continuity_chain_id")
            ),
            "continuity_chain_ids": [
                value
                for value in item.get("continuity_chain_ids", ())
                if isinstance(value, str) and value
            ] if isinstance(item.get("continuity_chain_ids"), list) else [],
            "provenance_version": _nonnegative_int(
                item.get("provenance_version"), 0
            ),
            "started_at": _safe_nonnegative_float(item.get("started_at"), 0.0),
            "ended_at": _optional_nonnegative_float(item.get("ended_at")),
            "reason": str(item.get("reason") or "") or None,
        })
    server = _ServerRuntime(
        key=key,
        engine=PhysicalEpisodeEngine(config),
        events=events[-MAX_FINALIZED_EVENTS:],
        coverage=sorted(coverage, key=lambda item: (item.start_at, item.end_at))[-MAX_COVERAGE_SEGMENTS:],
        fired_keys=fired,
        routed_fingerprints=fingerprints,
        incumbent_period_seconds=incumbent,
        regime_generation=generation,
        aggregate=_deserialize_aggregate(raw.get("aggregate")),
        event_seq=max(
            _nonnegative_int(raw.get("event_seq"), 0),
            max((item.sequence for item in events), default=0),
        ),
        folded_through_event_seq=_nonnegative_int(
            raw.get("folded_through_event_seq"), 0
        ),
        incomplete_episodes=[item for item in incomplete if isinstance(item, dict)][-MAX_INCOMPLETE_EPISODES:],
        extra_fields={name: value for name, value in raw.items() if name not in known},
        prior_regimes=_deserialize_prior_regimes(raw.get("prior_regimes")),
        expected_misses=misses[-60:],
        monitoring_sessions=sessions[-MAX_MONITORING_SESSIONS:],
    )
    server.dirty = server.dirty or sanitized_events
    server.folded_through_event_seq = min(
        server.folded_through_event_seq, server.event_seq
    )
    unfolded_events = [
        item
        for item in server.events
        if item.sequence > server.folded_through_event_seq
    ]
    if len(unfolded_events) != len(server.events):
        server.events = unfolded_events
        server.routed_fingerprints = {
            item.fingerprint for item in unfolded_events
        }
        server.dirty = True
    last_observed = max(
        (item.end_at for item in server.coverage),
        default=max((item.get("started_at", 0.0) for item in server.monitoring_sessions), default=0.0),
    )
    for session in server.monitoring_sessions:
        if session.get("ended_at") is None:
            session["ended_at"] = max(float(session.get("started_at", 0.0)), last_observed)
            session["reason"] = LifecycleMarker.APP_RESTART.value
            server.dirty = True
    active = raw.get("active_episode")
    restored_engine = (
        _deserialize_active_episode(key, active, config)
        if isinstance(active, dict)
        else None
    )
    if restored_engine is not None:
        server.engine = restored_engine
    elif isinstance(active, dict):
        server.incomplete_episodes.append({
            "event_id": str(active.get("event_id") or ""),
            "fingerprint": str(active.get("fingerprint") or ""),
            "started_at": _safe_nonnegative_float(active.get("started_at"), 0.0),
            "outcome": EventOutcome.INCOMPLETE.value,
            "reason": "app_restart_boundary",
        })
        server.incomplete_episodes[:] = server.incomplete_episodes[-MAX_INCOMPLETE_EPISODES:]
        server.dirty = True
    return server


def _serialize_event(event: PhysicalRestartEvent, *, include_samples: bool = True) -> dict:
    diagnostic_samples = list(event.samples)
    if len(diagnostic_samples) > 48:
        diagnostic_samples = [diagnostic_samples[0], *diagnostic_samples[-47:]]
    return {
        "event_id": event.event_id,
        "sequence": event.sequence,
        "fingerprint": event.fingerprint,
        "server_key": event.server_key,
        "episode_started_at": event.episode_started_at,
        "finalized_at": event.finalized_at,
        "canonical_phase_at": event.canonical_phase_at,
        "phase_uncertainty": event.phase_uncertainty,
        "sources": sorted(item.value for item in event.sources),
        "outcome": event.outcome.value,
        "authenticity": event.authenticity,
        "schedule_weight_suggestion": event.schedule_weight_suggestion,
        "drain": asdict(event.drain),
        "outage": {
            **asdict(event.outage),
            "failure_statuses": [item.value for item in event.outage.failure_statuses],
        },
        "recovery": asdict(event.recovery),
        "query_health": asdict(event.query_health),
        "coverage_complete": event.coverage_complete,
        "lifecycle_interruption": event.lifecycle_interruption.value if event.lifecycle_interruption else None,
        "samples": (
            [_serialize_sample(item) for item in diagnostic_samples]
            if include_samples
            else []
        ),
        "reason_codes": list(event.reason_codes),
        "app_session_id": event.app_session_id,
        "monitoring_session_id": event.monitoring_session_id,
        "poll_generation": event.poll_generation,
        "continuity_chain_id": event.continuity_chain_id,
        "provenance_version": event.provenance_version,
    }


def _deserialize_event(raw: object) -> PhysicalRestartEvent:
    if not isinstance(raw, dict):
        raise ValueError("event must be a mapping")
    drain = raw.get("drain") if isinstance(raw.get("drain"), dict) else {}
    outage = raw.get("outage") if isinstance(raw.get("outage"), dict) else {}
    recovery = raw.get("recovery") if isinstance(raw.get("recovery"), dict) else {}
    health = raw.get("query_health") if isinstance(raw.get("query_health"), dict) else {}
    samples = []
    for item in raw.get("samples") if isinstance(raw.get("samples"), list) else []:
        try:
            samples.append(_deserialize_sample(item))
        except Exception:
            continue
    lifecycle = raw.get("lifecycle_interruption")
    return PhysicalRestartEvent(
        event_id=_required_string(raw.get("event_id")),
        sequence=max(1, _nonnegative_int(raw.get("sequence"), 1)),
        fingerprint=_required_string(raw.get("fingerprint")),
        server_key=_required_string(raw.get("server_key")),
        episode_started_at=_safe_nonnegative_float(raw.get("episode_started_at"), 0.0),
        finalized_at=_safe_nonnegative_float(raw.get("finalized_at"), 0.0),
        canonical_phase_at=_optional_nonnegative_float(raw.get("canonical_phase_at")),
        phase_uncertainty=_safe_nonnegative_float(raw.get("phase_uncertainty"), 0.0),
        sources=frozenset(SignalSource(item) for item in raw.get("sources", []) if item in {value.value for value in SignalSource}),
        outcome=EventOutcome(raw.get("outcome")),
        authenticity=_bounded_float(raw.get("authenticity"), 0.0, 1.0),
        schedule_weight_suggestion=_bounded_float(raw.get("schedule_weight_suggestion"), 0.0, 1.0),
        drain=DrainSummary(
            baseline_players=_optional_count(drain.get("baseline_players")),
            last_positive_at=_optional_nonnegative_float(drain.get("last_positive_at")),
            drain_at=_optional_nonnegative_float(drain.get("drain_at")),
            low_started_at=_optional_nonnegative_float(drain.get("low_started_at")),
            zero_reached=_strict_bool(drain.get("zero_reached"), False),
            minimum_players=_optional_count(drain.get("minimum_players")),
            drop_fraction=_optional_bounded_float(drain.get("drop_fraction"), 0.0, 1.0),
            low_sample_count=_nonnegative_int(drain.get("low_sample_count"), 0),
            low_duration=_safe_nonnegative_float(drain.get("low_duration"), 0.0),
            abrupt=_strict_bool(drain.get("abrupt"), False),
            baseline_at=_optional_nonnegative_float(drain.get("baseline_at")),
            decline_duration=_safe_nonnegative_float(drain.get("decline_duration"), 0.0),
            inherited=_strict_bool(drain.get("inherited"), False),
        ),
        outage=OutageSummary(
            first_failure_at=_optional_nonnegative_float(outage.get("first_failure_at")),
            confirmed_offline_at=_optional_nonnegative_float(outage.get("confirmed_offline_at")),
            failure_count=_nonnegative_int(outage.get("failure_count"), 0),
            failure_statuses=tuple(
                InfoStatus(item) for item in outage.get("failure_statuses", [])
                if item in {value.value for value in InfoStatus}
            ),
            info_return_at=_optional_nonnegative_float(outage.get("info_return_at")),
        ),
        recovery=RecoverySummary(
            first_queue_at=_optional_nonnegative_float(recovery.get("first_queue_at")),
            first_player_at=_optional_nonnegative_float(recovery.get("first_player_at")),
            stable_recovery_at=_optional_nonnegative_float(recovery.get("stable_recovery_at")),
            positive_sample_count=_nonnegative_int(recovery.get("positive_sample_count"), 0),
            bounced_to_zero=_strict_bool(recovery.get("bounced_to_zero"), False),
        ),
        query_health=QueryHealthSummary(
            healthy_samples=_nonnegative_int(health.get("healthy_samples"), 0),
            failed_samples=_nonnegative_int(health.get("failed_samples"), 0),
            missing_player_samples=_nonnegative_int(health.get("missing_player_samples"), 0),
            continuous=_strict_bool(health.get("continuous"), False),
        ),
        coverage_complete=_strict_bool(raw.get("coverage_complete"), False),
        lifecycle_interruption=LifecycleMarker(lifecycle) if lifecycle in {item.value for item in LifecycleMarker} else None,
        samples=tuple(samples),
        reason_codes=tuple(str(item) for item in raw.get("reason_codes", []) if isinstance(item, str)),
        app_session_id=_optional_string(raw.get("app_session_id")),
        monitoring_session_id=_optional_string(raw.get("monitoring_session_id")),
        poll_generation=_optional_nonnegative_int(raw.get("poll_generation")),
        continuity_chain_id=_optional_string(raw.get("continuity_chain_id")),
        provenance_version=_nonnegative_int(raw.get("provenance_version"), 0),
    )


def _serialize_sample(sample: ObservationSample) -> dict:
    return {
        "wall_at": sample.wall_at,
        "monotonic_at": sample.monotonic_at,
        "app_session_id": sample.app_session_id,
        "monitoring_session_id": sample.monitoring_session_id,
        "poll_generation": sample.poll_generation,
        "server_key": sample.server_key,
        "info_status": sample.info_status.value,
        "info_latency": sample.info_latency,
        "player_status": sample.player_status.value,
        "players": sample.players,
        "max_players": sample.max_players,
        "queue_status": sample.queue_status.value,
        "queue": sample.queue,
        "lifecycle": sample.lifecycle.value,
        "continuity_chain_id": sample.continuity_chain_id,
        "provenance_version": sample.provenance_version,
    }


def _deserialize_sample(raw: object) -> ObservationSample:
    if not isinstance(raw, dict):
        raise ValueError("sample must be a mapping")
    return ObservationSample(
        wall_at=_safe_nonnegative_float(raw.get("wall_at"), 0.0),
        monotonic_at=_safe_nonnegative_float(raw.get("monotonic_at"), 0.0),
        app_session_id=_required_string(raw.get("app_session_id")),
        monitoring_session_id=_required_string(raw.get("monitoring_session_id")),
        poll_generation=_nonnegative_int(raw.get("poll_generation"), 0),
        server_key=_required_string(raw.get("server_key")),
        info_status=InfoStatus(raw.get("info_status")),
        info_latency=_optional_nonnegative_float(raw.get("info_latency")),
        player_status=FieldStatus(raw.get("player_status")),
        players=_optional_count(raw.get("players")),
        max_players=_optional_count(raw.get("max_players")),
        queue_status=FieldStatus(raw.get("queue_status")),
        queue=_optional_count(raw.get("queue")),
        lifecycle=LifecycleMarker(raw.get("lifecycle", LifecycleMarker.NORMAL.value)),
        continuity_chain_id=_optional_string(raw.get("continuity_chain_id")),
        provenance_version=_nonnegative_int(raw.get("provenance_version"), 0),
    )


def _serialize_coverage(segment: CoverageSegment) -> dict:
    return {
        "start_at": segment.start_at,
        "end_at": segment.end_at,
        "kind": segment.kind.value,
        "cadence": segment.cadence,
        "server_key": segment.server_key,
        "app_session_id": segment.app_session_id,
        "monitoring_session_id": segment.monitoring_session_id,
        "poll_generation": segment.poll_generation,
        "continuity_chain_id": segment.continuity_chain_id,
        "provenance_version": segment.provenance_version,
    }


def _deserialize_coverage(raw: object) -> CoverageSegment:
    if not isinstance(raw, dict):
        raise ValueError("coverage must be a mapping")
    return CoverageSegment(
        start_at=_safe_nonnegative_float(raw.get("start_at"), 0.0),
        end_at=_safe_nonnegative_float(raw.get("end_at"), 0.0),
        kind=CoverageKind(raw.get("kind")),
        cadence=max(0.001, _safe_nonnegative_float(raw.get("cadence"), 10.0)),
        server_key=_optional_string(raw.get("server_key")),
        app_session_id=_optional_string(raw.get("app_session_id")),
        monitoring_session_id=_optional_string(raw.get("monitoring_session_id")),
        poll_generation=_optional_nonnegative_int(raw.get("poll_generation")),
        continuity_chain_id=_optional_string(raw.get("continuity_chain_id")),
        provenance_version=_nonnegative_int(raw.get("provenance_version"), 0),
    )


def _serialize_aggregate(aggregate: LongTermAggregate) -> dict:
    return {
        "semantics_version": aggregate.semantics_version,
        "candidates": [asdict(item) for item in aggregate.candidates],
        "source_quality_counts": [list(item) for item in aggregate.source_quality_counts],
        "first_observation_at": aggregate.first_observation_at,
        "last_observation_at": aggregate.last_observation_at,
        "anomaly_count": aggregate.anomaly_count,
        "prior_regimes": [asdict(item) for item in aggregate.prior_regimes],
    }


def _deserialize_aggregate(raw: object) -> LongTermAggregate:
    if not isinstance(raw, dict) or raw.get("semantics_version") != AGGREGATE_SEMANTICS_VERSION:
        return LongTermAggregate()
    candidates = []
    lookup = {
        item.get("period_seconds"): item for item in raw.get("candidates", [])
        if isinstance(item, dict)
    }
    for period in CANDIDATE_PERIODS:
        item = lookup.get(period, {})
        candidates.append(CandidateAggregate(
            period_seconds=period,
            direct_count=_nonnegative_int(item.get("direct_count"), 0),
            direct_weight=_safe_nonnegative_float(item.get("direct_weight"), 0.0),
            miss_count=_nonnegative_int(item.get("miss_count"), 0),
            miss_penalty=_safe_nonnegative_float(item.get("miss_penalty"), 0.0),
            off_grid_count=_nonnegative_int(item.get("off_grid_count"), 0),
            off_grid_penalty=_safe_nonnegative_float(item.get("off_grid_penalty"), 0.0),
            hint_count=_nonnegative_int(item.get("hint_count"), 0),
            hint_weight=_safe_nonnegative_float(item.get("hint_weight"), 0.0),
            first_hint_at=_optional_nonnegative_float(item.get("first_hint_at")),
            last_hint_at=_optional_nonnegative_float(item.get("last_hint_at")),
            phase_vector_sin=_safe_finite_float(item.get("phase_vector_sin"), 0.0),
            phase_vector_cos=_safe_finite_float(item.get("phase_vector_cos"), 0.0),
            divisor_resolution_count=_nonnegative_int(item.get("divisor_resolution_count"), 0),
        ))
    source_counts = []
    for item in raw.get("source_quality_counts", []):
        if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str):
            source_counts.append((item[0], _nonnegative_int(item[1], 0)))
    return LongTermAggregate(
        semantics_version=AGGREGATE_SEMANTICS_VERSION,
        candidates=tuple(candidates),
        source_quality_counts=tuple(source_counts),
        first_observation_at=_optional_nonnegative_float(raw.get("first_observation_at")),
        last_observation_at=_optional_nonnegative_float(raw.get("last_observation_at")),
        anomaly_count=_nonnegative_int(raw.get("anomaly_count"), 0),
    )


def _deserialize_prior_regimes(raw: object) -> tuple[RegimeSummary, ...]:
    values = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        period = item.get("period_seconds")
        if type(period) is not int or period not in CANDIDATE_PERIODS:
            continue
        values.append(RegimeSummary(
            period_seconds=period,
            ended_at=_safe_nonnegative_float(item.get("ended_at"), 0.0),
            final_confidence=_bounded_float(item.get("final_confidence"), 0.0, 1.0),
            direct_interval_count=_nonnegative_int(item.get("direct_interval_count"), 0),
            reason=str(item.get("reason") or "historical_regime"),
        ))
    return tuple(values[-12:])


def _serialize_score(score: ScheduleScore | None) -> dict:
    if score is None:
        return {}
    return {
        "schedule_existence_confidence": score.schedule_existence_confidence,
        "selected_period_seconds": score.selected_period_seconds,
        "incumbent_period_seconds": score.incumbent_period_seconds,
        "pattern_status": score.pattern_status.value,
        "regime_status": score.regime_status.value,
        "prediction_usable": score.prediction_usable,
        "unresolved_competitors": list(score.unresolved_competitors),
        "recent_event_count": score.recent_event_count,
        "candidates": [
            {
                "period_seconds": item.period_seconds,
                "direct_support": item.direct_support,
                "strict_direct_interval_count": item.strict_direct_interval_count,
                "compatible_multiple_support": item.compatible_multiple_support,
                "compatible_multiple_interval_count": item.compatible_multiple_interval_count,
                "skip_over_interval_count": item.skip_over_interval_count,
                "fundamental_relationship_count": item.fundamental_relationship_count,
                "covered_miss_count": item.covered_miss_count,
                "covered_miss_penalty": item.covered_miss_penalty,
                "off_grid_penalty": item.off_grid_penalty,
                "fundamental_period_confidence": item.fundamental_period_confidence,
                "phase_confidence": item.phase_confidence,
                "establishment_gates_passed": item.establishment_gates_passed,
            }
            for item in score.candidates
        ],
    }


def _deserialize_suppression_key(value: object) -> SuppressionKey:
    if not isinstance(value, str):
        raise ValueError("suppression key must be a string")
    parts = value.split("|")
    if len(parts) != 6:
        raise ValueError("invalid suppression key")
    period = int(parts[3]) or None
    prediction = int(parts[5])
    return SuppressionKey(
        kind=AlertKeyKind(parts[0]),
        server_key=parts[1],
        event_id=None if parts[2] == "-" else parts[2],
        candidate_period_seconds=period,
        regime_generation=parts[4],
        prediction_at=None if prediction < 0 else prediction,
    )


def _event_diagnostic(event: PhysicalRestartEvent) -> dict:
    return {
        "event_id": event.event_id,
        "fingerprint": event.fingerprint,
        "started_at": event.episode_started_at,
        "finalized_at": event.finalized_at,
        "outcome": event.outcome.value,
        "reasons": list(event.reason_codes),
    }


def _active_episode_persistence_signature(
    episode: object,
    *,
    config: DetectionConfig,
) -> tuple[object, ...] | None:
    if episode is None:
        return None
    low_start = getattr(episode, "low_start_mono", None)
    low_samples = tuple(getattr(episode, "low_samples", ()) or ())
    low_count = _nonnegative_int(getattr(episode, "low_sample_count", 0), 0)
    low_endpoint = (
        getattr(episode, "first_player_mono", None)
        or getattr(episode, "first_queue_mono", None)
        or getattr(episode, "stable_recovery_mono", None)
        or (low_samples[-1] if low_samples else low_start)
    )
    confirmed_visible_low = bool(
        low_start is not None
        and low_endpoint is not None
        and low_endpoint - low_start >= config.low_state_minimum
        and low_count >= 3
        and any(value - low_start >= 30.0 for value in low_samples)
    )
    return (
        getattr(episode, "event_id", None),
        getattr(episode, "drain_wall", None),
        getattr(episode, "low_start_wall", None),
        getattr(episode, "zero_reached", None),
        confirmed_visible_low,
        getattr(episode, "confirmed_offline_wall", None),
        getattr(episode, "info_return_wall", None),
        getattr(episode, "first_queue_wall", None),
        getattr(episode, "first_player_wall", None),
        getattr(episode, "stable_recovery_wall", None),
        getattr(episode, "recovery_bounced", None),
        getattr(episode, "recovery_snapshot_unchanged", None),
        getattr(episode, "coverage_complete", None),
        getattr(episode, "lifecycle_interruption", None),
    )


def _active_episode_monotonic_watermark(episode: object) -> float | None:
    """Latest retained observation time from the episode's monotonic epoch."""

    values: list[float] = []
    for name in (
        "started_mono",
        "baseline_mono",
        "last_positive_mono",
        "drain_mono",
        "low_start_mono",
        "first_failure_mono",
        "last_failure_mono",
        "confirmed_offline_mono",
        "info_return_mono",
        "first_queue_mono",
        "first_player_mono",
        "stable_recovery_mono",
    ):
        parsed = _finite_number(getattr(episode, name, None))
        if parsed is not None and parsed >= 0:
            values.append(parsed)
    for name in ("low_samples", "recovery_positive_times"):
        for item in getattr(episode, name, ()) or ():
            parsed = _finite_number(item)
            if parsed is not None and parsed >= 0:
                values.append(parsed)
    for sample in getattr(episode, "samples", ()) or ():
        parsed = _finite_number(getattr(sample, "monotonic_at", None))
        if parsed is not None and parsed >= 0:
            values.append(parsed)
    return max(values) if values else None


def _next_prediction(score: ScheduleScore, now: float) -> float | None:
    if score.selected_period_seconds is None:
        return None
    candidate = score.candidate(score.selected_period_seconds)
    if candidate.phase_offset is None:
        return None
    period = float(candidate.period_seconds)
    prediction = now - ((now - candidate.phase_offset) % period) + period
    return prediction if math.isfinite(prediction) and prediction > now else None


def decision_score(server: _ServerRuntime) -> ScheduleScore:
    if server.score is None:
        raise RuntimeError("server score was not evaluated")
    return server.score


def _learning_confidence_severity(confidence: float) -> str:
    if confidence < 0.50:
        return "low"
    if confidence < 0.75:
        return "moderate"
    if confidence < 0.90:
        return "improving"
    return "strong"


def presentation_period_candidate(
    score: ScheduleScore | None, *, period_seconds: int | None = None
) -> tuple[int, float] | None:
    """Project evidence-backed normal confidence without selecting a period."""

    if score is None:
        return None
    candidates = (
        (item for item in score.candidates if item.period_seconds == period_seconds)
        if period_seconds is not None
        else iter(score.candidates)
    )
    backed = [
        item for item in candidates
        if item.fundamental_period_confidence > 0
        and (
            item.direct_support > 0
            or item.compatible_multiple_support > 0
            or item.fundamental_relationship_count > 0
            or item.hints.event_count > 0
        )
    ]
    if not backed:
        return None
    leading = max(
        backed,
        key=lambda item: (
            item.fundamental_period_confidence,
            item.direct_support + item.compatible_multiple_support,
        ),
    )
    return leading.period_seconds, leading.fundamental_period_confidence


def phase2_learning_summary(decision: ConsumerDecision | None, *, now: float) -> dict | None:
    if decision is None or decision.model_status is ConsumerModelStatus.NO_PATTERN:
        return None
    cycle = decision.selected_period_seconds
    prediction = decision.prediction_at if decision.prediction_usable else None
    if cycle is not None:
        hours = cycle / 3600
        unit = "hour" if hours == 1 else "hours"
        cycle_text = f"Every {hours:g} {unit}"
        confidence = decision.fundamental_period_confidence
        confidence_kind = "period"
        confidence_label = "Confidence:"
    elif decision.model_status is ConsumerModelStatus.PATTERN_OBSERVED:
        cycle_text = "Learning Restart Pattern"
        confidence = decision.schedule_existence_confidence
        confidence_kind = "pattern"
        confidence_label = "Pattern Confidence:"
    elif decision.model_status is ConsumerModelStatus.PERIOD_UNCERTAIN:
        cycle_text = "Period uncertain"
        confidence = decision.schedule_existence_confidence
        confidence_kind = "pattern"
        confidence_label = "Pattern Confidence:"
    elif decision.model_status is ConsumerModelStatus.SCHEDULE_CHANGE_SUSPECTED:
        cycle_text = "Schedule change suspected"
        confidence = decision.schedule_existence_confidence
        confidence_kind = "pattern"
        confidence_label = "Pattern Confidence:"
    elif decision.model_status is ConsumerModelStatus.NEW_REGIME_ESTABLISHING:
        cycle_text = "New schedule learning"
        confidence = decision.schedule_existence_confidence
        confidence_kind = "pattern"
        confidence_label = "Pattern Confidence:"
    else:
        cycle_text = "Period uncertain"
        confidence = decision.schedule_existence_confidence
        confidence_kind = "pattern"
        confidence_label = "Pattern Confidence:"
    if prediction is None:
        next_text = (
            "Period still learning"
            if cycle is None
            else "Prediction suspended"
        )
        countdown = "--"
    else:
        next_text = time.strftime("%a %H:%M", time.localtime(prediction))
        remaining = max(0, int(prediction - now))
        countdown = f"{remaining // 3600:02d}:{(remaining % 3600) // 60:02d}"
    return {
        "confidence_percent": int(round(confidence * 100)),
        "confidence_kind": confidence_kind,
        "confidence_label": confidence_label,
        "confidence_severity": _learning_confidence_severity(confidence),
        "confidence_visible": True,
        "cycle_text": cycle_text,
        "next_text": next_text,
        "next_restart_at": prediction,
        "countdown_text": countdown,
        "next_visible": cycle is None or decision.prediction_usable,
        "countdown_visible": decision.prediction_usable,
        "model_status": decision.model_status.value,
        "prediction_usable": decision.prediction_usable,
        "phase2": True,
    }


def phase2_alert_usability(decision: ConsumerDecision | None) -> dict:
    if decision is None:
        return {"usable": False, "mode": "", "message": "Restart learning is unavailable."}
    usable = decision.prediction_usable
    if usable:
        return {"usable": True, "mode": "phase2", "message": "Restart schedule established."}
    reasons = ", ".join(item.value.replace("_", " ") for item in decision.prediction_reasons[:2])
    return {
        "usable": False,
        "mode": "phase2",
        "message": f"Restart alerts are learning: {reasons or 'more covered observations needed'}."
    }


def _field_from_payload(payload: dict, name: str, *, healthy: bool) -> tuple[FieldStatus, int | None]:
    if not healthy or name not in payload or payload.get(name) is None:
        return FieldStatus.MISSING, None
    value = payload.get(name)
    if isinstance(value, bool):
        return FieldStatus.INVALID, None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return FieldStatus.INVALID, None
    if parsed < 0:
        return FieldStatus.INVALID, None
    return FieldStatus.PRESENT, parsed


def _event_at(event: PhysicalRestartEvent) -> float | None:
    return event.canonical_phase_at


def _active_episode_earliest_wall(episode: object) -> float:
    """Earliest observed wall time of an open episode, including inherited drain."""

    values = [
        value
        for value in (
            getattr(episode, "started_wall", None),
            getattr(episode, "drain_wall", None),
            getattr(episode, "low_start_wall", None),
            getattr(episode, "first_failure_wall", None),
        )
        if isinstance(value, (int, float)) and math.isfinite(value)
    ]
    return min(values)


def _query_visible_population_transition_observable(
    server: _ServerRuntime,
    candidate: CandidateScore,
    *,
    window_start: float,
    window_end: float,
) -> bool | None:
    """Return False only when a query-visible window lacks usable population evidence."""

    if candidate.phase_offset is None:
        return None
    query_visible = {
        EventOutcome.STRONG_QUERY_VISIBLE_RESTART,
        EventOutcome.PROBABLE_QUERY_VISIBLE_RESTART,
    }
    strong_outage = {
        EventOutcome.CORROBORATED_OFFLINE_RESTART,
        EventOutcome.CONFIRMED_OFFLINE_RESTART,
    }
    aligned_query_visible = False
    for event in server.events:
        at = _event_at(event)
        if at is None:
            continue
        residual = abs(
            (
                (at - candidate.phase_offset + candidate.period_seconds / 2)
                % candidate.period_seconds
            )
            - candidate.period_seconds / 2
        )
        tolerance = candidate_phase_tolerance(candidate.period_seconds) + max(
            0.0, event.phase_uncertainty
        )
        if residual > tolerance:
            continue
        if event.outcome in strong_outage:
            return None
        if event.outcome in query_visible:
            aligned_query_visible = True
    if not aligned_query_visible:
        return None

    # A populated sample inside the completed window means a drain would have
    # been observable.  No retained samples, or only zero/near-zero samples,
    # cannot support a miss for a query-visible schedule.
    return any(
        window_start <= observed_at <= window_end and players > 1
        for observed_at, players in server.player_observations
    )


def _required_string(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("required string is missing")
    return value


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    parsed = float(value)
    return parsed if math.isfinite(parsed) else None


def _safe_finite_float(value: object, default: float) -> float:
    parsed = _finite_number(value)
    return default if parsed is None else parsed


def _safe_nonnegative_float(value: object, default: float) -> float:
    parsed = _finite_number(value)
    return default if parsed is None or parsed < 0 else parsed


def _optional_nonnegative_float(value: object) -> float | None:
    parsed = _finite_number(value)
    return parsed if parsed is not None and parsed >= 0 else None


def _optional_unit_float(value: object) -> float | None:
    parsed = _finite_number(value)
    return parsed if parsed is not None and 0.0 <= parsed <= 1.0 else None


def _finite_nonnegative_float_list(value: object, limit: int) -> list[float]:
    if not isinstance(value, list):
        return []
    values = []
    for item in value:
        parsed = _optional_nonnegative_float(item)
        if parsed is not None:
            values.append(parsed)
    return values[-limit:]


def _bounded_float(value: object, low: float, high: float) -> float:
    parsed = _finite_number(value)
    return low if parsed is None else min(high, max(low, parsed))


def _optional_bounded_float(value: object, low: float, high: float) -> float | None:
    parsed = _finite_number(value)
    return None if parsed is None else min(high, max(low, parsed))


def _nonnegative_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if parsed >= 0 else default


def _optional_nonnegative_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _optional_count(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _strict_bool(value: object, default: bool) -> bool:
    return value if type(value) is bool else bool(default)


def _persisted_event_not_in_future(
    event: PhysicalRestartEvent, future_cutoff: float
) -> bool:
    timestamps = (
        event.episode_started_at,
        event.finalized_at,
        event.canonical_phase_at,
    )
    return all(value is None or value <= future_cutoff for value in timestamps)


def _minimum_optional(left: float | None, right: float | None) -> float | None:
    values = [item for item in (left, right) if item is not None]
    return min(values) if values else None


def _maximum_optional(left: float | None, right: float | None) -> float | None:
    values = [item for item in (left, right) if item is not None]
    return max(values) if values else None


def _server_activity_at(server: _ServerRuntime) -> float:
    values = [
        *(
            value
            for event in server.events
            for value in (event.finalized_at, event.canonical_phase_at)
            if value is not None
        ),
        *(segment.end_at for segment in server.coverage),
        *(
            value
            for session in server.monitoring_sessions
            for value in (session.get("started_at"), session.get("ended_at"))
            if isinstance(value, (int, float)) and math.isfinite(value)
        ),
    ]
    if server.aggregate.last_observation_at is not None:
        values.append(server.aggregate.last_observation_at)
    return max(values, default=0.0)
