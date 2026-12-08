# ==== MAIN.PY PART 1 ==== #

#!/usr/bin/env python3
import os
import logging
import time
import subprocess
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, wait
import threading
import re
import gi
import traceback
import weakref
import resource
from pathlib import Path
import sys
from datetime import datetime


logger = logging.getLogger(__name__)

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, Pango, GLib, Gdk, Graphene
from .discord_rpc import DiscordRPC
from .dayz_process import DayZProcessSnapshot, scan_dayz_processes
from .steam_native import (
    dayz_compatdata_dir,
    dayz_paths_summary,
    dayz_workshop_content_dir,
    is_native_steam_client_running,
    is_native_steam_running,
    resolve_native_steam_cmd,
)
from .config import (
    APP_ID,
    WINDOW_DEFAULT_SIZE,
    LOGO_WIDTH_RATIO,
    LOGO_MIN_HEIGHT,
    DIVIDER_COLOR,
    SIDEBAR_WIDTH,
    SIDEBAR_INNER_PADDING,
    DISCLAIMER_GAP_ABOVE,
    DISCLAIMER_COLOR,
    PING_MAX,
    STARTUP_WARMUP_READY_PERCENT,
    STARTUP_WARMUP_MAX_WAIT_SECS,
    STARTUP_LIVE_REST_WORKERS,
    STARTUP_LIVE_REST_TIMEOUT_SECS,
    STARTUP_LIVE_FLUSH_MAX,
    STARTUP_LIVE_FLUSH_MS,
    MAX_WORKERS,
    HI_WORKERS,
    BROWSER_LIVE_INTERVAL_SECS,
    BROWSER_LIVE_AHEAD_ROWS,
    BROWSER_LIVE_AHEAD_PER_TICK,
    BROWSER_LIVE_WORKERS,
    BROWSER_LIVE_TIMEOUT_SECS,
    BROWSER_LIVE_PING_DAMPEN_MS,
    BROWSER_LIVE_FALLBACK_ROW_HEIGHT_PX,
    OFFLINE_RECHECK_SECS,
    REFRESH_RATE_LIMIT_SECS,
    IMAGES_DIR,
    NEWS_CACHE_PATH,
    NEWS_STARTUP_DELAY_SECS,
    NEWS_STATE_PATH,
    DISCLAIMER_TEXT,
    DEAD_MAX_FAILS,
    RELEASES_URL,
    GLOBAL_PLAYERS_POLL_SECS,
    COMPANION_POLL_ONLINE_SECONDS,
    COMPANION_POLL_OFFLINE_SECONDS,
    COMPANION_ALERT_REARM_OFFLINE_SECONDS,
    COMPANION_RECOVERY_CONFIRM_DELAY_MS,
    COMPANION_RECOVERY_STABLE_ONLINE_SECONDS,
    COMPANION_RESTART_LEARNING_PATH,
    COMPANION_RESTART_LEARNING_PHASE2_PATH,
    AUTHORITATIVE_SCHEMA4_RUNTIME_ENABLED,
    SCHEMA4_AUTHORITY_CONSUMER_SHADOW_ENABLED,
    SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED,
)
from .likely_test_server import is_likely_test_server_name
from .server_regions import region_for, sanitize_region_ids
from .custom_servers import (
    CustomServer,
    CustomServerStoreReadOnly,
    load_custom_servers,
    merge_custom_rows,
    save_custom_servers,
)
from . import direct_connect as dc
from .direct_connect_ui import DirectConnectUI, joinable_with_warning

from .storage import (
    load_favorites,
    save_favorites,
    load_last_played,
    save_last_played,
    human_last_played,
    local_days_ago,
    load_last_companion_server,
    save_last_companion_server,
    clear_last_companion_server,
    load_dead_cache,
    save_dead_cache,
    prune_expired_dead_entries,
    clamp_dead_cache_entries,
)
from .launcher_user_config import set_launcher_shutdown_mode
from .db import fetch_db_overwrite_local, read_restart_seed_snapshot, read_servers_from_db
from .real_ping_controller import RealPingController
from .restart_seed import EMPTY_SNAPSHOT as EMPTY_RESTART_SEED_SNAPSHOT
from .restart_seed import (
    SEED_WARNING_LEAD_SECONDS,
    SEED_WARNING_TOLERANCE_SECONDS,
    SeedMissWatcher,
    confirm_seed,
    confirmed_seed_summary,
    last_aligned_restart,
    sc_phase_from_summary,
    sc_summary_is_learning,
    seed_aligned,
    seed_contradicted_by_restart,
    seed_summary,
    seed_warning_occurrence,
    time_change_indicated,
    time_change_pending_summary,
    with_phase,
)
from .companion_restart_phase2_scoring import event_learning_eligible
from .startup_perf import log_startup_phase
from .live import query_server_live, is_valid_hhmm
from .server_endpoint import (
    ServerEndpointValidationError,
    normalize_server_endpoint,
)
from .a2s_status_diagnostics import STATUS_DIAGNOSTICS, result_classification
from .maps import standardize_map, map_choices_from_db_rows
from .ui_row import ServerObject, hr, attach_pointer_cursor
from .column_view import (
    build_server_column_view,
    cleanup_column_view_construction_sources,
    required_mods_popup_suppression_count,
    refresh_column_view_sort_header_handlers,
    refresh_column_view_sort_indicators,
    set_background_download_column_attached,
    set_required_mods_popup_suppressed,
    set_sort_debug_bind_hook,
)
from .scrollbar_interaction import (
    ScrollbarDragLightController,
    ScrollbarFactoryMetrics,
    ScrollbarInteractionState,
    drag_light_enabled_from_env,
    format_scroll_drag_factory_summary,
    format_scroll_drag_summary,
)
from .browser_diagnostics import (
    PERF_STALL_INTERVAL_MS,
    BrowserPerfDiagnostics,
    BrowserReorderDebug,
    FilterTimingLogger,
    SortDebugRecorder,
    model_row_count,
)

from .settings import (
    load_settings,
    save_settings,
    reset_settings,
    autodetect_workshop_dir,
)

from .styles import add_platform_css_classes, get_app_css
from .update_ui import UpdateUI
from .restart_learning_notice_ui import RestartLearningNoticeUI
from .startup_presentation import StartupPresentationCoordinator
from .companion_learning_deletion import (
    StartupDeletionResult,
    apply_pending_deletion_at_startup,
    pending_learning_changes_conflict,
)
from .companion_learning_transfer import StartupImportResult, apply_pending_import_at_startup
from .companion_learning_transfer_ui import CompanionLearningTransferController
from .settings_ui import SettingsUI
from .sidebar_ui import build_search_area, build_sidebar, build_sidebar_toolbar
from .visible_refresh_indicator import VisibleRefreshIndicator
from . import news_feed as news_feed_module
from .news_feed import NewsFeedController
from .news_ticker_ui import NewsTickerSection
from .bound_row_tracker import BoundRowTracker
from .startup_ui import build_startup_overlay
from .wipe_badge import parse_wipe

from .workshop_mods import (
    parse_unresolved_mod_names,
    parse_mods_from_db,
    compute_missing_mods,
    parse_additional_mod_ids,
    merge_mod_lists_with_additional,
    ensure_watch_symlinks,
    scan_installed_mods_in_watch_folder,
)
from .steam_client_mods import run_steam_client_install
from .steam_ugc_backend import UGCHelperReapError
from .background_prepare_status_ui import BackgroundPrepareStatusUI
from .join_preparation_overlay_ui import JoinPreparationOverlayUI
from .launcher_state import bootstrap_launcher_state
from .join_prepare import join_prepare_and_launch
from .background_prepare import (
    BackgroundConsentResult,
    BackgroundConsentStatus,
    BackgroundPreparationRuntime,
    BackgroundServerPreparationSnapshot,
    SingleServerBackgroundPreparation,
    PreparationOperationState,
    preparation_operation_gate,
    prepare_server_mods_without_joining,
)
from .join_preparation_busy import (
    shared_join_preparation_busy,
    shared_join_preparation_state,
)
from .background_prepare_queue import (
    BackgroundBatchEntry,
    BackgroundPreparationQueue,
    BackgroundPreparationRequest,
    BackgroundQueueSnapshot,
    BackgroundQueueTransition,
    BackgroundRetryItem,
    BackgroundRetrySetupFailure,
    BackgroundServerState,
)
from .background_prepare_browser import BrowserPreparationPresenter
from .server_companion_ui import ServerCompanionPanel, companion_display_confidence_summary
from .server_companion_dock import ServerCompanionDockController
from .status_refresh_controller import StatusRefreshController, StatusRefreshWidgets
from .desktop_integration import ensure_user_desktop_integration
from .steam_global_players import SteamGlobalPlayersPoller
from .update_check import manual_update_check, startup_update_info
from . import update_package as update_package_module
from . import update_install as update_install_module
from . import app_notices, error_codes, server_companion_audio, server_companion_state
from . import settings as settings_module
from .local_connectivity import (
    IncidentVerdict,
    ServerCompanionConnectivityGuard,
)
from .launch_utils import launch_direct_steam_url
from .join_attempt import JoinAttemptTracker
from .join_popup_presentation import (
    JoinPopupActivityTracker,
    JoinPopupPhase,
    JoinPopupPresentation,
    JoinPopupPresentationController,
)
from .preparation_contracts import (
    JoinPopupPreparationPresenter,
    PreparationEventKind,
    PreparationOutcome,
    PreparationProgressEvent,
    PreparationStatus,
)
from .preparation_presentation import (
    PreparationPresentationReducer,
    PreparationProgressMode,
)
from .mod_metadata import clean_display_mod_name, mark_mods_used
from .mod_parsed import ParsedServerMods, parse_mods_preview
from . import server_mod_cache
from .mod_suggestion_cache import suggestion_cache_path
from .mod_suggestion_coordinator import ModSuggestionCacheCoordinator
from .mod_suggestion_popover import ModSuggestionPopover
from .mod_search import (
    build_server_mod_index,
    parse_required_mod_query,
    server_matches_mod_query,
    split_mod_search_operator,
)
from .companion_restart_phase2_consumers import AlertKeyKind, RecoveryAction
from .companion_restart_phase2_detection import (
    EventOutcome,
    LifecycleMarker,
    pending_strike_is_recent,
)
from .companion_restart_phase2_runtime import (
    LiveResultDisposition,
    Phase2RestartRuntime,
    RECOVERY_ALERT_OUT_OF_WINDOW_HOLD_SECONDS,
    RecoveryAlertWindowStatus,
    RuntimeNotice,
    live_result_disposition,
    phase2_alert_usability,
    phase2_learning_summary,
)


PERF_LOG_ENABLED = os.environ.get("DZLL_PERF_LOG") == "1"


def _environment_feature_enabled(name: str, *, default: bool) -> bool:
    """Honor exact enable/disable values and otherwise preserve the default."""
    value = os.environ.get(name)
    if value == "1":
        return True
    if value == "0":
        return False
    return default


STARTUP_BATCHING_ENABLED = _environment_feature_enabled(
    "DZLL_STARTUP_BATCHING", default=True,
)
A2S_WARMUP_500_ENABLED = _environment_feature_enabled(
    "DZLL_A2S_WARMUP_500", default=True,
)
A2S_SWEEP_DIAGNOSTICS_ENABLED = _environment_feature_enabled(
    "DZLL_A2S_SWEEP_DIAGNOSTICS", default=False,
)
_A2S_WARMUP_EXPERIMENT_MAX = 500
_A2S_WARMUP_EXPERIMENT_READY_PERCENT = 60
STARTUP_ROW_BATCH_BUDGET_NS = 6_000_000
_STARTUP_DB_APPLY_PENDING = object()
DEBUG_COLUMN_SORT = os.environ.get("DZLL_DEBUG_COLUMN_SORT") == "1"
DEBUG_SORT = os.environ.get("DZLL_DEBUG_SORT") == "1"
# Temporary opt-in timing for comparing sidebar filters with column sorting.
DEBUG_FILTER_TIMING = os.environ.get("DZLL_DEBUG_FILTER_TIMING") == "1"
DEBUG_MOD_SUGGESTIONS = os.environ.get("DZLL_DEBUG_MOD_SUGGESTIONS") == "1"
DEBUG_UI = os.environ.get("DZLL_DEBUG_UI") == "1"
DEBUG_BROWSER_REORDER = os.environ.get("DZLL_DEBUG_BROWSER_REORDER") == "1"
ENABLE_LEGACY_GTK_SORT_MODEL = os.environ.get("DZLL_ENABLE_LEGACY_GTK_SORT_MODEL") == "1"
DEBUG_SC_ALERTS = os.environ.get("DZLL_DEBUG_SC_ALERTS") == "1"
DEBUG_STARTUP_LIVE = os.environ.get("DZLL_DEBUG_STARTUP_LIVE") == "1"


def _log_a2s_sweep(message: str, *args) -> None:
    if not A2S_SWEEP_DIAGNOSTICS_ENABLED:
        return
    try:
        rendered = message % args if args else message
        sys.stderr.write(f"{rendered}\n")
        sys.stderr.flush()
    except Exception:
        pass  # Diagnostics must never affect sweep scheduling or lifecycle guards.


def _log_startup_apply_phase(owner, phase: str, start_ns: int, *, duration_ns=None, **fields) -> None:
    """Attach the current DB-application identity to one aggregate startup phase."""
    context = dict(getattr(owner, "_startup_perf_db_apply_context", {}) or {})
    context.update(fields)
    if duration_ns is None:
        log_startup_phase(owner._startup_perf_origin_ns, phase, start_ns, **context)
    else:
        log_startup_phase(
            owner._startup_perf_origin_ns, phase, start_ns,
            duration_ns=duration_ns, **context,
        )


def _schedule_startup_perf_next_frame_tick(owner, visible_rows: int) -> None:
    """Mark the next frame-clock tick after initial publication; this is not a draw-complete signal."""
    if not PERF_LOG_ENABLED:
        return
    widget = getattr(owner, "list_view", None)
    add_tick_callback = getattr(widget, "add_tick_callback", None)
    if not callable(add_tick_callback):
        return
    start_ns = time.monotonic_ns()
    context = dict(getattr(owner, "_startup_perf_db_apply_context", {}) or {})

    def on_tick(_widget, _frame_clock):
        log_startup_phase(
            owner._startup_perf_origin_ns, "initial_next_frame_tick", start_ns,
            timer_scope="latency_marker", meaning="next_frame_clock_tick_not_draw_complete",
            visible_rows=visible_rows, **context,
        )
        return False

    try:
        add_tick_callback(on_tick)
    except Exception:
        pass


FAST_SCROLL_RENDER_ENABLED = os.environ.get("DZLL_FAST_SCROLL_RENDER") == "1"
SCROLL_DRAG_PERF_ENABLED = os.environ.get("DZLL_SCROLL_DRAG_PERF") == "1"
SCROLL_DRAG_LIGHT_BIND_ENABLED = drag_light_enabled_from_env(
    os.environ.get("DZLL_SCROLL_DRAG_LIGHT_BIND")
)
INCREMENTAL_MODELS_DISABLED = os.environ.get("DZLL_DISABLE_INCREMENTAL_MODELS") == "1"
INCREMENTAL_MODELS_ENABLED = not INCREMENTAL_MODELS_DISABLED

BROWSER_LIVE_SCROLL_PAUSE_SECONDS = 1.0
SCROLLBAR_INTERACTION_WATCHDOG_MS = 15000


def enable_incremental_model_if_available(model, label: str) -> None:
    if not INCREMENTAL_MODELS_ENABLED:
        if PERF_LOG_ENABLED:
            print(f"[PERF] incremental {label} model disabled by env", flush=True)
        return
    setter = getattr(model, "set_incremental", None)
    if not callable(setter):
        if PERF_LOG_ENABLED:
            print(f"[PERF] incremental {label} model unavailable", flush=True)
        return
    try:
        setter(True)
        if PERF_LOG_ENABLED:
            print(f"[PERF] incremental {label} model enabled", flush=True)
    except Exception:
        if PERF_LOG_ENABLED:
            print(f"[PERF] incremental {label} model unavailable", flush=True)


def fav_key(ip: str, gport: int) -> str:
    return f"{ip}:{int(gport)}"


def _a2s_live_field_snapshot(obj) -> dict:
    return {
        "players": int(getattr(obj, "players", 0) or 0),
        "max_players": int(getattr(obj, "max_players", 0) or 0),
        "queue": int(getattr(obj, "queue", -1)),
        "ping": int(getattr(obj, "ping", -1)),
        "time": str(getattr(obj, "time", "") or ""),
        "timewarp": float(getattr(obj, "timewarp", 1.0) or 1.0),
        "password": bool(getattr(obj, "password", False)),
        "status": ("ONLINE" if int(getattr(obj, "ping", -1)) >= 0 else "OFFLINE"),
    }


def _a2s_changed_live_fields(before: dict, proposed: dict) -> list[str]:
    return [name for name in proposed if before.get(name) != proposed.get(name)]


def _db_advisory_text(value) -> str:
    """Return one DB display string without manufacturing text from bad types."""
    return value.strip() if isinstance(value, str) else ""


def _db_advisory_flag(value) -> bool:
    """Accept the integer 0/1 representation used by the server database."""
    return bool(value) if type(value) is int and value in (0, 1) else False


def _initialize_companion_restart_runtime_for_window(
    *,
    active_path: str | Path,
    legacy_path: str | Path,
    authoritative_schema4_runtime_enabled: bool,
    schema4_authority_consumer_shadow_enabled: bool,
    schema4_authority_production_cutover_enabled: bool,
) -> Phase2RestartRuntime:
    """Production window boundary for restart-learning startup failures."""

    return Phase2RestartRuntime.initialize_with_startup_fallback(
        active_path=active_path,
        legacy_path=legacy_path,
        authoritative_schema4_runtime_enabled=(
            authoritative_schema4_runtime_enabled
        ),
        schema4_authority_consumer_shadow_enabled=(
            schema4_authority_consumer_shadow_enabled
        ),
        schema4_authority_production_cutover_enabled=(
            schema4_authority_production_cutover_enabled
        ),
    )


# User-facing error texts, shared with the dev error preview (error_preview.py).
SERVER_LIST_UNAVAILABLE_TEXT = error_codes.with_code_suffix(
    "No servers found. DZLL could not download the server list and "
    "has no saved copy. Check your internet connection, then press "
    "Refresh.",
    error_codes.E0401,
)
SERVER_LIST_BUILD_FAILED_TEXT = error_codes.with_code_suffix(
    "No servers found. DZLL could not build the server list. "
    "Restart DZLL, and report this if it happens again.",
    error_codes.E0404,
)
UPDATE_CHECK_FAILED_TEXT = error_codes.with_code_suffix(
    "Could not check for updates", error_codes.E0701
)
JOIN_LAUNCH_ERROR_HEADING = "DZLL could not submit the launch request to Steam."
WATCHER_START_FAILED_TEXT = error_codes.with_code_suffix(
    "DZLL could not start watching for DayZ. DayZ may still start, "
    "but Server Companion and Discord status won't follow it.",
    error_codes.E0503,
)
WATCHER_TIMEOUT_TEXT = error_codes.with_code_suffix(
    "DZLL did not see DayZ start within 2 minutes. Check Steam "
    "for a prompt or an error, then try again.",
    error_codes.E0504,
)


REAP_BLOCKED_TEXT = error_codes.with_code_suffix(
    "Steam preparation is temporarily blocked until helper shutdown is confirmed.",
    error_codes.E0310,
)


def unexpected_join_error_text(context: str, exc: BaseException) -> str:
    """Log an unexpected Join failure (E0901) and return plain user text."""
    from .join_prepare import UNEXPECTED_PREPARATION_TEXT

    error_codes.log_error(error_codes.E0901, context, exc=exc)
    return error_codes.with_code_suffix(UNEXPECTED_PREPARATION_TEXT, error_codes.E0901)


def show_server_list_message(label, text: str, *, warning: bool = False) -> None:
    """Show ``text`` in the server list area; failures use the warning colour."""
    label.set_text(text)
    try:
        if warning:
            label.remove_css_class("dim-label")
            label.add_css_class("server-list-warning")
        else:
            label.remove_css_class("server-list-warning")
            label.add_css_class("dim-label")
    except Exception:
        pass  # styling is cosmetic; the message must still be shown
    label.set_visible(True)


def join_launch_error_text(error_kind: str) -> tuple[str, str]:
    """The code and status text for a launch request Steam did not take."""
    if str(error_kind or "") == "popen":
        code = error_codes.E0501
        guidance = "Make sure Steam is running, then press Join again."
    else:
        code = error_codes.E0502
        guidance = "Press Join again, and report this if it happens again."
    return code, error_codes.with_code_suffix(
        f"{JOIN_LAUNCH_ERROR_HEADING} {guidance}", code
    )


def _pending_import_startup_error_kind(result) -> str:
    """Preserve the pending transaction stage in disabled-runtime diagnostics."""

    status = str(getattr(result, "status", "") or "")
    if status == "rollback_failed":
        return "pending_import_rollback_failure"
    if status == "apply_failed":
        return "pending_import_apply_failure"
    if status == "pending_invalid":
        if str(getattr(result, "error_kind", "") or "") == "metadata":
            return "pending_import_metadata_invalid"
        return "pending_import_invalid"
    return "pending_import_startup_failure"


class DZLLWindow(Gtk.ApplicationWindow):
    SORT_KEYS = ("ping", "players", "played")  # (list sorting keys only)
    _ANSI_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")

    def __init__(self, app: Gtk.Application):
        super().__init__(application=app, title="DayZ Linux Launcher")

        # Keep construction-failure cleanup usable from the first fallible step.
        self._shutdown_cleanup_done = False
        self._startup_perf_origin_ns = (
            int(getattr(app, "_startup_perf_origin_ns", 0) or 0) if PERF_LOG_ENABLED else 0
        )
        self._startup_perf_db_apply_id = 0
        self._startup_perf_db_apply_context = {}
        self._perf_diagnostic_source_ids = []
        self._steam_global_players_startup_source_id = 0
        self._steam_global_players_poll_source_id = 0
        self._settings_init_idle_id = 0
        self._startup_update_idle_id = 0
        self._startup_row_batch_idle_id = 0
        self._startup_row_batch_generation = 0
        self._startup_row_batch_state = None
        self._companion_restart_phase2 = None
        self.server_companion_panel = None
        self._executor = None
        self._db_executor = None
        self._update_executor = None
        self._hi_executor = None
        self._browser_live_executor = None
        self._startup_live_executor = None

        # ---- Optional desktop integration for venv/source runs ----
        try:
            ensure_user_desktop_integration(
                app_id=APP_ID,
                app_name="DayZ Linux Launcher",
                icon_src_path=os.path.join(IMAGES_DIR, "com.bdingle.dzll.png"),
                categories="Game;",
            )
        except Exception:
            pass
        # ----------------------------------------------------------

        # Titlebar count state
        self._base_title = "DayZ Linux Launcher"

        # Window default size (from config.py)
        try:
            w, h = WINDOW_DEFAULT_SIZE
        except Exception:
            w, h = (1200, 690)
        self.set_default_size(int(w), int(h))

        self.connect("close-request", self._on_close_request)
        self.connect("map", self._on_last_played_map)
        self.connect("unmap", self._on_browser_scrollbar_unmap)
        self._perf_diagnostics = BrowserPerfDiagnostics(
            origin_ns=self._startup_perf_origin_ns,
            is_shut_down=lambda: bool(getattr(self, "_shutdown_cleanup_done", False)),
            sort_model=lambda: getattr(self, "sort_model", None),
            filter_model=lambda: getattr(self, "filter_model", None),
        )
        self._sort_debug = SortDebugRecorder(
            enabled=DEBUG_SORT,
            row_count=lambda: model_row_count(
                getattr(self, "column_view_store", None),
                getattr(self, "filter_model", None),
                getattr(self, "store", None),
            ),
        )
        self._filter_timing = FilterTimingLogger(
            enabled=DEBUG_FILTER_TIMING,
            sort_description=lambda: f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
        )
        self._browser_reorder = BrowserReorderDebug(
            enabled=DEBUG_BROWSER_REORDER,
            store=lambda: getattr(self, "column_view_store", None),
            scroller=lambda: self.scroller,
            filter_state=lambda: getattr(self, "_filter_state", None),
            ping_cutoff=lambda: getattr(self, "_ping_cutoff_ms", 0),
            key_for_obj=self._browser_reorder_key_for_obj,
            visible_range=self._browser_live_visible_range,
        )
        self._row_widgets = weakref.WeakSet()
        self._browser_bound_rows = BoundRowTracker()
        self._fast_scroll_render_refresh_id = 0
        self._scrollbar_interaction = ScrollbarInteractionState()
        self._scroll_drag_factory_metrics = ScrollbarFactoryMetrics(
            SCROLL_DRAG_PERF_ENABLED
        )
        self._scroll_drag_light = ScrollbarDragLightController(
            SCROLL_DRAG_LIGHT_BIND_ENABLED
        )
        self._scroll_drag_factory_snapshot = None
        self._scrollbar_interaction_controller = None
        self._scrollbar_interaction_watchdog_id = 0
        self._scroll_drag_adjustment_total = 0.0
        self._scroll_drag_adjustment_max = 0.0
        self._scroll_drag_popup_closed = 0
        self._scroll_drag_popup_suppression_start = 0
        self._scroll_drag_deferred_applied = {}
        if PERF_LOG_ENABLED:
            self._start_perf_diagnostics()
        if DEBUG_SORT:
            set_sort_debug_bind_hook(self._sort_debug.note_bind)

        # SETTINGS (persisted)
        self.settings = load_settings()
        self._settings_load_problem = settings_module.take_load_problem()
        self._ping_cutoff_ms = int(self.settings.get("high_ping_cutoff_ms", 250) or 250)

        # Steam global players state
        self._global_players_poller = SteamGlobalPlayersPoller(
            settings=lambda: self.settings,
            is_shut_down=lambda: bool(getattr(self, "_shutdown_cleanup_done", False)),
            submit=lambda work: self._executor.submit(work),
            schedule_idle=GLib.idle_add,
            on_updated=lambda: self._apply_titlebar_counts(),
        )
        self._steam_global_players_startup_source_id = int(
            GLib.timeout_add_seconds(2, self._steam_global_players_startup_tick) or 0
        )
        self._steam_global_players_poll_source_id = int(
            GLib.timeout_add_seconds(
                GLOBAL_PLAYERS_POLL_SECS,
                self._global_players_poller.tick,
            ) or 0
        )

        # Update check state
        self._update_info = None
        self._update_card_dismissed = False
        # Outcome of an update install from the previous run, shown once.
        try:
            self._update_result = update_install_module.take_result()
        except Exception:
            self._update_result = None
        self._server_db_update_inflight = False
        # Restart-schedule seeds from the server DB (runtime only; see
        # restart_seed.py). Replaced whole by the DB workers after each read.
        self._restart_seed_snapshot = EMPTY_RESTART_SEED_SNAPSHOT
        # Seed display layer state (runtime only, never persisted).
        self._restart_seed_suppressed = {}
        self._restart_seed_watchers = {}
        self._restart_seed_fired_warnings = set()
        self._server_companion_seed_layer = None

        # Sort defaults
        self.sort_key = "ping"
        self.sort_asc = False  # default: highest ping / offline first
        self._sort_changed_by_user = False
        self._search_filter_debounce_id = 0
        self._scroll_to_top_idle_id = 0
        self._sort_generation = 0
        self._filter_state = {}
        self._filter_query = ""
        self._filter_refresh_suppress_depth = 0
        self._mod_suggestions = self._build_mod_suggestion_coordinator()
        self._server_mod_cache_path = server_mod_cache.cache_path()
        self._server_mod_cache_generation = 0
        self._server_mod_cache_records = None
        self._server_mod_cache_persisted = {}
        self._server_mod_cache_candidate = {}
        self._server_mod_cache_needs_repair = False
        self._server_mod_cache_file_bytes = 0
        self._suggestion_sweep_complete = False
        self._suggestion_sweep_fallback_ready = False
        self._mod_suggestion_popover = self._build_mod_suggestion_popover()

        self.favorites = load_favorites()
        self.last_played = load_last_played()
        # Servers added by IP. Shown only while the server DB has no row for them.
        self.custom_servers = load_custom_servers()
        self._custom_server_injected_keys = frozenset()
        self._last_played_presentation_token = None
        self._last_server_companion_saved = load_last_companion_server()
        # R7: the learning database (pending-import apply, read, strict
        # validation, schema-3 projection, scoring) loads off the GTK thread.
        # Until it is installed a non-learning placeholder stands in.
        self._companion_import_startup_result = None
        self._companion_deletion_startup_result = None
        self._companion_restart_phase2 = Phase2RestartRuntime.loading_placeholder(
            active_path=COMPANION_RESTART_LEARNING_PHASE2_PATH
        )

        def load_phase2_learning_runtime():
            learning_dir = Path(COMPANION_RESTART_LEARNING_PHASE2_PATH).parent
            # A staged import and a staged deletion are mutually exclusive;
            # if both exist neither is applied.  Either one is applied under
            # the writer lock before the learning runtime opens.
            if pending_learning_changes_conflict(learning_dir):
                import_result = StartupImportResult(
                    "none", live_path=Path(COMPANION_RESTART_LEARNING_PHASE2_PATH)
                )
                deletion_result = StartupDeletionResult("conflict")
            else:
                import_result = apply_pending_import_at_startup(
                    config_dir=learning_dir,
                    live_path=COMPANION_RESTART_LEARNING_PHASE2_PATH,
                )
                deletion_result = apply_pending_deletion_at_startup(
                    config_dir=learning_dir,
                    live_path=COMPANION_RESTART_LEARNING_PHASE2_PATH,
                )
            self._companion_deletion_startup_result = deletion_result
            if import_result.safe_to_initialize:
                loaded = _initialize_companion_restart_runtime_for_window(
                    active_path=COMPANION_RESTART_LEARNING_PHASE2_PATH,
                    legacy_path=COMPANION_RESTART_LEARNING_PATH,
                    authoritative_schema4_runtime_enabled=(
                        AUTHORITATIVE_SCHEMA4_RUNTIME_ENABLED
                    ),
                    schema4_authority_consumer_shadow_enabled=(
                        SCHEMA4_AUTHORITY_CONSUMER_SHADOW_ENABLED
                    ),
                    schema4_authority_production_cutover_enabled=(
                        SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED
                    ),
                )
            else:
                loaded = Phase2RestartRuntime.disabled_for_startup_failure(
                    active_path=COMPANION_RESTART_LEARNING_PHASE2_PATH,
                    error=import_result.error or "unsafe learning state",
                    error_kind=_pending_import_startup_error_kind(import_result),
                )
            return import_result, loaded

        DZLLWindow._start_companion_restart_learning_load(
            self, load_phase2_learning_runtime
        )
        self._pending_last_played_obj = None
        self._pending_join_mod_ids = []
        self._pending_join_mod_names_by_id = {}
        self._pending_join_attempt_id = 0
        # (attempt_id, CustomServer, add_favourite) saved once DayZ is detected.
        self._pending_direct_connect = None
        # Saved custom servers being checked again before background prepare.
        self._custom_prepare_rechecks: set[str] = set()
        self._join_attempts = JoinAttemptTracker()
        self._join_preparation_leases = {}
        self._join_popup_presentation = JoinPopupPresentationController(
            schedule=lambda callback: GLib.idle_add(callback),
            commit=self._commit_join_popup_presentation,
            is_current_attempt=self._join_popup_attempt_is_current,
        )
        self._join_popup_item_activity = JoinPopupActivityTracker()
        self._join_preparation_presenter = JoinPopupPreparationPresenter(
            consume_event=self._steam_ugc_progress_to_overlay,
        )

        self.dead = load_dead_cache()
        if prune_expired_dead_entries(self.dead, now=int(time.time())):
            try:
                save_dead_cache(self.dead)
            except Exception:
                pass
        if clamp_dead_cache_entries(self.dead, now=int(time.time()), max_fails=DEAD_MAX_FAILS):
            try:
                save_dead_cache(self.dead)
            except Exception:
                pass

        self._dead_session = set()

        # live flags used by filter only
        self.live = {}
        self._refresh_rl = {}
        self._obj_by_key = {}
        self._server_companion_rows_loaded = False
        try:
            self._real_ping = DZLLWindow._build_real_ping_controller(self)
        except Exception as error:  # real ping is optional; DZLL works without it
            print(f"[REAL-PING] disabled: {error}", flush=True)
            self._real_ping = None

        self._executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)
        self._db_executor = ThreadPoolExecutor(max_workers=1)
        self._update_executor = ThreadPoolExecutor(max_workers=1)
        self._hi_executor = ThreadPoolExecutor(max_workers=HI_WORKERS)
        self._browser_live_executor = ThreadPoolExecutor(max_workers=BROWSER_LIVE_WORKERS)
        self._startup_live_executor = ThreadPoolExecutor(max_workers=STARTUP_LIVE_REST_WORKERS)
        self._browser_live_timer_id = 0
        self._browser_live_inflight = False
        self._browser_live_token = 0
        self._browser_live_target_keys = set()
        self._browser_live_last_refresh = {}
        self._browser_live_offline_streaks = {}
        self._browser_live_scroll_active_until = 0.0
        self._browser_live_filter_cooldown_until = 0.0
        self._browser_live_scroll_pause_logged_until = 0.0
        self._browser_live_filter_cooldown_logged_until = 0.0
        self._browser_live_apply_skip_logged_until = 0.0
        self._startup_live_generation = 0
        self._startup_live_rest_queue = deque()
        self._startup_live_rest_inflight = 0
        self._startup_live_rest_buffer = []
        self._startup_live_rest_flush_id = 0
        self._startup_live_rest_total = 0
        self._startup_live_rest_completed = 0
        self._startup_live_rest_started_at = 0.0
        self._startup_live_rest_last_log_completed = 0
        self._startup_warmup_keys = set()
        self._startup_warmup_completed = 0
        self._startup_warmup_target = 0
        self._startup_warmup_mode = "default"
        self._startup_warmup_cohort_count = 0
        self._startup_warmup_ready_percent = int(STARTUP_WARMUP_READY_PERCENT)
        self._startup_warmup_timeout_id = 0
        self._startup_warmup_revealed = False
        self._status_refresh = StatusRefreshController(
            widgets=lambda: StatusRefreshWidgets(
                button=getattr(self, "refresh_status_btn", None),
                progress_box=getattr(self, "status_refresh_progress_box", None),
                count_label=getattr(self, "status_refresh_progress_count_label", None),
                progress_bar=getattr(self, "status_refresh_progress_bar", None),
                icon=getattr(self, "refresh_status_icon", None),
            ),
            server_keys=lambda: list(getattr(self, "_obj_by_key", {}) or {}),
            lookup_server=lambda key: self._obj_by_key.get(key),
            submit=lambda *args: self._startup_live_executor.submit(*args),
            apply_live_results=lambda results, **kwargs: self._apply_live_results(results, **kwargs),
            refresh_browser=lambda: self._refresh_browser_after_status_refresh(),
            scroller=lambda: self.scroller,
            model_id=lambda: id(getattr(self, "column_view_store", None)),
            is_shut_down=lambda: bool(getattr(self, "_shutdown_cleanup_done", False)),
            debug=DEBUG_STARTUP_LIVE,
        )

        self._col_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(7)]

        self._settings_open = False
        self._settings_widgets = {}
        self._settings_update_guard = False

        # Shared Workshop preparation helpers (legacy member names remain below).
        self.compute_missing_mods = compute_missing_mods
        self.ensure_watch_symlinks = ensure_watch_symlinks
        self.scan_installed_mods_in_watch_folder = scan_installed_mods_in_watch_folder
        self.bootstrap_launcher_state = bootstrap_launcher_state
        self._run_steam_client_install_impl = run_steam_client_install
        self.run_steam_client_install = self._run_steam_client_install_with_stop_waiting
        self.GLib = GLib
        self.threading = threading

        # Shared UGC overlay state; legacy widget names are retained for now.
        self._steam_ugc_active_event = None

        # NEW: Cancel support
        self._join_preparation_cancel_event = threading.Event()
        self._steam_client_stop_waiting_event = threading.Event()
        self._steam_client_safe_cancel_requested = False
        self._steam_client_open_downloads_btn = None
        self._steam_ugc_worker_in_progress = False
        self._mod_download_backend_active = ""
        self._join_steam_start_allowed = False
        self._background_prepare_ui_generation = 0
        self._background_prepare_active = False
        self._background_prepare_cancel_requested = False
        self._background_prepare_terminal_handled = False
        self._background_prepare_controller = None
        self._background_prepare_snapshot = None
        self._background_prepare_queue = BackgroundPreparationQueue()
        self._preparation_reap_recovery_source_id = 0
        self._preparation_reap_recovery_generation = 0

        css = get_app_css(
            DIVIDER_COLOR=DIVIDER_COLOR,
            SIDEBAR_WIDTH=SIDEBAR_WIDTH,
            DISCLAIMER_COLOR=DISCLAIMER_COLOR,
        )

        provider = Gtk.CssProvider()
        provider.load_from_bytes(GLib.Bytes.new(css))
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        overlay = Gtk.Overlay()
        overlay.add_css_class("dzll-app-root")
        self._main_overlay = overlay
        self._ubuntu_geometry = add_platform_css_classes(overlay)
        self.set_child(overlay)

        self.content_root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        overlay.set_child(self.content_root)

        # Update card (extracted)
        self.update_ui = UpdateUI(self)
        self.update_revealer = self.update_ui.build(overlay)

        # Direct Connect card (join a server by IP and game port)
        self.direct_connect_ui = DirectConnectUI(self)
        self.direct_connect_ui.build(overlay)

        self.restart_learning_notice_ui = RestartLearningNoticeUI(self)
        self.restart_learning_notice_revealer = self.restart_learning_notice_ui.build(overlay)
        self.companion_learning_transfer = CompanionLearningTransferController(self)

        # SETTINGS SLIDE-OUT
        self.settings_scrim = Gtk.Box()
        self.settings_scrim.set_hexpand(True)
        self.settings_scrim.set_vexpand(True)
        self.settings_scrim.set_visible(False)
        self.settings_scrim.set_can_target(True)
        self.settings_scrim.add_css_class("settings-scrim")

        scrim_click = Gtk.GestureClick.new()
        scrim_click.set_button(0)
        scrim_click.connect("pressed", lambda *_: self._close_settings_panel())
        self.settings_scrim.add_controller(scrim_click)
        overlay.add_overlay(self.settings_scrim)

        self.settings_revealer = Gtk.Revealer()
        self.settings_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.settings_revealer.set_transition_duration(180)
        self.settings_revealer.set_reveal_child(False)
        self.settings_revealer.set_halign(Gtk.Align.END)
        self.settings_revealer.set_valign(Gtk.Align.FILL)
        self.settings_revealer.set_vexpand(True)

        self._settings_ui = SettingsUI(self)
        self._settings_ui._main_overlay = self._main_overlay
        panel = self._settings_ui.build_panel()
        self.settings_revealer.set_child(panel)
        overlay.add_overlay(self.settings_revealer)

        # DISCORD RICH FEATURES
        self._discord_last_join = None
        self._discord = DiscordRPC()
        # apply initial settings (safe even if not available)
        try:
            self._discord.apply_settings(self.settings)
        except Exception:
            pass
        self._discord_watch_lock = threading.Lock()
        self._discord_watch_active = False
        self._discord_watch_generation = 0
        self._discord_committed_watch_generation = None
        self._dayz_watch_shutdown_event = threading.Event()

        # ----------------------------
        # Shared mod-preparation overlay (legacy module/widget names retained).
        # ----------------------------
        self._join_preparation_overlay_ui = JoinPreparationOverlayUI(
            self,
            pulse_active=lambda: (
                not bool(getattr(self, "_shutdown_cleanup_done", False))
                and getattr(self, "_mod_download_backend_active", "") == "steam_client"
                and bool(getattr(self, "_steam_ugc_worker_in_progress", False))
            ),
            active_download=lambda: getattr(self, "_steam_ugc_active_event", None),
        )
        self._join_preparation_overlay_ui.build(overlay)

        # ----------------------------
        # START STEAM ON JOIN CONSENT OVERLAY
        # ----------------------------
        self.start_steam_join_scrim = Gtk.Box()
        self.start_steam_join_scrim.set_hexpand(True)
        self.start_steam_join_scrim.set_vexpand(True)
        self.start_steam_join_scrim.set_visible(False)
        self.start_steam_join_scrim.set_can_target(True)
        self.start_steam_join_scrim.add_css_class("settings-scrim")
        overlay.add_overlay(self.start_steam_join_scrim)

        self.start_steam_join_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.start_steam_join_box.set_halign(Gtk.Align.CENTER)
        self.start_steam_join_box.set_valign(Gtk.Align.CENTER)
        self.start_steam_join_box.set_visible(False)
        self.start_steam_join_box.set_can_target(True)
        self.start_steam_join_box.add_css_class("warning-card")
        overlay.add_overlay(self.start_steam_join_box)

        self.start_steam_join_title = Gtk.Label(label="Start Steam to join server?")
        self.start_steam_join_title.set_xalign(0.0)
        self.start_steam_join_title.set_wrap(True)
        self.start_steam_join_title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.start_steam_join_title.add_css_class("dzll-overlay-heading")
        self.start_steam_join_box.append(self.start_steam_join_title)

        self.start_steam_join_text = Gtk.Label(
            label="DZLL needs Steam running and logged in before it can check, download, "
                  "or update required Workshop mods and launch DayZ."
        )
        self.start_steam_join_text.set_xalign(0.0)
        self.start_steam_join_text.set_wrap(True)
        self.start_steam_join_text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.start_steam_join_text.set_max_width_chars(76)
        self.start_steam_join_box.append(self.start_steam_join_text)

        start_steam_helper_group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        start_steam_helper_group.set_margin_bottom(16)

        self.start_steam_join_check = Gtk.CheckButton(label="Always start Steam automatically")
        self.start_steam_join_check.set_halign(Gtk.Align.START)
        attach_pointer_cursor(self.start_steam_join_check)
        start_steam_helper_group.append(self.start_steam_join_check)

        self.start_steam_join_helper = Gtk.Label(label="You can change this later in Settings → Launch.")
        self.start_steam_join_helper.set_xalign(0.0)
        self.start_steam_join_helper.set_wrap(True)
        self.start_steam_join_helper.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.start_steam_join_helper.add_css_class("dim-label")
        self.start_steam_join_helper.set_margin_start(26)
        start_steam_helper_group.append(self.start_steam_join_helper)
        self.start_steam_join_box.append(start_steam_helper_group)

        start_steam_btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        start_steam_btn_row.set_halign(Gtk.Align.CENTER)

        self.start_steam_join_cancel_btn = Gtk.Button(label="Cancel")
        self.start_steam_join_cancel_btn.add_css_class("warning-btn")
        attach_pointer_cursor(self.start_steam_join_cancel_btn)
        start_steam_btn_row.append(self.start_steam_join_cancel_btn)

        self.start_steam_join_start_btn = Gtk.Button(label="Start Steam")
        self.start_steam_join_start_btn.add_css_class("suggested-action")
        self.start_steam_join_start_btn.add_css_class("warning-btn")
        attach_pointer_cursor(self.start_steam_join_start_btn)
        start_steam_btn_row.append(self.start_steam_join_start_btn)

        self.start_steam_join_box.append(start_steam_btn_row)

        self._start_steam_join_decision = None
        self._start_steam_join_loop = None

        start_steam_join_scrim_click = Gtk.GestureClick.new()
        start_steam_join_scrim_click.set_button(0)
        start_steam_join_scrim_click.connect(
            "pressed", lambda *_: self._finish_start_steam_join_consent(False)
        )
        self.start_steam_join_scrim.add_controller(start_steam_join_scrim_click)
        self.start_steam_join_cancel_btn.connect(
            "clicked", lambda *_: self._finish_start_steam_join_consent(False)
        )
        self.start_steam_join_start_btn.connect(
            "clicked", lambda *_: self._finish_start_steam_join_consent(True)
        )

        # ESC closes settings
        key = Gtk.EventControllerKey.new()
        key.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key)

        # startup overlay (extracted)
        build_startup_overlay(self, overlay)
        self._startup_presentation = StartupPresentationCoordinator(
            pending_notice=(
                self._server_companion_import_startup_notice()
                or self._companion_restart_phase2.pending_notice
            ),
            hide_startup=lambda: self._set_updating(False),
            maybe_show_update=lambda: self.update_ui.maybe_show(),
            blockers_visible=self._startup_notice_blockers_visible,
            show_notice=self.restart_learning_notice_ui.show,
        )
        self._connect_startup_notice_blockers()
        if self._settings_load_problem is not None:
            self.queue_app_notice(app_notices.settings_load_notice(self._settings_load_problem))
        self._settings_save_failure_handler = lambda: GLib.idle_add(self._on_settings_save_failed)
        settings_module.set_save_failure_handler(self._settings_save_failure_handler)

        # MAIN UI
        self.content_root.append(hr())

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.set_hexpand(True)
        root.set_vexpand(True)
        self.content_root.append(root)

        left_main_shell = Gtk.Overlay()
        left_main_shell.set_hexpand(True)
        left_main_shell.set_vexpand(True)
        self._search_area_overlay = left_main_shell
        root.append(left_main_shell)

        left_main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        left_main.set_hexpand(True)
        left_main.set_vexpand(True)
        left_main_shell.set_child(left_main)

        sidebar_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        sidebar_stack.set_size_request(SIDEBAR_WIDTH, -1)
        sidebar_stack.set_hexpand(False)
        sidebar_stack.set_vexpand(True)
        sidebar_stack.set_halign(Gtk.Align.START)
        left_main.append(sidebar_stack)

        sidebar_stack.append(build_sidebar_toolbar(self))

        sidebar_frame = build_sidebar(self, include_toolbar=False)
        self._install_header_mod_manager_button()
        try:
            self.refresh_status_btn.set_tooltip_text("Refresh all server status")
        except Exception:
            pass
        sidebar_stack.append(sidebar_frame)

        left_main.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        browser_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        browser_stack.set_hexpand(True)
        browser_stack.set_vexpand(True)
        left_main.append(browser_stack)

        self._search_area_overlay_margin_start = SIDEBAR_WIDTH + 1
        browser_stack.append(build_search_area(self))

        self._background_prepare_status_ui = BackgroundPrepareStatusUI(self)
        self.background_prepare_status = self._background_prepare_status_ui.build()
        browser_stack.append(self.background_prepare_status)

        main_shell = Gtk.Overlay()
        main_shell.set_hexpand(True)
        main_shell.set_vexpand(True)
        self.main_browser_box = main_shell
        browser_stack.append(main_shell)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main.set_hexpand(True)
        main.set_vexpand(True)
        main_shell.set_child(main)

        if DEBUG_UI:
            print("[UI] Column View enabled", flush=True)

        self.empty_label = Gtk.Label(label="No Servers Found.")
        self.empty_label.set_xalign(0.0)
        self.empty_label.set_wrap(True)
        self.empty_label.set_selectable(True)
        self.empty_label.set_margin_start(12)
        self.empty_label.set_margin_top(10)
        self.empty_label.set_margin_bottom(10)
        self.empty_label.add_css_class("dim-label")
        self.empty_label.set_visible(False)
        main.append(self.empty_label)

        self.store = Gio.ListStore.new(ServerObject)

        if ENABLE_LEGACY_GTK_SORT_MODEL:
            self.combined_filter = Gtk.CustomFilter.new(self._combined_filter_func, None)
            self.filter_model = Gtk.FilterListModel.new(self.store, self.combined_filter)
            enable_incremental_model_if_available(self.filter_model, "filter")

            self.sorter = Gtk.CustomSorter.new(self._sort_func, None)
            self.sort_model = Gtk.SortListModel.new(self.filter_model, self.sorter)
            enable_incremental_model_if_available(self.sort_model, "sort")

            self.selection = Gtk.NoSelection.new(self.sort_model)
        else:
            self.combined_filter = None
            self.filter_model = None
            self.sorter = None
            self.sort_model = None
            self.selection = None

        if PERF_LOG_ENABLED:
            print("[PERF] column view enabled", flush=True)
        self.column_view_store = Gio.ListStore.new(ServerObject)
        self.column_view_selection = Gtk.NoSelection.new(self.column_view_store)
        self.list_view, column_view_features = build_server_column_view(
            self.column_view_selection,
            self._on_fav_star_clicked,
            self._monitor_server_companion_for_obj,
            self._background_prepare_for_obj,
            self._join_row_for_obj,
            self._on_column_view_sort_header_clicked,
            self._is_server_companion_monitoring_obj,
            self._background_prepare_download_available,
            self._background_prepare_join_available,
            self._background_prepare_download_presentation,
            self._background_prepare_join_presentation,
            ubuntu_geometry=self._ubuntu_geometry,
            perf_metrics=(
                self._scroll_drag_factory_metrics
                if SCROLL_DRAG_PERF_ENABLED
                else None
            ),
            drag_light=(
                self._scroll_drag_light
                if SCROLL_DRAG_LIGHT_BIND_ENABLED
                else None
            ),
            bound_rows=self._browser_bound_rows,
        )
        self._set_background_download_column_visible(
            bool(self.settings.get("show_background_download_buttons", False))
        )
        refresh_column_view_sort_header_handlers(self.list_view)
        if PERF_LOG_ENABLED:
            enabled = []
            if column_view_features.get("column_separators"):
                enabled.append("column")
            if column_view_features.get("row_separators"):
                enabled.append("row")
            if enabled:
                print(f"[PERF] column view separators enabled: {', '.join(enabled)}", flush=True)

        self.scroller = Gtk.ScrolledWindow()
        self.scroller.add_css_class("dzll-browser-surface")
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_child(self.list_view)
        self.scroller.set_vexpand(True)
        self.scroller.set_hexpand(True)

        self.server_list_overlay = Gtk.Overlay()
        self.server_list_overlay.set_child(self.scroller)
        self.server_list_overlay.set_vexpand(True)
        self.server_list_overlay.set_hexpand(True)

        self.browser_toast_label = Gtk.Label()
        self.browser_toast_label.add_css_class("browser-toast")
        self.browser_toast_label.set_halign(Gtk.Align.START)
        self.browser_toast_label.set_valign(Gtk.Align.START)
        self.browser_toast_label.set_margin_start(0)
        self.browser_toast_label.set_margin_top(0)
        self.browser_toast_label.set_visible(False)
        try:
            self.browser_toast_label.set_can_target(False)
            self.browser_toast_label.set_can_focus(False)
        except Exception:
            pass
        self._browser_toast_timeout_id = 0
        self.server_list_overlay.add_overlay(self.browser_toast_label)

        main.append(self.server_list_overlay)

        self._visible_refresh_indicator = VisibleRefreshIndicator()
        main.append(self._visible_refresh_indicator.widget)
        DZLLWindow._build_news_ticker(self)
        try:
            vadj = self.scroller.get_vadjustment()
            if vadj:
                vadj.connect("value-changed", self._on_browser_scroll_value_changed)
        except Exception:
            pass
        self._install_browser_scrollbar_interaction_controller()

        self._server_companion_snapshot = None
        self._server_companion_obj = None
        self._server_companion_offline_since = None
        self._server_companion_restart_warning_fired = set()
        self._server_companion_poll_interval_secs = COMPANION_POLL_ONLINE_SECONDS
        self._server_companion_poll_timer_id = 0
        self._server_companion_poll_paused = False
        self._server_companion_poll_inflight = False
        self._server_companion_poll_token = 0
        self._server_companion_consecutive_offline_polls = 0
        self._server_companion_first_offline_strike_mono = None
        self._server_companion_recovery_confirmation_source_id = 0
        self._server_companion_recovery_confirmation_inflight = False
        self._server_companion_recovery_confirmation_nonce = 0
        self._server_companion_recovery_candidate = None
        self._server_companion_recovery_outage_sequence = 0
        self._server_companion_recovery_alert_suppressed = False
        self._server_companion_recovery_online_since = None
        self._server_companion_pending_recovery_alert = None
        self._server_companion_pending_recovery_alert_source_id = 0
        self._server_companion_visible_snapshot = None
        self._server_companion_observation_samples = deque(maxlen=5000)
        self._server_companion_phase2_first_accept_session_id = ""
        self._server_companion_phase2_logged_rejections = set()
        self._server_companion_connectivity = (
            DZLLWindow._create_server_companion_connectivity_guard(self)
        )
        self._pending_server_companion_obj = None
        self._server_companion_dock = ServerCompanionDockController(
            panel=lambda: getattr(self, "server_companion_panel", None),
            revealer=lambda: getattr(self, "server_companion_revealer", None),
            main_browser_box=lambda: self.main_browser_box,
            get_application=self.get_application,
            get_window_height=self.get_height,
            set_window_default_size=self.set_default_size,
            is_enabled=lambda: bool(self.settings.get("show_server_companion", False)),
            start_polling=lambda: self._start_server_companion_polling(),
            refresh_power_controls=lambda: self._refresh_server_companion_power_controls(),
            refresh_monitor_highlight=lambda: self._refresh_server_companion_monitor_highlight(),
        )
        self._server_companion_restart_alert_enabled = bool(
            self.settings.get("server_companion_restart_alert_enabled", False)
        )
        try:
            self._server_companion_alert_volume = max(
                0, min(100, int(self.settings.get(
                    "server_companion_alert_volume", server_companion_audio.DEFAULT_ALERT_VOLUME)))
            )
        except Exception:
            self._server_companion_alert_volume = server_companion_audio.DEFAULT_ALERT_VOLUME
        self._server_companion_alert_sound = server_companion_audio.normalize_alert_sound(
            self.settings.get("server_companion_alert_sound")
        )

        self.server_companion_panel = ServerCompanionPanel()
        self.server_companion_panel.set_on_clear(self.clear_server_companion)
        self.server_companion_panel.set_on_play_pause(self.toggle_server_companion_polling)
        self.server_companion_panel.set_on_join(self.join_server_companion)
        self.server_companion_panel.set_join_sensitivity_resolver(
            self._server_companion_join_sensitive,
        )
        self.server_companion_panel.set_on_restart_alert_toggled(self.set_server_companion_restart_alert_enabled)
        self.server_companion_panel.set_on_alert_sound_changed(self.set_server_companion_alert_sound)
        self.server_companion_panel.set_on_alert_volume_changed(self.set_server_companion_alert_volume)
        self.server_companion_panel.set_on_alert_test_clicked(self.test_server_companion_alert_sound)
        self.server_companion_panel.set_on_dock_toggle(self._server_companion_dock.toggle)
        self.server_companion_panel.set_on_power_off(lambda *_: self.set_server_companion_enabled(False))
        self.server_companion_panel.set_on_delete_learning(
            self._on_server_companion_delete_learning_clicked
        )
        self.server_companion_panel.set_docked(True)
        self.server_companion_panel.set_restart_alert_enabled(self._server_companion_restart_alert_enabled)
        self.server_companion_panel.set_alert_sound(self._server_companion_alert_sound)
        self.server_companion_panel.set_alert_volume(self._server_companion_alert_volume)

        self.server_companion_revealer = Gtk.Revealer()
        self.server_companion_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.server_companion_revealer.set_transition_duration(180)
        self.server_companion_revealer.set_reveal_child(False)
        self.server_companion_revealer.set_hexpand(False)
        self.server_companion_revealer.set_vexpand(True)
        self.server_companion_revealer.set_child(self.server_companion_panel)
        root.append(self.server_companion_revealer)

        self.set_server_companion_visible(bool(self.settings.get("show_server_companion", False)))

        self._update_sort_indicators()
        self._apply_titlebar_counts()
        self._start_browser_live_refresh()
        self._startup_update_idle_id = int(
            GLib.idle_add(self._begin_startup_update_from_idle) or 0
        )

    def _start_perf_diagnostics(self):
        perf = self._perf_diagnostics
        add = self._perf_diagnostic_source_ids.append
        add(int(GLib.timeout_add(PERF_STALL_INTERVAL_MS, perf.main_loop_stall_tick) or 0))
        add(int(GLib.timeout_add_seconds(1, perf.row_bind_tick) or 0))
        add(int(GLib.timeout_add_seconds(1, perf.sort_tick) or 0))
        add(int(GLib.timeout_add_seconds(1, perf.scroll_tick) or 0))
        add(int(GLib.timeout_add_seconds(1, perf.model_pending_tick) or 0))

    # ----------------------------
    # Titlebar counts
    # ----------------------------
    def _apply_titlebar_counts(self):
        show_master = bool(self.settings.get("show_counts_in_title_bar", False))
        show_servers = bool(self.settings.get("show_counts_servers_loaded", False))
        show_global = bool(self.settings.get("show_counts_global_players", False))

        if not show_master or (not show_servers and not show_global):
            self.set_title(self._base_title)
            return

        parts = []

        if show_servers:
            try:
                parts.append(f"Servers: {int(self.store.get_n_items())}")
            except Exception:
                parts.append("Servers: 0")

        if show_global:
            global_players = getattr(getattr(self, "_global_players_poller", None), "count", None)
            if isinstance(global_players, int):
                parts.append(f"Global Players: {int(global_players)}")
            else:
                parts.append("Global Players: --")

        suffix = " / ".join(parts)
        self.set_title(f"{self._base_title} — {suffix}")

    # ----------------------------
    # Steam Global Players
    # ----------------------------
    def _steam_global_players_startup_tick(self):
        self._steam_global_players_startup_source_id = 0
        self._global_players_poller.tick()
        return False

    # ----------------------------
    # Overlay
    # ----------------------------
    def _set_updating(self, is_updating: bool, text: str | None = None):
        if text:
            self.startup_label.set_text(text)
        self.startup_dimmer.set_visible(bool(is_updating))
        try:
            self.startup_spinner.set_spinning(bool(is_updating))
        except Exception:
            pass

    # ----------------------------
    # Shared mod-preparation overlay helpers (legacy names retained).
    # ----------------------------
    def _set_server_companion_join_status(
        self,
        message: str | None,
        flash: bool = False,
        *,
        transient: bool = True,
    ):
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None and hasattr(panel, "set_join_status"):
            panel.set_join_status(message, flash=flash, transient=transient)

    def _server_companion_join_sensitive(self, otherwise_joinable: bool) -> bool:
        return bool(
            otherwise_joinable
            and not shared_join_preparation_busy(self)
        )

    def _refresh_server_companion_join_sensitivity(self) -> bool:
        panel = getattr(self, "server_companion_panel", None)
        refresh = getattr(panel, "refresh_join_sensitivity", None)
        if not callable(refresh):
            return False
        refresh()
        return False

    def _show_steam_client_download_overlay(self, status: str = ""):
        self._mod_download_backend_active = "steam_client"
        self._steam_client_safe_cancel_requested = False
        self._steam_ugc_active_event = None
        try:
            self._steam_client_stop_waiting_event.clear()
        except Exception:
            self._steam_client_stop_waiting_event = threading.Event()
        self._steam_client_set_cancel_buttons(safe_cancel=False)
        self._set_server_companion_join_status("Checking/Updating Required Mods", flash=True)
        self._join_preparation_overlay_ui.show_preparing()
        self._join_popup_request(
            JoinPopupPhase.CHECKING,
            "Checking & Preparing Mods for Join...",
            backend="steam_client",
        )
        return False

    def _join_popup_attempt_id(self) -> int:
        pending_id = int(getattr(self, "_pending_join_attempt_id", 0) or 0)
        if pending_id:
            return pending_id
        active = getattr(getattr(self, "_join_attempts", None), "active", None)
        return int(getattr(active, "attempt_id", 0) or 0)

    def _join_popup_attempt_is_current(self, attempt_id: int) -> bool:
        current_id = self._join_popup_attempt_id()
        return int(attempt_id) == current_id

    def _commit_join_popup_presentation(self, state: JoinPopupPresentation) -> None:
        if state.phase in (JoinPopupPhase.DOWNLOADING, JoinPopupPhase.UPDATING):
            self._join_preparation_overlay_ui.render_active_text(state.text)
        else:
            self._steam_ugc_render_status(state.text)

    def _join_popup_enter_checking(self, attempt_id: int) -> bool:
        if not self._join_attempt_is_active(attempt_id):
            logger.debug(
                "Join %d stale popup callback rejected state=checking", attempt_id,
            )
            return False
        self._join_attempts.set_popup_state(attempt_id, "checking")
        self._join_log(attempt_id, "popup entered checking state")
        self._show_join_progress_overlay("Checking & Preparing Mods for Join...")
        return True

    def _join_popup_initialize_download_counter(self, attempt_id: int, mod_ids, *,
                                                backend: str) -> bool:
        initialized, total = self._join_attempts.initialize_download_counter(attempt_id, mod_ids)
        if not initialized:
            if not self._join_attempt_is_active(attempt_id):
                logger.debug(
                    "Join %d stale download counter initialization rejected",
                    attempt_id,
                )
            return False
        self._join_log(
            attempt_id,
            "download presentation counter initialized",
            backend=backend,
            total=total,
        )
        self._join_log(attempt_id, "fixed download work total", backend=backend, total=total)
        return True

    def _join_popup_note_genuine_transfer(self, attempt_id: int, mod_id: int, *,
                                          backend: str):
        result = self._join_attempts.note_genuine_mod_work(attempt_id, mod_id)
        if result.status == "stale":
            logger.debug(
                "Join %d stale download counter callback rejected mod_id=%d",
                attempt_id, int(mod_id),
            )
            return result
        if result.status in ("uninitialized", "not-in-work-set", "overflow"):
            self._join_log(
                attempt_id,
                "download display counter event rejected",
                backend=backend,
                mod_id=int(mod_id),
                reason=result.status,
                total=result.total,
            )
            return result
        if result.status == "assigned":
            self._join_log(
                attempt_id,
                "download display ordinal assigned",
                backend=backend,
                mod_id=int(mod_id),
                ordinal=result.assigned_ordinal,
                total=result.total,
            )
        elif result.status == "reused":
            self._join_log(
                attempt_id,
                "download display ordinal reused",
                backend=backend,
                mod_id=int(mod_id),
                ordinal=result.assigned_ordinal,
                displayed=result.display_ordinal,
                total=result.total,
            )
        elif result.status == "duplicate" and result.should_log_duplicate:
            self._join_log(
                attempt_id,
                "duplicate download display event suppressed",
                backend=backend,
                mod_id=int(mod_id),
                ordinal=result.display_ordinal,
                total=result.total,
            )
        if result.transition == "first":
            self._join_log(attempt_id, "genuine active-download display entered", backend=backend)
            self._join_log(attempt_id, "first genuine active mod", backend=backend, mod_id=int(mod_id))
        elif result.transition == "changed":
            self._join_log(attempt_id, "active mod changed", backend=backend, mod_id=int(mod_id))
        return result

    def _join_popup_show_launching(self, attempt_id: int) -> bool:
        active = self._join_attempts.active
        if active is None or active.attempt_id != int(attempt_id):
            logger.debug(
                "Join %d stale popup callback rejected state=launching", attempt_id,
            )
            return False
        if active.genuine_mod_work:
            state = "launching-downloaded"
            text = "All Mods Downloaded, Launching DayZ, Please Wait..."
            self._join_log(attempt_id, "all mod work completed")
            selection = "all downloaded"
        else:
            state = "launching-ready"
            text = "All Mods Ready, Launching DayZ, Please Wait..."
            self._join_log(attempt_id, "all mods ready without download")
            selection = "all ready"
        self._join_attempts.set_popup_state(attempt_id, state)
        self._join_log(attempt_id, "launching message selected", selection=selection)
        self._show_join_progress_overlay(text)
        return True

    def _join_popup_process_detected(self, attempt_id: int, process: str) -> bool:
        active = self._join_attempts.active
        if active is None or active.attempt_id != int(attempt_id):
            logger.debug(
                "Join %d stale popup callback rejected process=%r",
                attempt_id, process,
            )
            return False
        process = str(process)
        valid = process == "DayZ" or (process == "DayZ Launcher" and not active.skip_dayz_launcher)
        if not valid:
            return False
        if not self._join_attempts.close_popup(attempt_id, process):
            return False
        self._join_log(attempt_id, "popup closed with process reason", process=process)
        self._hide_join_preparation_overlay()
        return True

    def _join_popup_watcher_failure(self, attempt_id: int, reason: str) -> bool:
        if not self._join_attempt_is_active(attempt_id):
            logger.debug(
                "Join %d stale popup callback rejected state=watcher-error",
                attempt_id,
            )
            return False
        detail = str(reason or "DZLL did not detect DayZ starting.")
        logger.error("DayZ watcher failed: %s", detail)
        self._join_attempts.set_popup_state(attempt_id, "error")
        self._join_log(attempt_id, "watcher terminal failure", reason=detail)
        self._steam_ugc_render_status(detail, error=True)
        try:
            self.join_preparation_cancel_button.set_label("Close")
            self.join_preparation_cancel_button.set_tooltip_text(
                "Close this Join status."
            )
            self.join_preparation_cancel_button.set_sensitive(True)
            self.join_preparation_cancel_button.set_visible(True)
        except Exception:
            pass
        self._cleanup_join_attempt(attempt_id, "watcher terminal failure")
        return True

    def _join_popup_active_download_text(self, event: dict, *, current: int, total: int) -> str:
        name = (
            clean_display_mod_name(
                event.get("name"), event.get("id"), fallback=False,
            )
            or str(event.get("id") or "")
        )
        size = self._steam_ugc_format_size(event.get("total_bytes"))
        suffix = f" ({int(current)}/{int(total)})" if int(current) > 0 and int(total) > 0 else ""
        return f"Downloading Mod: {name} - {size}{suffix}"

    def _join_popup_request(self, phase: JoinPopupPhase, text: str, *,
                            backend: str | None = None, item_key=None,
                            immediate: bool = False, attempt_id: int | None = None) -> bool:
        owner_attempt_id = self._join_popup_attempt_id() if attempt_id is None else int(attempt_id or 0)
        state = JoinPopupPresentation(
            attempt_id=owner_attempt_id,
            backend=str(backend or getattr(self, "_mod_download_backend_active", "") or "join"),
            phase=phase,
            text=str(text or "").strip(),
            item_key=item_key,
        )
        if immediate:
            return self._join_popup_presentation.render_immediate(state)
        return self._join_popup_presentation.request(state)

    def _show_join_progress_overlay(self, status: str = ""):
        phase, text, immediate = JoinPreparationOverlayUI.join_progress_phase(status)
        try:
            self._set_updating(False)
        except Exception:
            pass
        self._join_preparation_overlay_ui.show_join_progress()
        try:
            self._join_popup_request(phase, text, backend="join", immediate=immediate)
        except Exception:
            pass
        return False

    def _hide_join_preparation_overlay(self):
        try:
            return self._join_preparation_overlay_ui._hide_join_preparation_overlay()
        finally:
            self._set_server_companion_join_status(None)

    def _join_preparation_cancel_clicked(self):
        active_join = getattr(getattr(self, "_join_attempts", None), "active", None)
        if active_join is not None and str(active_join.phase) in {"launching", "watching"}:
            self._join_log(
                active_join.attempt_id,
                "post-handoff Cancel callback ignored",
                phase=str(active_join.phase),
            )
            return None
        if (
            active_join is not None
            or bool(getattr(self, "_steam_ugc_worker_in_progress", False))
            or bool(getattr(self, "_mod_download_backend_active", ""))
        ):
            return self._steam_client_download_cancel_clicked(
                attempt_id=(
                    int(active_join.attempt_id)
                    if active_join is not None else None
                )
            )
        self._hide_join_preparation_overlay()
        return None

    # ----------------------------
    # Shared preparation run reset (legacy name retained)
    # ----------------------------
    def _reset_join_preparation_overlay(self):
        try:
            self._join_preparation_overlay_ui.stop_progress_timer()
            self._join_preparation_overlay_ui.set_layout_active(False)
            self._steam_ugc_active_event = None
            self._steam_client_safe_cancel_requested = False
            try:
                self._steam_client_stop_waiting_event.clear()
            except Exception:
                self._steam_client_stop_waiting_event = threading.Event()
            self._steam_client_set_cancel_buttons(safe_cancel=False)
        except Exception:
            pass
        return self._join_preparation_overlay_ui._reset_join_preparation_overlay()

    def _steam_client_set_cancel_buttons(self, safe_cancel: bool):
        try:
            self.join_preparation_cancel_button.set_label("Cancel")
            self.join_preparation_cancel_button.set_tooltip_text("Cancel download and unsubscribe unfinished mods.")
            self.join_preparation_cancel_button.set_sensitive(True)
        except Exception:
            pass
        try:
            btn = getattr(self, "_steam_client_open_downloads_btn", None)
            if btn is not None:
                btn.set_visible(False)
                btn.set_sensitive(False)
        except Exception:
            pass

    def _steam_client_download_cancel_clicked(self, attempt_id: int | None = None):
        active = getattr(getattr(self, "_join_attempts", None), "active", None)
        if attempt_id is not None and (
            active is None or int(active.attempt_id) != int(attempt_id)
        ):
            logger.debug(
                "Join %d stale Cancel callback rejected", int(attempt_id),
            )
            return None
        if bool(getattr(self, "_steam_client_safe_cancel_requested", False)):
            return self._steam_client_stop_waiting()

        self._steam_client_safe_cancel_requested = True
        try:
            self._join_preparation_cancel_event.set()
        except Exception:
            pass
        DZLLWindow._finish_start_steam_join_consent(
            self, False, always=False,
        )

        self._steam_client_set_cancel_buttons(safe_cancel=True)
        self._steam_ugc_render_cancelling()
        return None

    def _steam_client_stop_waiting(self):
        DZLLWindow._finish_start_steam_join_consent(
            self, False, always=False,
        )
        try:
            self._join_preparation_cancel_event.set()
        except Exception:
            pass
        try:
            self._steam_client_stop_waiting_event.set()
        except Exception:
            pass
        try:
            self._hide_join_preparation_overlay()
        except Exception:
            pass
        self._cleanup_active_join_attempt("stop waiting/cancel")
        return None

    def _steam_ugc_format_size(self, byte_count) -> str:
        try:
            total_bytes = int(byte_count or 0)
        except Exception:
            total_bytes = 0
        if total_bytes <= 0:
            return "Preparing download..."
        gib = 1024 * 1024 * 1024
        mib = 1024 * 1024
        if total_bytes >= gib:
            return f"{float(total_bytes) / float(gib):.1f} GB"
        return f"{round(float(total_bytes) / float(mib)):.0f} MB"

    def _steam_ugc_render_cancelling(self):
        try:
            attempt_id = self._join_popup_attempt_id()
            if attempt_id:
                self._join_attempts.set_popup_state(attempt_id, "error")
        except Exception:
            pass
        try:
            self._join_popup_presentation.invalidate_pending()
        except Exception:
            pass
        return self._join_preparation_overlay_ui.render_cancelling()

    def _steam_ugc_render_status(self, message: str, *, error: bool = False):
        text = str(message or "").strip()
        if not text:
            return False
        if error:
            try:
                attempt_id = self._join_popup_attempt_id()
                if attempt_id:
                    self._join_attempts.set_popup_state(attempt_id, "error")
            except Exception:
                pass
            try:
                self._join_popup_presentation.invalidate_pending()
            except Exception:
                pass
        self._join_preparation_overlay_ui.render_status(text, error=error)
        try:
            # Server Companion keeps a one-line status; the popup's wait
            # detail (second line) stays in the popup.
            self._set_server_companion_join_status(
                text.split("\n", 1)[0], flash=bool(error),
            )
        except Exception:
            pass
        return False

    def _steam_ugc_progress_from_worker(self, event: dict):
        try:
            presenter = getattr(self, "_join_preparation_presenter", None)
            if presenter is None:
                GLib.idle_add(self._steam_ugc_progress_to_overlay, dict(event or {}))
            else:
                progress_event = PreparationProgressEvent.from_authoritative_payload(event)
                GLib.idle_add(presenter.on_event, progress_event)
        except Exception:
            pass

    def _steam_ugc_progress_to_overlay(self, event: dict):
        if bool(getattr(self, "_steam_client_safe_cancel_requested", False)):
            return False
        if not isinstance(event, dict):
            return False

        try:
            origin_attempt_id = int(event.get("join_attempt_id") or 0)
        except Exception:
            origin_attempt_id = 0
        if origin_attempt_id > 0 and not self._join_attempt_is_active(origin_attempt_id):
            logger.debug(
                "Join %d stale download counter callback rejected",
                origin_attempt_id,
            )
            return False
        reducer = getattr(self, "_join_preparation_reducer", None)
        if reducer is None or reducer.operation_id != origin_attempt_id:
            reducer = PreparationPresentationReducer(
                operation_id=origin_attempt_id,
                is_current=self._join_attempt_is_active,
                initialise_counter=lambda ids: self._join_attempts.initialize_download_counter(
                    origin_attempt_id, ids,
                ),
                note_transfer=lambda mid: self._join_popup_note_genuine_transfer(
                    origin_attempt_id, mid, backend="steam_client",
                ),
                activity_tracker=self._join_popup_item_activity,
            )
            self._join_preparation_reducer = reducer
        progress_event = PreparationProgressEvent.from_authoritative_payload(event)
        reduction = reducer.apply(progress_event)
        outcome = reduction.activity
        if outcome is not None and outcome.should_log:
            mid = int(progress_event.item_id or 0)
            activity = self._join_popup_item_activity.get(origin_attempt_id, mid)
            fields = {
                "mod_id": mid,
                "source": str(event.get("event_source") or "ambiguous"),
                "request_attempted": bool(event.get("request_attempted", False)),
                "request_accepted": bool(event.get("request_accepted", False)),
                "installed_before": getattr(activity, "initial_classification", "ambiguous"),
                "bytes_advanced": bool(outcome.bytes_advanced),
                "reason": outcome.authorised_reason if outcome.presentation else outcome.suppressed_reason,
            }
            self._join_log(
                origin_attempt_id,
                "popup item presentation authorised" if outcome.presentation else "popup item presentation suppressed",
                **fields,
            )
        snapshot = reduction.snapshot
        if snapshot is not None:
            self._render_join_preparation_snapshot(snapshot)
        return False

    def _render_join_preparation_snapshot(self, snapshot):
        if snapshot.phase is JoinPopupPhase.ERROR:
            self._join_popup_presentation.invalidate_pending()
            self._steam_ugc_render_status(snapshot.stage_text, error=True)
            return
        if snapshot.current_item_id:
            size = self._steam_ugc_format_size(snapshot.item_total_bytes)
            suffix = (
                f" ({snapshot.current}/{snapshot.total})"
                if snapshot.current > 0 and snapshot.total > 0 else ""
            )
            text = f"Downloading Mod: {snapshot.current_mod_name} - {size}{suffix}"
            self._join_popup_presentation.request(JoinPopupPresentation(
                snapshot.operation_id, snapshot.backend, snapshot.phase, text,
                snapshot.current_item_id,
            ))
            self._steam_ugc_active_event = {
                "id": snapshot.current_item_id,
                "name": snapshot.current_mod_name,
                "total_bytes": snapshot.item_total_bytes,
            }
        else:
            text = snapshot.stage_text
            wait_detail = getattr(snapshot, "detail", "")
            if wait_detail:
                text = f"{text}\n{wait_detail}"
            self._join_popup_request(
                snapshot.phase, text, backend=snapshot.backend,
                immediate=snapshot.phase in (JoinPopupPhase.WAITING_STEAM, JoinPopupPhase.ERROR),
                attempt_id=snapshot.operation_id,
            )
        self._join_preparation_overlay_ui.render_progress(snapshot)

    def _open_steam_downloads(self):
        try:
            _steam_cmd = resolve_native_steam_cmd()
            if not _steam_cmd:
                print("[Steam client] Cannot open Steam Downloads: native Steam executable not found.", flush=True)
                return
            subprocess.Popen(
                [_steam_cmd, "steam://open/downloads"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as e:
            print(f"[Steam client] Failed to open Steam Downloads: {e}", flush=True)
        return None

    def _run_steam_client_install_with_stop_waiting(
            self, *args, stop_waiting_event=None, **kwargs):
        if stop_waiting_event is None:
            stop_waiting_event = self._steam_client_stop_waiting_event
        done = threading.Event()
        result = {"ok": False}

        def worker():
            try:
                result["ok"] = bool(self._run_steam_client_install_impl(*args, **kwargs))
            except Exception as e:
                result["error"] = e
            finally:
                done.set()

        threading.Thread(target=worker, daemon=True).start()

        while not done.is_set():
            try:
                if stop_waiting_event.is_set():
                    return False
            except Exception:
                pass
            done.wait(0.2)

        if "error" in result:
            raise result["error"]
        return bool(result.get("ok", False))

    # ----------------------------
    # Map dropdown update
    # ----------------------------
    def _set_map_choices(self, choices: list[str]):
        if not choices:
            choices = ["All Maps"]
        elif choices[0] == "All":
            choices = ["All Maps"] + list(choices[1:])
        try:
            old_idx = int(self.map_dropdown.get_selected())
        except Exception:
            old_idx = 0
        old_val = self.map_model.get_string(old_idx) if 0 <= old_idx < self.map_model.get_n_items() else "All Maps"
        if old_val == "All":
            old_val = "All Maps"

        n = self.map_model.get_n_items()
        self.map_model.splice(0, n, choices)

        new_idx = 0
        for i in range(self.map_model.get_n_items()):
            if self.map_model.get_string(i) == old_val:
                new_idx = i
                break
        try:
            self._push_filter_refresh_suppression()
            self.map_dropdown.set_selected(new_idx)
        except Exception:
            pass
        finally:
            self._pop_filter_refresh_suppression()

    # ----------------------------
    # Scroll
    # ----------------------------
    def _hide_browser_toast(self) -> bool:
        self._browser_toast_timeout_id = 0
        toast = getattr(self, "browser_toast_label", None)
        if toast is not None:
            try:
                toast.set_visible(False)
            except Exception:
                pass
        return False

    def _browser_toast_size(self, toast) -> tuple[int, int]:
        width = 84
        height = 30
        try:
            _min_w, nat_w, _min_base, _nat_base = toast.measure(Gtk.Orientation.HORIZONTAL, -1)
            _min_h, nat_h, _min_base, _nat_base = toast.measure(Gtk.Orientation.VERTICAL, -1)
            width = max(width, int(nat_w))
            height = max(height, int(nat_h))
        except Exception:
            pass
        return width, height

    def _position_browser_toast(self, source_widget=None, x=None, y=None) -> None:
        toast = getattr(self, "browser_toast_label", None)
        overlay = getattr(self, "server_list_overlay", None)
        if toast is None or overlay is None:
            return
        margin_x = 18
        margin_y = 18
        if source_widget is not None and x is not None and y is not None:
            try:
                ok, point = source_widget.compute_point(overlay, Graphene.Point().init(float(x), float(y)))
                if ok:
                    margin_x = int(round(float(point.x) + 10))
                    margin_y = int(round(float(point.y) + 10))
            except Exception:
                pass

        toast_w, toast_h = self._browser_toast_size(toast)
        try:
            overlay_w = int(overlay.get_width())
            overlay_h = int(overlay.get_height())
        except Exception:
            overlay_w = 0
            overlay_h = 0
        if overlay_w > 0:
            margin_x = max(0, min(margin_x, max(0, overlay_w - toast_w - 6)))
        if overlay_h > 0:
            margin_y = max(0, min(margin_y, max(0, overlay_h - toast_h - 6)))
        try:
            toast.set_margin_start(margin_x)
            toast.set_margin_top(margin_y)
        except Exception:
            pass

    def _show_browser_toast(self, text: str, timeout_ms: int = 700, source_widget=None, x=None, y=None) -> None:
        toast = getattr(self, "browser_toast_label", None)
        if toast is None:
            return
        tid = int(getattr(self, "_browser_toast_timeout_id", 0) or 0)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
            self._browser_toast_timeout_id = 0
        try:
            toast.set_text(str(text or ""))
            self._position_browser_toast(source_widget=source_widget, x=x, y=y)
            toast.set_visible(True)
        except Exception:
            return
        self._browser_toast_timeout_id = GLib.timeout_add(int(timeout_ms), self._hide_browser_toast)

    def _browser_vadjustment_value(self) -> float | None:
        try:
            vadj = self.scroller.get_vadjustment()
            if vadj is not None:
                return float(vadj.get_value())
        except Exception:
            pass
        return None

    def _install_browser_scrollbar_interaction_controller(self) -> bool:
        """Observe the native GTK4 scrollbar without claiming its events."""
        try:
            get_vscrollbar = getattr(self.scroller, "get_vscrollbar", None)
            scrollbar = get_vscrollbar() if callable(get_vscrollbar) else None
        except Exception:
            scrollbar = None
        if scrollbar is None:
            return False
        try:
            click_new = getattr(Gtk.GestureClick, "new", None)
            click = click_new() if callable(click_new) else Gtk.GestureClick()
        except Exception:
            return False
        try:
            click.set_button(1)
        except Exception:
            pass
        try:
            phase = getattr(getattr(Gtk, "PropagationPhase", None), "CAPTURE", None)
            set_phase = getattr(click, "set_propagation_phase", None)
            if phase is not None and callable(set_phase):
                set_phase(phase)
        except Exception:
            pass

        def connect_if_available(signal_name, callback):
            try:
                click.connect(signal_name, callback)
                return True
            except Exception:
                return False

        pressed_connected = connect_if_available(
            "pressed", self._on_browser_scrollbar_pressed
        )
        released_connected = connect_if_available(
            "released", self._on_browser_scrollbar_released
        )
        if not (pressed_connected and released_connected):
            return False
        connect_if_available("cancel", self._on_browser_scrollbar_cancelled)
        connect_if_available("stopped", self._on_browser_scrollbar_stopped)
        connect_if_available("unpaired-release", self._on_browser_scrollbar_unpaired_release)
        try:
            scrollbar.add_controller(click)
        except Exception:
            return False
        self._scrollbar_interaction_controller = click
        self._scrollbar_interaction_widget = scrollbar
        return True

    def _on_browser_scrollbar_pressed(self, *_args):
        state = self._scrollbar_interaction
        generation, began = state.begin(
            now=time.perf_counter(),
            adjustment_value=self._browser_vadjustment_value(),
        )
        if not began:
            return
        factory_metrics = getattr(self, "_scroll_drag_factory_metrics", None)
        if factory_metrics is not None:
            factory_metrics.begin(generation)
        drag_light = getattr(self, "_scroll_drag_light", None)
        if drag_light is not None:
            drag_light.begin(generation)
        self._scroll_drag_factory_snapshot = None
        self._browser_live_scroll_active_until = (
            time.monotonic() + BROWSER_LIVE_SCROLL_PAUSE_SECONDS
        )
        self._scroll_drag_adjustment_total = 0.0
        self._scroll_drag_adjustment_max = 0.0
        self._scroll_drag_deferred_applied = {}
        self._scroll_drag_popup_suppression_start = required_mods_popup_suppression_count()
        self._scroll_drag_popup_closed = int(set_required_mods_popup_suppressed(True))
        self._cancel_browser_scrollbar_watchdog()
        try:
            self._scrollbar_interaction_watchdog_id = GLib.timeout_add(
                SCROLLBAR_INTERACTION_WATCHDOG_MS,
                self._on_browser_scrollbar_watchdog,
                generation,
            )
        except Exception:
            self._scrollbar_interaction_watchdog_id = 0

    def _on_browser_scrollbar_released(self, *_args):
        self._settle_browser_scrollbar_interaction("release")

    def _on_browser_scrollbar_cancelled(self, *_args):
        self._settle_browser_scrollbar_interaction("cancel")

    def _on_browser_scrollbar_stopped(self, *_args):
        # GtkGestureClick::stopped means its time/distance threshold was
        # exceeded, which is expected during a real thumb drag. The release,
        # cancel, unpaired-release, unmap or watchdog remains authoritative.
        return None

    def _on_browser_scrollbar_unpaired_release(self, *_args):
        self._settle_browser_scrollbar_interaction("unpaired-release")

    def _on_browser_scrollbar_unmap(self, *_args):
        self._settle_browser_scrollbar_interaction("unmap")

    def _on_browser_scrollbar_watchdog(self, generation: int):
        self._scrollbar_interaction_watchdog_id = 0
        self._settle_browser_scrollbar_interaction("watchdog", generation=generation)
        return False

    def _cancel_browser_scrollbar_watchdog(self) -> None:
        source_id = int(getattr(self, "_scrollbar_interaction_watchdog_id", 0) or 0)
        self._scrollbar_interaction_watchdog_id = 0
        if not source_id:
            return
        try:
            GLib.source_remove(source_id)
        except Exception:
            pass

    def _defer_browser_scrollbar_work(self, category: str, work) -> bool:
        state = getattr(self, "_scrollbar_interaction", None)
        if state is None or not state.active:
            return False
        return state.defer(category, work, generation=state.generation)

    def _drain_browser_scrollbar_work(self, settlement) -> None:
        for category, work in settlement.deferred_work.items():
            applied = False
            try:
                if category == "browser-live-results":
                    token, target_keys, results = work
                    self._apply_browser_live_results(
                        token,
                        target_keys,
                        results,
                        _from_scroll_settle=True,
                    )
                    applied = True
            except Exception:
                applied = False
            if applied:
                counts = self._scroll_drag_deferred_applied
                counts[category] = int(counts.get(category, 0) or 0) + 1

    def _print_scroll_drag_summary(self, settlement, final_value, settle_latency) -> None:
        if not SCROLL_DRAG_PERF_ENABLED:
            return
        suppressed = max(
            0,
            required_mods_popup_suppression_count()
            - int(getattr(self, "_scroll_drag_popup_suppression_start", 0) or 0),
        )
        applied = sum(self._scroll_drag_deferred_applied.values())
        print(
            format_scroll_drag_summary(
                settlement,
                final_value,
                settle_latency,
                applied=applied,
                popup_closed=self._scroll_drag_popup_closed,
                popup_suppressed=suppressed,
                adjustment_total=self._scroll_drag_adjustment_total,
                adjustment_max=self._scroll_drag_adjustment_max,
            ),
            flush=True,
        )
        factory_line = format_scroll_drag_factory_summary(
            getattr(self, "_scroll_drag_factory_snapshot", None),
            light_enabled=SCROLL_DRAG_LIGHT_BIND_ENABLED,
        )
        if factory_line:
            print(factory_line, flush=True)

    def _settle_browser_scrollbar_interaction(
        self,
        reason: str,
        *,
        generation: int | None = None,
    ) -> bool:
        state = getattr(self, "_scrollbar_interaction", None)
        if state is None or not state.active:
            return False
        current_generation = state.generation if generation is None else int(generation)
        if not state.request_settle(generation=current_generation):
            return False
        settle_started = time.perf_counter()
        settlement = state.settle(
            reason=reason,
            now=settle_started,
            generation=current_generation,
        )
        if settlement is None:
            return False
        # State is inactive before popup restoration or deferred work is drained.
        self._cancel_browser_scrollbar_watchdog()
        drag_light = getattr(self, "_scroll_drag_light", None)
        if drag_light is not None:
            drag_light.deactivate(settlement.generation)
        set_required_mods_popup_suppressed(False)
        factory_metrics = getattr(self, "_scroll_drag_factory_metrics", None)
        if drag_light is not None:
            drag_light.refresh_bound_cells(
                factory_metrics if SCROLL_DRAG_PERF_ENABLED else None
            )
        self._scroll_drag_factory_snapshot = (
            factory_metrics.settle(settlement.generation)
            if factory_metrics is not None
            else None
        )
        final_value = self._browser_vadjustment_value()
        if settlement.reason != "shutdown":
            self._drain_browser_scrollbar_work(settlement)
        self._print_scroll_drag_summary(
            settlement,
            final_value,
            time.perf_counter() - settle_started,
        )
        return True

    def _on_browser_scroll_value_changed(self, *_args):
        drag_state = getattr(self, "_scrollbar_interaction", None)
        drag_active = bool(drag_state is not None and drag_state.active)
        start = time.perf_counter() if (PERF_LOG_ENABLED or (SCROLL_DRAG_PERF_ENABLED and drag_active)) else None
        try:
            if drag_active:
                value = self._browser_vadjustment_value()
                if value is not None:
                    drag_state.record_adjustment(
                        value,
                        generation=drag_state.generation,
                        now=(start if SCROLL_DRAG_PERF_ENABLED else None),
                    )
            if time.monotonic() < float(getattr(self, "_programmatic_scroll_to_top_active_until", 0.0) or 0.0):
                if DEBUG_COLUMN_SORT:
                    print("[COLUMN-SORT] ignore adjustment during programmatic top-scroll", flush=True)
                return
            tid = int(getattr(self, "_scroll_to_top_idle_id", 0) or 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                self._scroll_to_top_idle_id = 0
            self._browser_live_scroll_active_until = time.monotonic() + BROWSER_LIVE_SCROLL_PAUSE_SECONDS
            self._invalidate_browser_live_targets()
            if FAST_SCROLL_RENDER_ENABLED:
                self._queue_fast_scroll_full_refresh()
        finally:
            if start is not None:
                duration = time.perf_counter() - start
                if SCROLL_DRAG_PERF_ENABLED and drag_active:
                    self._scroll_drag_adjustment_total += duration
                    self._scroll_drag_adjustment_max = max(
                        self._scroll_drag_adjustment_max,
                        duration,
                    )
                self._perf_diagnostics.note_scroll(duration)

    def _queue_fast_scroll_full_refresh(self):
        if int(getattr(self, "_fast_scroll_render_refresh_id", 0) or 0):
            return

        def finish_after_scroll_idle():
            now = time.monotonic()
            if now < float(getattr(self, "_browser_live_scroll_active_until", 0.0) or 0.0):
                return True
            for row in list(getattr(self, "_row_widgets", ()) or ()):
                try:
                    row.full_render_bound()
                except Exception:
                    pass
            self._fast_scroll_render_refresh_id = 0
            return False

        try:
            self._fast_scroll_render_refresh_id = GLib.timeout_add(250, finish_after_scroll_idle)
        except Exception:
            self._fast_scroll_render_refresh_id = 0

    def _queue_scroll_to_top(self, reason: str = "unknown"):
        self._force_scroll_to_top_after_rebuild(reason=reason)

    def _force_scroll_to_top_after_rebuild(
        self,
        reason: str = "",
        sort_generation: int | None = None,
        delay_ms: int = 0,
    ):
        tid = int(getattr(self, "_scroll_to_top_idle_id", 0) or 0)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
            self._scroll_to_top_idle_id = 0
        self._programmatic_scroll_to_top_active_until = time.monotonic() + 0.35
        if DEBUG_COLUMN_SORT:
            print(
                f"[COLUMN-SORT] scroll top queued reason={reason} generation={sort_generation}",
                flush=True,
            )
        try:
            if delay_ms > 0:
                self._scroll_to_top_idle_id = GLib.timeout_add(
                    delay_ms, self._scroll_to_top, reason, sort_generation
                )
            else:
                self._scroll_to_top_idle_id = GLib.idle_add(
                    self._scroll_to_top, reason, sort_generation
                )
        except Exception:
            self._scroll_to_top_idle_id = 0

    def _scroll_to_top(self, reason: str = "", sort_generation: int | None = None):
        self._scroll_to_top_idle_id = 0
        if sort_generation is not None and sort_generation != self._sort_generation:
            if DEBUG_COLUMN_SORT:
                print(
                    f"[COLUMN-SORT] scroll top skipped reason={reason} "
                    f"generation={sort_generation} current={self._sort_generation}",
                    flush=True,
                )
            return False
        self._programmatic_scroll_to_top_active_until = time.monotonic() + 0.35
        flags = 0
        try:
            flags = Gtk.ListScrollFlags(0)
        except Exception:
            pass
        scroll_to = getattr(getattr(self, "list_view", None), "scroll_to", None)
        if callable(scroll_to):
            pos = 0
            try:
                count = int(getattr(self, "column_view_store", None).get_n_items())
            except Exception:
                count = 0
            if not (0 <= pos < count):
                self._sort_debug.note_scroll_to_skipped(pos, count, "out_of_range")
                self._set_scroller_to_top()
                try:
                    self._scroll_to_top_idle_id = GLib.idle_add(
                        self._scroll_to_top_final, reason, sort_generation
                    )
                except Exception:
                    self._scroll_to_top_idle_id = 0
                return False
            try:
                scroll_to(pos, None, flags, None)
            except TypeError:
                try:
                    scroll_to(pos, flags, None)
                except Exception:
                    pass
            except Exception:
                pass
        self._set_scroller_to_top()
        try:
            self._scroll_to_top_idle_id = GLib.idle_add(
                self._scroll_to_top_final, reason, sort_generation
            )
        except Exception:
            self._scroll_to_top_idle_id = 0
        if DEBUG_COLUMN_SORT:
            print(f"[COLUMN-SORT] scroll top applied reason={reason}", flush=True)
        return False

    def _scroll_to_top_final(self, reason: str = "", sort_generation: int | None = None):
        self._scroll_to_top_idle_id = 0
        if sort_generation is not None and sort_generation != self._sort_generation:
            if DEBUG_COLUMN_SORT:
                print(
                    f"[COLUMN-SORT] scroll top final skipped reason={reason} "
                    f"generation={sort_generation} current={self._sort_generation}",
                    flush=True,
                )
            return False
        self._programmatic_scroll_to_top_active_until = time.monotonic() + 0.2
        self._set_scroller_to_top()
        if DEBUG_COLUMN_SORT:
            print(f"[COLUMN-SORT] scroll top final correction reason={reason}", flush=True)
        return False

    def _set_scroller_to_top(self):
        try:
            vadj = self.scroller.get_vadjustment()
            if vadj:
                lower = 0.0
                try:
                    lower = float(vadj.get_lower())
                except Exception:
                    lower = 0.0
                vadj.set_value(lower)
        except Exception:
            pass

    def open_mods_manager(self):
        try:
            self._settings_ui.open_mods_manager()
        except Exception as e:
            print(f"[MODS UI] Failed to open mods manager: {e}")

    def _install_header_mod_manager_button(self):
        if getattr(self, "mod_manager_header_btn", None) is not None:
            return
        refresh_btn = getattr(self, "refresh_status_btn", None)
        if refresh_btn is None:
            return
        try:
            parent = refresh_btn.get_parent()
        except Exception:
            parent = None
        if parent is None:
            return

        btn = Gtk.Button()
        btn.set_can_focus(False)
        btn.add_css_class("flat")
        btn.set_child(Gtk.Image.new_from_icon_name("view-list-symbolic"))
        btn.set_tooltip_text("Manage installed mods")
        btn.connect("clicked", lambda *_: self.open_mods_manager())
        attach_pointer_cursor(btn)
        try:
            parent.append(btn)
            self.mod_manager_header_btn = btn
        except Exception:
            pass

    def _on_close_request(self, *_args):
        self._shutdown_cleanup()
        return False

    def _remove_construction_sources(self):
        try:
            cleanup_column_view_construction_sources(getattr(self, "list_view", None))
        except Exception:
            pass
        source_attrs = (
            "_steam_global_players_startup_source_id",
            "_steam_global_players_poll_source_id",
            "_news_startup_source_id",
            "_settings_init_idle_id",
            "_startup_update_idle_id",
        )
        source_ids = []
        for name in source_attrs:
            source_ids.append(int(getattr(self, name, 0) or 0))
            setattr(self, name, 0)
        source_ids.extend(
            int(value or 0)
            for value in tuple(getattr(self, "_perf_diagnostic_source_ids", ()) or ())
        )
        self._perf_diagnostic_source_ids = []

        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            for name in (
                "_empty_breathe_timer_id",
                "_empty_clock_timer_id",
                "_restart_countdown_colon_timer_id",
                "_join_status_flash_timer_id",
                "_join_status_clear_timer_id",
            ):
                source_ids.append(int(getattr(panel, name, 0) or 0))
                setattr(panel, name, 0)

        for source_id in source_ids:
            if not source_id:
                continue
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass

    def _shutdown_cleanup(self):
        if getattr(self, "_shutdown_cleanup_done", False):
            return
        self._shutdown_cleanup_done = True
        real_ping = getattr(self, "_real_ping", None)
        if real_ping is not None:
            try:
                real_ping.shutdown()
            except Exception:
                pass
        save_failure_handler = getattr(self, "_settings_save_failure_handler", None)
        if save_failure_handler is not None:
            settings_module.clear_save_failure_handler(save_failure_handler)
        DZLLWindow._cancel_startup_row_batches(self, "shutdown")
        mod_suggestions = getattr(self, "_mod_suggestions", None)
        if mod_suggestions is not None:  # absent if construction failed before it was built
            mod_suggestions.invalidate()
        mod_suggestion_popover = getattr(self, "_mod_suggestion_popover", None)
        if mod_suggestion_popover is not None:  # absent if construction failed before it was built
            try:
                mod_suggestion_popover.cancel_refresh()
            except Exception:
                pass
        DZLLWindow._cancel_search_filter_debounce(self)
        self._server_mod_cache_generation = int(getattr(self, "_server_mod_cache_generation", 0) or 0) + 1
        try:
            self._dayz_watch_shutdown_event.set()
        except Exception:
            pass
        try:
            self._finish_start_steam_join_consent(False, always=False)
        except Exception:
            logger.exception("Could not terminate Steam-start consent during shutdown")
        DZLLWindow._remove_construction_sources(self)
        self._background_prepare_ui_generation = int(
            getattr(self, "_background_prepare_ui_generation", 0) or 0
        ) + 1
        reap_recovery_source = int(
            getattr(self, "_preparation_reap_recovery_source_id", 0) or 0
        )
        if reap_recovery_source:
            try:
                GLib.source_remove(reap_recovery_source)
            except Exception:
                pass
            self._preparation_reap_recovery_source_id = 0
        self._preparation_reap_recovery_generation = 0
        queue = getattr(self, "_background_prepare_queue", None)
        try:
            transition = queue.shutdown() if queue is not None else None
        except Exception:
            logger.exception("Background preparation shutdown failed")
            transition = None
        controller = (
            transition.controller_to_cancel
            if transition is not None and transition.controller_to_cancel is not None
            else getattr(self, "_background_prepare_controller", None)
        )
        if controller is not None:
            try:
                controller.cancel()
            except Exception:
                pass
        try:
            gate = preparation_operation_gate(self)
            if gate.try_recover_reap_failure() and queue is not None:
                queue.clear_reap_block()
        except Exception:
            logger.exception("Steam helper reap recovery check failed during shutdown")
        try:
            self._settle_browser_scrollbar_interaction("shutdown")
        except Exception:
            pass
        drag_light = getattr(self, "_scroll_drag_light", None)
        if drag_light is not None:
            try:
                drag_light.clear()
            except Exception:
                pass

        try:
            active = self._join_attempts.close("application shutdown")
            if active is not None:
                self._join_popup_item_activity.clear_attempt(active.attempt_id)
                self._clear_join_pending_state(active.attempt_id)
        except Exception:
            pass
        join_overlay_ui = getattr(self, "_join_preparation_overlay_ui", None)
        if join_overlay_ui is not None:  # absent if construction failed before it was built
            try:
                join_overlay_ui.stop_progress_timer()
            except Exception:
                pass

        try:
            self._startup_presentation.begin_shutdown()
        except Exception:
            pass

        try:
            guard = getattr(self, "_server_companion_connectivity", None)
            if guard is not None:
                guard.shutdown()
        except Exception:
            pass

        try:
            self._record_server_companion_monitor_ended(
                "shutdown", source="application_shutdown"
            )
        except Exception:
            pass

        try:
            DZLLWindow._finish_companion_restart_learning_load_for_shutdown(self)
        except Exception:
            pass

        try:
            runtime = getattr(self, "_companion_restart_phase2", None)
            if runtime is not None:
                runtime.shutdown(wall_at=time.time(), monotonic_at=time.monotonic())
        except Exception:
            pass

        try:
            self._stop_server_companion_polling()
        except Exception:
            pass

        try:
            self._stop_browser_live_refresh()
        except Exception:
            pass
        try:
            bound_rows = getattr(self, "_browser_bound_rows", None)
            if bound_rows is not None:
                bound_rows.clear()
        except Exception:
            pass
        try:
            indicator = getattr(self, "_visible_refresh_indicator", None)
            if indicator is not None:
                indicator.cleanup()
        except Exception:
            pass
        try:
            news_feed = getattr(self, "_news_feed", None)
            if news_feed is not None:
                news_feed.shutdown()
            news_ticker = getattr(self, "_news_ticker", None)
            if news_ticker is not None:
                news_ticker.cleanup()
        except Exception:
            pass
        try:
            DZLLWindow._log_a2s_sweep_terminal(self, "cancelled")
            self._startup_live_generation = int(getattr(self, "_startup_live_generation", 0) or 0) + 1
        except Exception:
            pass
        try:
            timeout_id = int(getattr(self, "_startup_warmup_timeout_id", 0) or 0)
            if timeout_id:
                GLib.source_remove(timeout_id)
            self._startup_warmup_timeout_id = 0
        except Exception:
            pass
        try:
            self._status_refresh.cancel()
        except Exception:
            pass

        try:
            self._server_companion_dock.destroy_undocked_window(reattach=False)
        except Exception:
            pass

        try:
            cancel_event = getattr(self, "_join_preparation_cancel_event", None)
            if isinstance(cancel_event, threading.Event):
                cancel_event.set()
        except Exception:
            pass

        try:
            if getattr(self, "_discord", None):
                self._discord.clear()
                self._discord.disconnect()
        except Exception:
            pass

        try:
            update_ui = getattr(self, "update_ui", None)
            if update_ui is not None:
                update_ui.shutdown()
        except Exception:
            pass

        try:
            direct_connect_ui = getattr(self, "direct_connect_ui", None)
            if direct_connect_ui is not None:
                direct_connect_ui.shutdown()
        except Exception:
            pass

        for name in ("_executor", "_db_executor", "_update_executor", "_hi_executor", "_browser_live_executor", "_startup_live_executor"):
            try:
                executor = getattr(self, name, None)
                if executor:
                    executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    # ----------------------------
    # Server companion panel
    # ----------------------------
    def set_server_companion_visible(self, visible: bool):
        visible = bool(visible)
        dock = self._server_companion_dock
        if visible:
            dock.dock()
            try:
                self.main_browser_box.set_size_request(int(WINDOW_DEFAULT_SIZE[0]) - int(SIDEBAR_WIDTH), -1)
            except Exception:
                pass
            self.server_companion_revealer.set_visible(True)
            self.server_companion_revealer.set_reveal_child(True)
            self._restore_server_companion_if_enabled()
            self._start_server_companion_polling()
        else:
            dock.cancel_post_undock_shrink()
            if not bool(dock.docked):
                dock.destroy_undocked_window(reattach=True)
            self.server_companion_revealer.set_reveal_child(False)
            self.server_companion_revealer.set_visible(False)
            dock.collapse_dock_space()
            self._record_server_companion_monitor_ended(
                "paused", source="companion_visibility_hidden"
            )
            self._stop_server_companion_polling()
        self._refresh_server_companion_monitor_highlight()
        self._refresh_server_companion_power_controls()

    def _refresh_server_companion_power_controls(self):
        toggle_btn = getattr(self, "server_companion_toggle_btn", None)
        if toggle_btn is None:
            return

        enabled = bool(self.settings.get("show_server_companion", False))
        toggle_btn.set_tooltip_text(
            "Turn off Server Companion" if enabled else "Turn on Server Companion"
        )
        dot = getattr(self, "server_companion_toggle_dot", None)
        if dot is not None:
            dot.set_visible(enabled)

    def _on_server_companion_toggle_clicked(self, *_args):
        if bool(self._server_companion_dock.reparenting):
            return
        enabled = bool(self.settings.get("show_server_companion", False))
        self.set_server_companion_enabled(not enabled)

    def set_server_companion_enabled(self, enabled: bool):
        enabled = bool(enabled)
        self.settings["show_server_companion"] = enabled
        try:
            save_settings(self.settings)
        except Exception:
            pass

        widget = getattr(self, "_settings_widgets", {}).get("show_server_companion")
        if widget is not None:
            old_guard = bool(getattr(self, "_settings_update_guard", False))
            try:
                self._settings_update_guard = True
                widget.set_active(enabled)
            except Exception:
                pass
            finally:
                self._settings_update_guard = old_guard

        self.set_server_companion_visible(enabled)

    def _server_companion_identity_for_obj(self, obj: ServerObject | None) -> tuple[str, int] | None:
        if not isinstance(obj, ServerObject):
            return None
        ip = str(getattr(obj, "ip", "") or "").strip()
        try:
            gport = int(getattr(obj, "gport", 0) or 0)
        except Exception:
            gport = 0
        if not ip or gport <= 0:
            return None
        return ip, gport

    def _is_server_companion_monitoring_obj(self, obj: ServerObject | None) -> bool:
        if not bool(self.settings.get("show_server_companion", False)):
            return False
        current = self._server_companion_identity_for_obj(getattr(self, "_server_companion_obj", None))
        candidate = self._server_companion_identity_for_obj(obj)
        return current is not None and current == candidate

    def _refresh_server_companion_monitor_highlight(self):
        try:
            refresh = getattr(getattr(self, "list_view", None), "refresh_monitor_highlights", None)
            if callable(refresh):
                refresh()
        except Exception:
            pass

    def _debug_server_companion_alert(self, message: str):
        if not DEBUG_SC_ALERTS:
            return
        try:
            print(f"[SC-ALERT] {message}", flush=True)
        except Exception:
            pass

    def _server_companion_alert_server_label(self, snapshot: dict | None = None) -> str:
        snapshot = snapshot if isinstance(snapshot, dict) else getattr(self, "_server_companion_snapshot", None)
        if not isinstance(snapshot, dict):
            snapshot = {}
        name = str(snapshot.get("name") or "").strip() or "<unknown>"
        ip = str(snapshot.get("ip") or "").strip()
        qport = str(snapshot.get("qport") or "").strip()
        address = f"{ip}:{qport}" if ip and qport else (ip or "<unknown>")
        return f"{name} ({address})"

    def _restore_server_companion_if_enabled(self):
        if not bool(getattr(self, "_server_companion_rows_loaded", False)):
            return
        if getattr(self, "_server_companion_snapshot", None) is not None:
            return
        if not bool(self.settings.get("show_server_companion", False)):
            return
        panel = getattr(self, "server_companion_panel", None)
        if panel is None or panel.get_root() is None:
            return
        data = getattr(self, "_last_server_companion_saved", None)
        if not data:
            return
        obj = server_companion_state.obj_from_persisted(
            data,
            key_for=fav_key,
            objects_by_key=self._obj_by_key,
            favorites=self.favorites,
            last_played=self.last_played,
        )
        if obj is None:
            return
        self.set_server_companion_server(obj, persist=False)

    def _companion_authority_work_pending(self, key) -> bool:
        """R8: a learning rebuild or ordered learning work is pending for ``key``."""

        runtime = getattr(self, "_companion_restart_phase2", None)
        probe = getattr(runtime, "authority_work_pending", None)
        if not key or not callable(probe):
            return False
        try:
            return probe(key) is True
        except Exception:
            return False

    def _companion_authority_intake_paused(self, key) -> bool:
        """R8a: learning intake for ``key`` is paused while its backlog drains."""

        runtime = getattr(self, "_companion_restart_phase2", None)
        probe = getattr(runtime, "authority_intake_paused", None)
        if not key or not callable(probe):
            return False
        try:
            return probe(key) is True
        except Exception:
            return False

    def _run_when_companion_authority_current(self, key, callback):
        """R8: run ``callback`` now, or in order once ``key``'s learning rebuilds are installed.

        Returns True when it ran immediately and False when it was queued.
        Without a background-capable runtime (or without a key) it always
        runs immediately.  R8a: returns None when the runtime refused it
        (backlog at its bound); it is then dropped, never run against stale
        learning state.
        """

        runtime = getattr(self, "_companion_restart_phase2", None)
        schedule = getattr(runtime, "when_authority_current", None)
        if (
            not key
            or not callable(schedule)
            or not DZLLWindow._companion_authority_work_pending(self, key)
        ):
            callback()
            return True
        try:
            return schedule(key, callback) is True
        except Exception as exc:
            self._debug_server_companion_alert(
                f"restart-learning ordered work refused; dropped: {exc!r}"
            )
            return None

    def _companion_session_pending_durability(self, key) -> bool:
        runtime = getattr(self, "_companion_restart_phase2", None)
        probe = getattr(runtime, "monitoring_session_pending_durability", None)
        if not callable(probe):
            return False
        try:
            return bool(probe(key))
        except Exception:
            return False

    def _start_companion_restart_learning_load(self, loader) -> None:
        """Run ``loader`` on a dedicated thread; install the result on GTK."""

        self._companion_learning_load_lock = threading.Lock()
        self._companion_learning_load_result = None
        self._companion_learning_load_installed = False

        def run() -> None:
            try:
                result = loader()
            except Exception as exc:
                logger.exception("Server Companion restart-learning load failed")
                result = (
                    None,
                    Phase2RestartRuntime.disabled_for_startup_failure(
                        active_path=COMPANION_RESTART_LEARNING_PHASE2_PATH,
                        error=f"{type(exc).__name__}: {exc}",
                    ),
                )
            with self._companion_learning_load_lock:
                self._companion_learning_load_result = result
            try:
                GLib.idle_add(DZLLWindow._install_companion_restart_learning, self)
            except Exception:
                logger.exception("Server Companion restart-learning install scheduling failed")

        thread = threading.Thread(
            target=run, name="dzll-companion-learning-load", daemon=True
        )
        self._companion_learning_load_thread = thread
        thread.start()

    def _take_companion_restart_learning_load(self):
        lock = getattr(self, "_companion_learning_load_lock", None)
        if lock is None:
            return None
        with lock:
            if self._companion_learning_load_installed:
                return None
            result = self._companion_learning_load_result
            if result is None:
                return None
            self._companion_learning_load_installed = True
            self._companion_learning_load_result = None
            return result

    def _install_companion_restart_learning(self) -> bool:
        """GTK thread: replace the loading placeholder with the loaded runtime."""

        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            DZLLWindow._discard_companion_restart_learning_load(self)
            return False
        result = DZLLWindow._take_companion_restart_learning_load(self)
        if result is None:
            return False
        import_result, runtime = result
        self._companion_import_startup_result = import_result
        self._companion_restart_phase2 = runtime
        DZLLWindow._enable_companion_background_persistence(self)
        # Settings was built before the loader applied any pending import or
        # deletion, so its pending line and button states are stale until
        # refreshed here.
        controller = getattr(self, "companion_learning_transfer", None)
        if controller is not None:
            try:
                controller.refresh_pending_state()
            except Exception as exc:
                self._debug_server_companion_alert(
                    f"learning transfer pending refresh failed safely: {exc!r}"
                )
        notice = None
        try:
            notice = self._server_companion_import_startup_notice() or runtime.pending_notice
        except Exception as exc:
            self._debug_server_companion_alert(
                f"restart-learning startup notice failed safely: {exc!r}"
            )
        coordinator = getattr(self, "_startup_presentation", None)
        if (
            notice is not None
            and coordinator is not None
            and coordinator.pending_notice is None
            and not coordinator.notice_showing
        ):
            coordinator.pending_notice = notice
            try:
                coordinator.try_show_notice()
            except Exception:
                pass
        try:
            if (
                getattr(self, "_server_companion_poll_timer_id", 0)
                and self._server_companion_should_poll()
            ):
                key = self._server_companion_restart_learning_key()
                if key:
                    self._record_server_companion_monitor_started(key)
            self._refresh_server_companion_restart_learning_summary()
        except Exception as exc:
            self._debug_server_companion_alert(
                f"restart-learning install refresh failed safely: {exc!r}"
            )
        return False

    def _discard_companion_restart_learning_load(self) -> None:
        """Shutdown: close a runtime that was loaded but never installed."""

        result = DZLLWindow._take_companion_restart_learning_load(self)
        if result is None:
            return
        _import_result, runtime = result
        try:
            runtime.shutdown(wall_at=time.time(), monotonic_at=time.monotonic())
        except Exception:
            pass

    def _finish_companion_restart_learning_load_for_shutdown(self) -> None:
        """Shutdown: let an in-progress load (and import apply) finish safely."""

        thread = getattr(self, "_companion_learning_load_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=60.0)
        DZLLWindow._discard_companion_restart_learning_load(self)

    def _enable_companion_background_persistence(self) -> None:
        """R7: schema-4 writes run on the runtime's ordered worker thread.

        Completions, status changes and alert dispatch return to the GTK
        thread through ``GLib.idle_add``; the GTK thread never serializes,
        validates or writes the learning database during normal operation.
        """

        runtime = getattr(self, "_companion_restart_phase2", None)
        if runtime is None:
            return
        try:
            runtime.set_persistence_status_listener(
                lambda: DZLLWindow._on_companion_persistence_status_changed(self)
            )
            runtime.enable_background_persistence(post_to_owner=GLib.idle_add)
            settled = getattr(runtime, "set_authority_settled_listener", None)
            if callable(settled):
                settled(
                    lambda key: DZLLWindow._on_companion_authority_settled(self, key)
                )
        except Exception as exc:
            logger.warning(
                "Server Companion background persistence unavailable; "
                "writes stay synchronous: %r",
                exc,
            )

    def _on_companion_authority_settled(self, key) -> None:
        """R8a: re-present once a server's backlog has drained after a coalesced refresh."""

        again = getattr(self, "_server_companion_refresh_again", None)
        if not isinstance(again, set) or key not in again:
            return
        again.discard(key)
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return
        if self._server_companion_restart_learning_key() != key:
            return
        try:
            self._refresh_server_companion_restart_learning_summary()
        except Exception as exc:
            self._debug_server_companion_alert(
                f"restart-learning refresh after backlog failed safely: {exc!r}"
            )

    def _on_companion_persistence_status_changed(self) -> None:
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return
        try:
            DZLLWindow._surface_restart_learning_persistence_notice(self)
        except Exception as exc:
            self._debug_server_companion_alert(
                f"restart-learning persistence status refresh failed: {exc!r}"
            )

    def _server_companion_restart_learning_key(self):
        obj = getattr(self, "_server_companion_obj", None)
        if not isinstance(obj, ServerObject):
            return None
        ip = str(getattr(obj, "ip", "") or "").strip()
        gport = self._safe_positive_int(getattr(obj, "gport", 0))
        return f"{ip}:{gport}" if ip and gport > 0 else None

    def _record_server_companion_monitor_started(self, key: str | None = None) -> None:
        key = key or self._server_companion_restart_learning_key()
        if not key:
            return
        try:
            generation = int(
                getattr(self, "_server_companion_poll_token", 0) or 0
            )
            session_id, created = (
                self._companion_restart_phase2.ensure_monitoring_session(
                    key,
                    wall_at=time.time(),
                    monotonic_at=time.monotonic(),
                    poll_generation=generation,
                )
            )
            self._debug_server_companion_alert(
                "restart-learning session "
                f"{'created' if created else 'reused'}: "
                f"server={key!r} generation={generation} session={session_id!r}"
            )
        except Exception as exc:
            self._debug_server_companion_alert(
                "restart-learning session ensure failed: "
                f"server={key!r} "
                f"generation={int(getattr(self, '_server_companion_poll_token', 0) or 0)} "
                f"error={exc!r}"
            )
        DZLLWindow._surface_restart_learning_persistence_notice(self)

    def _record_server_companion_monitor_ended(
        self,
        reason: str,
        key: str | None = None,
        *,
        source: str = "direct",
        expected_generation: int | None = None,
        expected_session_id: str | None = None,
    ) -> None:
        key = key or self._server_companion_restart_learning_key()
        if not key:
            return
        generation = (
            int(getattr(self, "_server_companion_poll_token", 0) or 0)
            if expected_generation is None
            else int(expected_generation)
        )
        session_id = (
            self._companion_restart_phase2.active_monitoring_session_id(key)
            if expected_session_id is None
            else str(expected_session_id)
        )
        marker = {
            "paused": LifecycleMarker.PAUSE,
            "server_switch": LifecycleMarker.SERVER_SWITCH,
            "clear": LifecycleMarker.CLEAR,
            "shutdown": LifecycleMarker.SHUTDOWN,
            # Observations contaminated by local connectivity loss, or
            # separated by an unobserved interval: an existing persisted
            # marker meaning "observation continuity was not maintained".
            "connectivity": LifecycleMarker.SLEEP_GAP,
        }.get(str(reason), LifecycleMarker.PAUSE)
        try:
            polling_active = bool(
                getattr(self, "_server_companion_poll_timer_id", 0)
                or getattr(self, "_server_companion_poll_inflight", False)
            )
            update = self._companion_restart_phase2.end_monitoring_if_current(
                key,
                marker=marker,
                wall_at=time.time(),
                monotonic_at=time.monotonic(),
                expected_session_id=session_id,
                expected_poll_generation=generation,
            )
            self._debug_server_companion_alert(
                "restart-learning lifecycle end "
                f"{'accepted' if update.accepted else 'rejected'}: "
                f"source={source!r} reason={reason!r} server={key!r} "
                f"generation={generation} session={session_id!r} "
                f"polling_active={polling_active} "
                f"rejection={getattr(update, 'rejected_reason', None)!r}"
            )
        except Exception as exc:
            self._debug_server_companion_alert(
                "restart-learning lifecycle end failed: "
                f"source={source!r} reason={reason!r} server={key!r} "
                f"generation={generation} session={session_id!r} error={exc!r}"
            )

    def _server_companion_restart_learning_summary(self):
        key = self._server_companion_restart_learning_key()
        if not key:
            return None
        try:
            decision = self._companion_restart_phase2.decision(
                key,
                now=time.time(),
                server_online_healthy=bool((getattr(self, "_server_companion_snapshot", None) or {}).get("online", False)),
                restart_alert_enabled=bool(getattr(self, "_server_companion_restart_alert_enabled", False)),
            )
            summary = phase2_learning_summary(decision, now=time.time())
            summary_source = "schema3"
            if SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED:
                authority_summary = (
                    self._companion_restart_phase2.authority_consumer_cutover_summary(
                        key, now=time.time()
                    )
                )
                if authority_summary is not None:
                    summary = authority_summary
                    summary_source = "schema4"
            snapshot = getattr(self, "_server_companion_snapshot", None) or {}
            confirmed_offline = (
                summary is not None
                and not bool(snapshot.get("online", False))
                and int(getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0) >= 2
            )
            if confirmed_offline and summary_source == "schema3":
                summary = {
                    **summary,
                    "countdown_text": "00:00",
                    "prediction_usable": True,
                }
            elif (
                confirmed_offline
                and bool(summary.get("countdown_safe", False))
                and bool(summary.get("countdown_visible", False))
                and bool(summary.get("prediction_usable", False))
            ):
                reason_codes = tuple(summary.get("reason_codes") or ())
                hold_reason = "confirmed_offline_countdown_held_at_zero"
                summary = {
                    **summary,
                    "countdown_text": "00:00",
                    "reason_codes": (
                        reason_codes
                        if hold_reason in reason_codes
                        else (*reason_codes, hold_reason)
                    ),
                }
            if summary_source == "schema4":
                period_seconds = summary.get("cycle_period_seconds")
            else:
                period_seconds = getattr(decision, "selected_period_seconds", None)
            projection = getattr(
                self._companion_restart_phase2, "presentation_period_candidate", None
            )
            learning = period_seconds is None and (
                summary is None
                or summary.get("presentation_key") in {"none", "pattern_only"}
                or summary.get("cycle_text") in {"Still Learning", "Learning Restart Pattern"}
            )
            candidate = (
                projection(key, period_seconds=None)
                if learning and callable(projection)
                else None
            )
            summary = companion_display_confidence_summary(
                summary, candidate, period_seconds=period_seconds
            )
            return DZLLWindow._apply_restart_seed_layer(
                self, key, summary, confirmed_offline=confirmed_offline
            )
        except Exception as exc:
            debug = getattr(self, "_debug_server_companion_alert", None)
            if callable(debug):
                try:
                    debug(
                        "restart-learning summary unavailable: "
                        f"server={key!r} "
                        f"schema4_cutover={bool(SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED)} "
                        f"error={exc!r}"
                    )
                except Exception:
                    pass
            return None

    # ------------------------------------------------------------------
    # Restart-seed display layer (decision record D4, D5, D9)
    # ------------------------------------------------------------------

    def _server_companion_active_seed(self, key, now: float):
        """The usable, unsuppressed restart seed for ``key`` at ``now``."""

        snapshot = getattr(self, "_restart_seed_snapshot", None)
        if snapshot is None or not key:
            return None
        seed = snapshot.seed_for(key, now)
        if seed is None:
            return None
        suppressed = getattr(self, "_restart_seed_suppressed", None) or {}
        if suppressed.get(key) == snapshot.metadata.restart_computed_at:
            return None
        return seed

    def _suppress_restart_seed(self, key, reason: str, at: float | None = None) -> None:
        """Ignore ``key``'s seed until the builder publishes new restart data."""

        snapshot = getattr(self, "_restart_seed_snapshot", None)
        if snapshot is None or not key:
            return
        suppressed = getattr(self, "_restart_seed_suppressed", None)
        if not isinstance(suppressed, dict):
            suppressed = {}
            self._restart_seed_suppressed = suppressed
        suppressed[key] = snapshot.metadata.restart_computed_at
        layer = getattr(self, "_server_companion_seed_layer", None)
        if layer and layer[0] == key:
            self._server_companion_seed_layer = None
        print(
            f"[SC] Restart seed ignored for {key}: {reason}"
            + (f" at {int(at)}" if at is not None else "")
        )

    # Layer modes kept in ``_server_companion_seed_layer`` as (key, seed, mode);
    # the seed carries the phase the layer times its countdown and warnings by.
    SEED_LAYER_WARNING_MODES = frozenset({"reported", "confirmed", "time_change_confirmed"})
    SEED_LAYER_TIME_CHANGE_MODES = frozenset({"time_change_pending", "time_change_confirmed"})
    SC_ESTABLISHED_PRESENTATIONS = frozenset({"confirmed_cycle", "confirmed_new_cycle", "likely_cycle"})

    def _server_companion_retained_events(self, key) -> tuple:
        """SC's retained finalized events for ``key`` (read-only), or ()."""

        runtime = getattr(self, "_companion_restart_phase2", None)
        reader = getattr(runtime, "retained_restart_events", None)
        if not key or not callable(reader):
            return ()
        try:
            return tuple(reader(key))
        except Exception:
            return ()

    def _apply_restart_seed_layer(self, key, summary, *, confirmed_offline: bool = False):
        """The restart-seed layer over Server Companion's summary.

        While SC is learning: "Reported Cycle / Unverified", or a confirmed
        cycle at 85 % / 95 % once SC's own eligible offline restarts match the
        seed (step 3).  Over an established SC cycle: SC's summary (with the
        confirmed confidence when they agree and it is higher), or "Possible
        Time Change" / the confirmed new time when the builder saw the
        server move (D8).  Never changes SC's learning or persisted state.
        """

        try:
            now = time.time()
            seed = DZLLWindow._server_companion_active_seed(self, key, now)
            if seed is None:
                self._server_companion_seed_layer = None
                return summary
            events = DZLLWindow._server_companion_retained_events(self, key)
            if sc_summary_is_learning(summary):
                confirmation = confirm_seed(seed, events, now)
                if confirmation.confirmed:
                    timed = with_phase(seed, confirmation.observed_phase_seconds)
                    self._server_companion_seed_layer = (key, timed, "confirmed")
                    return confirmed_seed_summary(
                        timed, confirmation, now, confirmed_offline=confirmed_offline
                    )
                self._server_companion_seed_layer = (key, seed, "reported")
                return seed_summary(seed, now, confirmed_offline=confirmed_offline)
            self._server_companion_seed_layer = None
            return DZLLWindow._restart_seed_over_established(
                self, key, seed, summary, events, now, confirmed_offline=confirmed_offline
            )
        except Exception:
            # The layer is optional: never let it replace or hide Server
            # Companion's own summary.
            logger.exception("Restart seed layer failed; showing Server Companion's summary")
            try:
                self._server_companion_seed_layer = None
            except Exception:
                pass
            return summary

    def _restart_seed_over_established(
        self, key, seed, summary, events, now: float, *, confirmed_offline: bool = False
    ):
        """Seed input while SC presents a cycle of its own (R3, D8)."""

        period = summary.get("cycle_period_seconds")
        if not seed.sc_supported or period != seed.period_seconds:
            return summary
        presentation = summary.get("presentation_key")
        if presentation == "possible_time_change":
            # SC already withholds for a time shift; the seed may confirm the
            # new time sooner when the builder also saw the move.
            if seed.changed_at is None:
                return summary
            confirmation = confirm_seed(seed, events, now)
            if not confirmation.confirmed:
                return summary
            timed = with_phase(seed, confirmation.observed_phase_seconds)
            self._server_companion_seed_layer = (key, timed, "time_change_confirmed")
            return confirmed_seed_summary(timed, confirmation, now, confirmed_offline=confirmed_offline)
        if presentation not in DZLLWindow.SC_ESTABLISHED_PRESENTATIONS:
            return summary
        sc_phase = sc_phase_from_summary(summary, period)
        if sc_phase is None:
            return summary
        if seed_aligned(seed, sc_phase):
            # R3: SC agrees with the seed; never show a lower confidence than
            # the layer had already shown (display only).
            confirmation = confirm_seed(seed, events, now)
            layered_percent = int(round(confirmation.confidence * 100))
            try:
                shown = int(summary.get("confidence_percent") or 0)
            except (TypeError, ValueError):
                shown = 0
            if confirmation.confirmed and layered_percent > shown:
                return {**summary, "confidence_percent": layered_percent}
            return summary
        last_aligned = last_aligned_restart(events, period, sc_phase)
        if not time_change_indicated(
            seed, sc_period=period, sc_phase=sc_phase, sc_last_aligned_at=last_aligned
        ):
            return summary
        confirmation = confirm_seed(seed, events, now)
        if confirmation.confirmed:
            timed = with_phase(seed, confirmation.observed_phase_seconds)
            self._server_companion_seed_layer = (key, timed, "time_change_confirmed")
            return confirmed_seed_summary(timed, confirmation, now, confirmed_offline=confirmed_offline)
        self._server_companion_seed_layer = (key, seed, "time_change_pending")
        return time_change_pending_summary(summary)

    def _restart_seed_blocks_sc_warning(self, key, now: float) -> bool:
        """Whether SC's scheduled warning must not play now (R4, R5)."""

        layer = getattr(self, "_server_companion_seed_layer", None)
        if layer and layer[0] == key and layer[2] in DZLLWindow.SEED_LAYER_TIME_CHANGE_MODES:
            # R5: SC still predicts the old time; the server has moved.
            return True
        horizon = SEED_WARNING_LEAD_SECONDS + 2 * SEED_WARNING_TOLERANCE_SECONDS
        for fired_key, occurrence in tuple(getattr(self, "_restart_seed_fired_warnings", None) or ()):
            # R4: the layer already warned for this restart (hand-over).
            if fired_key == key and 0 <= occurrence - now <= horizon:
                return True
        return False

    def _observe_restart_seed_poll(self, key, at: float, healthy: bool) -> None:
        """Feed one applied poll result to the seed's miss watcher (D5)."""

        watchers = getattr(self, "_restart_seed_watchers", None)
        if not isinstance(watchers, dict):
            watchers = {}
            self._restart_seed_watchers = watchers
        seed = DZLLWindow._server_companion_active_seed(self, key, at)
        if seed is None:
            watchers.pop(key, None)
            return
        watcher = watchers.get(key)
        if watcher is None or watcher.seed != seed:
            watcher = SeedMissWatcher(seed)
            watchers[key] = watcher
        missed = watcher.observe(at, bool(healthy))
        if missed is not None:
            watchers.pop(key, None)
            DZLLWindow._suppress_restart_seed(self, key, "watched_reported_time_without_restart", missed)

    def _check_restart_seed_contradiction(self, key, event) -> None:
        """An eligible offline restart off the reported grid hides the seed (D9)."""

        if getattr(event, "outcome", None) not in {
            EventOutcome.CORROBORATED_OFFLINE_RESTART,
            EventOutcome.CONFIRMED_OFFLINE_RESTART,
        }:
            return
        try:
            if not event_learning_eligible(event):
                return
        except Exception:
            return
        restart_at = getattr(event, "canonical_phase_at", None)
        if restart_at is None:
            return
        snapshot = getattr(self, "_restart_seed_snapshot", None)
        seed = DZLLWindow._server_companion_active_seed(self, key, time.time())
        if seed is None or snapshot is None:
            return
        built_at = snapshot.metadata.built_at
        if built_at is None or restart_at < built_at:
            return
        if seed_contradicted_by_restart(seed, restart_at):
            DZLLWindow._suppress_restart_seed(self, key, "off_grid_restart_observed", restart_at)

    def _maybe_play_restart_seed_warning(self, snapshot) -> None:
        """Warn before a reported or confirmed restart shown by the layer (D5).

        Runtime-only suppression: never touches Server Companion's persisted
        alert records.  SC's own warning is not eligible while SC is learning,
        and ``_restart_seed_blocks_sc_warning`` covers the time-change and
        hand-over cases.
        """

        layer = getattr(self, "_server_companion_seed_layer", None)
        key = self._server_companion_restart_learning_key()
        if not layer or not key or layer[0] != key:
            return
        if layer[2] not in DZLLWindow.SEED_LAYER_WARNING_MODES:
            return
        if not bool(getattr(self, "_server_companion_restart_alert_enabled", False)):
            return
        if not bool((snapshot or {}).get("online", False)):
            return
        now = time.time()
        active = DZLLWindow._server_companion_active_seed(self, key, now)
        seed = layer[1]
        if active is None or active.period_seconds != seed.period_seconds:
            return
        occurrence = seed_warning_occurrence(seed, now)
        if occurrence is None:
            return
        fired = getattr(self, "_restart_seed_fired_warnings", None)
        if not isinstance(fired, set):
            fired = set()
            self._restart_seed_fired_warnings = fired
        token = (key, int(round(occurrence)))
        if token in fired:
            return
        ok, message = self._play_server_companion_restart_warning_sound()
        if ok:
            fired.add(token)
        else:
            self._debug_server_companion_alert(
                f"reported-restart warning playback failed; not marking fired: {message}"
            )
        self._set_server_companion_alert_audio_status(None if ok else message)

    def _server_companion_restart_alert_usability_summary(self):
        key = self._server_companion_restart_learning_key()
        if not key:
            return phase2_alert_usability(None)
        try:
            return phase2_alert_usability(
                self._companion_restart_phase2.decision(key, now=time.time())
            )
        except Exception:
            return phase2_alert_usability(None)

    def _refresh_server_companion_restart_learning_summary(self) -> None:
        key_of = getattr(self, "_server_companion_restart_learning_key", None)
        key = key_of() if callable(key_of) else None
        DZLLWindow._refresh_server_companion_learning_blocked(self, key)
        if key and DZLLWindow._companion_authority_work_pending(self, key):
            # R8: present the rebuilt authority, not the one it replaces.
            # R8a: at most one deferred refresh is queued per server (it
            # reads the state current when it runs).
            queued = getattr(self, "_server_companion_refresh_queued", None)
            if not isinstance(queued, set):
                queued = set()
                self._server_companion_refresh_queued = queued
            if key in queued:
                again = getattr(self, "_server_companion_refresh_again", None)
                if not isinstance(again, set):
                    again = set()
                    self._server_companion_refresh_again = again
                again.add(key)
                return
            queued.add(key)

            def refresh_when_current() -> None:
                queued.discard(key)
                if bool(getattr(self, "_shutdown_cleanup_done", False)):
                    return
                if self._server_companion_restart_learning_key() != key:
                    return
                DZLLWindow._refresh_server_companion_restart_learning_summary(self)

            outcome = DZLLWindow._run_when_companion_authority_current(
                self, key, refresh_when_current
            )
            if outcome is not False:
                queued.discard(key)
            if outcome is None:
                # R8a: refused while intake is paused; re-present once the
                # backlog has drained (authority-settled listener).
                again = getattr(self, "_server_companion_refresh_again", None)
                if not isinstance(again, set):
                    again = set()
                    self._server_companion_refresh_again = again
                again.add(key)
            return
        DZLLWindow._surface_restart_learning_persistence_notice(self)
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            panel.set_restart_learning_summary(self._server_companion_restart_learning_summary())
            if hasattr(panel, "set_restart_alert_usability"):
                panel.set_restart_alert_usability(self._server_companion_restart_alert_usability_summary())
            self._server_companion_dock.update_undocked_size()

    def _refresh_server_companion_learning_blocked(self, key) -> None:
        """Show Learning Blocked only for a selected server whose stored
        learning record is quarantined or otherwise persistence-blocked
        (the runtime's authoritative per-server status; never inferred from
        confidence).  A cheap per-server lookup; it starts no learning."""

        panel = getattr(self, "server_companion_panel", None)
        if panel is None or not hasattr(panel, "set_learning_blocked"):
            return
        runtime = getattr(self, "_companion_restart_phase2", None)
        blocked = False
        if key and runtime is not None and hasattr(runtime, "server_persistence_block"):
            try:
                blocked = runtime.server_persistence_block(key) is not None
            except Exception:
                blocked = False
        panel.set_learning_blocked(blocked)
        DZLLWindow._refresh_server_companion_delete_learning_state(self, key)

    def _refresh_server_companion_delete_learning_state(self, key=None) -> None:
        """Enable the panel bin, or disable it with the reason as tooltip."""

        panel = getattr(self, "server_companion_panel", None)
        controller = getattr(self, "companion_learning_transfer", None)
        if panel is None or controller is None or not hasattr(panel, "set_delete_learning_state"):
            return
        if key is None:
            key_of = getattr(self, "_server_companion_restart_learning_key", None)
            key = key_of() if callable(key_of) else None
        try:
            reason = controller.server_deletion_block_reason(key)
        except Exception:
            logger.exception("SC learning deletion: bin state evaluation failed")
            reason = None
        panel.set_delete_learning_state(reason is None, reason)

    def _on_server_companion_delete_learning_clicked(self) -> None:
        """Panel bin: confirm deleting the monitored server's learning data.

        The server identity and name are captured now, so a later server
        switch cannot change what the confirmation deletes.
        """

        key = self._server_companion_restart_learning_key()
        controller = getattr(self, "companion_learning_transfer", None)
        if not key or controller is None:
            return
        snapshot = getattr(self, "_server_companion_snapshot", None) or {}
        name = str(snapshot.get("name") or "") if isinstance(snapshot, dict) else ""
        if not name:
            name = str(getattr(getattr(self, "_server_companion_obj", None), "name", "") or "")
        controller.choose_delete_server(key, name)

    def _surface_restart_learning_persistence_notice(self) -> bool:
        runtime = getattr(self, "_companion_restart_phase2", None)
        notice = runtime.pending_notice if runtime is not None else None
        if notice is None:
            signature = getattr(
                self, "_restart_learning_persistence_notice_signature", None
            )
            if isinstance(signature, tuple) and signature[:1] == (
                "persistence_write_failed",
            ):
                presenter = getattr(self, "restart_learning_notice_ui", None)
                try:
                    if presenter is not None and presenter.visible():
                        presenter.hide()
                except Exception as exc:
                    debug = getattr(self, "_debug_server_companion_alert", None)
                    if callable(debug):
                        debug(
                            "restart-learning persistence recovery notice cleanup "
                            f"failed: {exc!r}"
                        )
                self._restart_learning_persistence_notice_signature = None
            return False
        if notice.kind != "persistence_write_failed":
            return False
        signature = (notice.kind, str(getattr(runtime, "persistence_error", "") or ""))
        if getattr(self, "_restart_learning_persistence_notice_signature", None) == signature:
            return False
        presenter = getattr(self, "restart_learning_notice_ui", None)
        if presenter is None:
            return False
        try:
            shown = bool(presenter.show(notice))
        except Exception as exc:
            debug = getattr(self, "_debug_server_companion_alert", None)
            if callable(debug):
                debug(f"restart-learning persistence notice unavailable: {exc!r}")
            return False
        if not shown:
            return False
        self._restart_learning_persistence_notice_signature = signature
        return True

    def _safe_positive_int(self, value) -> int:
        try:
            return max(0, int(value))
        except Exception:
            return 0

    def _create_server_companion_connectivity_guard(self):
        def submit(fn):
            executor = getattr(self, "_hi_executor", None)
            if executor is None:
                raise RuntimeError("Server Companion executor unavailable")
            return executor.submit(fn)

        def log(message: str) -> None:
            logger.info("Server Companion %s", message)

        return ServerCompanionConnectivityGuard(
            submit=submit,
            post=GLib.idle_add,
            on_local_failure=lambda incident: (
                DZLLWindow._on_server_companion_local_connectivity_failure(
                    self, incident
                )
            ),
            on_connectivity_restored=lambda incident: (
                DZLLWindow._on_server_companion_connectivity_restored(
                    self, incident
                )
            ),
            log=log,
        )

    def _server_companion_connectivity_scope(self):
        key = self._server_companion_restart_learning_key()
        if not key:
            return None
        return (str(key), int(getattr(self, "_server_companion_poll_token", 0) or 0))

    def _close_server_companion_connectivity_incident(self, reason: str) -> None:
        guard = getattr(self, "_server_companion_connectivity", None)
        if guard is not None:
            try:
                guard.close_incident(reason)
            except Exception:
                pass

    def _neutralise_server_companion_incident(
        self, reason: str, *, resume: bool
    ) -> None:
        """Exclude an incident from learning and alerts.

        Cancels the recovery confirmation and any held alert, ends the
        learner's monitoring session through the existing lifecycle
        mechanism (any open episode is finalized interrupted and
        learning-ineligible, outside live alert dispatch), and optionally
        begins a fresh session with a new pre-roll and continuity chain.
        """

        self._cancel_server_companion_recovery_confirmation()
        self._cancel_server_companion_pending_recovery_alert()
        key = self._server_companion_restart_learning_key()
        if key:
            self._record_server_companion_monitor_ended(
                "connectivity", key, source=f"connectivity:{reason}"
            )
            if resume:
                self._record_server_companion_monitor_started(key)
        logger.info(
            "Server Companion incident excluded from restart learning and "
            "alerts: reason=%s resumed=%s",
            reason,
            bool(resume),
        )

    def _on_server_companion_local_connectivity_failure(self, incident) -> None:
        if getattr(incident, "scope", None) != (
            DZLLWindow._server_companion_connectivity_scope(self)
        ):
            return
        DZLLWindow._neutralise_server_companion_incident(
            self, "local_connectivity_failure", resume=False
        )

    def _on_server_companion_connectivity_restored(self, incident) -> None:
        if getattr(incident, "scope", None) != (
            DZLLWindow._server_companion_connectivity_scope(self)
        ):
            return
        key = self._server_companion_restart_learning_key()
        if key and self._server_companion_should_poll():
            # Fresh session, pre-roll and chain.  The incident itself stays
            # contaminated: no restart or alert can come from it.
            self._record_server_companion_monitor_started(key)

    def _cancel_server_companion_recovery_confirmation(self) -> None:
        source_id = int(
            getattr(
                self,
                "_server_companion_recovery_confirmation_source_id",
                0,
            )
            or 0
        )
        if source_id:
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        if bool(
            getattr(
                self,
                "_server_companion_recovery_confirmation_inflight",
                False,
            )
        ):
            self._server_companion_poll_inflight = False
        self._server_companion_recovery_confirmation_source_id = 0
        self._server_companion_recovery_confirmation_inflight = False
        self._server_companion_recovery_candidate = None
        self._server_companion_recovery_confirmation_nonce = int(
            getattr(
                self,
                "_server_companion_recovery_confirmation_nonce",
                0,
            )
            or 0
        ) + 1

    def _server_companion_recovery_session_id(self, key: str | None) -> str:
        if not key:
            return ""
        try:
            return str(
                self._companion_restart_phase2.active_monitoring_session_id(key)
                or ""
            )
        except Exception:
            return ""

    def _server_companion_recovery_confirmation_is_current(
        self, candidate: dict | None
    ) -> bool:
        if not isinstance(candidate, dict):
            return False
        if candidate is not getattr(
            self, "_server_companion_recovery_candidate", None
        ):
            return False
        if int(candidate.get("nonce", -1)) != int(
            getattr(
                self,
                "_server_companion_recovery_confirmation_nonce",
                0,
            )
            or 0
        ):
            return False
        if int(candidate.get("poll_generation", -1)) != int(
            getattr(self, "_server_companion_poll_token", 0) or 0
        ):
            return False
        if int(candidate.get("outage_sequence", -1)) != int(
            getattr(self, "_server_companion_recovery_outage_sequence", 0) or 0
        ):
            return False
        key = self._server_companion_restart_learning_key()
        if str(candidate.get("server_key") or "") != str(key or ""):
            return False
        if str(candidate.get("monitoring_session_id") or "") != (
            self._server_companion_recovery_session_id(key)
        ):
            return False
        snapshot = getattr(self, "_server_companion_snapshot", None) or {}
        if bool(snapshot.get("online", False)):
            return False
        if int(
            getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0
        ) < 2:
            return False
        if str(candidate.get("ip") or "") != str(snapshot.get("ip") or ""):
            return False
        if int(candidate.get("qport") or 0) != int(snapshot.get("qport") or 0):
            return False
        return bool(self._server_companion_should_poll())

    def _schedule_server_companion_recovery_confirmation(self) -> bool:
        if getattr(self, "_server_companion_recovery_candidate", None) is not None:
            return False
        if bool(
            getattr(
                self,
                "_server_companion_recovery_confirmation_inflight",
                False,
            )
        ):
            return False
        snapshot = getattr(self, "_server_companion_snapshot", None) or {}
        if bool(snapshot.get("online", False)) or int(
            getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0
        ) < 2:
            return False
        key = self._server_companion_restart_learning_key()
        nonce = int(
            getattr(
                self,
                "_server_companion_recovery_confirmation_nonce",
                0,
            )
            or 0
        ) + 1
        self._server_companion_recovery_confirmation_nonce = nonce
        candidate = {
            "nonce": nonce,
            "poll_generation": int(
                getattr(self, "_server_companion_poll_token", 0) or 0
            ),
            "monitoring_session_id": (
                self._server_companion_recovery_session_id(key)
            ),
            "server_key": str(key or ""),
            "outage_sequence": int(
                getattr(self, "_server_companion_recovery_outage_sequence", 0)
                or 0
            ),
            "ip": str(snapshot.get("ip") or ""),
            "qport": int(snapshot.get("qport") or 0),
        }
        if not candidate["ip"] or int(candidate["qport"]) <= 0:
            return False
        self._server_companion_recovery_candidate = candidate
        self._server_companion_recovery_confirmation_source_id = GLib.timeout_add(
            COMPANION_RECOVERY_CONFIRM_DELAY_MS,
            self._begin_server_companion_recovery_confirmation,
            candidate,
        )
        self._debug_server_companion_alert(
            "recovery candidate scheduled: "
            f"server={candidate['server_key']!r} "
            f"generation={candidate['poll_generation']} "
            f"session={candidate['monitoring_session_id']!r} "
            f"outage={candidate['outage_sequence']} nonce={nonce} "
            f"delay_ms={COMPANION_RECOVERY_CONFIRM_DELAY_MS}"
        )
        return True

    def _begin_server_companion_recovery_confirmation(
        self, candidate: dict
    ) -> bool:
        self._server_companion_recovery_confirmation_source_id = 0
        if not self._server_companion_recovery_confirmation_is_current(candidate):
            if candidate is getattr(
                self, "_server_companion_recovery_candidate", None
            ):
                self._cancel_server_companion_recovery_confirmation()
            return False
        if bool(getattr(self, "_server_companion_poll_inflight", False)):
            self._cancel_server_companion_recovery_confirmation()
            return False

        self._server_companion_recovery_confirmation_inflight = True
        self._server_companion_poll_inflight = True

        def worker():
            try:
                info = query_server_live(
                    str(candidate["ip"]),
                    int(candidate["qport"]),
                    cycle_id=(
                        "companion-recovery-confirm:"
                        f"{candidate['poll_generation']}:"
                        f"{candidate['outage_sequence']}:"
                        f"{candidate['nonce']}"
                    ),
                    generation=candidate["poll_generation"],
                )
            except Exception as exc:
                info = {
                    "ok": False,
                    "err": str(exc),
                    "a2s_classification": "socket-error",
                }
            GLib.idle_add(
                self._apply_server_companion_recovery_confirmation_result,
                candidate,
                info,
            )

        try:
            self._hi_executor.submit(worker)
        except Exception as exc:
            self._server_companion_recovery_confirmation_inflight = False
            self._server_companion_poll_inflight = False
            self._debug_server_companion_alert(
                f"recovery confirmation submit failed: {exc!r}"
            )
            self._cancel_server_companion_recovery_confirmation()
        return False

    def _apply_server_companion_recovery_confirmation_result(
        self, candidate: dict, info: dict
    ) -> bool:
        if not self._server_companion_recovery_confirmation_is_current(candidate):
            if candidate is getattr(
                self, "_server_companion_recovery_candidate", None
            ):
                self._cancel_server_companion_recovery_confirmation()
            return False
        self._server_companion_recovery_confirmation_inflight = False
        self._server_companion_poll_inflight = False
        disposition = live_result_disposition(info)
        self._server_companion_recovery_candidate = None
        self._server_companion_recovery_confirmation_nonce = int(
            getattr(
                self,
                "_server_companion_recovery_confirmation_nonce",
                0,
            )
            or 0
        ) + 1
        if disposition is LiveResultDisposition.HEALTHY:
            self._debug_server_companion_alert(
                "recovery confirmation succeeded: "
                f"server={candidate['server_key']!r} "
                f"generation={candidate['poll_generation']} "
                f"session={candidate['monitoring_session_id']!r} "
                f"outage={candidate['outage_sequence']}"
            )
            self._server_companion_poll_inflight = True
            return self._apply_server_companion_live_result(
                int(candidate["poll_generation"]),
                info,
                confirmed_recovery=candidate,
            )
        self._debug_server_companion_alert(
            "recovery confirmation failed; remaining offline: "
            f"disposition={disposition.value} "
            f"server={candidate['server_key']!r} "
            f"outage={candidate['outage_sequence']}"
        )
        self._server_companion_poll_inflight = True
        return self._apply_server_companion_live_result(
            int(candidate["poll_generation"]), info
        )

    def _update_server_companion_recovery_alert_rearm(
        self,
        now: float,
        *,
        healthy: bool = False,
        qualifying_failure: bool = False,
    ) -> None:
        if not bool(
            getattr(self, "_server_companion_recovery_alert_suppressed", False)
        ):
            return
        online_since = getattr(
            self, "_server_companion_recovery_online_since", None
        )
        snapshot = getattr(self, "_server_companion_snapshot", None) or {}
        if online_since is not None and bool(snapshot.get("online", False)):
            if (
                now - float(online_since)
                >= COMPANION_RECOVERY_STABLE_ONLINE_SECONDS
            ):
                self._server_companion_recovery_alert_suppressed = False
                self._server_companion_recovery_online_since = None
                self._debug_server_companion_alert(
                    "recovery alert re-armed after credible online operation: "
                    f"seconds={now - float(online_since):.1f}"
                )
                return
        if qualifying_failure:
            self._server_companion_recovery_online_since = None
        elif healthy and online_since is None:
            self._server_companion_recovery_online_since = now

    def _cancel_server_companion_pending_recovery_alert(self) -> None:
        source_id = int(
            getattr(
                self,
                "_server_companion_pending_recovery_alert_source_id",
                0,
            )
            or 0
        )
        if source_id:
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        self._server_companion_pending_recovery_alert_source_id = 0
        self._server_companion_pending_recovery_alert = None

    def _server_companion_pending_recovery_alert_is_current(
        self, pending: dict | None, *, require_online: bool = True
    ) -> bool:
        if not isinstance(pending, dict):
            return False
        if pending is not getattr(
            self, "_server_companion_pending_recovery_alert", None
        ):
            return False
        key = self._server_companion_restart_learning_key()
        if str(pending.get("server_key") or "") != str(key or ""):
            return False
        if int(pending.get("poll_generation", -1)) != int(
            getattr(self, "_server_companion_poll_token", 0) or 0
        ):
            return False
        if int(pending.get("outage_sequence", -1)) != int(
            getattr(self, "_server_companion_recovery_outage_sequence", 0) or 0
        ):
            return False
        if str(pending.get("monitoring_session_id") or "") != (
            self._server_companion_recovery_session_id(key)
        ):
            return False
        if require_online and not bool(
            (getattr(self, "_server_companion_snapshot", None) or {}).get(
                "online", False
            )
        ):
            return False
        return True

    def _maybe_hold_server_companion_confirmed_recovery_alert(
        self,
        snapshot: dict,
        *,
        now: float,
        now_wall: float,
        confirmed_recovery: dict,
    ) -> bool:
        if not bool(
            getattr(self, "_server_companion_restart_alert_enabled", False)
        ) or bool(
            getattr(self, "_server_companion_recovery_alert_suppressed", False)
        ):
            return False
        key = self._server_companion_restart_learning_key()
        if not key:
            return False
        try:
            expected = self._companion_restart_phase2.recovery_alert_expected_window(
                key
            )
        except Exception as exc:
            self._debug_server_companion_alert(
                "confirmed recovery expected-window policy unavailable; "
                f"using immediate alert: {exc!r}"
            )
            return False
        if expected.status is not RecoveryAlertWindowStatus.OUTSIDE_WINDOW:
            return False
        event_id = str(expected.event_id or "")
        if not event_id:
            return False
        existing = getattr(
            self, "_server_companion_pending_recovery_alert", None
        )
        if isinstance(existing, dict):
            if str(existing.get("event_id") or "") == event_id:
                return True
            self._cancel_server_companion_pending_recovery_alert()
        pending = {
            "server_key": str(key),
            "monitoring_session_id": str(
                confirmed_recovery.get("monitoring_session_id") or ""
            ),
            "poll_generation": int(
                confirmed_recovery.get("poll_generation", -1)
            ),
            "outage_sequence": int(
                confirmed_recovery.get("outage_sequence", -1)
            ),
            "event_id": event_id,
            "recovery_mono": float(now),
            "recovery_wall": float(now_wall),
            "snapshot": dict(snapshot),
        }
        self._server_companion_pending_recovery_alert = pending
        try:
            source_id = GLib.timeout_add(
                int(RECOVERY_ALERT_OUT_OF_WINDOW_HOLD_SECONDS * 1000),
                self._release_server_companion_pending_recovery_alert,
                pending,
            )
        except Exception as exc:
            self._server_companion_pending_recovery_alert = None
            self._server_companion_pending_recovery_alert_source_id = 0
            self._debug_server_companion_alert(
                "confirmed recovery hold scheduling failed; using immediate "
                f"alert: {exc!r}"
            )
            return False
        if not source_id:
            self._server_companion_pending_recovery_alert = None
            self._server_companion_pending_recovery_alert_source_id = 0
            return False
        self._server_companion_pending_recovery_alert_source_id = source_id
        self._debug_server_companion_alert(
            "confirmed recovery alert held outside expected restart window: "
            f"server={key!r} event={event_id!r} "
            f"residual_seconds={getattr(expected, 'residual_seconds', None)!r}"
        )
        return True

    def _release_server_companion_pending_recovery_alert(
        self, pending: dict
    ) -> bool:
        guard = getattr(self, "_server_companion_connectivity", None)
        if guard is not None and guard.incident_open():
            # A new, unverified failure sequence is in progress: never let a
            # deferred alert escape while local connectivity is in question.
            self._debug_server_companion_alert(
                "held confirmed recovery alert cancelled: failure sequence open"
            )
            self._cancel_server_companion_pending_recovery_alert()
            return False
        if not self._server_companion_pending_recovery_alert_is_current(pending):
            if pending is getattr(
                self, "_server_companion_pending_recovery_alert", None
            ):
                self._cancel_server_companion_pending_recovery_alert()
            return False
        self._server_companion_pending_recovery_alert = None
        self._server_companion_pending_recovery_alert_source_id = 0
        self._debug_server_companion_alert(
            "held confirmed recovery alert released after bounded hold: "
            f"server={pending['server_key']!r} event={pending['event_id']!r}"
        )
        self._emit_server_companion_confirmed_recovery_alert(
            dict(pending.get("snapshot") or {}),
            now=time.monotonic(),
            now_wall=time.time(),
            event_id=str(pending.get("event_id") or ""),
            recovery_online_since=float(pending.get("recovery_mono", 0.0)),
        )
        return False

    def _resolve_server_companion_pending_recovery_alert(
        self, event, snapshot: dict
    ) -> bool:
        pending = getattr(
            self, "_server_companion_pending_recovery_alert", None
        )
        if not isinstance(pending, dict) or str(
            pending.get("event_id") or ""
        ) != str(getattr(event, "event_id", "") or ""):
            return False
        guard = getattr(self, "_server_companion_connectivity", None)
        if (
            str(pending.get("monitoring_session_id") or "")
            != str(getattr(event, "monitoring_session_id", "") or "")
            or int(pending.get("poll_generation", -1))
            != int(getattr(event, "poll_generation", -2))
            or not self._server_companion_pending_recovery_alert_is_current(
                pending
            )
            or (guard is not None and guard.incident_open())
        ):
            self._cancel_server_companion_pending_recovery_alert()
            return True
        outcome = getattr(event, "outcome", None)
        if outcome is EventOutcome.SERVICE_INTERRUPTION:
            self._debug_server_companion_alert(
                "held confirmed recovery alert suppressed after non-restart "
                f"classification: server={pending['server_key']!r} "
                f"event={pending['event_id']!r}"
            )
            self._cancel_server_companion_pending_recovery_alert()
            return True
        if outcome not in {
            EventOutcome.CONFIRMED_OFFLINE_RESTART,
            EventOutcome.CORROBORATED_OFFLINE_RESTART,
        }:
            return False
        recovery_online_since = float(pending.get("recovery_mono", 0.0))
        event_id = str(pending.get("event_id") or "")
        self._cancel_server_companion_pending_recovery_alert()
        self._debug_server_companion_alert(
            "held confirmed recovery alert released by restart classification: "
            f"server={pending['server_key']!r} event={event_id!r} "
            f"outcome={outcome.value!r}"
        )
        self._emit_server_companion_confirmed_recovery_alert(
            snapshot,
            now=time.monotonic(),
            now_wall=time.time(),
            event_id=event_id,
            recovery_online_since=recovery_online_since,
        )
        return True

    def _emit_server_companion_confirmed_recovery_alert(
        self,
        snapshot: dict,
        *,
        now: float,
        now_wall: float,
        event_id: str | None = None,
        recovery_online_since: float | None = None,
    ) -> bool:
        if not bool(
            getattr(self, "_server_companion_restart_alert_enabled", False)
        ):
            return False
        if bool(
            getattr(self, "_server_companion_recovery_alert_suppressed", False)
        ):
            self._debug_server_companion_alert(
                "confirmed recovery alert suppressed during stable-online window"
            )
            return False

        key = self._server_companion_restart_learning_key()
        try:
            if key and not event_id:
                event_id = self._companion_restart_phase2.provisional_event_id(key)
            if key:
                if event_id:
                    suppression = self._companion_restart_phase2.event_suppression_key(
                        key,
                        kind=AlertKeyKind.GENERIC_RECOVERY,
                        event_id=event_id,
                    )
                    if not self._companion_restart_phase2.mark_fired(
                        key, suppression, now=now_wall
                    ):
                        self._server_companion_recovery_alert_suppressed = True
                        self._server_companion_recovery_online_since = (
                            now
                            if recovery_online_since is None
                            else recovery_online_since
                        )
                        self._debug_server_companion_alert(
                            "confirmed recovery alert already reserved: "
                            f"event={event_id!r}"
                        )
                        return False
        except Exception as exc:
            self._debug_server_companion_alert(
                "confirmed recovery persistent suppression unavailable; "
                f"using session one-shot: {exc!r}"
            )

        # Reserve the operational one-shot before invoking audio/notification.
        self._server_companion_recovery_alert_suppressed = True
        self._server_companion_recovery_online_since = (
            now if recovery_online_since is None else recovery_online_since
        )
        self._debug_server_companion_alert(
            "confirmed recovery alert emitted immediately: "
            f"server={str(key or '')!r} event={str(event_id or '')!r}"
        )
        self._server_companion_alert_back_online(snapshot, alert_type="back online")
        return True

    def set_server_companion_server(self, obj: ServerObject, persist: bool = True):
        try:
            ip, gport, qport = normalize_server_endpoint(
                getattr(obj, "ip", None),
                getattr(obj, "gport", None),
                getattr(obj, "qport", None),
            )
        except ServerEndpointValidationError as exc:
            logger.warning(
                "Rejected Server Companion endpoint before monitoring: %s", exc
            )
            return
        obj.ip = ip
        obj.gport = gport
        obj.qport = qport
        old_key = self._server_companion_restart_learning_key()
        snapshot = server_companion_state.snapshot_from_obj(obj)
        new_key = f"{ip}:{gport}" if ip and gport > 0 else None
        if new_key and DZLLWindow._server_companion_actively_polling(self, new_key):
            DZLLWindow._keep_server_companion_session(self, obj, new_key, persist)
            return
        self._cancel_server_companion_recovery_confirmation()
        self._cancel_server_companion_pending_recovery_alert()
        DZLLWindow._close_server_companion_connectivity_incident(
            self, "server_selected"
        )
        if old_key and old_key != new_key:
            self._record_server_companion_monitor_ended(
                "server_switch", old_key, source="server_selection_changed"
            )
        if old_key != new_key:
            self._server_companion_recovery_alert_suppressed = False
            self._server_companion_recovery_online_since = None
            self._server_companion_recovery_outage_sequence = 0
        self._server_companion_poll_token += 1
        # A poll still in flight for the old token is discarded on return
        # without clearing the flag, so clear it here (as stopping polling
        # does); otherwise every later poll is skipped and the panel freezes.
        self._server_companion_poll_inflight = False
        self._server_companion_poll_paused = False
        self._server_companion_consecutive_offline_polls = 0
        self._server_companion_first_offline_strike_mono = None
        self._server_companion_visible_snapshot = dict(snapshot)
        self._server_companion_observation_samples.clear()
        self._server_companion_offline_since = None
        self._set_server_companion_poll_interval(COMPANION_POLL_ONLINE_SECONDS)
        self._server_companion_obj = obj
        self._server_companion_snapshot = snapshot
        self._record_server_companion_monitor_started(new_key)
        if persist:
            data = server_companion_state.persisted_from_obj(obj)
            self._last_server_companion_saved = data
            try:
                save_last_companion_server(data)
            except Exception:
                pass
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            panel.set_server_snapshot(snapshot)
            self._refresh_server_companion_restart_learning_summary()
            panel.set_polling_paused(False)
        self._refresh_server_companion_monitor_highlight()
        self._start_server_companion_polling()

    def _server_companion_actively_polling(self, key: str) -> bool:
        """``key`` is the monitored server and its polling is running."""
        return bool(
            key == self._server_companion_restart_learning_key()
            and getattr(self, "_server_companion_snapshot", None) is not None
            and bool(self.settings.get("show_server_companion", False))
            and not bool(getattr(self, "_server_companion_poll_paused", False))
            and int(getattr(self, "_server_companion_poll_timer_id", 0) or 0)
        )

    def _keep_server_companion_session(self, obj: ServerObject, key: str, persist: bool) -> None:
        """Re-selecting the server already being polled (for example when
        DayZ starts after joining it) keeps the poll generation and the
        monitoring session. A new session would end a restart still in
        progress as ``SERVER_SWITCH`` and make it learning-ineligible."""
        self._debug_server_companion_alert(
            f"same server re-selected; keeping monitoring session: server={key!r}"
        )
        self._server_companion_obj = obj
        if persist:
            data = server_companion_state.persisted_from_obj(obj)
            self._last_server_companion_saved = data
            try:
                save_last_companion_server(data)
            except Exception:
                pass
        self._record_server_companion_monitor_started(key)
        self._refresh_server_companion_monitor_highlight()

    def clear_server_companion(self):
        self._cancel_server_companion_recovery_confirmation()
        self._cancel_server_companion_pending_recovery_alert()
        DZLLWindow._close_server_companion_connectivity_incident(
            self, "server_cleared"
        )
        self._record_server_companion_monitor_ended(
            "clear", source="companion_server_cleared"
        )
        self._server_companion_poll_token += 1
        self._server_companion_snapshot = None
        self._server_companion_obj = None
        self._last_server_companion_saved = {}
        self._server_companion_consecutive_offline_polls = 0
        self._server_companion_first_offline_strike_mono = None
        self._server_companion_visible_snapshot = None
        self._server_companion_observation_samples.clear()
        self._server_companion_offline_since = None
        self._server_companion_recovery_alert_suppressed = False
        self._server_companion_recovery_online_since = None
        self._server_companion_recovery_outage_sequence = 0
        self._server_companion_restart_warning_fired.clear()
        self._set_server_companion_poll_interval(COMPANION_POLL_ONLINE_SECONDS)
        self._stop_server_companion_polling()
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            if hasattr(panel, "set_restart_alert_usability"):
                panel.set_restart_alert_usability(self._server_companion_restart_alert_usability_summary())
            panel.clear_server()
        clear_last_companion_server()
        self._refresh_server_companion_monitor_highlight()

    def join_server_companion(self):
        obj = getattr(self, "_server_companion_obj", None)
        if not isinstance(obj, ServerObject):
            return
        try:
            key = fav_key(obj.ip, int(obj.gport))
            current = self._obj_by_key.get(key)
            if isinstance(current, ServerObject):
                obj = current
                self._server_companion_obj = current
        except Exception:
            pass
        self._join_row_for_obj(obj)

    def _server_companion_should_poll(self) -> bool:
        if not bool(self.settings.get("show_server_companion", False)):
            self._debug_server_companion_alert("poll skipped: Server Companion disabled")
            return False
        if getattr(self, "_server_companion_snapshot", None) is None:
            self._debug_server_companion_alert("poll skipped: no monitored server snapshot")
            return False
        if bool(getattr(self, "_server_companion_poll_paused", False)):
            self._debug_server_companion_alert("poll skipped: polling paused")
            return False
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None and panel.get_root() is not None:
            self._debug_server_companion_alert(
                f"poll allowed: panel has root docked={bool(self._server_companion_dock.docked)}"
            )
            return True
        docked_revealed = bool(self._server_companion_dock.docked) and bool(
            getattr(getattr(self, "server_companion_revealer", None), "get_reveal_child", lambda: False)()
        )
        self._debug_server_companion_alert(f"poll {'allowed' if docked_revealed else 'skipped'}: docked revealer visible={docked_revealed}")
        return docked_revealed

    def _start_server_companion_polling(self):
        if not self._server_companion_should_poll():
            return
        key = self._server_companion_restart_learning_key()
        if key:
            self._debug_server_companion_alert(
                "Companion polling start ensuring learner ownership: "
                f"server={key!r} "
                f"generation={int(getattr(self, '_server_companion_poll_token', 0) or 0)}"
            )
            self._record_server_companion_monitor_started(key)
        if not self._server_companion_poll_timer_id:
            self._server_companion_poll_timer_id = GLib.timeout_add_seconds(
                self._server_companion_poll_interval_secs,
                self._server_companion_poll_tick,
            )
        self._submit_server_companion_poll()

    def _set_server_companion_poll_interval(self, interval_secs: int):
        interval_secs = int(interval_secs)
        if interval_secs == int(getattr(self, "_server_companion_poll_interval_secs", 0) or 0):
            return
        self._server_companion_poll_interval_secs = interval_secs
        timer_id = int(getattr(self, "_server_companion_poll_timer_id", 0) or 0)
        if timer_id:
            try:
                GLib.source_remove(timer_id)
            except Exception:
                pass
            self._server_companion_poll_timer_id = 0
        if self._server_companion_should_poll():
            self._server_companion_poll_timer_id = GLib.timeout_add_seconds(
                self._server_companion_poll_interval_secs,
                self._server_companion_poll_tick,
            )

    def _stop_server_companion_polling(self):
        self._cancel_server_companion_recovery_confirmation()
        self._cancel_server_companion_pending_recovery_alert()
        DZLLWindow._close_server_companion_connectivity_incident(
            self, "polling_stopped"
        )
        self._server_companion_poll_token = int(
            getattr(self, "_server_companion_poll_token", 0) or 0
        ) + 1
        self._server_companion_poll_inflight = False
        self._server_companion_consecutive_offline_polls = 0
        self._server_companion_first_offline_strike_mono = None
        if bool(
            getattr(self, "_server_companion_recovery_alert_suppressed", False)
        ):
            self._server_companion_recovery_online_since = None
        self._server_companion_visible_snapshot = None
        timer_id = int(getattr(self, "_server_companion_poll_timer_id", 0) or 0)
        if timer_id:
            try:
                GLib.source_remove(timer_id)
            except Exception:
                pass
        self._server_companion_poll_timer_id = 0

    def _server_companion_poll_tick(self):
        if not self._server_companion_should_poll():
            self._server_companion_poll_timer_id = 0
            return False
        self._submit_server_companion_poll()
        return True

    def _submit_server_companion_poll(self):
        if (
            self._server_companion_poll_inflight
            or getattr(self, "_server_companion_recovery_candidate", None) is not None
            or bool(
                getattr(
                    self,
                    "_server_companion_recovery_confirmation_inflight",
                    False,
                )
            )
            or not self._server_companion_should_poll()
        ):
            return
        if DZLLWindow._companion_authority_intake_paused(
            self, self._server_companion_restart_learning_key()
        ):
            # R8a: the learning backlog for this server is draining; the poll
            # timer keeps ticking and polling resumes once capacity returns.
            self._debug_server_companion_alert(
                "poll skipped: restart-learning intake paused while queued "
                "learning updates drain"
            )
            return
        snapshot = dict(self._server_companion_snapshot or {})
        ip = str(snapshot.get("ip") or "")
        qport = int(snapshot.get("qport") or 0)
        if not ip or qport <= 0:
            return

        token = int(self._server_companion_poll_token)
        self._server_companion_poll_inflight = True

        def worker():
            info = query_server_live(ip, qport)
            GLib.idle_add(self._apply_server_companion_live_result, token, info)

        try:
            self._hi_executor.submit(worker)
        except Exception:
            self._server_companion_poll_inflight = False

    def _apply_server_companion_live_result(
        self,
        token: int,
        info: dict,
        *,
        confirmed_recovery: dict | None = None,
    ):
        if token != int(getattr(self, "_server_companion_poll_token", 0)):
            return False
        pending_key = self._server_companion_restart_learning_key()
        if pending_key and DZLLWindow._companion_authority_work_pending(self, pending_key):
            # R8: an earlier poll's finish (or its learning rebuild) is still
            # pending.  Apply this result after it, in order, so window state
            # is read and updated exactly as with synchronous rebuilds.  The
            # poll stays in flight meanwhile, which also pauses new polls.
            queued = DZLLWindow._run_when_companion_authority_current(
                self,
                pending_key,
                lambda: DZLLWindow._apply_server_companion_live_result(
                    self, token, info, confirmed_recovery=confirmed_recovery
                ),
            )
            if queued is None:
                # R8a: refused at the bound; drop this result like a lost
                # poll so polling continues once capacity returns.
                self._server_companion_poll_inflight = False
            return False
        self._server_companion_poll_inflight = False
        if not self._server_companion_should_poll():
            return False

        snapshot = dict(self._server_companion_snapshot or {})
        now = time.monotonic()
        now_wall = time.time()
        key = self._server_companion_restart_learning_key()
        disposition = live_result_disposition(info)
        DZLLWindow._observe_restart_seed_poll(
            self, key, now_wall, disposition is LiveResultDisposition.HEALTHY
        )
        confirmed_offline = (
            not bool(snapshot.get("online", False))
            and int(
                getattr(
                    self,
                    "_server_companion_consecutive_offline_polls",
                    0,
                )
                or 0
            )
            >= 2
        )
        connectivity_excluded = False
        learning_suspended = False
        guard = getattr(self, "_server_companion_connectivity", None)
        scope = (str(key), int(token)) if guard is not None and key else None
        if scope is not None:
            try:
                if disposition is LiveResultDisposition.HEALTHY:
                    connectivity_excluded = (
                        DZLLWindow._gate_server_companion_recovery_connectivity(
                            self,
                            guard,
                            scope,
                            confirmed_offline=confirmed_offline,
                            confirmation_pending=(
                                confirmed_offline and confirmed_recovery is None
                            ),
                        )
                    )
                    if connectivity_excluded:
                        confirmed_recovery = None
                elif disposition in {
                    LiveResultDisposition.NEUTRAL,
                    LiveResultDisposition.PROTOCOL_FAILURE,
                }:
                    guard.note_observation(
                        scope, confirmed_offline=confirmed_offline
                    )
                else:
                    guard.note_failure(scope, confirmed_offline=confirmed_offline)
                learning_suspended = guard.learning_suspended(scope)
            except Exception as exc:
                self._debug_server_companion_alert(
                    f"connectivity guard failed safely: {exc!r}"
                )
                # Fail closed for this observation only.
                learning_suspended = disposition is not LiveResultDisposition.HEALTHY
                if disposition is LiveResultDisposition.HEALTHY and confirmed_offline:
                    DZLLWindow._neutralise_server_companion_incident(
                        self, "connectivity_guard_error", resume=True
                    )
                    connectivity_excluded = True
                    confirmed_recovery = None
        if (
            disposition is LiveResultDisposition.HEALTHY
            and confirmed_offline
            and confirmed_recovery is None
            and not connectivity_excluded
        ):
            self._schedule_server_companion_recovery_confirmation()
            return False
        phase2_update = None
        if key and not learning_suspended:
            try:
                phase2_update = self._companion_restart_phase2.ingest_live_result(
                    key,
                    poll_generation=token,
                    info=info,
                    wall_at=now_wall,
                    monotonic_at=now,
                )
            except Exception as exc:
                self._debug_server_companion_alert(f"Phase 2 poll mapping failed safely: {exc!r}")
            if (
                phase2_update is not None
                and not getattr(phase2_update, "accepted", True)
                and getattr(phase2_update, "rejected_reason", None)
                == "no_active_monitoring_session"
                and DZLLWindow._companion_session_pending_durability(self, key)
            ):
                # R7: a session whose start is still being committed in the
                # background becomes usable once its write completes.
                self._record_server_companion_monitor_started(key)
        return DZLLWindow._finish_server_companion_live_result_when_current(
            self,
            token=token,
            key=key,
            info=info,
            snapshot=snapshot,
            now=now,
            now_wall=now_wall,
            disposition=disposition,
            confirmed_offline=confirmed_offline,
            confirmed_recovery=confirmed_recovery,
            guard=guard,
            phase2_update=phase2_update,
        )

    def _finish_server_companion_live_result_when_current(
        self,
        *,
        token: int,
        key,
        info: dict,
        snapshot: dict,
        now: float,
        now_wall: float,
        disposition,
        confirmed_offline: bool,
        confirmed_recovery: dict | None,
        guard,
        phase2_update,
    ):
        """R8: finish a poll result once the server's learning authority is current.

        The observation has already been ingested (and its learning rebuild
        queued).  Everything after it reads the rebuilt authority or depends
        on window state that the next poll reads, so it runs at once when no
        rebuild is pending and otherwise in order after the rebuild is
        installed, on the GTK thread.  A deferred finish whose poll was
        superseded (server switch, stop, clear, shutdown) is dropped: its
        evidence is already saved, but it never alerts or updates the
        presentation of a different monitoring session.
        """

        state = {"deferred": False}

        def finish() -> None:
            if state["deferred"] and not DZLLWindow._server_companion_deferred_result_current(
                self, token, key
            ):
                self._debug_server_companion_alert(
                    "deferred poll result dropped after monitoring changed: "
                    f"server={key!r} generation={token}"
                )
                return
            DZLLWindow._finish_server_companion_live_result(
                self,
                token=token,
                key=key,
                info=info,
                snapshot=snapshot,
                now=now,
                now_wall=now_wall,
                disposition=disposition,
                confirmed_offline=confirmed_offline,
                confirmed_recovery=confirmed_recovery,
                guard=guard,
                phase2_update=phase2_update,
            )

        if DZLLWindow._run_when_companion_authority_current(self, key, finish) is False:
            state["deferred"] = True
        return False

    def _server_companion_deferred_result_current(self, token: int, key) -> bool:
        return bool(
            not bool(getattr(self, "_shutdown_cleanup_done", False))
            and int(token) == int(getattr(self, "_server_companion_poll_token", 0) or 0)
            and self._server_companion_restart_learning_key() == key
        )

    def _finish_server_companion_live_result(
        self,
        *,
        token: int,
        key,
        info: dict,
        snapshot: dict,
        now: float,
        now_wall: float,
        disposition,
        confirmed_offline: bool,
        confirmed_recovery: dict | None,
        guard,
        phase2_update,
    ):
        if disposition in {
            LiveResultDisposition.NEUTRAL,
            LiveResultDisposition.PROTOCOL_FAILURE,
        }:
            if (
                int(getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0) == 1
                and not pending_strike_is_recent(
                    getattr(self, "_server_companion_first_offline_strike_mono", None),
                    now,
                    COMPANION_POLL_ONLINE_SECONDS,
                )
            ):
                self._server_companion_consecutive_offline_polls = 0
                self._server_companion_first_offline_strike_mono = None
            self._debug_server_companion_alert(
                f"poll result preserved: disposition={disposition.value} "
                f"consecutive={int(getattr(self, '_server_companion_consecutive_offline_polls', 0) or 0)}"
            )
        elif disposition is LiveResultDisposition.HEALTHY:
            self._debug_server_companion_alert(
                f"poll result: online name={str(snapshot.get('name') or '')!r} alert_enabled={bool(getattr(self, '_server_companion_restart_alert_enabled', False))}"
            )
            snapshot["ping"] = int((info or {}).get("ping_ms", snapshot.get("ping", -1)) or 0)
            snapshot["players"] = int((info or {}).get("players", snapshot.get("players", 0)) or 0)
            snapshot["max_players"] = int((info or {}).get("max_players", snapshot.get("max_players", 0)) or 0)
            queue = (info or {}).get("queue")
            if queue is None:
                snapshot.pop("queue", None)
                queue_value = -1
            else:
                queue_value = int(queue)
                snapshot["queue"] = queue_value
            companion_obj = getattr(self, "_server_companion_obj", None)
            if isinstance(companion_obj, ServerObject):
                companion_obj.queue = queue_value
            live_time = str((info or {}).get("time") or "")
            if live_time:
                snapshot["time"] = live_time
            snapshot["online"] = True
            snapshot.pop("connectivity", None)
            self._server_companion_offline_since = None
            self._server_companion_consecutive_offline_polls = 0
            self._server_companion_first_offline_strike_mono = None
            self._set_server_companion_poll_interval(COMPANION_POLL_ONLINE_SECONDS)
            if confirmed_recovery is not None and confirmed_offline:
                held = self._maybe_hold_server_companion_confirmed_recovery_alert(
                    snapshot,
                    now=now,
                    now_wall=now_wall,
                    confirmed_recovery=confirmed_recovery,
                )
                if not held:
                    self._emit_server_companion_confirmed_recovery_alert(
                        snapshot, now=now, now_wall=now_wall
                    )
        else:
            self._update_server_companion_recovery_alert_rearm(
                now, qualifying_failure=True
            )
            prior_failures = int(
                getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0
            )
            first_strike_mono = getattr(
                self, "_server_companion_first_offline_strike_mono", None
            )
            if prior_failures >= 2:
                self._server_companion_consecutive_offline_polls = prior_failures + 1
            elif prior_failures == 1 and pending_strike_is_recent(
                first_strike_mono,
                now,
                COMPANION_POLL_ONLINE_SECONDS,
            ):
                self._server_companion_consecutive_offline_polls = 2
            else:
                self._server_companion_consecutive_offline_polls = 1
                self._server_companion_first_offline_strike_mono = now
            failure_count = int(self._server_companion_consecutive_offline_polls)
            if guard is not None and guard.local_failure_active():
                # Both independent providers failed: present a local
                # connectivity problem, not a confirmed server outage.
                snapshot["connectivity"] = "local_failure"
            else:
                snapshot.pop("connectivity", None)
            if failure_count < 2:
                self._set_server_companion_poll_interval(COMPANION_POLL_ONLINE_SECONDS)
                self._debug_server_companion_alert(
                    "poll result: qualifying failure strike 1; visible online state preserved"
                )
            else:
                snapshot["ping"] = -1
                snapshot["online"] = False
                offline_since = getattr(self, "_server_companion_offline_since", None)
                if offline_since is None:
                    offline_since = now
                    self._server_companion_offline_since = offline_since
                    self._server_companion_recovery_outage_sequence = int(
                        getattr(
                            self,
                            "_server_companion_recovery_outage_sequence",
                            0,
                        )
                        or 0
                    ) + 1
                self._set_server_companion_poll_interval(COMPANION_POLL_OFFLINE_SECONDS)
                self._debug_server_companion_alert(
                    f"poll result: offline consecutive={failure_count} "
                    f"offline_seconds={now - float(offline_since):.1f}"
                )

        new_online = bool(snapshot.get("online", False))
        self._server_companion_snapshot = snapshot
        if disposition is LiveResultDisposition.HEALTHY:
            self._update_server_companion_recovery_alert_rearm(now, healthy=True)
        if phase2_update is not None:
            session_id = self._companion_restart_phase2.active_monitoring_session_id(
                key
            )
            if bool(getattr(phase2_update, "accepted", False)):
                if (
                    session_id
                    and session_id
                    != str(
                        getattr(
                            self,
                            "_server_companion_phase2_first_accept_session_id",
                            "",
                        )
                        or ""
                    )
                ):
                    self._server_companion_phase2_first_accept_session_id = session_id
                    self._debug_server_companion_alert(
                        "restart-learning first observation accepted: "
                        f"server={key!r} generation={token} session={session_id!r}"
                    )
            else:
                reason = str(
                    getattr(phase2_update, "rejected_reason", None) or "unknown"
                )
                rejection_key = (key, token, session_id, reason)
                logged = getattr(
                    self, "_server_companion_phase2_logged_rejections", None
                )
                if not isinstance(logged, set):
                    logged = set()
                    self._server_companion_phase2_logged_rejections = logged
                if rejection_key not in logged:
                    logged.add(rejection_key)
                    self._debug_server_companion_alert(
                        "restart-learning observation rejected: "
                        f"server={key!r} generation={token} "
                        f"session={session_id!r} reason={reason!r}"
                    )
            DZLLWindow._handle_phase2_query_visible_repopulation_alert(
                self,
                phase2_update,
                snapshot,
            )
            self._handle_phase2_finalized_events(phase2_update, snapshot)
        self._maybe_play_server_companion_restart_warning(snapshot)
        DZLLWindow._maybe_play_restart_seed_warning(self, snapshot)
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            visible_snapshot = snapshot
            if (
                not new_online
                and int(getattr(self, "_server_companion_consecutive_offline_polls", 0) or 0) < 2
            ):
                visible_snapshot = dict(getattr(self, "_server_companion_visible_snapshot", None) or snapshot)
            self._server_companion_visible_snapshot = dict(visible_snapshot)
            panel.set_server_snapshot(visible_snapshot)
            self._refresh_server_companion_restart_learning_summary()
            panel.set_polling_paused(False)
        return False

    def _gate_server_companion_recovery_connectivity(
        self,
        guard,
        scope,
        *,
        confirmed_offline: bool,
        confirmation_pending: bool,
    ) -> bool:
        """Decide a healthy observation after a failure sequence.

        Returns True when the failure sequence is excluded from learning and
        alerts (it was neutralised).  A verified sequence keeps its incident
        open while the recovery confirmation query is pending, and closes it
        once the confirmed recovery is applied.
        """

        if not guard.incident_open(scope):
            if confirmed_offline:
                # Visible offline with no connectivity record: unverifiable.
                DZLLWindow._neutralise_server_companion_incident(
                    self, "connectivity_unrecorded", resume=True
                )
                return True
            return False
        incident = guard.incident
        verdict = guard.evaluate_recovery(scope, confirmed_offline=confirmed_offline)
        if verdict is IncidentVerdict.VERIFIED_HEALTHY:
            if not confirmation_pending:
                guard.close_incident("verified_recovery")
            return False
        multi_failure = bool(
            confirmed_offline or int(getattr(incident, "failure_count", 0) or 0) >= 2
        )
        excluded = verdict is IncidentVerdict.CONTAMINATED or multi_failure
        if excluded:
            DZLLWindow._neutralise_server_companion_incident(
                self, f"recovery_{verdict.value}", resume=True
            )
        guard.resume_learning()
        guard.close_incident(f"recovery_{verdict.value}")
        self._debug_server_companion_alert(
            "failure sequence ended without verified local connectivity: "
            f"verdict={verdict.value} excluded={excluded} "
            f"reasons={sorted(getattr(incident, 'reasons', ()) or ())!r}"
        )
        return excluded

    def _handle_phase2_query_visible_repopulation_alert(
        self,
        update,
        snapshot: dict,
    ) -> None:
        event_id = str(
            getattr(update, "query_visible_repopulation_event_id", None) or ""
        )
        if not event_id:
            return
        key = self._server_companion_restart_learning_key()
        if not key:
            return
        online = bool((snapshot or {}).get("online", False))
        players = int((snapshot or {}).get("players", 0) or 0)
        alert_enabled = bool(
            getattr(
                self,
                "_server_companion_restart_alert_enabled",
                False,
            )
        )
        if not (online and players > 0 and alert_enabled):
            return
        try:
            suppression = self._companion_restart_phase2.event_suppression_key(
                key,
                kind=AlertKeyKind.GENERIC_RECOVERY,
                event_id=event_id,
            )
            reserved = self._companion_restart_phase2.mark_fired(
                key,
                suppression,
                now=time.time(),
            )
        except Exception as exc:
            self._debug_server_companion_alert(
                "query-visible first-repopulation alert reservation failed safely: "
                f"server={key!r} event={event_id!r} error={exc!r}"
            )
            return
        if reserved:
            self._debug_server_companion_alert(
                "query-visible recovery alert emitted on first repopulation: "
                f"server={key!r} event={event_id!r}"
            )
            self._server_companion_alert_back_online(
                snapshot,
                alert_type="query-visible rejoin",
            )

    def _handle_phase2_finalized_events(self, update, snapshot: dict) -> None:
        key = self._server_companion_restart_learning_key()
        if not key:
            return
        for event in tuple(getattr(update, "finalized_events", ()) or ()):
            DZLLWindow._check_restart_seed_contradiction(self, key, event)
            if DZLLWindow._resolve_server_companion_pending_recovery_alert(
                self, event, snapshot
            ):
                continue
            if self._server_companion_is_validated_query_visible_recovery(event):
                alert_enabled = bool(
                    getattr(
                        self,
                        "_server_companion_restart_alert_enabled",
                        False,
                    )
                )
                if alert_enabled:
                    try:
                        suppression = (
                            self._companion_restart_phase2.event_suppression_key(
                                key,
                                kind=AlertKeyKind.GENERIC_RECOVERY,
                                event_id=event.event_id,
                            )
                        )
                        reserved = self._companion_restart_phase2.mark_fired(
                            key,
                            suppression,
                            now=time.time(),
                        )
                    except Exception as exc:
                        reserved = False
                        self._debug_server_companion_alert(
                            "query-visible recovery alert reservation failed safely: "
                            f"server={key!r} event={event.event_id!r} error={exc!r}"
                        )
                    if reserved:
                        self._debug_server_companion_alert(
                            "query-visible recovery alert emitted immediately: "
                            f"server={key!r} event={event.event_id!r}"
                        )
                        self._server_companion_alert_back_online(
                            snapshot,
                            alert_type="query-visible rejoin",
                        )
                # This physical event is query-visible-only. Never offer it to
                # the generic offline-recovery consumer later in this handler.
                continue
            outage_start = event.outage.first_failure_at
            outage_end = event.outage.info_return_at
            generic_duration_ok = bool(
                outage_start is not None
                and outage_end is not None
                and outage_end - outage_start >= COMPANION_ALERT_REARM_OFFLINE_SECONDS
            )
            try:
                decision = self._companion_restart_phase2.decision(
                    key,
                    now=time.time(),
                    server_online_healthy=bool((snapshot or {}).get("online", False)),
                    restart_alert_enabled=bool(getattr(self, "_server_companion_restart_alert_enabled", False)),
                    event=event,
                    generic_duration_ok=generic_duration_ok,
                )
            except Exception as exc:
                self._debug_server_companion_alert(f"Phase 2 event policy failed safely: {exc!r}")
                continue
            if SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED:
                dispatch_state = {"returned": False}

                def recovery_result(
                    result, decision=decision, dispatch_state=dispatch_state
                ) -> None:
                    # R8: a dispatch ordered behind a pending learning
                    # rebuild reports here; a schema-3 safe fallback then
                    # runs in the same order the synchronous path used.
                    if dispatch_state["returned"] and result.source != "schema4":
                        DZLLWindow._dispatch_phase2_schema3_recovery(
                            self, key, decision, snapshot
                        )

                result = self._companion_restart_phase2.dispatch_authority_consumer_action(
                    key,
                    kind="generic_recovery",
                    now=time.time(),
                    action=lambda: (
                        self._server_companion_alert_back_online(
                            snapshot, alert_type="back online"
                        )
                        is None
                    ),
                    on_result=recovery_result,
                    still_wanted=lambda: (
                        not bool(getattr(self, "_shutdown_cleanup_done", False))
                        and self._server_companion_restart_learning_key() == key
                    ),
                )
                dispatch_state["returned"] = True
                if result.source == "schema4":
                    continue
            DZLLWindow._dispatch_phase2_schema3_recovery(self, key, decision, snapshot)
        self._refresh_server_companion_restart_learning_summary()

    def _dispatch_phase2_schema3_recovery(self, key, decision, snapshot) -> None:
        action = decision.preferred_recovery_action
        key_to_record = None
        alert_type = "back online"
        if action is RecoveryAction.QUERY_VISIBLE_RECOVERY:
            key_to_record = decision.query_visible_key
            alert_type = "query-visible rejoin"
        elif action is RecoveryAction.SCHEDULED_RECOVERY:
            key_to_record = decision.scheduled_event_key
            alert_type = "scheduled restart recovery"
        elif action is RecoveryAction.GENERIC_RECOVERY:
            key_to_record = decision.generic_recovery_key
        if key_to_record is not None:
            self._server_companion_alert_back_online(snapshot, alert_type=alert_type)
            self._companion_restart_phase2.mark_fired(key, key_to_record, now=time.time())

    @staticmethod
    def _server_companion_is_validated_query_visible_recovery(event) -> bool:
        return bool(
            getattr(event, "outcome", None)
            is EventOutcome.STRONG_QUERY_VISIBLE_RESTART
            and bool(getattr(event, "coverage_complete", False))
            and bool(getattr(getattr(event, "query_health", None), "continuous", False))
            and getattr(getattr(event, "outage", None), "first_failure_at", None)
            is None
            and getattr(
                getattr(event, "outage", None),
                "confirmed_offline_at",
                None,
            )
            is None
            and getattr(
                getattr(event, "recovery", None),
                "stable_recovery_at",
                None,
            )
            is not None
        )

    def _maybe_play_server_companion_restart_warning(self, snapshot: dict | None):
        key = self._server_companion_restart_learning_key()
        if not key:
            self._debug_server_companion_alert("restart-warning skipped: no restart-learning key")
            return
        if DZLLWindow._restart_seed_blocks_sc_warning(self, key, time.time()):
            self._debug_server_companion_alert(
                "restart-warning skipped: restart-seed layer owns this restart"
            )
            return
        try:
            decision = self._companion_restart_phase2.decision(
                key,
                now=time.time(),
                server_online_healthy=bool((snapshot or {}).get("online", False)),
                restart_alert_enabled=bool(getattr(self, "_server_companion_restart_alert_enabled", False)),
            )
        except Exception as exc:
            self._debug_server_companion_alert(f"restart-warning policy unavailable: {exc!r}")
            return
        if SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED:
            action_result: dict[str, object] = {}
            warning_state = {"returned": False}

            def play_schema4_warning() -> bool:
                ok, message = self._play_server_companion_restart_warning_sound()
                action_result["message"] = message
                return bool(ok)

            def schema4_warning_result(result) -> None:
                # Runs on the GTK thread once the outcome is final: at once
                # with inline persistence, or after the reservation's durable
                # commit with background persistence.
                if result.source != "schema4":
                    # R8: a dispatch ordered behind a pending learning
                    # rebuild takes the schema-3 safe fallback here.
                    if warning_state["returned"]:
                        DZLLWindow._play_phase2_schema3_warning(self, key, decision)
                    return
                message = action_result.get("message")
                self._set_server_companion_alert_audio_status(
                    None if result.emitted else (str(message) if message else None)
                )

            result = self._companion_restart_phase2.dispatch_authority_consumer_action(
                key,
                kind="scheduled_warning",
                now=time.time(),
                action=play_schema4_warning,
                on_result=schema4_warning_result,
                still_wanted=lambda: (
                    not bool(getattr(self, "_shutdown_cleanup_done", False))
                    and self._server_companion_restart_learning_key() == key
                    and bool(
                        getattr(self, "_server_companion_restart_alert_enabled", False)
                    )
                ),
            )
            warning_state["returned"] = True
            if result.source == "schema4":
                return
        DZLLWindow._play_phase2_schema3_warning(self, key, decision)

    def _play_phase2_schema3_warning(self, key, decision) -> None:
        if not decision.warning_eligible or decision.warning_key is None:
            self._debug_server_companion_alert(
                "restart-warning skipped: "
                + ",".join(item.value for item in decision.warning_reasons)
            )
            return
        ok, message = self._play_server_companion_restart_warning_sound()
        if ok:
            self._companion_restart_phase2.mark_fired(
                key, decision.warning_key, now=time.time()
            )
        else:
            self._debug_server_companion_alert(f"restart-warning playback failed; not marking fired: {message}")
        self._set_server_companion_alert_audio_status(None if ok else message)

    def toggle_server_companion_polling(self):
        if getattr(self, "_server_companion_snapshot", None) is None:
            return
        self._server_companion_poll_paused = not bool(getattr(self, "_server_companion_poll_paused", False))
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None:
            panel.set_polling_paused(self._server_companion_poll_paused)
        if self._server_companion_poll_paused:
            self._record_server_companion_monitor_ended(
                "paused", source="companion_play_pause_button"
            )
            self._stop_server_companion_polling()
        else:
            self._record_server_companion_monitor_started()
            self._start_server_companion_polling()

    def set_server_companion_restart_alert_enabled(self, enabled: bool):
        self._server_companion_restart_alert_enabled = bool(enabled)
        self.settings["server_companion_restart_alert_enabled"] = self._server_companion_restart_alert_enabled
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def set_server_companion_alert_volume(self, volume: int):
        try:
            self._server_companion_alert_volume = max(0, min(100, int(volume)))
        except Exception:
            self._server_companion_alert_volume = server_companion_audio.DEFAULT_ALERT_VOLUME
        self.settings["server_companion_alert_volume"] = self._server_companion_alert_volume
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def set_server_companion_alert_sound(self, sound: str):
        sound = server_companion_audio.normalize_alert_sound(sound)
        self._server_companion_alert_sound = sound
        self.settings["server_companion_alert_sound"] = sound
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _set_server_companion_alert_audio_status(self, message: str | None):
        panel = getattr(self, "server_companion_panel", None)
        if panel is not None and hasattr(panel, "set_alert_audio_status"):
            panel.set_alert_audio_status(message)

    def test_server_companion_alert_sound(self, volume: int):
        self.set_server_companion_alert_volume(volume)
        ok, message = self._play_server_companion_online_sound()
        self._set_server_companion_alert_audio_status(None if ok else message)

    def _server_companion_alert_back_online(self, snapshot: dict, alert_type: str = "back online"):
        self._debug_server_companion_alert(
            f"alert firing: type={alert_type!r} sound_category='online' "
            f"server={self._server_companion_alert_server_label(snapshot)}"
        )
        ok, message = self._play_server_companion_online_sound()
        self._set_server_companion_alert_audio_status(None if ok else message)
        server_companion_audio.send_back_online_notification(self.get_application, snapshot)

    def _play_server_companion_online_sound(self):
        return self._play_server_companion_alert_sound("online")

    def _play_server_companion_restart_warning_sound(self):
        return self._play_server_companion_alert_sound("restart_warning")

    def _play_server_companion_alert_sound(self, event: str):
        return server_companion_audio.play_alert_sound(
            event,
            volume=getattr(self, "_server_companion_alert_volume", server_companion_audio.DEFAULT_ALERT_VOLUME),
            sound=getattr(self, "_server_companion_alert_sound", server_companion_audio.DEFAULT_ALERT_SOUND),
            debug=self._debug_server_companion_alert,
        )

    # ----------------------------
    # Startup sequence
    # ----------------------------
    def _startup_notice_blockers_visible(self) -> bool:
        widgets = (
            getattr(self, "settings_scrim", None),
            getattr(self, "settings_revealer", None),
            getattr(self, "start_steam_join_scrim", None),
            getattr(self, "start_steam_join_box", None),
            getattr(
                getattr(self, "_join_preparation_overlay_ui", None),
                "join_preparation_scrim",
                None,
            ),
            getattr(
                getattr(self, "_join_preparation_overlay_ui", None),
                "join_preparation_card",
                None,
            ),
        )
        for widget in widgets:
            if widget is None:
                continue
            reveal_getter = getattr(widget, "get_reveal_child", None)
            if callable(reveal_getter):
                try:
                    if bool(reveal_getter()):
                        return True
                except Exception:
                    pass
                continue
            try:
                if bool(widget.get_visible()):
                    return True
            except Exception:
                pass
        return False

    def _connect_startup_notice_blockers(self) -> None:
        widgets = (
            getattr(self, "settings_scrim", None),
            getattr(self, "settings_revealer", None),
            getattr(self, "start_steam_join_scrim", None),
            getattr(self, "start_steam_join_box", None),
            getattr(
                getattr(self, "_join_preparation_overlay_ui", None),
                "join_preparation_scrim",
                None,
            ),
            getattr(
                getattr(self, "_join_preparation_overlay_ui", None),
                "join_preparation_card",
                None,
            ),
        )
        for widget in widgets:
            if widget is None:
                continue
            for signal in ("notify::visible", "notify::reveal-child"):
                try:
                    widget.connect(signal, lambda *_: self._retry_restart_learning_notice())
                except Exception:
                    pass

    def _retry_restart_learning_notice(self):
        coordinator = getattr(self, "_startup_presentation", None)
        if coordinator is not None:
            coordinator.blocker_visibility_changed()
        return False

    def _server_companion_import_startup_notice(self):
        result = getattr(self, "_companion_import_startup_result", None)
        if result is None or not result.notice_title:
            deletion = getattr(self, "_companion_deletion_startup_result", None)
            if deletion is None or not deletion.notice_title:
                return None
            deletion_code = {
                "failed": error_codes.E0641,
                "pending_invalid": error_codes.E0641,
                "conflict": error_codes.E0642,
            }.get(str(deletion.status), "")
            return RuntimeNotice(
                kind=(
                    "learning_data_deleted"
                    if deletion.status == "applied"
                    else "initialization_failed"
                ),
                title=deletion.notice_title,
                body=deletion.notice_body or "",
                code=deletion_code,
                detail=str(getattr(deletion, "error", "") or ""),
            )
        import_code = {
            "pending_invalid": error_codes.E0636,
            "apply_failed": error_codes.E0636,
            "rolled_back": error_codes.E0637,
            "rollback_failed": error_codes.E0638,
        }.get(str(result.status), "")
        return RuntimeNotice(
            kind=(
                "corrupt_state_recovered"
                if result.status in {"applied", "rolled_back"}
                else "initialization_failed"
            ),
            title=result.notice_title,
            body=result.notice_body or "",
            backup_path=str(result.backup_path) if result.backup_path else None,
            code=import_code,
            detail=str(getattr(result, "error", "") or ""),
        )

    def update_install_blocker(self) -> str:
        """Why DZLL must not close for an update install right now, or ""."""
        try:
            if (
                shared_join_preparation_busy(self)
                or preparation_operation_gate(self).state is not PreparationOperationState.IDLE
            ):
                return "a join or mod preparation is running"
        except Exception:
            return "a join or mod preparation is running"
        mods = getattr(getattr(self, "_settings_ui", None), "_mods_mgr_overlay", None)
        if mods is not None and any(
            bool(getattr(mods, name, False))
            for name in ("_mod_operation_running", "_mod_operation_pending", "_batch_unsubscribe_running")
        ):
            return "a Mod Manager operation is running"
        transfer = getattr(self, "companion_learning_transfer", None)
        if transfer is not None and bool(getattr(transfer, "_busy", False)):
            return "a Server Companion import or delete is running"
        return ""

    _CLOSE_ON_LAUNCH_MAX_TRIES = 10

    def _close_dzll_after_dayz_launch(self, attempt_id: int, tries: int = 0) -> bool:
        """"Close DZLL on Launch": quit once DayZ is detected for a Join.

        Waits (up to ~10 s) while work that must not be cut off is running,
        using the same checks as an update install; otherwise stays open."""
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False
        if not bool(self.settings.get("close_dzll_on_launch", False)):
            return False
        blocker = self.update_install_blocker()
        if blocker:
            if tries + 1 < self._CLOSE_ON_LAUNCH_MAX_TRIES:
                GLib.timeout_add(1000, self._close_dzll_after_dayz_launch, attempt_id, tries + 1)
            else:
                logger.info("Close DZLL on Launch skipped: %s", blocker)
                self._join_log(attempt_id, "close DZLL on launch skipped", reason=blocker)
            return False
        logger.info("Close DZLL on Launch: DayZ is running, closing DZLL")
        self._join_log(attempt_id, "closing DZLL on launch")
        app = self.get_application()
        if app is not None:
            app.quit()
        return False

    def begin_update_install(self, session) -> bool:
        """Close DZLL; the approved install (``update_install.ApprovalSession``)
        runs once shutdown is complete."""
        if self.update_install_blocker():
            return False
        app = self.get_application()
        request = getattr(app, "request_update_install", None)
        if not callable(request):
            return False
        request(session)
        return True

    def _on_update_ui_visibility_changed(self, visible: bool):
        coordinator = getattr(self, "_startup_presentation", None)
        if coordinator is not None:
            coordinator.update_visibility_changed(bool(visible))
        return False

    def queue_app_notice(self, notice) -> bool:
        """Show a DZLL notice on the notice card, after any notice already showing."""
        coordinator = getattr(self, "_startup_presentation", None)
        if coordinator is not None:
            return bool(coordinator.queue_notice(notice))
        presenter = getattr(self, "restart_learning_notice_ui", None)
        return bool(presenter is not None and presenter.show(notice))

    def _on_settings_save_failed(self):
        if not bool(getattr(self, "_shutdown_cleanup_done", False)):
            self.queue_app_notice(app_notices.settings_save_notice())
        return False

    def _on_restart_learning_notice_hidden(self):
        coordinator = getattr(self, "_startup_presentation", None)
        if coordinator is not None:
            coordinator.notice_dismissed()
        return False

    def _complete_startup_presentation(self):
        perf_visible = False
        if PERF_LOG_ENABLED:
            try:
                perf_visible = bool(self.startup_dimmer.get_visible())
            except Exception:
                pass
        overlay_start_ns = time.monotonic_ns() if perf_visible else 0
        coordinator = getattr(self, "_startup_presentation", None)
        if coordinator is not None:
            coordinator.complete_startup()
        else:
            self._set_updating(False)
        self._apply_titlebar_counts()
        if perf_visible:
            try:
                visible_rows = int(self.column_view_store.get_n_items())
            except Exception:
                visible_rows = -1
            _log_startup_apply_phase(
                self, "startup_overlay_dismissal", overlay_start_ns,
                timer_scope="exclusive", visible_rows=visible_rows,
            )
        if self._mod_suggestions.allow_pending_restore():
            self._mod_suggestions.schedule_deferred_restore()
        return False

    def _begin_startup_update_from_idle(self):
        self._startup_update_idle_id = 0
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False
        return self._begin_startup_update()

    def _begin_startup_update(self):
        if getattr(self, "_server_db_update_inflight", False):
            self._set_updating(True, "Updating The Server Database, Please Wait…")
            return False

        self._server_db_update_inflight = True
        self._set_updating(True, "Updating The Server Database, Please Wait…")
        self.empty_label.set_visible(False)
        self._startup_db_applied = False
        self._startup_db_provisional = False
        if PERF_LOG_ENABLED:
            log_startup_phase(self._startup_perf_origin_ns, "db_startup_submit", time.monotonic_ns())

        def apply_db_rows_once(rows, ok, provisional=False, allow_batch=False):
            if getattr(self, "_startup_db_applied", False):
                return False
            if provisional:
                if getattr(self, "_startup_db_provisional", False):
                    return False
                self._startup_db_provisional = True
                self._suggestion_provisional_load = True
                apply_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
                try:
                    return self._apply_db_rows(rows, ok)
                finally:
                    self._suggestion_provisional_load = False
                    if PERF_LOG_ENABLED:
                        _log_startup_apply_phase(
                            self, "db_gtk_completion", apply_start_ns,
                            timer_scope="parent", includes="all_db_gtk_apply_phases",
                            rows=len(rows or ()), fetched_ok=ok, provisional=True,
                        )
            self._startup_db_applied = True
            apply_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            def batched_complete(outcome):
                if PERF_LOG_ENABLED:
                    _log_startup_apply_phase(
                        self, "db_gtk_completion", apply_start_ns,
                        timer_scope="parent", includes="all_db_gtk_apply_phases",
                        rows=len(rows or ()), fetched_ok=ok, provisional=False,
                        path="batched", outcome=outcome,
                    )
                self._server_db_update_inflight = False
            result = None
            try:
                result = self._apply_db_rows(
                    rows, ok,
                    allow_startup_batching=allow_batch,
                    batched_complete=batched_complete,
                )
                if result is _STARTUP_DB_APPLY_PENDING:
                    return result
                return result
            finally:
                if PERF_LOG_ENABLED and result is not _STARTUP_DB_APPLY_PENDING:
                    _log_startup_apply_phase(
                        self, "db_gtk_completion", apply_start_ns,
                        timer_scope="parent", includes="all_db_gtk_apply_phases",
                        rows=len(rows or ()), fetched_ok=ok, provisional=False, path="synchronous",
                    )

        def finish_startup(rows, ok, err=None):
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "db_gtk_callback_entry", time.monotonic_ns(),
                                  rows=len(rows or ()), fetched_ok=ok, error=bool(err))
            if err is not None:
                print(f"[DB] Startup server database update failed: {err}")
                if rows:
                    print("[DB] Startup server database update failed; using cached database")
                    try:
                        apply_db_rows_once(rows, False)
                    finally:
                        self._server_db_update_inflight = False
                    return False
                if getattr(self, "_startup_db_provisional", False):
                    self._startup_db_applied = True
                    self._complete_startup_presentation()
                    self._server_db_update_inflight = False
                    return False
                try:
                    apply_db_rows_once([], False)
                finally:
                    self._server_db_update_inflight = False
                return False

            if not ok:
                print("[DB] Startup server database update failed: fetch returned false")
                if rows:
                    print("[DB] Startup server database update failed; using cached database")
                    if getattr(self, "_startup_db_provisional", False):
                        self._startup_db_applied = True
                        self._complete_startup_presentation()
                        self._server_db_update_inflight = False
                        return False
                    try:
                        apply_db_rows_once(rows, False)
                    finally:
                        self._server_db_update_inflight = False
                    return False
                if getattr(self, "_startup_db_provisional", False):
                    self._startup_db_applied = True
                    self._complete_startup_presentation()
                    self._server_db_update_inflight = False
                    return False
                try:
                    apply_db_rows_once([], False)
                finally:
                    self._server_db_update_inflight = False
                return False

            result = None
            try:
                result = apply_db_rows_once(rows, ok, allow_batch=True)
            finally:
                if result is not _STARTUP_DB_APPLY_PENDING:
                    self._server_db_update_inflight = False
            return False

        def db_watchdog():
            if getattr(self, "_startup_db_applied", False):
                return False
            read_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            rows = read_servers_from_db()
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "db_watchdog_gtk_read", read_start_ns,
                                  rows=len(rows))
            apply_db_rows_once(rows, False, True)
            return False

        GLib.timeout_add_seconds(30, db_watchdog)

        def worker():
            worker_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "db_worker_start", worker_start_ns)
            try:
                # Remove downloaded update packages that are installed or
                # superseded (keeps one pending, newer update).
                update_package_module.cleanup_update_cache()
            except Exception:
                pass
            try:
                update_info = startup_update_info(self.settings, save_settings=save_settings)
                if update_info is not None:
                    self._update_info = update_info
            except Exception:
                pass

            try:
                fetch_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
                ok = fetch_db_overwrite_local()
                if PERF_LOG_ENABLED:
                    log_startup_phase(self._startup_perf_origin_ns, "db_worker_fetch", fetch_start_ns,
                                      fetched_ok=ok)
                if not ok:
                    read_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
                    rows = read_servers_from_db()
                    if PERF_LOG_ENABLED:
                        log_startup_phase(self._startup_perf_origin_ns, "db_worker_read_cached", read_start_ns,
                                          rows=len(rows))
                    DZLLWindow._refresh_restart_seed_snapshot(self)
                    GLib.idle_add(finish_startup, rows, False, None, priority=GLib.PRIORITY_DEFAULT)
                    return

                read_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
                rows = read_servers_from_db()
                if PERF_LOG_ENABLED:
                    log_startup_phase(self._startup_perf_origin_ns, "db_worker_read", read_start_ns,
                                      rows=len(rows))
                DZLLWindow._refresh_restart_seed_snapshot(self)

                GLib.idle_add(finish_startup, rows, ok, None, priority=GLib.PRIORITY_DEFAULT)
            except Exception as e:
                GLib.idle_add(finish_startup, [], False, e, priority=GLib.PRIORITY_DEFAULT)
            finally:
                if PERF_LOG_ENABLED:
                    log_startup_phase(self._startup_perf_origin_ns, "db_worker_total", worker_start_ns)

        try:
            self._db_executor.submit(worker)
        except Exception:
            self._server_db_update_inflight = False
            self._complete_startup_presentation()
        return False

    def _refresh_restart_seed_snapshot(self) -> None:
        """Re-read restart seeds after a DB read (DB worker thread).

        The snapshot is immutable and replaced in one assignment, so GTK-side
        readers always see a whole snapshot. A failure leaves the previous
        snapshot in place and never affects the server list.
        """
        try:
            self._restart_seed_snapshot = read_restart_seed_snapshot()
        except Exception:
            logger.exception("Restart seed snapshot refresh failed")

    def _manual_update_server_database(self):
        if getattr(self, "_server_db_update_inflight", False):
            self._set_updating(True, "Updating The Server Database, Please Wait…")
            return

        self._server_db_update_inflight = True
        self.sort_key = "ping"
        self.sort_asc = False
        self._sort_changed_by_user = False
        self._snapshot_all_sort_keys()
        try:
            sorter = getattr(self, "sorter", None)
            if sorter is not None:
                self._sort_debug.note_model_event("manual_db_sorter_changed")
                sorter.changed(Gtk.SorterChange.DIFFERENT)
        except Exception:
            pass
        self._rebuild_column_view_store(reorder_reason="manual-database-update")
        self._update_sort_indicators()
        self._queue_scroll_to_top()
        self._set_updating(True, "Updating The Server Database, Please Wait…")

        def finish(rows, ok, err=None):
            if err is not None or not ok:
                detail = f"manual server database update failed: {err or 'fetch returned false'}"
                print(f"[DB] {detail}")
                error_codes.log_error(error_codes.E0403, detail)
                self._set_updating(False)
                self._server_db_update_inflight = False
                self.queue_app_notice(app_notices.server_list_update_notice())
                return False

            self._apply_db_rows(rows, ok)
            self._set_updating(False)
            self._server_db_update_inflight = False
            return False

        # Results come back at default priority, not idle priority: while the
        # updating spinner animates on a slow software renderer, a redraw is
        # always due and idle callbacks would never run.
        def worker():
            try:
                ok = fetch_db_overwrite_local()
                if not ok:
                    GLib.idle_add(finish, [], False, None, priority=GLib.PRIORITY_DEFAULT)
                    return

                rows = read_servers_from_db()
                DZLLWindow._refresh_restart_seed_snapshot(self)

                GLib.idle_add(finish, rows, ok, None, priority=GLib.PRIORITY_DEFAULT)
            except Exception as e:
                GLib.idle_add(finish, [], False, e, priority=GLib.PRIORITY_DEFAULT)

        self._db_executor.submit(worker)

    def _manual_check_for_updates(self, status_callback=None):
        def set_status(text: str):
            if status_callback:
                try:
                    status_callback(text)
                except Exception:
                    pass
            return False

        def finish(state: str, tag: str = "", url: str = ""):
            if state == "available":
                self._update_info = {"tag": tag, "url": url or RELEASES_URL}
                self._update_card_dismissed = False
                set_status("Update available")
                self._close_settings_panel()
                self.update_ui.maybe_show(ignore_suppression=True)
            elif state == "latest":
                self._update_info = None
                set_status("You have the latest version")
            else:
                error_codes.log_error(error_codes.E0701, f"manual update check returned {state!r}")
                set_status(UPDATE_CHECK_FAILED_TEXT)
            return False

        def worker():
            GLib.idle_add(finish, *manual_update_check(self.settings, save_settings=save_settings))

        self._update_executor.submit(worker)

    def _apply_db_rows(
            self, rows: list, fetched_ok: bool, *,
            allow_startup_batching: bool = False, batched_complete=None):
        db_ready_ns = time.monotonic_ns()
        if getattr(self, "_startup_row_batch_state", None) is not None:
            DZLLWindow._cancel_startup_row_batches(self, "superseded")
        if PERF_LOG_ENABLED:
            load_id = int(getattr(self, "_startup_perf_db_apply_id", 0) or 0) + 1
            self._startup_perf_db_apply_id = load_id
            self._startup_perf_db_apply_context = {
                "load_id": load_id,
                "input_rows": len(rows or ()),
                "fetched_ok": bool(fetched_ok),
                "provisional": bool(getattr(self, "_suggestion_provisional_load", False)),
                "server_cache_state": (
                    "memory_reuse" if getattr(self, "_server_mod_cache_records", None) is not None
                    else "disk_load"
                ),
                "suggestion_cache_state": (
                    "memory_hit" if bool(self._mod_suggestions.ready)
                    else "disk_lookup_pending"
                ),
            }
        self._suggestion_current_db_fetched_ok = bool(fetched_ok)
        self._suggestion_sweep_complete = False
        self._suggestion_sweep_fallback_ready = not fetched_ok
        validation_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        endpoint_valid_rows = []
        db_keys = set()
        for dbrow in rows or []:
            try:
                db_ip, db_gport, _db_qport = normalize_server_endpoint(
                    dbrow.get("ip"),
                    dbrow.get("gport"),
                    dbrow.get("qport"),
                    allow_missing_query_port=True,
                )
            except (AttributeError, ServerEndpointValidationError):
                continue
            endpoint_valid_rows.append(dbrow)
            db_keys.add(fav_key(db_ip, db_gport))
        # Direct Connect servers join the same row path. A DB row for the same
        # ip:gameport wins; the custom record stays on disk for when the DB
        # drops it.
        custom_rows, custom_injected, _custom_shadowed = merge_custom_rows(
            db_keys, getattr(self, "custom_servers", None),
        )
        endpoint_valid_rows.extend(custom_rows)
        self._custom_server_injected_keys = custom_injected

        if PERF_LOG_ENABLED:
            self._startup_perf_db_apply_context["valid_rows"] = len(endpoint_valid_rows)
            _log_startup_apply_phase(
                self, "endpoint_validation", validation_start_ns,
                timer_scope="exclusive", valid_rows=len(endpoint_valid_rows),
            )

        previous_map_state = DZLLWindow._snapshot_startup_map_state(self)
        map_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        map_choice_ns = map_model_ns = 0
        map_choices_finished = False
        try:
            map_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            choices = map_choices_from_db_rows(endpoint_valid_rows)
            if PERF_LOG_ENABLED:
                map_choice_ns += time.monotonic_ns() - map_tick_ns
                map_choices_finished = True
            map_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            self._set_map_choices(choices)
            if PERF_LOG_ENABLED:
                map_model_ns += time.monotonic_ns() - map_tick_ns
        except Exception:
            if PERF_LOG_ENABLED and not map_choices_finished:
                map_choice_ns += time.monotonic_ns() - map_tick_ns
            elif PERF_LOG_ENABLED:
                map_model_ns += time.monotonic_ns() - map_tick_ns
            map_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            self._set_map_choices(["All Maps"])
            if PERF_LOG_ENABLED:
                map_model_ns += time.monotonic_ns() - map_tick_ns
        if PERF_LOG_ENABLED:
            map_total_ns = time.monotonic_ns() - map_start_ns
            _log_startup_apply_phase(
                self, "map_choice_build", map_start_ns, duration_ns=map_choice_ns,
                timer_scope="exclusive", rows=len(endpoint_valid_rows),
            )
            _log_startup_apply_phase(
                self, "map_model_update", map_start_ns, duration_ns=map_model_ns,
                timer_scope="exclusive", rows=len(endpoint_valid_rows),
            )
            _log_startup_apply_phase(
                self, "map_preparation", map_start_ns,
                duration_ns=map_total_ns,
                timer_scope="parent", includes="map_choice_build,map_model_update",
                rows=len(endpoint_valid_rows),
            )

        fallback_reason = DZLLWindow._startup_batching_fallback_reason(
            self, fetched_ok, allow_startup_batching,
        )
        if not fallback_reason and not endpoint_valid_rows:
            fallback_reason = "no_valid_rows"
        if not fallback_reason:
            if PERF_LOG_ENABLED:
                _log_startup_apply_phase(
                    self, "startup_row_load_path", time.monotonic_ns(), duration_ns=0,
                    timer_scope="marker", path="batched", rows=len(endpoint_valid_rows),
                )
            return DZLLWindow._start_startup_row_batches(
                self, endpoint_valid_rows, batched_complete, db_ready_ns=db_ready_ns,
                previous_map_state=previous_map_state,
            )
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "startup_row_load_path", time.monotonic_ns(), duration_ns=0,
                timer_scope="marker", path="synchronous", reason=fallback_reason,
                rows=len(endpoint_valid_rows),
            )
        loaded = self._load_rows_into_store(endpoint_valid_rows)
        return DZLLWindow._finish_db_rows_application(self, loaded, fetched_ok)

    def _finish_db_rows_application(self, loaded: bool, fetched_ok: bool):
        if not loaded:
            self._suggestion_sweep_fallback_ready = True
            self._server_companion_rows_loaded = False
            msg = "No Servers Found."
            if not fetched_ok:
                msg = SERVER_LIST_UNAVAILABLE_TEXT
                error_codes.log_error(
                    error_codes.E0401, "server database download failed and no usable local copy"
                )
            show_server_list_message(self.empty_label, msg, warning=not fetched_ok)
            self._complete_startup_presentation()
            return False

        post_load_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        if PERF_LOG_ENABLED:
            self._startup_perf_list_publication_ns = post_load_start_ns
        if bool(fetched_ok) and not bool(getattr(self, "_suggestion_provisional_load", False)) and hasattr(self, "_server_mod_cache_candidate"):
            generation = int(getattr(self, "_server_mod_cache_generation", 0) or 0)
            try:
                GLib.timeout_add_seconds(25, DZLLWindow._schedule_server_mod_cache_write, self, generation)
            except Exception:
                pass  # A cache timer failure cannot invalidate the loaded server rows.

        self._server_companion_rows_loaded = True
        DZLLWindow._log_a2s_sweep_terminal(self, "superseded")
        DZLLWindow._end_startup_sweep_progress(self)
        self._startup_live_generation = int(getattr(self, "_startup_live_generation", 0) or 0) + 1
        self._restore_server_companion_if_enabled()
        self._set_updating(True, "Updating The Server Database, Please Wait…")
        if not fetched_ok:
            self._auto_sort_lowest_ping_after_startup()
            self._complete_startup_presentation()
            if PERF_LOG_ENABLED:
                _log_startup_apply_phase(
                    self, "post_load_startup_coordination", post_load_start_ns,
                    timer_scope="parent",
                    includes="cached_final_visible_store_rebuild,startup_overlay_dismissal",
                    outcome="cached_reveal",
                )
            return False
        keys = sorted(self._obj_by_key.keys(), key=self._bm_live_group)
        warmup_count = sum(self._bm_live_group(k) <= 1 for k in keys)
        if DEBUG_STARTUP_LIVE:
            print(
                f"[STARTUP-LIVE] warmup={warmup_count} total={len(keys)} "
                f"workers={STARTUP_LIVE_REST_WORKERS}",
                flush=True,
            )
        a2s_submit_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        self._submit_startup_rest_batches(keys, warmup_count=warmup_count)
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "a2s_initial_submission", a2s_submit_start_ns,
                timer_scope="parent", includes="a2s_setup,warmup_marker,initial_executor_submissions",
                total_rows=len(keys), warmup_rows=warmup_count,
            )

        GLib.timeout_add_seconds(OFFLINE_RECHECK_SECS, self._offline_recheck_tick)
        self._apply_titlebar_counts()
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "post_load_startup_coordination", post_load_start_ns,
                timer_scope="parent", includes="a2s_initial_submission",
                total_rows=len(keys), warmup_rows=warmup_count, outcome="a2s_started",
            )
        return False

    def _startup_batching_fallback_reason(
            self, fetched_ok: bool, allow_startup_batching: bool) -> str:
        if not STARTUP_BATCHING_ENABLED:
            return "disabled"
        if not allow_startup_batching:
            return "unsupported_caller"
        if not fetched_ok:
            return "nonfinal_database"
        if bool(getattr(self, "_suggestion_provisional_load", False)) or bool(
                getattr(self, "_startup_db_provisional", False)):
            return "provisional_or_replacement"
        if ENABLE_LEGACY_GTK_SORT_MODEL or getattr(self, "sort_model", None) is not None:
            return "legacy_model"
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return "shutdown"
        if getattr(self, "column_view_store", None) is None:
            return "column_view_unavailable"
        try:
            if int(self.store.get_n_items()) or int(self.column_view_store.get_n_items()):
                return "rows_already_committed"
        except Exception:
            return "ambiguous_model_state"
        if getattr(self, "_obj_by_key", None):
            return "endpoint_index_not_empty"
        return ""

    def _start_startup_row_batches(
            self, rows: list, batched_complete, *, db_ready_ns: int | None = None,
            previous_map_state=None):
        self._mod_suggestions.invalidate()
        self._server_mod_cache_generation = int(
            getattr(self, "_server_mod_cache_generation", 0) or 0
        ) + 1
        cache_path = getattr(self, "_server_mod_cache_path", None) or server_mod_cache.cache_path()
        cache_load_stages = {} if PERF_LOG_ENABLED else None
        cache_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        cache_state = (
            "disk_load" if getattr(self, "_server_mod_cache_records", None) is None
            else "memory_reuse"
        )
        if getattr(self, "_server_mod_cache_records", None) is None:
            records = server_mod_cache.load(
                cache_path,
                perf_report=(cache_load_stages.update if cache_load_stages is not None else None),
            )
            self._server_mod_cache_records = records
            self._server_mod_cache_persisted = {
                key: record[0] for key, record in records.items()
            }
            self._server_mod_cache_file_bytes = int(
                (cache_load_stages or {}).get("file_bytes", 0)
            )
        else:
            records = self._server_mod_cache_records
        if PERF_LOG_ENABLED:
            context = getattr(self, "_startup_perf_db_apply_context", None)
            if isinstance(context, dict):
                context["server_cache_state"] = cache_state

        generation = int(getattr(self, "_startup_row_batch_generation", 0) or 0) + 1
        self._startup_row_batch_generation = generation
        started_ns = time.monotonic_ns()
        self._startup_row_batch_state = {
            "generation": generation,
            "rows": tuple(rows),
            "index": 0,
            "objects": [],
            "obj_by_key": {},
            "live_defaults": {},
            "committed_live_keys": [],
            "records": dict(records),
            "cache_candidate": {},
            "cache_load_stages": cache_load_stages,
            "cache_start_ns": cache_start_ns,
            "cache_hits": 0,
            "cache_misses": 0,
            "cache_needs_repair": False,
            "fingerprint_ns": 0,
            "restore_ns": 0,
            "rebuild_ns": 0,
            "scalar_ns": 0,
            "sidecar_ns": 0,
            "mod_prep_ns": 0,
            "object_ns": 0,
            "sort_key_ns": 0,
            "slice_ns": [],
            "started_ns": started_ns,
            "db_ready_ns": int(db_ready_ns or started_ns),
            "row_build_finished_ns": 0,
            "setup_ns": 0,
            "complete": batched_complete,
            "published": False,
            "previous_map_state": previous_map_state,
            "sort_snapshot_now_ts": int(time.time()),
        }
        try:
            self._startup_row_batch_idle_id = int(
                GLib.idle_add(DZLLWindow._run_startup_row_batch, self, generation) or 0
            )
        except Exception:
            self._fail_startup_row_batches(generation, "idle_submission_failed")
            return False
        if not self._startup_row_batch_idle_id:
            self._fail_startup_row_batches(generation, "idle_submission_failed")
            return False
        state = getattr(self, "_startup_row_batch_state", None)
        if isinstance(state, dict) and state.get("generation") == generation:
            state["setup_ns"] = time.monotonic_ns() - state["db_ready_ns"]
        return _STARTUP_DB_APPLY_PENDING

    def _build_startup_batched_row(self, state: dict, dbrow: dict) -> None:
        scalar_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        ip, gport, qport = normalize_server_endpoint(
            dbrow.get("ip"), dbrow.get("gport"), dbrow.get("qport"),
            allow_missing_query_port=True,
        )
        name = _db_advisory_text(dbrow.get("name"))
        map_name = standardize_map(_db_advisory_text(dbrow.get("map")))
        try:
            players = int(dbrow.get("players") or 0)
        except Exception:
            players = 0
        try:
            maxp = int(dbrow.get("maxPlayers") or 0)
        except Exception:
            maxp = 0
        password = _db_advisory_flag(dbrow.get("password"))
        third_person = _db_advisory_flag(dbrow.get("third_person"))
        official = type(dbrow.get("official")) is int and dbrow.get("official") == 1
        raw_mods_json = dbrow.get("mods")
        mods_json = raw_mods_json if isinstance(raw_mods_json, str) else ""
        mod_count_db = dbrow.get("modCount")
        k = fav_key(ip, gport)
        if PERF_LOG_ENABLED:
            state["scalar_ns"] += time.monotonic_ns() - scalar_tick_ns

        cache_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        digest = server_mod_cache.fingerprint(mods_json)
        if PERF_LOG_ENABLED:
            state["fingerprint_ns"] += time.monotonic_ns() - cache_tick_ns
        cache_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        cached_mods = server_mod_cache.lookup(state["records"], k, digest)
        if PERF_LOG_ENABLED:
            state["restore_ns"] += time.monotonic_ns() - cache_tick_ns
        parsed_mods = None
        if cached_mods is None:
            state["cache_misses"] += 1
            if k in self._server_mod_cache_persisted and self._server_mod_cache_persisted[k] == digest:
                state["cache_needs_repair"] = True
            mod_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            parsed_mods = ParsedServerMods.from_json(mods_json)
            cnt, preview = parse_mods_preview(
                mods_json, max_names=8, parsed_mods=parsed_mods,
            )
            mod_index = build_server_mod_index(mods_json, parsed_mods=parsed_mods)
            if PERF_LOG_ENABLED:
                elapsed_ns = time.monotonic_ns() - mod_start_ns
                state["mod_prep_ns"] += elapsed_ns
                state["rebuild_ns"] += elapsed_ns
            record = (digest, cnt, preview, mod_index)
            state["records"][k] = record
        else:
            state["cache_hits"] += 1
            cnt, preview, mod_index = cached_mods
            record = state["records"][k]
        state["cache_candidate"][k] = record

        scalar_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        if mod_count_db is not None:
            try:
                cnt = int(mod_count_db)
            except Exception:
                pass
        try:
            timewarp = float(dbrow["timeWarp"]) if dbrow.get("timeWarp") is not None else None
        except (TypeError, ValueError, OverflowError):
            timewarp = None
        try:
            night_timewarp = float(dbrow["nightTimeWarp"]) if dbrow.get("nightTimeWarp") is not None else None
        except (TypeError, ValueError, OverflowError):
            night_timewarp = None
        time_str = _db_advisory_text(dbrow.get("time"))
        if not is_valid_hhmm(time_str):
            time_str = "--:--"
        country = _db_advisory_text(dbrow.get("country"))
        try:
            ping_db = int(dbrow.get("ping")) if dbrow.get("ping") is not None else -1
        except Exception:
            ping_db = -1
        ping_db = DZLLWindow._real_ping_register_row(self, k, ip, country, dbrow, ping_db)
        try:
            bm_rank = int(dbrow.get("bm_rank")) if dbrow.get("bm_rank") is not None else 999999999
        except Exception:
            bm_rank = 999999999
        fav = bool(self.favorites.get(k, False))
        lp_ts = self.last_played.get(k)
        if PERF_LOG_ENABLED:
            state["scalar_ns"] += time.monotonic_ns() - scalar_tick_ns
        sort_key_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        sort_snapshot_now_ts = int(state["sort_snapshot_now_ts"])
        played_disp = human_last_played(lp_ts, now_ts=sort_snapshot_now_ts) if lp_ts else ""
        played_days = local_days_ago(lp_ts, now_ts=sort_snapshot_now_ts) if lp_ts is not None else None
        sort_ping = (PING_MAX + 999) if ping_db < 0 else ping_db
        sort_played_days = 999999 if played_days is None else played_days
        if PERF_LOG_ENABLED:
            state["sort_key_ns"] += time.monotonic_ns() - sort_key_start_ns

        object_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        obj = ServerObject(
            fav=fav,
            custom=k in getattr(self, "_custom_server_injected_keys", ()),
            password=password, third_person=third_person, official=official,
            name=name, country=country, ip=ip, gport=gport, qport=qport,
            mod_count=cnt, mods_preview=preview, mods_json=mods_json,
            mods_unresolved=parse_unresolved_mod_names(dbrow.get("mods_unresolved")) or None,
            wipe=parse_wipe(dbrow.get("wipe_reported_at"), dbrow.get("wipe_basis")),
            time=time_str, timewarp=timewarp, night_timewarp=night_timewarp,
            played=played_disp, map_name=map_name, players=players,
            max_players=maxp, ping=ping_db, bm_rank=bm_rank,
            sort_ping=sort_ping, sort_players=players,
            sort_played_days=sort_played_days,
        )
        if PERF_LOG_ENABLED:
            state["object_ns"] += time.monotonic_ns() - object_start_ns
        sidecar_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        obj.name_lc = name.strip().lower()
        obj.ipport_lc = f"{ip}:{gport}".lower()
        obj.search_blob = f"{obj.name_lc}\n{obj.ipport_lc}"
        obj.filter_key = k
        obj.is_likely_test_server = self._is_likely_test_server_name(name)
        obj.mod_search_index = mod_index
        self._sort_debug.attach_notify_probe(obj)
        state["objects"].append(obj)
        state["obj_by_key"][k] = obj
        state["live_defaults"].setdefault(
            k, {"hide_high_ping": False, "offline": (ping_db < 0)},
        )
        if PERF_LOG_ENABLED:
            state["sidecar_ns"] += time.monotonic_ns() - sidecar_start_ns

    def _run_startup_row_batch(self, generation: int):
        state = getattr(self, "_startup_row_batch_state", None)
        if (not isinstance(state, dict) or state.get("generation") != generation or
                generation != int(getattr(self, "_startup_row_batch_generation", 0) or 0) or
                bool(getattr(self, "_shutdown_cleanup_done", False))):
            return False
        slice_start_ns = time.monotonic_ns()
        deadline_ns = slice_start_ns + STARTUP_ROW_BATCH_BUDGET_NS
        try:
            while state["index"] < len(state["rows"]):
                dbrow = state["rows"][state["index"]]
                self._build_startup_batched_row(state, dbrow)
                state["index"] += 1
                if time.monotonic_ns() >= deadline_ns:
                    break
        except Exception:
            logger.exception("Experimental startup row batching failed during construction")
            state["slice_ns"].append(time.monotonic_ns() - slice_start_ns)
            self._fail_startup_row_batches(generation, "row_construction_failed")
            return False
        state["slice_ns"].append(time.monotonic_ns() - slice_start_ns)
        if state["index"] < len(state["rows"]):
            return True
        state["row_build_finished_ns"] = time.monotonic_ns()
        return self._publish_startup_row_batches(generation)

    def _publish_startup_row_batches(self, generation: int):
        state = getattr(self, "_startup_row_batch_state", None)
        if (not isinstance(state, dict) or state.get("generation") != generation or
                bool(getattr(self, "_shutdown_cleanup_done", False))):
            return False
        if not state.get("objects"):
            complete = state.get("complete")
            self._startup_row_batch_generation = generation + 1
            self._startup_row_batch_state = None
            self._startup_row_batch_idle_id = 0
            self._mod_suggestions.drop_pending_restore()
            try:
                self._finish_db_rows_application(False, True)
            except Exception:
                logger.exception("Empty experimental startup row transaction failed during recovery")
                try:
                    self._set_updating(False)
                except Exception:
                    pass
            finally:
                self._server_db_update_inflight = False
                if callable(complete):
                    try:
                        complete("empty")
                    except Exception:
                        logger.exception("Empty startup row completion callback failed")
            return False
        publication_start_ns = time.monotonic_ns()
        component_ns = {}
        try:
            state["previous_server_cache_state"] = {
                "records": self._server_mod_cache_records,
                "candidate": self._server_mod_cache_candidate,
                "needs_repair": self._server_mod_cache_needs_repair,
            }
            tick_ns = time.monotonic_ns()
            self.store.splice(0, int(self.store.get_n_items()), state["objects"])
            self._obj_by_key.clear()
            self._obj_by_key.update(state["obj_by_key"])
            self._browser_live_offline_streaks.clear()
            for key, default in state["live_defaults"].items():
                if key not in self.live:
                    self.live[key] = default
                    state["committed_live_keys"].append(key)
            self._server_mod_cache_candidate = state["cache_candidate"]
            if len(state["records"]) > server_mod_cache.MAX_ENTRIES:
                self._server_mod_cache_records = dict(state["cache_candidate"])
            else:
                self._server_mod_cache_records = state["records"]
            self._server_mod_cache_needs_repair = bool(state["cache_needs_repair"])
            component_ns["source_store_publication"] = time.monotonic_ns() - tick_ns

            tick_ns = time.monotonic_ns()
            self._on_filter_changed(reason="load")
            component_ns["initial_visible_store_rebuild"] = time.monotonic_ns() - tick_ns
            try:
                sorter = getattr(self, "sorter", None)
                if sorter is not None:
                    self._sort_debug.note_model_event("load_sorter_changed")
                    sorter.changed(Gtk.SorterChange.DIFFERENT)
            except Exception:
                pass
            state["published"] = True
            if state["objects"] and not bool(self._mod_suggestions.ready):
                self._mod_suggestions.mark_restore_pending()
        except Exception:
            logger.exception("Experimental startup row batching failed during publication")
            self._rollback_startup_row_publication(state)
            self._fail_startup_row_batches(generation, "publication_failed")
            return False

        complete = state.get("complete")
        self._startup_row_batch_state = None
        self._startup_row_batch_idle_id = 0
        terminal_outcome = "published"
        recover_deferred_suggestions = False
        post_load_start_ns = time.monotonic_ns()
        post_load_ns = 0
        try:
            try:
                self._apply_titlebar_counts()
            except Exception:
                terminal_outcome = "published_titlebar_failed"
                logger.exception("Experimental startup row publication titlebar coordination failed")
            try:
                if getattr(self, "_discord", None):
                    self._discord.set_menu()
            except Exception:
                pass

            publication_ns = time.monotonic_ns() - publication_start_ns
            slices = state["slice_ns"]
            row_cpu_ns = sum(slices)
            if PERF_LOG_ENABLED:
                DZLLWindow._log_server_mod_cache_apply(
                    self, state["cache_start_ns"], state["cache_load_stages"],
                    state["cache_hits"], state["cache_misses"], state["fingerprint_ns"],
                    state["restore_ns"], state["rebuild_ns"], len(state["cache_candidate"]),
                )
                row_other_ns = max(
                    0, row_cpu_ns - state["scalar_ns"] - state["sidecar_ns"] -
                    state["mod_prep_ns"] - state["object_ns"] - state["sort_key_ns"],
                )
                for phase, duration_ns, scope in (
                    ("row_scalar_conversion", state["scalar_ns"], "exclusive_aggregate"),
                    ("row_sidecar_attachment", state["sidecar_ns"], "exclusive_aggregate"),
                    ("row_conversion", row_other_ns, "exclusive_residual"),
                    ("mod_preview_index", state["mod_prep_ns"], "exclusive_aggregate"),
                    ("server_object_construction", state["object_ns"], "exclusive_aggregate"),
                    ("row_sort_key_snapshot", state["sort_key_ns"], "exclusive_aggregate"),
                ):
                    _log_startup_apply_phase(
                        self, phase, state["started_ns"], duration_ns=duration_ns,
                        timer_scope=scope, rows=len(state["objects"]), path="batched",
                    )
                _log_startup_apply_phase(
                    self, "row_loop_total", state["started_ns"], duration_ns=row_cpu_ns,
                    timer_scope="parent", includes="idle_slice_execution_only",
                    rows=len(state["objects"]), path="batched",
                    elapsed_ms=f"{(state['row_build_finished_ns'] - state['started_ns']) / 1_000_000:.3f}",
                )
                _log_startup_apply_phase(
                    self, "startup_row_batch_build", state["started_ns"],
                    duration_ns=state["row_build_finished_ns"] - state["started_ns"],
                    timer_scope="wall_elapsed", batch_count=len(slices),
                    max_slice_ms=f"{max(slices, default=0) / 1_000_000:.3f}",
                    average_slice_ms=f"{(row_cpu_ns / len(slices) if slices else 0) / 1_000_000:.3f}",
                    row_build_cpu_ms=f"{row_cpu_ns / 1_000_000:.3f}",
                    rows=len(state["objects"]), cache_hits=state["cache_hits"],
                    cache_misses=state["cache_misses"],
                )
                for name, duration_ns in component_ns.items():
                    _log_startup_apply_phase(
                        self, f"batched_{name}", publication_start_ns,
                        duration_ns=duration_ns, timer_scope="exclusive",
                        rows=len(state["objects"]),
                    )
                largest_name, largest_ns = max(component_ns.items(), key=lambda item: item[1])
                _log_startup_apply_phase(
                    self, "startup_row_batch_publication", publication_start_ns,
                    duration_ns=publication_ns, timer_scope="parent",
                    includes=",".join(f"batched_{name}" for name in component_ns),
                    rows=len(state["objects"]), visible_rows=int(self.column_view_store.get_n_items()),
                    largest_publication_component=largest_name,
                    largest_publication_component_ms=f"{largest_ns / 1_000_000:.3f}",
                    db_ready_to_publication_ms=f"{(time.monotonic_ns() - state['db_ready_ns']) / 1_000_000:.3f}",
                )

            post_load_start_ns = time.monotonic_ns()
            self._finish_db_rows_application(True, True)
            post_load_ns = time.monotonic_ns() - post_load_start_ns
            if PERF_LOG_ENABLED:
                uninterrupted = {
                    "initial_batch_setup": int(state.get("setup_ns", 0) or 0),
                    "max_idle_slice": max(slices, default=0),
                    "final_publication": publication_ns,
                    "post_load_startup_coordination": post_load_ns,
                }
                largest_sync_name, largest_sync_ns = max(
                    uninterrupted.items(), key=lambda item: item[1],
                )
                _log_startup_apply_phase(
                    self, "startup_row_batch_summary", state["db_ready_ns"],
                    duration_ns=time.monotonic_ns() - state["db_ready_ns"],
                    timer_scope="wall_elapsed", batch_count=len(slices),
                    largest_sync_phase=largest_sync_name,
                    largest_sync_ms=f"{largest_sync_ns / 1_000_000:.3f}",
                    initial_batch_setup_ms=f"{uninterrupted['initial_batch_setup'] / 1_000_000:.3f}",
                    max_idle_slice_ms=f"{uninterrupted['max_idle_slice'] / 1_000_000:.3f}",
                    final_publication_ms=f"{publication_ns / 1_000_000:.3f}",
                    post_load_coordination_ms=f"{post_load_ns / 1_000_000:.3f}",
                    cache_hits=state["cache_hits"], cache_misses=state["cache_misses"],
                )
        except Exception:
            terminal_outcome = "published_post_load_failed"
            logger.exception("Experimental startup row batching failed after publication")
            DZLLWindow._log_a2s_sweep_terminal(self, "cancelled")
            DZLLWindow._end_startup_sweep_progress(self)
            self._startup_live_generation = int(
                getattr(self, "_startup_live_generation", 0) or 0
            ) + 1
            for attr in ("_startup_warmup_timeout_id", "_startup_live_rest_flush_id"):
                source_id = int(getattr(self, attr, 0) or 0)
                if source_id:
                    try:
                        GLib.source_remove(source_id)
                    except Exception:
                        pass
                setattr(self, attr, 0)
            self._startup_live_rest_queue = deque()
            self._startup_live_rest_buffer = []
            self._startup_live_rest_inflight = 0
            self._suggestion_sweep_fallback_ready = True
            try:
                coordinator = getattr(self, "_startup_presentation", None)
                if coordinator is not None:
                    coordinator.complete_startup()
                else:
                    self._set_updating(False)
            except Exception:
                try:
                    self._set_updating(False)
                except Exception:
                    pass
            if self._mod_suggestions.allow_pending_restore():
                recover_deferred_suggestions = True
        finally:
            self._server_db_update_inflight = False
            if callable(complete):
                try:
                    complete(terminal_outcome)
                except Exception:
                    logger.exception("Startup row completion callback failed")
        if recover_deferred_suggestions:
            try:
                self._mod_suggestions.schedule_deferred_restore()
            except Exception:
                logger.exception("Deferred suggestions could not resume after startup coordination failure")
        return False

    def _rollback_startup_row_publication(self, state=None) -> None:
        for store_name in ("column_view_store", "store"):
            store = getattr(self, store_name, None)
            if store is None:
                continue
            try:
                count = int(store.get_n_items())
                if count:
                    store.splice(0, count, [])
            except Exception:
                pass
        try:
            self._obj_by_key.clear()
            self._browser_live_offline_streaks.clear()
        except Exception:
            pass
        if isinstance(state, dict):
            for key in state.get("committed_live_keys", ()):
                self.live.pop(key, None)
            previous_cache = state.get("previous_server_cache_state", {})
            if previous_cache:
                self._server_mod_cache_records = previous_cache["records"]
                self._server_mod_cache_candidate = previous_cache["candidate"]
                self._server_mod_cache_needs_repair = previous_cache["needs_repair"]
                return
        self._server_mod_cache_candidate = {}

    def _snapshot_startup_map_state(self):
        try:
            choices = tuple(
                self.map_model.get_string(index)
                for index in range(int(self.map_model.get_n_items()))
            )
            selected = int(self.map_dropdown.get_selected())
        except Exception:
            return None
        filter_state = getattr(self, "_filter_state", None)
        return {
            "choices": choices,
            "selected": selected,
            "filter_state": dict(filter_state) if isinstance(filter_state, dict) else filter_state,
        }

    def _restore_startup_map_state(self, state) -> None:
        if not isinstance(state, dict):
            return
        snapshot = state.get("previous_map_state")
        if not isinstance(snapshot, dict):
            return
        try:
            self._set_map_choices(list(snapshot["choices"]))
            self._push_filter_refresh_suppression()
            try:
                self.map_dropdown.set_selected(int(snapshot["selected"]))
            finally:
                self._pop_filter_refresh_suppression()
        except Exception:
            logger.exception("Experimental startup row batching could not restore map choices")
        filter_state = snapshot.get("filter_state")
        self._filter_state = dict(filter_state) if isinstance(filter_state, dict) else filter_state

    def _fail_startup_row_batches(self, generation: int, outcome: str) -> None:
        state = getattr(self, "_startup_row_batch_state", None)
        if not isinstance(state, dict) or state.get("generation") != generation:
            return
        complete = state.get("complete")
        DZLLWindow._restore_startup_map_state(self, state)
        self._startup_row_batch_generation = generation + 1
        self._startup_row_batch_state = None
        self._startup_row_batch_idle_id = 0
        self._suggestion_sweep_fallback_ready = True
        self._server_companion_rows_loaded = False
        try:
            error_codes.log_error(error_codes.E0404, "startup server list build failed")
            show_server_list_message(self.empty_label, SERVER_LIST_BUILD_FAILED_TEXT, warning=True)
            self._complete_startup_presentation()
        except Exception:
            try:
                self._set_updating(False)
            except Exception:
                pass
        finally:
            self._server_db_update_inflight = False
            if callable(complete):
                try:
                    complete(outcome)
                except Exception:
                    logger.exception("Failed startup row completion callback failed")
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "startup_row_batch_failure", time.monotonic_ns(), duration_ns=0,
                timer_scope="marker", outcome=outcome,
            )

    def _cancel_startup_row_batches(self, reason: str) -> None:
        state = getattr(self, "_startup_row_batch_state", None)
        source_id = int(getattr(self, "_startup_row_batch_idle_id", 0) or 0)
        DZLLWindow._restore_startup_map_state(self, state)
        self._startup_row_batch_generation = int(
            getattr(self, "_startup_row_batch_generation", 0) or 0
        ) + 1
        self._startup_row_batch_state = None
        self._startup_row_batch_idle_id = 0
        if source_id:
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        if PERF_LOG_ENABLED and isinstance(state, dict):
            _log_startup_apply_phase(
                self, "startup_row_batch_cancelled", time.monotonic_ns(), duration_ns=0,
                timer_scope="marker", reason=reason,
                completed_rows=state.get("index", 0), total_rows=len(state.get("rows", ())),
            )

    # ----------------------------
    # Load rows
    # ----------------------------
    def _log_server_mod_cache_apply(self, start_ns, stages, hits, misses, fingerprint_ns, restore_ns, rebuild_ns, entries):
        stages = stages or {}
        load_ns = int(stages.get("total_ns", 0))
        total_ns = load_ns + fingerprint_ns + restore_ns + rebuild_ns
        _log_startup_apply_phase(
            self, "server_mod_cache_apply", start_ns,
            duration_ns=total_ns, hits=hits, misses=misses,
            timer_scope="overlap", overlaps="row_loop_total",
            hit_rate=f"{hits / (hits + misses):.4f}" if hits + misses else "0.0000",
            entries=entries, file_bytes=getattr(self, "_server_mod_cache_file_bytes", 0),
            cache_read_ms=f"{stages.get('read_ns', 0) / 1_000_000:.3f}",
            cache_integrity_ms=f"{stages.get('integrity_ns', 0) / 1_000_000:.3f}",
            cache_decode_ms=f"{stages.get('decode_ns', 0) / 1_000_000:.3f}",
            cache_envelope_restore_ms=f"{stages.get('restore_ns', 0) / 1_000_000:.3f}",
            fingerprint_ms=f"{fingerprint_ns / 1_000_000:.3f}",
            record_restore_ms=f"{restore_ns / 1_000_000:.3f}",
            miss_rebuild_ms=f"{rebuild_ns / 1_000_000:.3f}",
            total_cache_ms=f"{total_ns / 1_000_000:.3f}",
            peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )

    def _schedule_server_mod_cache_write(self, expected_generation=None):
        if (bool(getattr(self, "_shutdown_cleanup_done", False)) or
                (expected_generation is not None and expected_generation != int(getattr(self, "_server_mod_cache_generation", 0) or 0))):
            return False
        candidate = getattr(self, "_server_mod_cache_candidate", None)
        if not candidate:
            return False
        fingerprints = {key: record[0] for key, record in candidate.items()}
        self._server_mod_cache_records = dict(candidate)
        if (fingerprints == getattr(self, "_server_mod_cache_persisted", {}) and
                not bool(getattr(self, "_server_mod_cache_needs_repair", False))):
            return False
        path = getattr(self, "_server_mod_cache_path", None) or server_mod_cache.cache_path()
        generation = int(getattr(self, "_server_mod_cache_generation", 0) or 0)
        plain_records = dict(candidate)
        start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        try:
            future = self._update_executor.submit(server_mod_cache.stage, path, plain_records,
                                                  perf_report=(lambda _stages: None) if PERF_LOG_ENABLED else None)
            future.add_done_callback(lambda done, gen=generation, began=start_ns, expected=fingerprints: GLib.idle_add(
                DZLLWindow._on_server_mod_cache_write_done, self, gen, began, expected, done,
            ))
        except Exception:
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "server_mod_cache_write", start_ns,
                                  result="submit_failed", entries=len(candidate))
        return False

    def _on_server_mod_cache_write_done(self, generation, start_ns, fingerprints, future):
        try:
            staged, stages = future.result()
        except Exception:
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "server_mod_cache_write", start_ns,
                                  result="worker_failed")
            return False
        if (bool(getattr(self, "_shutdown_cleanup_done", False)) or
                generation != int(getattr(self, "_server_mod_cache_generation", 0) or 0)):
            staged.unlink(missing_ok=True)
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "server_mod_cache_write", start_ns,
                                  result="stale", entries=stages["entries"])
            return False
        path = getattr(self, "_server_mod_cache_path", None) or server_mod_cache.cache_path()
        try:
            server_mod_cache.publish(staged, path)
        except OSError:
            staged.unlink(missing_ok=True)
            if PERF_LOG_ENABLED:
                log_startup_phase(self._startup_perf_origin_ns, "server_mod_cache_write", start_ns,
                                  result="publish_failed", entries=stages["entries"])
            return False
        self._server_mod_cache_persisted = fingerprints
        self._server_mod_cache_needs_repair = False
        self._server_mod_cache_file_bytes = stages["file_bytes"]
        if PERF_LOG_ENABLED:
            log_startup_phase(
                self._startup_perf_origin_ns, "server_mod_cache_write", start_ns,
                result="published", generation=generation, entries=stages["entries"], file_bytes=stages["file_bytes"],
                serialization_ms=f"{stages['serialize_ns'] / 1_000_000:.3f}",
                write_ms=f"{stages['write_ns'] / 1_000_000:.3f}",
                total_write_ms=f"{(time.monotonic_ns() - start_ns) / 1_000_000:.3f}",
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            )
        return False

    def _load_rows_into_store(self, rows: list) -> bool:
        self._mod_suggestions.invalidate()
        self._server_mod_cache_generation = int(getattr(self, "_server_mod_cache_generation", 0) or 0) + 1
        cache_path = getattr(self, "_server_mod_cache_path", None) or server_mod_cache.cache_path()
        cache_load_stages = {} if PERF_LOG_ENABLED else None
        cache_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        cache_state = "disk_load" if getattr(self, "_server_mod_cache_records", None) is None else "memory_reuse"
        if getattr(self, "_server_mod_cache_records", None) is None:
            records = server_mod_cache.load(
                cache_path, perf_report=(cache_load_stages.update if cache_load_stages is not None else None),
            )
            self._server_mod_cache_records = records
            self._server_mod_cache_persisted = {key: record[0] for key, record in records.items()}
            self._server_mod_cache_file_bytes = int((cache_load_stages or {}).get("file_bytes", 0))
        else:
            records = self._server_mod_cache_records
        cache_candidate = {}
        self._server_mod_cache_candidate = cache_candidate
        cache_hits = cache_misses = fingerprint_ns = restore_ns = rebuild_ns = 0
        if PERF_LOG_ENABLED:
            context = getattr(self, "_startup_perf_db_apply_context", None)
            if not isinstance(context, dict):
                context = {}
                self._startup_perf_db_apply_context = context
            context["server_cache_state"] = cache_state
        clear_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        n = self.store.get_n_items()
        if n:
            self.store.splice(0, n, [])
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "source_store_clear", clear_start_ns,
                timer_scope="exclusive", removed_rows=n,
            )
        sidecar_clear_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        self._obj_by_key.clear()
        self._browser_live_offline_streaks.clear()
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "source_sidecar_clear", sidecar_clear_start_ns,
                timer_scope="exclusive", endpoint_rows=n,
            )

        if not rows:
            if len(records) > server_mod_cache.MAX_ENTRIES:
                self._server_mod_cache_records = {}
            if PERF_LOG_ENABLED:
                DZLLWindow._log_server_mod_cache_apply(self, cache_start_ns, cache_load_stages, 0, 0, 0, 0, 0, 0)
            index_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            self._mod_suggestions.rebuild_index()
            if PERF_LOG_ENABLED:
                _log_startup_apply_phase(
                    self, "global_mod_suggestion_index", index_start_ns,
                    timer_scope="parent", includes="mod_suggestion_cache_load_or_hit", rows=0,
                )
            return False

        row_loop_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        scalar_ns = sidecar_ns = mod_prep_ns = object_ns = insertion_ns = 0
        inserted_rows = 0
        parsed_mods_by_key = {}
        for dbrow in rows:
            scalar_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            try:
                ip, gport, qport = normalize_server_endpoint(
                    dbrow.get("ip"),
                    dbrow.get("gport"),
                    dbrow.get("qport"),
                    allow_missing_query_port=True,
                )
            except (AttributeError, ServerEndpointValidationError):
                continue

            name = _db_advisory_text(dbrow.get("name"))
            raw_map = _db_advisory_text(dbrow.get("map"))
            map_name = standardize_map(raw_map)

            try:
                players = int(dbrow.get("players") or 0)
            except Exception:
                players = 0
            try:
                maxp = int(dbrow.get("maxPlayers") or 0)
            except Exception:
                maxp = 0

            password = _db_advisory_flag(dbrow.get("password"))
            third_person = _db_advisory_flag(dbrow.get("third_person"))
            official = type(dbrow.get("official")) is int and dbrow.get("official") == 1

            raw_mods_json = dbrow.get("mods")
            mods_json = raw_mods_json if isinstance(raw_mods_json, str) else ""
            mod_count_db = dbrow.get("modCount")
            k = fav_key(ip, gport)
            if PERF_LOG_ENABLED:
                scalar_ns += time.monotonic_ns() - scalar_tick_ns
            cache_tick = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            digest = server_mod_cache.fingerprint(mods_json)
            if PERF_LOG_ENABLED:
                fingerprint_ns += time.monotonic_ns() - cache_tick
            cache_tick = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            cached_mods = server_mod_cache.lookup(records, k, digest)
            if PERF_LOG_ENABLED:
                restore_ns += time.monotonic_ns() - cache_tick
            parsed_mods = None
            if cached_mods is None:
                cache_misses += 1
                if k in self._server_mod_cache_persisted and self._server_mod_cache_persisted[k] == digest:
                    self._server_mod_cache_needs_repair = True
                mod_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
                parsed_mods = ParsedServerMods.from_json(mods_json)
                cnt, preview = parse_mods_preview(mods_json, max_names=8, parsed_mods=parsed_mods)
                mod_index = build_server_mod_index(mods_json, parsed_mods=parsed_mods)
                if PERF_LOG_ENABLED:
                    elapsed = time.monotonic_ns() - mod_start_ns
                    mod_prep_ns += elapsed
                    rebuild_ns += elapsed
                record = (digest, cnt, preview, mod_index)
                records[k] = record
            else:
                cache_hits += 1
                cnt, preview, mod_index = cached_mods
                record = records[k]
            cache_candidate[k] = record
            scalar_tick_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            if mod_count_db is not None:
                try:
                    cnt = int(mod_count_db)
                except Exception:
                    pass

            try:
                timewarp = float(dbrow["timeWarp"]) if dbrow.get("timeWarp") is not None else None
            except (TypeError, ValueError, OverflowError):
                timewarp = None
            try:
                night_timewarp = float(dbrow["nightTimeWarp"]) if dbrow.get("nightTimeWarp") is not None else None
            except (TypeError, ValueError, OverflowError):
                night_timewarp = None
            time_str = _db_advisory_text(dbrow.get("time"))
            if not is_valid_hhmm(time_str):
                time_str = "--:--"

            country = _db_advisory_text(dbrow.get("country"))
            try:
                ping_db = int(dbrow.get("ping")) if dbrow.get("ping") is not None else -1
            except Exception:
                ping_db = -1
            ping_db = DZLLWindow._real_ping_register_row(self, k, ip, country, dbrow, ping_db)
            try:
                bm_rank = int(dbrow.get("bm_rank")) if dbrow.get("bm_rank") is not None else 999999999
            except Exception:
                bm_rank = 999999999

            fav = bool(self.favorites.get(k, False))

            lp_ts = self.last_played.get(k)
            played_disp = human_last_played(lp_ts) if lp_ts else ""
            if PERF_LOG_ENABLED:
                scalar_ns += time.monotonic_ns() - scalar_tick_ns

            object_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            obj = ServerObject(
                fav=fav,
                custom=k in getattr(self, "_custom_server_injected_keys", ()),
                password=password,
                third_person=third_person,
                official=official,
                name=name,
                country=country,
                ip=ip,
                gport=gport,
                qport=qport,
                mod_count=cnt,
                mods_preview=preview,
                mods_json=mods_json,
                mods_unresolved=parse_unresolved_mod_names(dbrow.get("mods_unresolved")) or None,
                wipe=parse_wipe(dbrow.get("wipe_reported_at"), dbrow.get("wipe_basis")),
                time=time_str,
                timewarp=timewarp,
                night_timewarp=night_timewarp,
                played=played_disp,
                map_name=map_name,
                players=players,
                max_players=maxp,
                ping=ping_db,
                bm_rank=bm_rank,
            )
            if PERF_LOG_ENABLED:
                object_ns += time.monotonic_ns() - object_start_ns
            sidecar_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            obj.name_lc = name.strip().lower()
            obj.ipport_lc = f"{ip}:{gport}".lower()
            obj.search_blob = f"{obj.name_lc}\n{obj.ipport_lc}"
            obj.filter_key = k
            obj.is_likely_test_server = self._is_likely_test_server_name(name)
            obj.mod_search_index = mod_index
            self._sort_debug.attach_notify_probe(obj)
            if PERF_LOG_ENABLED:
                sidecar_ns += time.monotonic_ns() - sidecar_start_ns

            insertion_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            self.store.append(obj)
            if PERF_LOG_ENABLED:
                insertion_ns += time.monotonic_ns() - insertion_start_ns
                inserted_rows += 1
            sidecar_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
            self._obj_by_key[k] = obj
            parsed_mods_by_key[k] = parsed_mods
            self.live.setdefault(k, {"hide_high_ping": False, "offline": (ping_db < 0)})
            if PERF_LOG_ENABLED:
                sidecar_ns += time.monotonic_ns() - sidecar_start_ns

        row_loop_ns = time.monotonic_ns() - row_loop_start_ns if PERF_LOG_ENABLED else 0
        if PERF_LOG_ENABLED:
            DZLLWindow._log_server_mod_cache_apply(
                self, cache_start_ns, cache_load_stages, cache_hits, cache_misses,
                fingerprint_ns, restore_ns, rebuild_ns, len(cache_candidate),
            )
            row_other_ns = max(
                0, row_loop_ns - scalar_ns - sidecar_ns - mod_prep_ns - object_ns - insertion_ns
            )
            _log_startup_apply_phase(
                self, "row_scalar_conversion", row_loop_start_ns,
                duration_ns=scalar_ns, timer_scope="exclusive_aggregate", rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "row_sidecar_attachment", row_loop_start_ns,
                duration_ns=sidecar_ns, timer_scope="exclusive_aggregate", rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "row_conversion", row_loop_start_ns,
                duration_ns=row_other_ns, timer_scope="exclusive_residual",
                excludes="row_scalar_conversion,row_sidecar_attachment,mod_preview_index,server_object_construction,source_store_insertion",
                rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "mod_preview_index", row_loop_start_ns,
                duration_ns=mod_prep_ns, timer_scope="exclusive_aggregate", rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "server_object_construction", row_loop_start_ns,
                duration_ns=object_ns, timer_scope="exclusive_aggregate", rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "source_store_insertion", row_loop_start_ns,
                duration_ns=insertion_ns, timer_scope="exclusive_aggregate", rows=inserted_rows,
            )
            _log_startup_apply_phase(
                self, "row_loop_total", row_loop_start_ns,
                duration_ns=row_loop_ns,
                timer_scope="parent", includes="row_scalar_conversion,row_sidecar_attachment,row_conversion,mod_preview_index,server_object_construction,source_store_insertion",
                rows=inserted_rows,
            )
        index_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        self._load_parsed_mods_by_key = parsed_mods_by_key if all(value is not None for value in parsed_mods_by_key.values()) else None
        if len(records) > server_mod_cache.MAX_ENTRIES:
            self._server_mod_cache_records = dict(cache_candidate)
        try:
            self._mod_suggestions.rebuild_index()
        finally:
            self._load_parsed_mods_by_key = None
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "global_mod_suggestion_index", index_start_ns,
                timer_scope="parent", includes="mod_suggestion_cache_load_or_hit",
                rows=inserted_rows,
            )
        snapshot_start_ns = time.monotonic_ns() if PERF_LOG_ENABLED else 0
        self._snapshot_all_sort_keys()
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "sort_key_snapshot", snapshot_start_ns,
                timer_scope="exclusive", rows=inserted_rows,
            )
        self._on_filter_changed(reason="load")
        try:
            sorter = getattr(self, "sorter", None)
            if sorter is not None:
                self._sort_debug.note_model_event("load_sorter_changed")
                sorter.changed(Gtk.SorterChange.DIFFERENT)
        except Exception:
            pass

        self._apply_titlebar_counts()

        # ---- Init Discord Status ----
        try:
            if getattr(self, "_discord", None):
                self._discord.set_menu()
        except Exception:
            pass
        # -----------------------------

        return self.store.get_n_items() > 0

    # ----------------------------
    # Snapshot sort keys
    # ----------------------------
    def _set_int_property_if_changed(self, obj: ServerObject, prop_name: str, value: int) -> bool:
        try:
            new_value = int(value)
        except Exception:
            return False
        try:
            if int(getattr(obj, prop_name)) == new_value:
                return False
        except Exception:
            pass
        try:
            setattr(obj, prop_name, new_value)
            return True
        except Exception:
            return False

    def _update_row_sort_ping(self, obj: ServerObject) -> bool:
        try:
            ping = int(obj.ping)
        except Exception:
            ping = -1
        return self._set_int_property_if_changed(obj, "sort_ping", (PING_MAX + 999) if ping < 0 else ping)

    def _update_row_sort_players(self, obj: ServerObject) -> bool:
        try:
            players = int(obj.players)
        except Exception:
            players = 0
        return self._set_int_property_if_changed(obj, "sort_players", players)

    def _update_row_sort_played_days(self, obj: ServerObject, now_ts: int | None = None) -> bool:
        if now_ts is None:
            now_ts = int(time.time())
        k = fav_key(obj.ip, obj.gport)
        ts = self.last_played.get(k)
        days = local_days_ago(ts, now_ts=now_ts) if ts is not None else None
        played_days = 999999 if days is None else days
        return self._set_int_property_if_changed(obj, "sort_played_days", played_days)

    def _refresh_last_played_calendar(self) -> bool:
        """Refresh history-backed rows when the local date or timezone changes."""
        now_ts = int(time.time())
        try:
            localtime_stat = os.stat("/etc/localtime")
            localtime_source = (
                localtime_stat.st_dev, localtime_stat.st_ino,
                localtime_stat.st_size, localtime_stat.st_mtime_ns,
                localtime_stat.st_ctime_ns,
            )
        except OSError:
            localtime_source = None
        source = (os.environ.get("TZ"), localtime_source)
        previous = getattr(self, "_last_played_presentation_token", None)
        if (previous is None or source != previous[1]) and hasattr(time, "tzset"):
            time.tzset()
        try:
            local_now = datetime.fromtimestamp(now_ts)
            local_clock = time.localtime(now_ts)
        except (ValueError, OverflowError, OSError):
            return False
        token = (
            local_now.date(), source,
            getattr(local_clock, "tm_zone", None),
            getattr(local_clock, "tm_gmtoff", None),
        )
        if token == previous:
            return False

        changed = False
        membership_changed = False
        played_only = bool((getattr(self, "_filter_state", None) or {}).get("played_only", False))
        current_rows = getattr(self, "_obj_by_key", {})
        for key, ts in self.last_played.items():
            obj = current_rows.get(key)
            if not isinstance(obj, ServerObject):
                continue
            played = human_last_played(ts, now_ts=now_ts)
            old_played = (obj.played or "").strip()
            if old_played != played:
                obj.played = played
                changed = True
                if played_only and bool(old_played) != bool(played):
                    membership_changed = True
            if self._update_row_sort_played_days(obj, now_ts):
                changed = True
        if membership_changed or (changed and getattr(self, "sort_key", None) == "played"):
            self._rebuild_column_view_store(reorder_reason="last-played-calendar")
        self._last_played_presentation_token = token
        return changed

    def _on_last_played_map(self, *_args):
        self._refresh_last_played_calendar()

    def _snapshot_row_sort_keys(self, obj: ServerObject, now_ts: int):
        self._update_row_sort_ping(obj)
        self._update_row_sort_players(obj)
        ts = self.last_played.get(fav_key(obj.ip, obj.gport))
        played = human_last_played(ts, now_ts=now_ts) if ts is not None else ""
        if obj.played != played:
            obj.played = played
        self._update_row_sort_played_days(obj, now_ts)

    def _snapshot_all_sort_keys(self):
        now_ts = int(time.time())
        n = self.store.get_n_items()
        for i in range(n):
            obj = self.store.get_item(i)
            if isinstance(obj, ServerObject):
                self._snapshot_row_sort_keys(obj, now_ts)

    def _rebuild_column_view_store(self, timing_ctx: dict | None = None, reorder_reason: str | None = None):
        if DEBUG_FILTER_TIMING and timing_ctx is None:
            current_ctx = getattr(getattr(self, "_filter_timing", None), "current_ctx", None)
            if isinstance(current_ctx, dict):
                timing_ctx = current_ctx
        self._sort_debug.note_model_event("column_view_rebuild")
        display_store = getattr(self, "column_view_store", None)
        if display_store is None:
            return

        reason = str(reorder_reason or "unknown")
        startup_rebuild = PERF_LOG_ENABLED and reason in {"load", "sort:ping"} and not bool(
            getattr(getattr(self, "_startup_presentation", None), "startup_completed", False)
        )
        perf_rebuild_name = ""
        if startup_rebuild:
            perf_rebuild_name = (
                "initial" if reason == "load" else
                ("warmup" if getattr(self, "_startup_live_rest_started_at", 0.0) else "cached_final")
            )
        perf_rebuild_start_ns = time.monotonic_ns() if startup_rebuild else 0
        if self.sort_key == "players" and not self._browser_reorder_is_background_reason(reason):
            self._snapshot_all_sort_keys()
        debug_reorder = DEBUG_BROWSER_REORDER
        before_count = 0
        before_keys = []
        before_scroll_key = "-"
        live_filter_state = {}
        if debug_reorder:
            try:
                before_count = int(display_store.get_n_items())
            except Exception:
                before_count = 0
            before_keys = self._browser_reorder.visible_keys(5)
            before_scroll_key = self._browser_reorder.scroll_key()
            live_filter_state = self._browser_reorder.live_filter_state()
            self._browser_reorder.log(
                "rebuild-start",
                mode="rebuild_sorted",
                reason=reason,
                background=self._browser_reorder_is_background_reason(reason),
                sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
                live_sensitive=self._active_filter_depends_on_live_values(),
                visible_before=before_count,
                first_before=before_keys,
                scroll_key=before_scroll_key,
                **live_filter_state,
            )

        timing_enabled = DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict)
        total_start = time.perf_counter() if (DEBUG_COLUMN_SORT or timing_enabled) else None
        filter_start = total_start
        rows = []
        try:
            n = int(self.store.get_n_items())
        except Exception:
            n = 0
        rejected_rows = 0
        filter_func_elapsed = 0.0

        perf_scan_start_ns = time.monotonic_ns() if startup_rebuild else 0
        for i in range(n):
            obj = self.store.get_item(i)
            if not isinstance(obj, ServerObject):
                rejected_rows += 1
                continue
            try:
                filter_func_start = time.perf_counter() if timing_enabled else None
                if not self._combined_filter_func(obj):
                    if filter_func_start is not None:
                        filter_func_elapsed += time.perf_counter() - filter_func_start
                    rejected_rows += 1
                    continue
                if filter_func_start is not None:
                    filter_func_elapsed += time.perf_counter() - filter_func_start
            except Exception:
                if filter_func_start is not None:
                    filter_func_elapsed += time.perf_counter() - filter_func_start
                rejected_rows += 1
                continue
            rows.append(obj)
        filter_elapsed = (time.perf_counter() - filter_start) if filter_start is not None else 0.0
        if startup_rebuild:
            _log_startup_apply_phase(
                self, f"{perf_rebuild_name}_filter_scan", perf_scan_start_ns,
                timer_scope="exclusive", source_rows=n, matched_rows=len(rows),
            )

        sort_start = time.perf_counter() if (DEBUG_COLUMN_SORT or DEBUG_SORT or timing_enabled) else None
        perf_sort_start_ns = time.monotonic_ns() if startup_rebuild else 0

        def bm_group_for_sort(obj: ServerObject) -> int:
            try:
                rank = int(getattr(obj, "bm_rank", 999999999))
            except Exception:
                return 3
            return 0 if rank <= 100 else (1 if rank <= 1000 else (2 if rank <= 2000 else 3))

        def row_sort_key(obj: ServerObject):
            key_start = time.perf_counter() if DEBUG_SORT else None
            try:
                fav_group = DZLLWindow._favourite_sort_group(self, obj)

                trusted_group = 0
                if bool(self.settings.get("prioritise_trusted_servers", False)):
                    trusted_group = bm_group_for_sort(obj)

                if self.sort_key == "ping":
                    try:
                        active_value = int(getattr(obj, "sort_ping", 999999))
                    except Exception:
                        active_value = 999999
                elif self.sort_key == "players":
                    try:
                        active_value = int(getattr(obj, "sort_players", 0))
                    except Exception:
                        active_value = 0
                elif self.sort_key == "played":
                    try:
                        active_value = int(getattr(obj, "sort_played_days", 999999))
                    except Exception:
                        active_value = 999999
                    played_group = 0 if active_value < 999999 and (getattr(obj, "played", "") or "").strip() else 1
                    if not self.sort_asc and played_group == 0:
                        active_value = -active_value
                    try:
                        gport = int(getattr(obj, "gport", 0))
                    except Exception:
                        gport = 0
                    return (
                        fav_group,
                        played_group,
                        active_value if played_group == 0 else 0,
                        trusted_group,
                        str(getattr(obj, "name", "") or "").lower(),
                        str(getattr(obj, "ip", "") or "").lower(),
                        gport,
                    )
                else:
                    active_value = 0
                if not self.sort_asc:
                    active_value = -active_value

                try:
                    gport = int(getattr(obj, "gport", 0))
                except Exception:
                    gport = 0
                return (
                    fav_group,
                    trusted_group,
                    active_value,
                    str(getattr(obj, "name", "") or "").lower(),
                    str(getattr(obj, "ip", "") or "").lower(),
                    gport,
                )
            finally:
                if key_start is not None:
                    self._sort_debug.note_key_build(time.perf_counter() - key_start)

        rows.sort(key=row_sort_key)
        sort_elapsed = (time.perf_counter() - sort_start) if sort_start is not None else 0.0
        if startup_rebuild:
            _log_startup_apply_phase(
                self, f"{perf_rebuild_name}_sort", perf_sort_start_ns,
                timer_scope="exclusive", rows=len(rows),
            )

        replace_start = time.perf_counter() if (DEBUG_COLUMN_SORT or timing_enabled) else None
        perf_splice_start_ns = time.monotonic_ns() if startup_rebuild else 0
        old_count_start = time.perf_counter() if timing_enabled else None
        old_count = 0
        old_count_elapsed = 0.0
        store_update = "splice"
        prepare_elapsed = 0.0
        splice_call_elapsed = 0.0
        splice = getattr(display_store, "splice", None)
        if callable(splice):
            try:
                old_count = int(display_store.get_n_items())
            except Exception:
                old_count = 0
            old_count_elapsed = (time.perf_counter() - old_count_start) if old_count_start is not None else 0.0
            prepare_start = time.perf_counter() if timing_enabled else None
            replacement_rows = rows
            prepare_elapsed = (time.perf_counter() - prepare_start) if prepare_start is not None else 0.0
            splice_call_start = time.perf_counter() if timing_enabled else None
            try:
                self._browser_reorder.log(
                    "splice-call",
                    mode="rebuild_sorted",
                    reason=reason,
                    update="splice",
                    removed=old_count,
                    inserted=len(replacement_rows),
                    visible_before=old_count,
                    first_before=before_keys,
                    scroll_key=before_scroll_key,
                )
                splice(0, old_count, replacement_rows)
            except Exception:
                splice = None
            splice_call_elapsed = (time.perf_counter() - splice_call_start) if splice_call_start is not None else 0.0
        else:
            old_count_elapsed = (time.perf_counter() - old_count_start) if old_count_start is not None else 0.0
        if not callable(splice):
            store_update = "fallback"
            fallback_start = time.perf_counter() if timing_enabled else None
            try:
                old_count = int(display_store.get_n_items())
            except Exception:
                old_count = 0
            try:
                display_store.remove_all()
            except Exception:
                try:
                    for i in range(int(display_store.get_n_items()) - 1, -1, -1):
                        display_store.remove(i)
                except Exception:
                    pass

            for obj in rows:
                try:
                    display_store.append(obj)
                except Exception:
                    pass
            splice_call_elapsed = (time.perf_counter() - fallback_start) if fallback_start is not None else splice_call_elapsed
        post_splice_start = time.perf_counter() if timing_enabled else None
        if timing_enabled:
            try:
                new_store_count = int(display_store.get_n_items())
            except Exception:
                new_store_count = len(rows)
        else:
            new_store_count = len(rows)
        post_splice_elapsed = (time.perf_counter() - post_splice_start) if post_splice_start is not None else 0.0
        replace_elapsed = (time.perf_counter() - replace_start) if replace_start is not None else 0.0
        if startup_rebuild:
            _log_startup_apply_phase(
                self, f"{perf_rebuild_name}_visible_store_splice", perf_splice_start_ns,
                timer_scope="exclusive", removed_rows=old_count, inserted_rows=len(rows),
                update=store_update,
            )

        if STATUS_DIAGNOSTICS.enabled:
            included_ids = {id(obj) for obj in rows}
            for index in range(n):
                obj = self.store.get_item(index)
                if not isinstance(obj, ServerObject):
                    continue
                STATUS_DIAGNOSTICS.emit(
                    "row-lifecycle",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=getattr(self, "_browser_live_token", "-"),
                    cycle=f"model-rebuild:{reason}",
                    query="none",
                    row_id=id(obj),
                    model_id=id(display_store),
                    classification="ignored",
                    disposition=("applied" if id(obj) in included_ids else "ignored"),
                    row_lifecycle=("rebound" if id(obj) in included_ids else "filtered"),
                    reason=reason,
                )

        if timing_enabled:
            timing_ctx["rebuild"] = {
                "total_ms": ((time.perf_counter() - total_start) * 1000.0) if total_start is not None else 0.0,
                "scan_ms": filter_elapsed * 1000.0,
                "filter_func_ms": filter_func_elapsed * 1000.0,
                "sort_ms": sort_elapsed * 1000.0,
                "splice_ms": replace_elapsed * 1000.0,
                "store_old_count_ms": old_count_elapsed * 1000.0,
                "store_prepare_ms": prepare_elapsed * 1000.0,
                "store_splice_call_ms": splice_call_elapsed * 1000.0,
                "store_post_splice_ms": post_splice_elapsed * 1000.0,
                "source_rows": n,
                "matched_rows": len(rows),
                "rejected_rows": rejected_rows,
                "spliced_rows": len(rows),
                "old_count": old_count,
                "new_count": new_store_count,
                "delta_count": new_store_count - old_count,
                "removed_count": old_count,
                "inserted_count": len(rows),
                "replace_all": True,
                "store_update": store_update,
                "sort_skipped": False,
            }

        if debug_reorder:
            try:
                after_count = int(display_store.get_n_items())
            except Exception:
                after_count = len(rows)
            self._browser_reorder.log(
                "rebuild-finish",
                mode="rebuild_sorted",
                reason=reason,
                background=self._browser_reorder_is_background_reason(reason),
                sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
                live_sensitive=self._active_filter_depends_on_live_values(),
                visible_before=before_count,
                visible_after=after_count,
                removed=old_count,
                inserted=len(rows),
                delta=after_count - before_count,
                update=store_update,
                first_before=before_keys,
                first_after=self._browser_reorder.visible_keys(5),
                scroll_before=before_scroll_key,
                scroll_after=self._browser_reorder.scroll_key(),
                **live_filter_state,
            )

        if DEBUG_COLUMN_SORT:
            total_elapsed = time.perf_counter() - total_start
            print(
                f"[COLUMN-SORT] rebuild column store count={len(rows)} "
                f"filter={filter_elapsed:.3f}s sort={sort_elapsed:.3f}s "
                f"replace={replace_elapsed:.3f}s total={total_elapsed:.3f}s "
                f"sort_key={self.sort_key} asc={self.sort_asc}",
                flush=True,
            )
        if startup_rebuild:
            _log_startup_apply_phase(
                self, f"{perf_rebuild_name}_visible_store_rebuild", perf_rebuild_start_ns,
                timer_scope="parent",
                includes=f"{perf_rebuild_name}_filter_scan,{perf_rebuild_name}_sort,{perf_rebuild_name}_visible_store_splice",
                source_rows=n, visible_rows=len(rows),
            )
            if perf_rebuild_name == "initial":
                _schedule_startup_perf_next_frame_tick(self, len(rows))

    def _reconcile_visible_store_membership_preserve_order(self, reason: str = "live"):
        display_store = getattr(self, "column_view_store", None)
        source_store = getattr(self, "store", None)
        if display_store is None or source_store is None:
            return

        before_keys = self._browser_reorder.visible_keys(5)
        before_scroll_key = self._browser_reorder.scroll_key()
        live_filter_state = self._browser_reorder.live_filter_state() if DEBUG_BROWSER_REORDER else {}
        try:
            old_count = int(display_store.get_n_items())
        except Exception:
            old_count = 0

        self._browser_reorder.log(
            "membership-reconcile-start",
            mode="membership_reconcile_preserve_order",
            reason=reason,
            background=True,
            sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
            sort_skipped=True,
            visible_before=old_count,
            first_before=before_keys,
            scroll_key=before_scroll_key,
            **live_filter_state,
        )

        rows = []
        visible_keys = set()
        removed_count = 0
        for i in range(old_count):
            try:
                obj = display_store.get_item(i)
            except Exception:
                obj = None
            if not isinstance(obj, ServerObject):
                removed_count += 1
                continue
            try:
                if not self._combined_filter_func(obj):
                    removed_count += 1
                    continue
            except Exception:
                removed_count += 1
                continue
            rows.append(obj)
            visible_keys.add(self._browser_reorder_key_for_obj(obj))

        added_count = 0
        source_rows = 0
        rejected_rows = 0
        try:
            source_count = int(source_store.get_n_items())
        except Exception:
            source_count = 0
        for i in range(source_count):
            try:
                obj = source_store.get_item(i)
            except Exception:
                obj = None
            source_rows += 1
            if not isinstance(obj, ServerObject):
                rejected_rows += 1
                continue
            key = self._browser_reorder_key_for_obj(obj)
            if key in visible_keys:
                continue
            try:
                if not self._combined_filter_func(obj):
                    rejected_rows += 1
                    continue
            except Exception:
                rejected_rows += 1
                continue
            rows.append(obj)
            visible_keys.add(key)
            added_count += 1

        splice = getattr(display_store, "splice", None)
        if callable(splice):
            self._browser_reorder.log(
                "splice-call",
                mode="membership_reconcile_preserve_order",
                reason=reason,
                update="splice",
                removed=old_count,
                inserted=len(rows),
                kept=len(rows) - added_count,
                removed_membership=removed_count,
                added=added_count,
                sort_skipped=True,
                first_before=before_keys,
                scroll_key=before_scroll_key,
            )
            try:
                splice(0, old_count, rows)
            except Exception:
                splice = None
        if not callable(splice):
            try:
                display_store.remove_all()
            except Exception:
                try:
                    for i in range(int(display_store.get_n_items()) - 1, -1, -1):
                        display_store.remove(i)
                except Exception:
                    pass
            for obj in rows:
                try:
                    display_store.append(obj)
                except Exception:
                    pass

        try:
            new_count = int(display_store.get_n_items())
        except Exception:
            new_count = len(rows)
        self._browser_reorder.log(
            "membership-reconcile-finish",
            mode="membership_reconcile_preserve_order",
            reason=reason,
            background=True,
            sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
            sort_skipped=True,
            source_rows=source_rows,
            rejected=rejected_rows,
            kept=len(rows) - added_count,
            removed=removed_count,
            added=added_count,
            visible_before=old_count,
            visible_after=new_count,
            delta=new_count - old_count,
            first_before=before_keys,
            first_after=self._browser_reorder.visible_keys(5),
            scroll_before=before_scroll_key,
            scroll_after=self._browser_reorder.scroll_key(),
            **live_filter_state,
        )

    # ----------------------------
    # Live refresh
    # ----------------------------
    def _bm_live_group(self, k) -> int:
        obj = self._obj_by_key.get(k)
        try:
            rank = int(getattr(obj, "bm_rank", 999999999))
        except Exception:
            return 3
        return 0 if rank <= 100 else (1 if rank <= 1000 else (2 if rank <= 2000 else 3))

    def _log_a2s_sweep_terminal(self, reason: str, generation=None):
        if not A2S_SWEEP_DIAGNOSTICS_ENABLED:
            return
        try:
            DZLLWindow._log_a2s_sweep_terminal_enabled(self, reason, generation)
        except Exception:
            pass  # Diagnostics must never affect sweep lifecycle guards.

    def _log_a2s_sweep_terminal_enabled(self, reason: str, generation=None):
        active_generation = getattr(self, "_a2s_sweep_diag_generation", None)
        if active_generation is None:
            return
        if generation is not None and generation != active_generation:
            return
        if getattr(self, "_a2s_sweep_diag_terminal_generation", None) == active_generation:
            return
        queued = len(getattr(self, "_startup_live_rest_queue", ()) or ())
        inflight = int(getattr(self, "_startup_live_rest_inflight", 0) or 0)
        dispatched = int(getattr(self, "_a2s_sweep_diag_dispatched", 0) or 0)
        completed = int(getattr(self, "_a2s_sweep_diag_completed", 0) or 0)
        responsive = int(getattr(self, "_a2s_sweep_diag_responsive", 0) or 0)
        started_at = float(getattr(self, "_startup_live_rest_started_at", 0.0) or 0.0)
        elapsed = max(0.0, time.monotonic() - started_at) if started_at else 0.0
        self._a2s_sweep_diag_terminal_generation = active_generation
        _log_a2s_sweep(
            "[A2S-SWEEP] terminal generation=%s reason=%s elapsed=%.3fs "
            "attempted_dispatched=%d completed_attempts=%d successfully_responsive=%d "
            "remaining_queued=%d remaining_inflight=%d",
            active_generation, reason, elapsed, dispatched, completed, responsive,
            queued, inflight,
        )
        if (
            reason == "exhausted"
            and queued == 0
            and inflight == 0
            and completed == dispatched
        ):
            _log_a2s_sweep(
                "FULL A2S SWEEP COMPLETE generation=%s elapsed=%.3fs "
                "attempted_dispatched=%d completed_attempts=%d successfully_responsive=%d",
                active_generation, elapsed, dispatched, completed, responsive,
            )

    def _submit_startup_rest_batches(self, keys, warmup_count=0):
        DZLLWindow._log_a2s_sweep_terminal(self, "superseded")
        DZLLWindow._end_startup_sweep_progress(self)
        keys = list(keys or [])
        eligible_keys = keys[:max(0, int(warmup_count or 0))]
        startup_completed = bool(
            getattr(getattr(self, "_startup_presentation", None), "startup_completed", False)
        )
        experimental_warmup = bool(A2S_WARMUP_500_ENABLED and not startup_completed)
        if experimental_warmup:
            # The production source is already unique (_obj_by_key keys). Keep
            # the experimental boundary robust for direct callers while
            # retaining first-occurrence dispatch order.
            keys = list(dict.fromkeys(keys))
            warmup_keys = list(dict.fromkeys(eligible_keys))[:_A2S_WARMUP_EXPERIMENT_MAX]
            warmup_percent = _A2S_WARMUP_EXPERIMENT_READY_PERCENT
            warmup_mode = "experimental_500_60"
        else:
            warmup_keys = keys[:max(0, int(warmup_count or 0))]
            warmup_percent = int(STARTUP_WARMUP_READY_PERCENT)
            warmup_mode = "default"
        self._suggestion_sweep_complete = False
        self._suggestion_sweep_fallback_ready = False
        self._startup_live_generation = int(getattr(self, "_startup_live_generation", 0) or 0) + 1
        generation = self._startup_live_generation
        self._startup_live_rest_queue = deque(keys)
        self._startup_live_rest_inflight = 0
        self._startup_live_rest_buffer = []
        self._startup_live_rest_total = len(keys)
        self._startup_live_rest_completed = 0
        self._startup_live_rest_started_at = time.monotonic()
        self._a2s_sweep_diag_generation = generation
        self._a2s_sweep_diag_terminal_generation = None
        self._a2s_sweep_diag_dispatched = 0
        self._a2s_sweep_diag_completed = 0
        self._a2s_sweep_diag_responsive = 0
        self._startup_warmup_mode = warmup_mode
        self._startup_warmup_cohort_count = len(warmup_keys)
        self._startup_warmup_ready_percent = warmup_percent
        self._startup_warmup_keys = set(warmup_keys)
        self._startup_warmup_completed = 0
        self._startup_warmup_target = (
            (len(warmup_keys) * warmup_percent + 99) // 100
        ) if warmup_keys else 0
        if A2S_SWEEP_DIAGNOSTICS_ENABLED:
            _log_a2s_sweep(
                "[A2S-SWEEP] start generation=%s distinct_eligible_endpoints=%d",
                generation, len(set(keys)),
            )
        if PERF_LOG_ENABLED:
            self._startup_perf_warmup_start_ns = time.monotonic_ns()
            self._startup_perf_sweep_logged_generation = 0
            _log_startup_apply_phase(
                self, "a2s_warmup_start", self._startup_perf_warmup_start_ns,
                timer_scope="marker", a2s_generation=generation,
                warmup_mode=warmup_mode,
                eligible_rows=len(eligible_keys),
                warmup_rows=len(warmup_keys),
                cohort_count=len(warmup_keys),
                completion_percent=warmup_percent,
                completion_target=self._startup_warmup_target,
                total_rows=len(keys),
            )
        self._startup_live_rest_last_log_completed = 0
        self._startup_warmup_revealed = False
        timeout_id = int(getattr(self, "_startup_warmup_timeout_id", 0) or 0)
        if timeout_id:
            GLib.source_remove(timeout_id)
        self._startup_warmup_timeout_id = 0
        tid = int(getattr(self, "_startup_live_rest_flush_id", 0) or 0)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
        self._startup_live_rest_flush_id = 0
        if DEBUG_STARTUP_LIVE:
            print(
                f"[STARTUP-LIVE] rest start queued={len(keys)} workers={STARTUP_LIVE_REST_WORKERS} "
                f"timeout={STARTUP_LIVE_REST_TIMEOUT_SECS:.2f}s "
                f"flush_max={STARTUP_LIVE_FLUSH_MAX} flush_ms={STARTUP_LIVE_FLUSH_MS}",
                flush=True,
            )
        if not keys:
            self._complete_startup_warmup(generation, reveal_reason="threshold")
            self._suggestion_sweep_complete = True
            DZLLWindow._log_a2s_sweep_terminal(self, "exhausted", generation)
            if PERF_LOG_ENABLED:
                self._startup_perf_sweep_logged_generation = generation
                _log_startup_apply_phase(
                    self, "a2s_sweep_completion", self._startup_perf_warmup_start_ns,
                    timer_scope="parent", includes="entire_a2s_sweep_wait_and_callbacks",
                    a2s_generation=generation, warmup_mode=warmup_mode,
                    cohort_count=len(warmup_keys), completed=0, total=0,
                )
            return False
        if warmup_keys:
            self._startup_warmup_timeout_id = GLib.timeout_add_seconds(
                STARTUP_WARMUP_MAX_WAIT_SECS, self._on_startup_warmup_timeout, generation
            )
        else:
            self._complete_startup_warmup(generation, reveal_reason="threshold")
        self._pump_startup_rest_sweep(generation)
        return False

    def _on_startup_warmup_timeout(self, generation: int):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        self._startup_warmup_timeout_id = 0
        return self._complete_startup_warmup(generation, reveal_reason="timeout")

    def _complete_startup_warmup(self, generation: int, reveal_reason=None):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        if self._startup_warmup_revealed:
            return False
        if reveal_reason not in {"threshold", "timeout", "sweep_exhausted"}:
            reveal_reason = (
                "threshold"
                if self._startup_warmup_completed >= self._startup_warmup_target
                else "timeout"
            )
        if A2S_SWEEP_DIAGNOSTICS_ENABLED and reveal_reason == "threshold":
            _log_a2s_sweep(
                "[A2S-SWEEP] warmup threshold reached generation=%s completed=%d target=%d",
                generation, self._startup_warmup_completed, self._startup_warmup_target,
            )
        if PERF_LOG_ENABLED:
            _log_startup_apply_phase(
                self, "a2s_warmup_threshold",
                getattr(self, "_startup_perf_warmup_start_ns", time.monotonic_ns()),
                timer_scope="parent", includes="warmup_wait_and_result_callbacks",
                a2s_generation=generation, completed=self._startup_warmup_completed,
                target=self._startup_warmup_target,
                warmup_mode=getattr(self, "_startup_warmup_mode", "default"),
                cohort_count=getattr(self, "_startup_warmup_cohort_count", 0),
                reason=reveal_reason,
            )
        self._startup_warmup_revealed = True
        timeout_id = int(getattr(self, "_startup_warmup_timeout_id", 0) or 0)
        self._startup_warmup_timeout_id = 0
        if timeout_id:
            GLib.source_remove(timeout_id)
        flush_id = int(getattr(self, "_startup_live_rest_flush_id", 0) or 0)
        if flush_id:
            GLib.source_remove(flush_id)
            self._startup_live_rest_flush_id = 0
        self._flush_startup_rest_results(generation)
        self._auto_sort_lowest_ping_after_startup()
        was_completed = bool(getattr(getattr(self, "_startup_presentation", None), "startup_completed", False))
        self._complete_startup_presentation()
        if PERF_LOG_ENABLED:
            publication_ns = int(
                getattr(self, "_startup_perf_list_publication_ns", 0) or 0
            )
            publication_to_dismissal_ms = (
                f"{(time.monotonic_ns() - publication_ns) / 1_000_000:.3f}"
                if publication_ns else "unknown"
            )
            _log_startup_apply_phase(
                self, "a2s_warmup_reveal",
                getattr(self, "_startup_perf_warmup_start_ns", time.monotonic_ns()),
                timer_scope="parent", includes="warmup_wait,flush,final_sort,overlay_dismissal",
                a2s_generation=generation, completed=self._startup_warmup_completed,
                target=self._startup_warmup_target,
                warmup_mode=getattr(self, "_startup_warmup_mode", "default"),
                cohort_count=getattr(self, "_startup_warmup_cohort_count", 0),
                reveal_reason=reveal_reason,
                publication_to_overlay_dismissal_ms=publication_to_dismissal_ms,
            )
        if was_completed:
            self._set_updating(False)
        return False

    def _query_startup_rest_one(self, generation: int, k, ip: str, qport: int):
        obj = self._obj_by_key.get(k)
        try:
            info = query_server_live(
                ip,
                qport,
                timeout=STARTUP_LIVE_REST_TIMEOUT_SECS,
                gport=(obj.gport if obj is not None else qport),
                cycle_id=f"startup-rest:{generation}:{k}",
                generation=generation,
                row_id=(id(obj) if obj is not None else "missing"),
                model_id=id(getattr(self, "column_view_store", None)),
            )
        except Exception as e:
            info = {"ok": False, "err": str(e)}
        return generation, (k, info)

    def _pump_startup_rest_sweep(self, generation: int):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False

        cap = int(STARTUP_LIVE_REST_WORKERS)
        while int(getattr(self, "_startup_live_rest_inflight", 0) or 0) < cap:
            try:
                k = self._startup_live_rest_queue.popleft()
            except Exception:
                break
            obj = self._obj_by_key.get(k)
            if not obj:
                self._startup_live_rest_completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0) + 1
                continue
            try:
                ip = str(obj.ip)
                qport = int(obj.qport)
            except Exception:
                self._startup_live_rest_completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0) + 1
                continue

            self._startup_live_rest_inflight = int(getattr(self, "_startup_live_rest_inflight", 0) or 0) + 1
            try:
                fut = self._startup_live_executor.submit(self._query_startup_rest_one, generation, k, ip, qport)
                if A2S_SWEEP_DIAGNOSTICS_ENABLED:
                    self._a2s_sweep_diag_dispatched = int(
                        getattr(self, "_a2s_sweep_diag_dispatched", 0) or 0
                    ) + 1
                fut.add_done_callback(
                    lambda done_fut, gen=generation, key=k: GLib.idle_add(
                        self._on_startup_rest_future_done,
                        gen,
                        done_fut,
                        key,
                    )
                )
            except Exception:
                self._startup_live_rest_inflight = max(0, int(getattr(self, "_startup_live_rest_inflight", 0) or 0) - 1)
                self._startup_live_rest_completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0) + 1

        DZLLWindow._show_startup_sweep_progress(self, generation)
        self._maybe_finish_startup_rest_sweep(generation)
        return False

    def _show_startup_sweep_progress(self, generation: int):
        """Show the startup A2S sweep in the sidebar refresh button and progress line."""
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        if getattr(self, "_startup_sweep_progress_stopped_generation", None) == generation:
            return False
        controller = getattr(self, "_status_refresh", None)
        if controller is None:
            return False
        try:
            controller.show_external_progress(
                int(getattr(self, "_startup_live_rest_completed", 0) or 0),
                int(getattr(self, "_startup_live_rest_total", 0) or 0),
                on_stop=lambda gen=generation: DZLLWindow._stop_startup_rest_sweep(self, gen),
            )
        except Exception:
            pass  # Progress display must never affect the sweep.
        return False

    def _end_startup_sweep_progress(self):
        controller = getattr(self, "_status_refresh", None)
        if controller is None:
            return
        try:
            controller.end_external_progress()
        except Exception:
            pass  # Progress display must never affect the sweep.

    def _stop_startup_rest_sweep(self, generation: int):
        """User stop from the refresh button: drop queued servers, let in-flight queries finish.

        The sweep then completes through ``_maybe_finish_startup_rest_sweep``
        as usual (results flushed, warm-up revealed, suggestion sweep marked
        complete), so no startup invariant is skipped.
        """
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        self._startup_sweep_progress_stopped_generation = generation
        DZLLWindow._log_a2s_sweep_terminal(self, "stopped", generation)
        self._startup_live_rest_queue = deque()
        self._maybe_finish_startup_rest_sweep(generation)
        return False

    def _on_startup_rest_future_done(self, generation: int, fut, key=None):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        self._startup_live_rest_inflight = max(0, int(getattr(self, "_startup_live_rest_inflight", 0) or 0) - 1)
        self._startup_live_rest_completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0) + 1
        if key in self._startup_warmup_keys:
            self._startup_warmup_completed += 1
        try:
            result_generation, result = fut.result()
        except Exception:
            result_generation, result = generation, None
        if A2S_SWEEP_DIAGNOSTICS_ENABLED:
            self._a2s_sweep_diag_completed = int(
                getattr(self, "_a2s_sweep_diag_completed", 0) or 0
            ) + 1
            if (
                result_generation == generation
                and isinstance(result, (tuple, list))
                and len(result) > 1
                and isinstance(result[1], dict)
                and bool(result[1].get("ok", False))
            ):
                self._a2s_sweep_diag_responsive = int(
                    getattr(self, "_a2s_sweep_diag_responsive", 0) or 0
                ) + 1
        if result_generation == generation and result:
            self._startup_live_rest_buffer.append(result)
            if len(self._startup_live_rest_buffer) >= int(STARTUP_LIVE_FLUSH_MAX):
                self._flush_startup_rest_results(generation)
            elif not int(getattr(self, "_startup_live_rest_flush_id", 0) or 0):
                try:
                    self._startup_live_rest_flush_id = GLib.timeout_add(
                        int(STARTUP_LIVE_FLUSH_MS),
                        self._flush_startup_rest_results,
                        generation,
                    )
                except Exception:
                    self._startup_live_rest_flush_id = 0

        if (
            not self._startup_warmup_revealed
            and self._startup_warmup_completed >= self._startup_warmup_target
        ):
            self._complete_startup_warmup(generation, reveal_reason="threshold")

        if DEBUG_STARTUP_LIVE:
            completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0)
            total = int(getattr(self, "_startup_live_rest_total", 0) or 0)
            last_logged = int(getattr(self, "_startup_live_rest_last_log_completed", 0) or 0)
            if completed == total or completed - last_logged >= 250:
                self._startup_live_rest_last_log_completed = completed
                elapsed = time.monotonic() - float(getattr(self, "_startup_live_rest_started_at", time.monotonic()) or time.monotonic())
                rate = (completed / elapsed) if elapsed > 0 else 0.0
                print(
                    f"[STARTUP-LIVE] rest progress completed={completed}/{total} "
                    f"elapsed={elapsed:.1f}s rate={rate:.1f}/s",
                    flush=True,
                )

        self._pump_startup_rest_sweep(generation)
        return False

    def _flush_startup_rest_results(self, generation: int):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        self._startup_live_rest_flush_id = 0
        results = list(getattr(self, "_startup_live_rest_buffer", ()) or ())
        self._startup_live_rest_buffer = []
        if results:
            if DEBUG_STARTUP_LIVE:
                print(f"[STARTUP-LIVE] rest flush size={len(results)}", flush=True)
            self._apply_live_results(results, reason="startup-batch")
        self._maybe_finish_startup_rest_sweep(generation)
        return False

    def _maybe_finish_startup_rest_sweep(self, generation: int):
        if generation != int(getattr(self, "_startup_live_generation", 0) or 0):
            return False
        if int(getattr(self, "_startup_live_rest_inflight", 0) or 0) > 0:
            return False
        if len(getattr(self, "_startup_live_rest_queue", ()) or ()) > 0:
            return False
        if getattr(self, "_startup_live_rest_buffer", None):
            tid = int(getattr(self, "_startup_live_rest_flush_id", 0) or 0)
            if tid:
                try:
                    GLib.source_remove(tid)
                except Exception:
                    pass
                self._startup_live_rest_flush_id = 0
            self._flush_startup_rest_results(generation)
            return False
        if not self._startup_warmup_revealed:
            reveal_reason = (
                "threshold"
                if self._startup_warmup_completed >= self._startup_warmup_target
                else "sweep_exhausted"
            )
            self._complete_startup_warmup(generation, reveal_reason=reveal_reason)
        self._suggestion_sweep_complete = True
        DZLLWindow._end_startup_sweep_progress(self)
        DZLLWindow._log_a2s_sweep_terminal(self, "exhausted", generation)
        DZLLWindow._real_ping_start_startup_check(self)
        if PERF_LOG_ENABLED and getattr(self, "_startup_perf_sweep_logged_generation", 0) != generation:
            self._startup_perf_sweep_logged_generation = generation
            _log_startup_apply_phase(
                self, "a2s_sweep_completion",
                getattr(self, "_startup_perf_warmup_start_ns", time.monotonic_ns()),
                timer_scope="parent", includes="entire_a2s_sweep_wait_and_callbacks",
                a2s_generation=generation, completed=self._startup_live_rest_completed,
                total=self._startup_live_rest_total,
                warmup_mode=getattr(self, "_startup_warmup_mode", "default"),
                cohort_count=getattr(self, "_startup_warmup_cohort_count", 0),
            )
        if DEBUG_STARTUP_LIVE:
            total = int(getattr(self, "_startup_live_rest_total", 0) or 0)
            completed = int(getattr(self, "_startup_live_rest_completed", 0) or 0)
            elapsed = time.monotonic() - float(getattr(self, "_startup_live_rest_started_at", time.monotonic()) or time.monotonic())
            rate = (completed / elapsed) if elapsed > 0 else 0.0
            print(
                f"[STARTUP-LIVE] rest complete completed={completed}/{total} "
                f"elapsed={elapsed:.2f}s rate={rate:.1f}/s",
                flush=True,
            )
        return False

    def _refresh_browser_after_status_refresh(self):
        """Re-filter, re-sort and rebuild the browser once a manual status sweep has applied its results."""
        try:
            combined_filter = getattr(self, "combined_filter", None)
            if combined_filter is not None:
                self._sort_debug.note_model_event("status_filter_changed")
                combined_filter.changed(Gtk.FilterChange.DIFFERENT)
        except Exception:
            pass
        self._snapshot_all_sort_keys()
        try:
            sorter = getattr(self, "sorter", None)
            if sorter is not None:
                self._sort_debug.note_model_event("status_sorter_changed")
                sorter.changed(Gtk.SorterChange.DIFFERENT)
        except Exception:
            pass
        self._browser_reorder.log(
            "status-refresh-finish",
            calls_rebuild=True,
            calls_filter_changed=False,
            only_updates_rows=False,
        )
        self._rebuild_column_view_store(reorder_reason="status-refresh")

    def _submit_live_batch(self, keys, reason="batch"):
        if not keys:
            return

        def worker():
            results = []
            for k in keys:
                obj = self._obj_by_key.get(k)
                if not obj:
                    continue
                cycle = f"{reason}:{time.monotonic_ns()}:{k}"
                info = query_server_live(
                    obj.ip,
                    obj.qport,
                    gport=obj.gport,
                    cycle_id=cycle,
                    generation="untokened",
                    row_id=id(obj),
                    model_id=id(getattr(self, "column_view_store", None)),
                )
                results.append((k, info))
            GLib.idle_add(self._apply_live_results, results, reason)

        self._executor.submit(worker)

    def _start_browser_live_refresh(self):
        if int(getattr(self, "_browser_live_timer_id", 0) or 0):
            return
        try:
            self._browser_live_timer_id = GLib.timeout_add_seconds(
                BROWSER_LIVE_INTERVAL_SECS,
                self._browser_live_tick,
            )
        except Exception as e:
            print(f"[BROWSER-LIVE] failed to start: {e!r}", flush=True)
            self._browser_live_timer_id = 0

    def _stop_browser_live_refresh(self):
        tid = int(getattr(self, "_browser_live_timer_id", 0) or 0)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
        self._browser_live_timer_id = 0
        self._browser_live_token += 1
        self._browser_live_target_keys = set()
        self._browser_live_inflight = False

    def _invalidate_browser_live_targets(self):
        self._browser_live_token += 1
        self._browser_live_target_keys = set()

    def _browser_live_should_pause(self) -> bool:
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return True
        interaction = getattr(self, "_scrollbar_interaction", None)
        if interaction is not None and interaction.active:
            return True
        try:
            now = time.monotonic()
            if now < float(getattr(self, "_browser_live_filter_cooldown_until", 0.0) or 0.0):
                if PERF_LOG_ENABLED and now >= float(getattr(self, "_browser_live_filter_cooldown_logged_until", 0.0) or 0.0):
                    print("[PERF] browser-live paused: filter-cooldown", flush=True)
                    self._browser_live_filter_cooldown_logged_until = now + 1.0
                return True
            if now < float(getattr(self, "_browser_live_scroll_active_until", 0.0) or 0.0):
                if PERF_LOG_ENABLED and now >= float(getattr(self, "_browser_live_scroll_pause_logged_until", 0.0) or 0.0):
                    print("[PERF] browser-live paused: scrolling", flush=True)
                    self._browser_live_scroll_pause_logged_until = now + 1.0
                return True
        except Exception:
            pass
        try:
            if not bool(self.get_visible()):
                return True
        except Exception:
            pass
        try:
            if not bool(self.get_mapped()):
                return True
        except Exception:
            pass
        try:
            surface = self.get_surface()
            state = surface.get_state() if surface is not None else None
            if state is not None and bool(state & Gdk.ToplevelState.MINIMIZED):
                return True
        except Exception:
            pass
        if bool(getattr(self, "_steam_ugc_worker_in_progress", False)):
            return True
        if bool(getattr(self, "_mod_download_backend_active", "")):
            return True
        return False

    def _browser_live_visible_range(self, model, total, scroller):
        """Return ``(start, end, source)`` for the rows in the browser viewport.

        ``source`` names the method that produced the range:

        - ``"realised"``: rows GTK has bound and placed inside the viewport
          (exact, independent of row heights).
        - ``"pitch"``: GTK's average row pitch, adjustment span / row count.
          Used before any row is allocated; inexact with mixed row heights.
        - ``"fixed"``: ``BROWSER_LIVE_FALLBACK_ROW_HEIGHT_PX``, only when the
          adjustment gives no usable span.
        """
        tracker = getattr(self, "_browser_bound_rows", None)
        if tracker is not None:
            try:
                positions = tracker.visible_positions(scroller, model)
            except Exception:
                positions = []
            if positions:
                return positions[0], min(total, positions[-1] + 1), "realised"

        source = "fixed"
        first = 0
        visible_count = 1
        try:
            row_h = max(1.0, float(BROWSER_LIVE_FALLBACK_ROW_HEIGHT_PX))
        except Exception:
            row_h = 64.0
        try:
            vadj = scroller.get_vadjustment()
            if vadj:
                lower = float(vadj.get_lower())
                span = float(vadj.get_upper()) - lower
                if span > 0.0:
                    row_h = max(1.0, span / float(total))
                    source = "pitch"
                value = max(0.0, float(vadj.get_value()) - lower)
                page = max(1.0, float(vadj.get_page_size()))
                first = max(0, int(value // row_h))
                visible_count = max(1, int(-(-page // row_h)) + 1)
        except Exception:
            source = "fixed"
            first = 0
            visible_count = 1

        start = min(max(0, first), max(0, total - 1))
        return start, min(total, start + visible_count), source

    def _browser_live_candidate_groups(self):
        model = getattr(self, "column_view_store", None)
        if model is None and ENABLE_LEGACY_GTK_SORT_MODEL:
            model = getattr(self, "sort_model", None)
        if model is None:
            model = getattr(self, "store", None)
        scroller = getattr(self, "scroller", None)
        if model is None or scroller is None:
            return [], []

        try:
            total = int(model.get_n_items())
        except Exception:
            total = 0
        if total <= 0:
            return [], []

        start, visible_end, source = DZLLWindow._browser_live_visible_range(
            self, model, total, scroller
        )
        self._browser_live_range_source = source
        ahead_end = min(total, visible_end + int(BROWSER_LIVE_AHEAD_ROWS))

        def collect_range(first_idx, end_idx, seen):
            rows = []
            for idx in range(first_idx, end_idx):
                try:
                    obj = model.get_item(idx)
                except Exception:
                    obj = None
                if not isinstance(obj, ServerObject):
                    continue
                k = fav_key(obj.ip, obj.gport)
                if k in seen:
                    continue
                seen.add(k)
                rows.append((k, obj.ip, obj.qport))
            return rows

        seen = set()
        visible_rows = collect_range(start, visible_end, seen)
        ahead_rows = collect_range(visible_end, ahead_end, seen)
        return visible_rows, ahead_rows

    def _browser_live_tick(self):
        self._mod_suggestions.schedule_deferred_restore()
        if self._browser_live_should_pause():
            return True
        self._mod_suggestions.schedule_refresh()
        self._mod_suggestions.schedule_migration()
        self._refresh_last_played_calendar()
        if bool(getattr(self, "_browser_live_inflight", False)):
            return True

        now = time.monotonic()
        visible_rows, ahead_rows = self._browser_live_candidate_groups()
        visible_candidates = list(visible_rows)
        ahead_candidates = []
        for k, ip, qport in ahead_rows:
            last = float(self._browser_live_last_refresh.get(k, 0.0) or 0.0)
            if (now - last) < float(BROWSER_LIVE_INTERVAL_SECS):
                continue
            ahead_candidates.append((k, ip, qport))
            if len(ahead_candidates) >= int(BROWSER_LIVE_AHEAD_PER_TICK):
                break

        candidates = visible_candidates + ahead_candidates
        if not candidates:
            return True

        self._browser_live_token += 1
        token = self._browser_live_token
        target_keys = {k for k, _ip, _qport in candidates}
        self._browser_live_target_keys = set(target_keys)
        self._browser_live_inflight = True
        DZLLWindow._real_ping_visible_tick(self, [k for k, _ip, _qport in visible_candidates])
        for k in target_keys:
            self._browser_live_last_refresh[k] = now

        for k, ip, qport in candidates:
            obj = self._obj_by_key.get(k)
            if obj is None:
                continue
            STATUS_DIAGNOSTICS.emit(
                "refresh-scheduled",
                ip=ip,
                gport=obj.gport,
                qport=qport,
                generation=token,
                cycle=f"browser:{token}:{k}",
                query="INFO",
                row_id=id(obj),
                model_id=id(getattr(self, "column_view_store", None)),
                disposition="submitted",
            )

        def query_one(item):
            k, ip, qport = item
            obj = self._obj_by_key.get(k)
            try:
                return (
                    k,
                    query_server_live(
                        ip,
                        qport,
                        timeout=BROWSER_LIVE_TIMEOUT_SECS,
                        gport=(obj.gport if obj is not None else qport),
                        cycle_id=f"browser:{token}:{k}",
                        generation=token,
                        row_id=(id(obj) if obj is not None else "missing"),
                        model_id=id(getattr(self, "column_view_store", None)),
                    ),
                )
            except Exception as e:
                return (k, {"ok": False, "err": str(e)})

        def worker():
            results = []
            not_done = set()
            deadline = max(2.0, float(BROWSER_LIVE_TIMEOUT_SECS) + 1.0)
            try:
                futures = {self._browser_live_executor.submit(query_one, item): item for item in candidates}
                done, not_done = wait(futures, timeout=deadline)
                for fut in done:
                    try:
                        result = fut.result()
                        if result:
                            results.append(result)
                    except Exception:
                        pass
                for fut in not_done:
                    try:
                        cancelled = fut.cancel()
                    except Exception:
                        cancelled = False
                    k, ip, qport = futures[fut]
                    obj = self._obj_by_key.get(k)
                    if obj is not None:
                        STATUS_DIAGNOSTICS.emit(
                            "query-cancel",
                            ip=ip,
                            gport=obj.gport,
                            qport=qport,
                            generation=token,
                            cycle=f"browser:{token}:{k}",
                            query="INFO",
                            classification="cancelled",
                            elapsed_ms=f">={deadline * 1000.0:.1f}",
                            row_id=id(obj),
                            model_id=id(getattr(self, "column_view_store", None)),
                            previous_streak=getattr(self, "_browser_live_offline_streaks", {}).get(k, 0),
                            new_streak=getattr(self, "_browser_live_offline_streaks", {}).get(k, 0),
                            streak_action="unchanged",
                            visible_before=("ONLINE" if int(getattr(obj, "ping", -1)) >= 0 else "OFFLINE"),
                            requested_status="unchanged",
                            final_status=("ONLINE" if int(getattr(obj, "ping", -1)) >= 0 else "OFFLINE"),
                            applied=False,
                            disposition="ignored",
                            reason=("future-cancelled" if cancelled else "future-still-running"),
                        )
            finally:
                GLib.idle_add(self._apply_browser_live_results, token, target_keys, results)

        try:
            threading.Thread(target=worker, daemon=True).start()
        except Exception:
            self._browser_live_inflight = False
        return True

    def _apply_browser_live_results(
        self,
        token,
        target_keys,
        results,
        *,
        _from_scroll_settle: bool = False,
    ):
        start = time.perf_counter() if PERF_LOG_ENABLED else None
        applied_rows = 0
        try:
            if not _from_scroll_settle and self._defer_browser_scrollbar_work(
                "browser-live-results",
                (token, set(target_keys or set()), list(results or [])),
            ):
                return False
            try:
                now = time.monotonic()
                if (
                    not _from_scroll_settle
                    and now < float(getattr(self, "_browser_live_scroll_active_until", 0.0) or 0.0)
                ):
                    if PERF_LOG_ENABLED and now >= float(getattr(self, "_browser_live_apply_skip_logged_until", 0.0) or 0.0):
                        print("[PERF] browser-live apply skipped: scrolling", flush=True)
                        self._browser_live_apply_skip_logged_until = now + 1.0
                    return False
            except Exception:
                pass
            current_token = int(getattr(self, "_browser_live_token", 0) or 0)
            token_stale = token != current_token
            if token_stale:
                self._diagnose_rejected_browser_results(token, target_keys, results, "stale", "newer-generation")
                return False
            current_targets = set(getattr(self, "_browser_live_target_keys", set()) or set())
            target_stale = set(target_keys or set()) != current_targets
            if target_stale:
                self._diagnose_rejected_browser_results(token, target_keys, results, "stale", "targets-superseded")
                return False
            filtered = []
            for k, info in (results or []):
                if k not in current_targets:
                    continue
                adjusted = dict(info or {})
                obj = self._obj_by_key.get(k)
                if obj is not None and adjusted.get("ok") and "ping_ms" in adjusted:
                    try:
                        current_ping = DZLLWindow._real_ping_last_raw(self, k, obj)
                        new_ping = int(adjusted.get("ping_ms", -1))
                        if current_ping >= 0 and new_ping >= 0:
                            if abs(new_ping - current_ping) < int(BROWSER_LIVE_PING_DAMPEN_MS):
                                adjusted["ping_ms"] = current_ping
                    except Exception:
                        pass
                filtered.append((k, adjusted))
            if filtered:
                applied_rows = len(filtered)
                self._apply_live_results(filtered, reason="browser-live")
                DZLLWindow._pulse_visible_refresh_indicator(self)
        finally:
            if PERF_LOG_ENABLED and applied_rows > 0 and start is not None:
                duration_ms = (time.perf_counter() - start) * 1000.0
                print(f"[PERF] browser-live apply: rows={applied_rows} duration={duration_ms:.1f}ms", flush=True)
            self._browser_live_inflight = False
        return False

    def _pulse_visible_refresh_indicator(self):
        indicator = getattr(self, "_visible_refresh_indicator", None)
        if indicator is None:
            return
        try:
            indicator.pulse()
        except Exception:
            pass

    def _diagnose_rejected_browser_results(self, token, target_keys, results, classification, reason):
        result_keys = {k for k, _info in (results or [])}
        for k in set(target_keys or set()):
            obj = self._obj_by_key.get(k)
            if obj is None:
                continue
            STATUS_DIAGNOSTICS.emit(
                "result-rejected",
                ip=obj.ip,
                gport=obj.gport,
                qport=obj.qport,
                generation=token,
                cycle=f"browser:{token}:{k}",
                query="INFO",
                classification=classification,
                row_id=id(obj),
                model_id=id(getattr(self, "column_view_store", None)),
                applied=False,
                disposition="rejected-as-stale",
                reason=reason,
                result_present=(k in result_keys),
            )

    def _offline_recheck_tick(self):
        self._browser_reorder.log("offline-recheck-tick", fired=True)
        offline_items = []

        for k, obj in self._obj_by_key.items():
            try:
                if int(obj.ping) < 0:
                    offline_items.append(k)
            except Exception:
                continue

        if not offline_items:
            self._browser_reorder.log(
                "offline-recheck-tick",
                offline_rows=0,
                submits_recheck=False,
                does_nothing_visible=True,
                triggers_filter_or_rebuild=False,
            )
            return True

        start = int(getattr(self, "_offline_recheck_cursor", 0) or 0)
        if start >= len(offline_items):
            start = 0
        batch_size = 100
        ordered = offline_items[start:] + offline_items[:start]
        batch = ordered[:batch_size]
        self._offline_recheck_cursor = (start + len(batch)) % max(1, len(offline_items))
        self._browser_reorder.log(
            "offline-recheck-submit",
            offline_rows=len(offline_items),
            batch=len(batch),
            submits_recheck=True,
            triggers_filter_or_rebuild=False,
        )
        self._submit_live_batch(batch, reason="offline-recheck")
        return True

    def _apply_live_results(self, results, reason="batch"):
        now = int(time.time())
        changed_any = False
        background_live_update = reason in ("batch", "browser-live", "offline-recheck")
        trigger_filter = reason not in ("manual-refresh", "batch", "browser-live", "offline-recheck")
        live_filter_active = False
        live_filter_membership_changed = False
        live_filter_membership_changed_rows = 0
        manual_success = False
        startup_live = reason in ("startup-first", "startup-batch", "manual-status-refresh")
        debug_row_notifications = 0
        debug_ping_updates = 0
        debug_player_updates = 0
        self._browser_reorder.log(
            "live-results-start",
            reason=reason,
            result_count=len(results or []),
            trigger_filter=trigger_filter,
            background_live_update=background_live_update,
            live_filter_active=live_filter_active,
            sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
        )

        for k, info in (results or []):
            obj = self._obj_by_key.get(k)
            if not obj:
                continue
            diag = dict((info or {}).get("_a2s_diag") or {})
            cycle_id = str(diag.get("cycle_id") or f"{reason}:untracked:{k}")
            result_generation = diag.get("generation", getattr(self, "_browser_live_token", "-"))
            classification = str(
                diag.get("classification")
                or result_classification((info or {}).get("err"), ok=bool((info or {}).get("ok")))
            )
            try:
                visible_before = "ONLINE" if int(getattr(obj, "ping", -1)) >= 0 else "OFFLINE"
            except Exception:
                visible_before = "OFFLINE"
            visible_before_live_update = None
            if live_filter_active:
                try:
                    visible_before_live_update = bool(self._combined_filter_func(obj))
                except Exception:
                    visible_before_live_update = None

            if bool((info or {}).get("neutral")):
                previous_streak = int(
                    getattr(self, "_browser_live_offline_streaks", {}).get(k, 0) or 0
                )
                STATUS_DIAGNOSTICS.emit(
                    "status-observation",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=result_generation,
                    cycle=cycle_id,
                    query="INFO",
                    classification="alive-but-info-unavailable",
                    final_logical_outcome="alive-but-info-unavailable",
                    row_id=id(obj),
                    model_id=id(getattr(self, "column_view_store", None)),
                    previous_streak=previous_streak,
                    new_streak=previous_streak,
                    streak_action="unchanged",
                    cycle_failure="none",
                    visible_before=visible_before,
                    requested_status="unchanged",
                    final_status=visible_before,
                    applied=False,
                    disposition="neutral-preserved",
                    reason="alive-but-info-unavailable",
                    status_preserved=True,
                    streak_preserved=True,
                    row_lifecycle="retained",
                )
                continue

            if not info or not info.get("ok"):
                streaks = getattr(self, "_browser_live_offline_streaks", {})
                previous_streak = int(streaks.get(k, 0) or 0)
                streak = previous_streak + 1
                streaks[k] = streak
                self._browser_live_offline_streaks = streaks
                try:
                    was_visibly_online = int(getattr(obj, "ping", -1)) >= 0
                except Exception:
                    was_visibly_online = False
                if was_visibly_online and streak < 2:
                    STATUS_DIAGNOSTICS.emit(
                        "status-observation",
                        ip=obj.ip,
                        gport=obj.gport,
                        qport=obj.qport,
                        generation=result_generation,
                        cycle=cycle_id,
                        query="INFO",
                        classification=classification,
                        row_id=id(obj),
                        model_id=id(getattr(self, "column_view_store", None)),
                        previous_streak=previous_streak,
                        new_streak=streak,
                        streak_action="incremented",
                        cycle_failure="first",
                        visible_before=visible_before,
                        requested_status="unchanged",
                        final_status=visible_before,
                        applied=False,
                        disposition="coalesced-by-debounce",
                        reason="first-consecutive-failure",
                        row_lifecycle="retained",
                    )
                    continue

                obj.ping = -1
                self._update_row_sort_ping(obj)
                debug_row_notifications += 1
                debug_ping_updates += 1
                self.live.setdefault(k, {})["offline"] = True
                STATUS_DIAGNOSTICS.emit(
                    "status-observation",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=result_generation,
                    cycle=cycle_id,
                    query="INFO",
                    classification=classification,
                    row_id=id(obj),
                    model_id=id(getattr(self, "column_view_store", None)),
                    previous_streak=previous_streak,
                    new_streak=streak,
                    streak_action="incremented",
                    cycle_failure=("first" if streak == 1 else "second"),
                    visible_before=visible_before,
                    requested_status="OFFLINE",
                    final_status="OFFLINE",
                    applied=True,
                    disposition="applied",
                    reason=f"failure-streak-{streak}",
                    row_lifecycle="retained",
                )
                self.live.setdefault(k, {})["hide_high_ping"] = False

                d = self.dead.get(k, {"fail_count": 0, "dead_until": 0, "last_fail": 0})
                d["last_fail"] = now

                if reason == "offline-recheck":
                    d["fail_count"] = int(d.get("fail_count", 0) or 0) + 1
                    if d["fail_count"] >= DEAD_MAX_FAILS:
                        d["fail_count"] = DEAD_MAX_FAILS

                d["dead_until"] = 0
                self.dead[k] = d
                try:
                    save_dead_cache(self.dead)
                except Exception:
                    pass

                changed_any = True
                if visible_before_live_update is not None:
                    try:
                        if visible_before_live_update != bool(self._combined_filter_func(obj)):
                            live_filter_membership_changed = True
                            live_filter_membership_changed_rows += 1
                    except Exception:
                        pass
                continue

            previous_streak = int(getattr(self, "_browser_live_offline_streaks", {}).get(k, 0) or 0)
            debug_success = STATUS_DIAGNOSTICS.enabled and STATUS_DIAGNOSTICS.matches(
                obj.ip, obj.gport
            )
            before_fields = _a2s_live_field_snapshot(obj) if debug_success else {}
            try:
                self._browser_live_offline_streaks.pop(k, None)
            except Exception:
                pass

            ping_ms = DZLLWindow._real_ping_effective(self, k, int(info.get("ping_ms", 0) or 0))
            players = int(info.get("players", obj.players) or 0)
            maxp = int(info.get("max_players", obj.max_players) or 0)
            t = (info.get("time") or "").strip()
            proposed_time = t if is_valid_hhmm(t) else "--:--"
            queue = info.get("queue")
            proposed_fields = {}
            changed_fields = []
            notify_emitted = []
            apply_tracker = None
            notify_ids = []
            if debug_success:
                proposed_fields = {
                    "players": players,
                    "max_players": maxp,
                    "queue": (-1 if queue is None else int(queue)),
                    "ping": ping_ms,
                    "time": proposed_time,
                    "timewarp": before_fields["timewarp"],
                    "password": bool(info.get("password", obj.password)),
                    "status": "ONLINE",
                }
                changed_fields = _a2s_changed_live_fields(before_fields, proposed_fields)
                parsed = dict(diag.get("parsed_info") or {})
                STATUS_DIAGNOSTICS.emit(
                    "live-fields-before-apply",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=result_generation,
                    cycle=cycle_id,
                    query="INFO",
                    previous_values=before_fields,
                    proposed_values=proposed_fields,
                    raw_parsed_values=(parsed or "unavailable"),
                    changed_fields=(",".join(changed_fields) if changed_fields else "none"),
                    unchanged_fields=(
                        ",".join(name for name in proposed_fields if name not in changed_fields)
                        or "none"
                    ),
                    ping_dampened=(
                        parsed.get("ping_ms") != ping_ms if parsed else "unknown"
                    ),
                )
                apply_tracker = {"refreshed_cells": []}
                obj._a2s_status_apply_tracker = apply_tracker

                def record_notify(_changed_obj, pspec):
                    notify_emitted.append(str(getattr(pspec, "name", "unknown")))

                for prop_name in ("time", "players", "max-players", "queue", "password", "ping"):
                    try:
                        notify_ids.append(obj.connect(f"notify::{prop_name}", record_notify))
                    except Exception:
                        pass

            obj.time = proposed_time
            debug_row_notifications += 1

            obj.players = players
            debug_row_notifications += 1
            debug_player_updates += 1
            self._update_row_sort_players(obj)
            obj.max_players = maxp
            debug_row_notifications += 1
            obj.queue = -1 if queue is None else int(queue)
            debug_row_notifications += 1
            try:
                obj.password = bool(info.get("password", obj.password))
                debug_row_notifications += 1
            except Exception:
                pass

            ping_written = int(getattr(obj, "ping", -1)) != ping_ms
            if ping_written:
                obj.ping = ping_ms
                self._update_row_sort_ping(obj)
                debug_row_notifications += 1
                debug_ping_updates += 1
            self.live.setdefault(k, {})["offline"] = False
            if debug_success:
                for notify_id in notify_ids:
                    try:
                        obj.disconnect(notify_id)
                    except Exception:
                        pass
                final_fields = _a2s_live_field_snapshot(obj)
                written_fields = ["time", "players", "max_players", "queue", "password"]
                if ping_written:
                    written_fields.append("ping")
                refreshed_cells = list((apply_tracker or {}).get("refreshed_cells", []))
                STATUS_DIAGNOSTICS.emit(
                    "live-fields-after-apply",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=result_generation,
                    cycle=cycle_id,
                    query="INFO",
                    written_fields=",".join(written_fields),
                    notify_signals=(",".join(notify_emitted) if notify_emitted else "none"),
                    final_model_values=final_fields,
                    changed_fields=(",".join(changed_fields) if changed_fields else "none"),
                )
                STATUS_DIAGNOSTICS.emit(
                    "visible-row-after-apply",
                    ip=obj.ip,
                    gport=obj.gport,
                    qport=obj.qport,
                    generation=result_generation,
                    cycle=cycle_id,
                    query="INFO",
                    row_id=id(obj),
                    model_id=id(getattr(self, "column_view_store", None)),
                    row_rebound=False,
                    row_replaced=False,
                    row_recreated=False,
                    refreshed_cells=(",".join(refreshed_cells) if refreshed_cells else "none"),
                    players_cell_refreshed=("players" in refreshed_cells),
                    ping_cell_refreshed=("ping" in refreshed_cells),
                    time_cell_refreshed=("time" in refreshed_cells),
                    time_column_notify_binding=False,
                    visible_readback_source="model",
                    final_visible_values=final_fields,
                )
                try:
                    del obj._a2s_status_apply_tracker
                except Exception:
                    pass
            STATUS_DIAGNOSTICS.emit(
                "status-observation",
                ip=obj.ip,
                gport=obj.gport,
                qport=obj.qport,
                generation=result_generation,
                cycle=cycle_id,
                query="INFO",
                classification="success",
                row_id=id(obj),
                model_id=id(getattr(self, "column_view_store", None)),
                previous_streak=previous_streak,
                new_streak=0,
                streak_action="reset",
                cycle_failure="none",
                visible_before=visible_before,
                requested_status="ONLINE",
                final_status="ONLINE",
                applied=True,
                disposition="applied",
                reason=("success-recovery" if visible_before == "OFFLINE" else "success-refresh"),
                row_lifecycle="retained",
            )

            cut = int(getattr(self, "_ping_cutoff_ms", 250) or 250)
            self.live.setdefault(k, {})["hide_high_ping"] = (ping_ms > cut)

            if k in self.dead:
                self.dead.pop(k, None)
                try:
                    save_dead_cache(self.dead)
                except Exception:
                    pass

            if k in self._dead_session:
                self._dead_session.discard(k)

            changed_any = True
            if visible_before_live_update is not None:
                try:
                    if visible_before_live_update != bool(self._combined_filter_func(obj)):
                        live_filter_membership_changed = True
                        live_filter_membership_changed_rows += 1
                except Exception:
                    pass
            manual_success = (reason == "manual-refresh")

        called_filter_changed = False
        called_membership_reconcile = False
        skipped_stable_order = False
        if changed_any and background_live_update:
            skipped_stable_order = True
            if DEBUG_FILTER_TIMING and skipped_stable_order:
                print(
                    f"[filter-timing] action={reason} live_rebuild=skipped stable_order "
                    f"live_filter_active={str(bool(live_filter_active)).lower()} "
                    f"membership_changed={str(bool(live_filter_membership_changed)).lower()} "
                    f"sort={self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
                    flush=True,
                )
        elif changed_any and (trigger_filter or manual_success) and not startup_live:
            called_filter_changed = True
            self._on_filter_changed(reason="live")

        self._browser_reorder.log(
            "live-results-finish",
            reason=reason,
            changed_any=changed_any,
            trigger_filter=trigger_filter,
            background_live_update=background_live_update,
            live_filter_active=live_filter_active,
            membership_changed=live_filter_membership_changed,
            membership_changed_rows=live_filter_membership_changed_rows,
            calls_filter_changed=called_filter_changed,
            calls_membership_reconcile=called_membership_reconcile,
            calls_rebuild_directly=False,
            skipped_rebuild_stable_order=skipped_stable_order,
            row_property_updates=debug_row_notifications,
            ping_updates=debug_ping_updates,
            player_updates=debug_player_updates,
            sort=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
        )
        self._sort_debug.note_live_update(reason, row_notifications=debug_row_notifications, ping_updates=debug_ping_updates)
        self._apply_titlebar_counts()
        return False

    def _is_likely_test_server_name(self, name: str) -> bool:
        return is_likely_test_server_name(name)

# ==== MAIN.PY PART 3 ==== #
    # ----------------------------
    # Filters
    # ----------------------------
    def _combined_filter_func(self, obj, _data=None) -> bool:
        if not obj:
            return False

        state = getattr(self, "_filter_state", None) or {}
        if not state:
            state = self._build_filter_state()
            self._filter_state = state
        k = getattr(obj, "filter_key", None) or fav_key(obj.ip, obj.gport)
        is_fav = bool(getattr(self, "favorites", {}).get(k, False))
        # A server added by IP lives in the browser only while it is a favourite.
        if bool(getattr(obj, "custom", False)) and not is_fav:
            return False
        if bool(state.get("hide_official_servers", False)) and bool(getattr(obj, "official", False)) and not is_fav:
            return False
        # Region Filters: only the ticked regions (nothing ticked shows all). Favourites exempt.
        regions = state.get("regions")
        if regions and not is_fav and region_for(getattr(obj, "country", "")) not in regions:
            return False

        live = state.get("live", {}).get(k)
        if not is_fav and live and bool(live.get("hide_high_ping", False)):
            try:
                if int(obj.ping) >= 0:
                    return False
            except Exception:
                pass

        q = str(state.get("query") or "")
        ipport = getattr(obj, "ipport_lc", "") or f"{obj.ip}:{obj.gport}".lower()

        if bool(state.get("hide_test_servers", True)) and bool(getattr(obj, "is_likely_test_server", False)) and not is_fav:
            return False

        max_players_cutoff = int(state.get("max_players_cutoff", 0) or 0)
        if not is_fav and max_players_cutoff > 0 and int(obj.max_players) < max_players_cutoff:
            return False

        if bool(state.get("show_fav", False)) and not is_fav:
            return False

        # 1PP Only: reject servers that allow 3PP
        if bool(state.get("one_pp_only", False)) and bool(obj.third_person):
            return False
        # 3PP Only: reject servers that do NOT allow 3PP
        if bool(state.get("three_pp_only", False)) and (not bool(obj.third_person)):
            return False


        if bool(state.get("no_password", False)) and bool(obj.password):
            return False
        if not is_fav and bool(state.get("online_only", False)):
            try:
                if int(obj.ping) < 0:
                    return False
            except Exception:
                return False
        if bool(state.get("played_only", False)):
            if not (obj.played or "").strip():
                return False

        selected_map = str(state.get("selected_map") or "All Maps")
        if selected_map not in ("All", "All Maps"):
            if (obj.map_name or "") != selected_map:
                return False

        if q:
            if q not in (getattr(obj, "search_blob", "") or ""):
                return False

        mod_query = state.get("mod_query", ())
        if bool(state.get("mod_query_mode", False)):
            if not mod_query:
                return False
            if not server_matches_mod_query(getattr(obj, "mod_search_index", None), mod_query):
                return False

        return True

    def _build_filter_state(self):
        try:
            max_players_cutoff = int(self.settings.get("hide_below_max_players", 0) or 0)
        except Exception:
            max_players_cutoff = 0
        try:
            sel_idx = int(self.map_dropdown.get_selected())
        except Exception:
            sel_idx = 0
        try:
            selected_map = self.map_model.get_string(sel_idx) if 0 <= sel_idx < self.map_model.get_n_items() else "All Maps"
        except Exception:
            selected_map = "All Maps"

        def active(name: str) -> bool:
            try:
                return bool(getattr(self, name).get_active())
            except Exception:
                return False

        mod_search = self._mod_suggestion_popover
        raw_query = (mod_search.normal_filter_text() or "").strip().lower()
        normal_query, raw_mod_query, mod_query_mode = split_mod_search_operator(raw_query)
        selected_mod_terms = mod_search.chip_query_terms()
        if selected_mod_terms:
            raw_mod_query = ",".join(selected_mod_terms)
            mod_query_mode = True
        mod_query = parse_required_mod_query(raw_mod_query) if mod_query_mode else ()
        active_query = normal_query if len(normal_query) >= 3 else ""
        search_key = f"text:{active_query}|mod:{repr(mod_query)}" if mod_query_mode else active_query
        return {
            "raw_query": raw_query,
            "query": active_query,
            "search_key": search_key,
            "mod_query_mode": mod_query_mode,
            "mod_query": mod_query,
            "now": int(time.time()),
            "live": self.live,
            "show_fav": active("cb_show_fav"),
            "one_pp_only": active("cb_1pp_only"),
            "three_pp_only": active("cb_3pp_only"),
            "no_password": active("cb_no_password"),
            "online_only": active("cb_online_only"),
            "played_only": active("cb_played_only"),
            "selected_map": selected_map,
            "hide_test_servers": bool(self.settings.get("hide_test_servers", True)),
            "hide_official_servers": bool(self.settings.get("hide_official_servers", False)),
            "max_players_cutoff": max_players_cutoff,
            "regions": frozenset(sanitize_region_ids(self.settings.get("filter_regions"))),
        }

    def _active_filter_depends_on_live_values(self) -> bool:
        state = getattr(self, "_filter_state", None) or {}
        if not state:
            state = self._build_filter_state()
            self._filter_state = state
        if bool(state.get("online_only", False)):
            return True
        if bool(state.get("no_password", False)):
            return True
        try:
            if int(state.get("max_players_cutoff", 0) or 0) > 0:
                return True
        except Exception:
            pass
        try:
            if int(getattr(self, "_ping_cutoff_ms", 0) or 0) > 0:
                return True
        except Exception:
            pass
        return False

    def _cancel_search_filter_debounce(self):
        tid = int(getattr(self, "_search_filter_debounce_id", 0) or 0)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
        self._search_filter_debounce_id = 0

    def _build_mod_suggestion_coordinator(self) -> ModSuggestionCacheCoordinator:
        """Wire the autocomplete catalogue to this window's rows, load state and perf instrumentation."""
        return ModSuggestionCacheCoordinator(
            cache_path=suggestion_cache_path(),
            servers=lambda: getattr(self, "_obj_by_key", None),
            parsed_mods_by_key=lambda: getattr(self, "_load_parsed_mods_by_key", None),
            db_fetched_ok=lambda: bool(getattr(self, "_suggestion_current_db_fetched_ok", False)),
            provisional_load=lambda: bool(getattr(self, "_suggestion_provisional_load", False)),
            db_update_inflight=lambda: bool(getattr(self, "_server_db_update_inflight", False)),
            sweep_ready=lambda: (
                bool(getattr(self, "_suggestion_sweep_complete", False))
                or bool(getattr(self, "_suggestion_sweep_fallback_ready", False))
            ),
            is_shut_down=lambda: bool(getattr(self, "_shutdown_cleanup_done", False)),
            submit=lambda *args, **kwargs: self._update_executor.submit(*args, **kwargs),
            on_index_replaced=lambda: self._mod_suggestion_popover.forget_rows(),
            on_restored=lambda: self._mod_suggestion_popover.queue_refresh(),
            perf_enabled=lambda: PERF_LOG_ENABLED,
            perf_context=lambda: getattr(self, "_startup_perf_db_apply_context", None),
            log_apply_phase=lambda phase, start_ns, **fields: _log_startup_apply_phase(
                self, phase, start_ns, **fields,
            ),
            log_phase=lambda phase, start_ns, **fields: log_startup_phase(
                self._startup_perf_origin_ns, phase, start_ns, **fields,
            ),
        )

    def _build_mod_suggestion_popover(self) -> ModSuggestionPopover:
        """Wire the mod-search popover to the catalogue and this window's search filter."""
        return ModSuggestionPopover(
            catalogue=self._mod_suggestions,
            has_rows=lambda: getattr(self, "_obj_by_key", None),
            apply_search_filter=lambda **kwargs: self._apply_search_filter_changed(**kwargs),
            cancel_search_filter_debounce=lambda: self._cancel_search_filter_debounce(),
            debug_enabled=lambda: DEBUG_MOD_SUGGESTIONS,
        )

    def _on_search_changed_debounced(self):
        self._cancel_search_filter_debounce()

        def apply_search_filter():
            self._search_filter_debounce_id = 0
            self._apply_search_filter_changed(scroll=True, reason="search")
            return False

        self._search_filter_debounce_id = GLib.timeout_add(200, apply_search_filter)

    def _push_filter_refresh_suppression(self):
        self._filter_refresh_suppress_depth = int(getattr(self, "_filter_refresh_suppress_depth", 0) or 0) + 1

    def _pop_filter_refresh_suppression(self):
        depth = int(getattr(self, "_filter_refresh_suppress_depth", 0) or 0)
        self._filter_refresh_suppress_depth = max(0, depth - 1)

    def _filter_refresh_is_suppressed(self) -> bool:
        return int(getattr(self, "_filter_refresh_suppress_depth", 0) or 0) > 0

    def _browser_reorder_key_for_obj(self, obj) -> str:
        if not isinstance(obj, ServerObject):
            return "-"
        ip = str(getattr(obj, "ip", "") or "")
        try:
            gport = int(getattr(obj, "gport", 0) or 0)
        except Exception:
            gport = 0
        try:
            qport = int(getattr(obj, "qport", 0) or 0)
        except Exception:
            qport = 0
        return f"{ip}:{gport}:{qport}"

    def _browser_reorder_is_background_reason(self, reason: str) -> bool:
        return str(reason or "") in {"batch", "live", "browser-live", "offline-recheck"}

    def _on_filter_changed(
        self,
        *_args,
        scroll: bool = False,
        reason: str = "unknown",
        force: bool = False,
        skip_gtk_filter: bool = False,
        timing_ctx: dict | None = None,
    ):
        ctx = timing_ctx
        on_filter_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
        if DEBUG_FILTER_TIMING and ctx is None:
            current_ctx = getattr(getattr(self, "_filter_timing", None), "current_ctx", None)
            if isinstance(current_ctx, dict):
                ctx = current_ctx
        if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
            ctx["action"] = str(ctx.get("action") or reason or "unknown")
            if "callback_start" in ctx:
                try:
                    ctx["callback_entry_ms"] = (on_filter_start - float(ctx.get("callback_start"))) * 1000.0
                except Exception:
                    pass
        if self._filter_refresh_is_suppressed() and not force:
            self._browser_reorder.log(
                "filter-changed",
                reason=reason,
                skip_gtk_filter=skip_gtk_filter,
                force=force,
                suppressed=True,
                rebuild_visible_store=False,
            )
            if PERF_LOG_ENABLED:
                print(f"[PERF] filter refresh suppressed: reason={reason}", flush=True)
            if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
                ctx["on_filter_ms"] = (time.perf_counter() - on_filter_start) * 1000.0
                ctx["gtk_filter"] = "suppressed"
                if not bool(ctx.get("defer_log")):
                    self._filter_timing.log(ctx)
            return
        build_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
        new_state = self._build_filter_state()
        if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
            ctx["build_state_ms"] = (time.perf_counter() - build_start) * 1000.0
        state_unchanged = (
            not force
            and bool(getattr(self, "_filter_state", None))
            and new_state == getattr(self, "_filter_state", None)
        )
        self._browser_reorder.log(
            "filter-changed",
            reason=reason,
            skip_gtk_filter=skip_gtk_filter,
            force=force,
            state_changed=not state_unchanged,
            unchanged_rebuild=state_unchanged,
            scroll=scroll,
        )
        if state_unchanged:
            self._filter_state = new_state
            self._filter_query = str(new_state.get("search_key") or new_state.get("query") or "")
            self._rebuild_column_view_store(timing_ctx=ctx, reorder_reason=reason)
            if scroll:
                if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
                    ctx["scroll_queued"] = True
                self._force_scroll_to_top_after_rebuild(reason=reason)
            if PERF_LOG_ENABLED:
                print(f"[PERF] filter refresh skipped: unchanged state reason={reason}", flush=True)
            if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
                ctx["on_filter_ms"] = (time.perf_counter() - on_filter_start) * 1000.0
                ctx["gtk_filter"] = "unchanged-skipped"
                if not bool(ctx.get("defer_log")):
                    self._filter_timing.log(ctx)
            return
        self._apply_filter_changed(
            Gtk.FilterChange.DIFFERENT,
            scroll=scroll,
            state=new_state,
            hint_name="DIFFERENT",
            reason=reason,
            invalidate_gtk_filter=not bool(skip_gtk_filter),
            timing_ctx=ctx,
        )
        if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
            ctx["on_filter_ms"] = (time.perf_counter() - on_filter_start) * 1000.0
            if not bool(ctx.get("defer_log")):
                self._filter_timing.log(ctx)

    def _apply_search_filter_changed(self, scroll: bool = False, reason: str = "search"):
        old_query = str(getattr(self, "_filter_query", "") or "")
        new_state = self._build_filter_state()
        new_query = str(new_state.get("search_key") or new_state.get("query") or "")
        raw_query = str(new_state.get("raw_query") or "")
        if new_query == old_query:
            self._filter_state = new_state
            self._filter_query = new_query
            if PERF_LOG_ENABLED and 0 < len(raw_query) < 3:
                print(f"[PERF] search refresh skipped: short query treated as inactive reason={reason}", flush=True)
            return

        change = Gtk.FilterChange.DIFFERENT
        hint_name = "DIFFERENT"
        if new_query.startswith(old_query):
            change = Gtk.FilterChange.MORE_STRICT
            hint_name = "MORE_STRICT"
        elif old_query.startswith(new_query):
            change = Gtk.FilterChange.LESS_STRICT
            hint_name = "LESS_STRICT"
        if 0 < len(raw_query) < 3:
            hint_name = f"{hint_name} inactive_query"

        self._apply_filter_changed(change, scroll=scroll, state=new_state, hint_name=hint_name, reason=reason)

    def _apply_filter_changed(
        self,
        change,
        *,
        scroll: bool = False,
        state: dict | None = None,
        hint_name: str = "DIFFERENT",
        reason: str = "unknown",
        invalidate_gtk_filter: bool = True,
        timing_ctx: dict | None = None,
    ):
        start = time.perf_counter() if PERF_LOG_ENABLED else None
        apply_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
        self._filter_state = state if isinstance(state, dict) else self._build_filter_state()
        self._filter_query = str(self._filter_state.get("search_key") or self._filter_state.get("query") or "")
        self._invalidate_browser_live_targets()
        if invalidate_gtk_filter:
            gtk_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
            try:
                combined_filter = getattr(self, "combined_filter", None)
                if combined_filter is not None:
                    self._sort_debug.note_model_event(f"filter_changed_{hint_name}")
                    combined_filter.changed(change)
            except Exception:
                pass
            if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
                timing_ctx["gtk_filter"] = "called" if getattr(self, "combined_filter", None) is not None else "no-legacy-model"
                timing_ctx["gtk_filter_ms"] = (time.perf_counter() - gtk_start) * 1000.0
        else:
            # The visible ColumnView is driven by column_view_store, rebuilt below.
            # Sidebar checkbox/map filters skip redundant GTK filter invalidation.
            self._sort_debug.note_model_event(f"filter_changed_{hint_name}_visible_store")
            if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
                timing_ctx["gtk_filter"] = "skipped"
                timing_ctx["gtk_filter_ms"] = 0.0
        self._browser_reorder.log(
            "apply-filter",
            reason=reason,
            invalidate_gtk_filter=invalidate_gtk_filter,
            rebuild_visible_store=True,
            hint=hint_name,
        )
        self._rebuild_column_view_store(timing_ctx=timing_ctx, reorder_reason=reason)
        rows = 0
        try:
            if getattr(self, "column_view_store", None) is not None:
                rows = int(self.column_view_store.get_n_items())
            elif getattr(self, "filter_model", None) is not None:
                rows = int(self.filter_model.get_n_items())
            elif getattr(self, "store", None) is not None:
                rows = int(self.store.get_n_items())
        except Exception:
            rows = 0
        if reason in {"map", "perspective", "region", "search", "load"} and rows >= 1000:
            self._browser_live_filter_cooldown_until = time.monotonic() + 2.0
        if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
            timing_ctx["apply_ms"] = (time.perf_counter() - apply_start) * 1000.0
        if PERF_LOG_ENABLED and start is not None:
            duration_ms = (time.perf_counter() - start) * 1000.0
            print(f"[PERF] filter refresh: rows={rows} duration={duration_ms:.1f}ms hint={hint_name} reason={reason}", flush=True)
        if scroll:
            if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
                timing_ctx["scroll_queued"] = True
            self._force_scroll_to_top_after_rebuild(reason=reason)

    # ----------------------------
    # Sorting
    # ----------------------------
    def _favourite_sort_group(self, obj) -> int:
        """Favourite tier for sorting: yellow 0, blue (added by IP) 1, others 2.

        Applies while Pin Favourites or Show Favourites is on; otherwise every
        row is in tier 0 and the normal sort decides.
        """
        pin = bool(self.settings.get("pin_favorite_servers", False))
        show_fav = False
        if not pin:
            checkbox = getattr(self, "cb_show_fav", None)
            try:
                show_fav = bool(checkbox.get_active()) if checkbox is not None else False
            except Exception:
                show_fav = False
        if not (pin or show_fav):
            return 0
        if not bool(getattr(obj, "fav", False)):
            return 2
        return 1 if bool(getattr(obj, "custom", False)) else 0

    def _sort_func(self, a: ServerObject, b: ServerObject, _data=None):
        debug_key = str(getattr(self, "sort_key", "") or "")
        start = time.perf_counter() if (PERF_LOG_ENABLED or DEBUG_SORT) else None
        try:
            return self._sort_func_impl(a, b, _data)
        finally:
            if start is not None:
                duration = time.perf_counter() - start
                if PERF_LOG_ENABLED:
                    self._perf_diagnostics.note_sort(duration)
                self._sort_debug.note_compare(debug_key, duration, a, b)

    def _sort_func_impl(self, a: ServerObject, b: ServerObject, _data=None):
        def cmp_int(x: int, y: int) -> int:
            return -1 if x < y else (1 if x > y else 0)

        def cmp_str(x: str, y: str) -> int:
            x = (x or "").lower()
            y = (y or "").lower()
            return -1 if x < y else (1 if x > y else 0)

        def bm_group(obj: ServerObject) -> int:
            try:
                rank = int(getattr(obj, "bm_rank", 999999999))
            except Exception:
                return 3
            return 0 if rank <= 100 else (1 if rank <= 1000 else (2 if rank <= 2000 else 3))

        def played_sort_value(obj: ServerObject) -> tuple[bool, int]:
            try:
                days = int(getattr(obj, "sort_played_days", 999999))
            except Exception:
                days = 999999
            has_history = days < 999999 and bool((getattr(obj, "played", "") or "").strip())
            return has_history, days

        if self.sort_key == "played":
            has_a, ka = played_sort_value(a)
            has_b, kb = played_sort_value(b)

            c = cmp_int(
                DZLLWindow._favourite_sort_group(self, a),
                DZLLWindow._favourite_sort_group(self, b),
            )
            if c == 0:
                c = cmp_int(0 if has_a else 1, 0 if has_b else 1)
            if c == 0 and has_a and has_b:
                c = cmp_int(ka, kb)
                if not self.sort_asc:
                    c = -c
            if c == 0 and bool(self.settings.get("prioritise_trusted_servers", False)):
                c = cmp_int(bm_group(a), bm_group(b))
            if c == 0:
                c = cmp_str(a.name, b.name)
            if c == 0:
                c = cmp_str(a.ip, b.ip)
            if c == 0:
                c = cmp_int(int(a.gport), int(b.gport))

            if c == 0:
                return Gtk.Ordering.EQUAL
            return Gtk.Ordering.SMALLER if c < 0 else Gtk.Ordering.LARGER

        c = cmp_int(
            DZLLWindow._favourite_sort_group(self, a),
            DZLLWindow._favourite_sort_group(self, b),
        )
        if c != 0:
            return Gtk.Ordering.SMALLER if c < 0 else Gtk.Ordering.LARGER

        if bool(self.settings.get("prioritise_trusted_servers", False)):
            ga = bm_group(a)
            gb = bm_group(b)
            c = cmp_int(ga, gb)

            if c != 0:
                return Gtk.Ordering.SMALLER if c < 0 else Gtk.Ordering.LARGER

        if self.sort_key == "ping":
            ka = int(getattr(a, "sort_ping", 999999))
            kb = int(getattr(b, "sort_ping", 999999))
            c = cmp_int(ka, kb)
            if not self.sort_asc:
                c = -c
        elif self.sort_key == "players":
            ka = int(getattr(a, "sort_players", 0))
            kb = int(getattr(b, "sort_players", 0))
            c = cmp_int(ka, kb)
            if not self.sort_asc:
                c = -c
        else:
            c = 0

        if c == 0:
            c = cmp_str(a.name, b.name)
        if c == 0:
            c = cmp_str(a.ip, b.ip)
        if c == 0:
            c = cmp_int(int(a.gport), int(b.gport))

        if c == 0:
            return Gtk.Ordering.EQUAL
        return Gtk.Ordering.SMALLER if c < 0 else Gtk.Ordering.LARGER

    def _set_sort(self, key: str, user_initiated: bool = True, timing_ctx: dict | None = None):
        if key not in self.SORT_KEYS:
            return
        sort_set_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
        old_sort_key = getattr(self, "sort_key", "")
        old_sort_asc = bool(getattr(self, "sort_asc", True))
        self._invalidate_browser_live_targets()
        if user_initiated:
            self._sort_changed_by_user = True
        if self.sort_key == key:
            self.sort_asc = not self.sort_asc
        else:
            self.sort_key = key
            self.sort_asc = True

        self._sort_generation += 1
        sort_generation = self._sort_generation
        self._update_sort_indicators()

        self._browser_reorder.log(
            "set-sort",
            old=f"{old_sort_key}:{'asc' if old_sort_asc else 'desc'}",
            new=f"{self.sort_key}:{'asc' if self.sort_asc else 'desc'}",
            user_initiated=user_initiated,
            rebuild_visible_store=True,
        )

        direction = "asc" if self.sort_asc else "desc"
        self._sort_debug.begin(key, direction)
        try:
            if key == "played":
                self._snapshot_all_sort_keys()
            sorter_start = time.perf_counter() if DEBUG_FILTER_TIMING else None
            try:
                sorter = getattr(self, "sorter", None)
                if sorter is not None:
                    self._sort_debug.note_model_event("sorter_changed")
                    sorter.changed(Gtk.SorterChange.DIFFERENT)
            except Exception:
                pass
            if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
                timing_ctx["sorter_invalidation_ms"] = (time.perf_counter() - sorter_start) * 1000.0
            self._rebuild_column_view_store(timing_ctx=timing_ctx, reorder_reason=f"sort:{key}")
        finally:
            self._sort_debug.finish()

        if DEBUG_FILTER_TIMING and isinstance(timing_ctx, dict):
            timing_ctx["sort_set_ms"] = (time.perf_counter() - sort_set_start) * 1000.0
            timing_ctx["scroll_queued"] = True
        self._force_scroll_to_top_after_rebuild(
            reason="sort", sort_generation=sort_generation, delay_ms=40
        )

    def _on_column_view_sort_header_clicked(self, key_or_title):
        ctx = self._filter_timing.context("sort", time.perf_counter()) if DEBUG_FILTER_TIMING else None
        key = str(key_or_title or "").strip().lower()
        title_to_key = {
            "played": "played",
            "players": "players",
            "ping": "ping",
        }
        key = title_to_key.get(key, key)
        if key in {"players", "ping", "played"}:
            if DEBUG_FILTER_TIMING and isinstance(ctx, dict):
                ctx["action"] = f"sort:{key}"
            self._set_sort(key, timing_ctx=ctx)
            self._filter_timing.log(ctx)

    # ----------------------------
    # Real ping (real_ping.py, real_ping_controller.py)
    # ----------------------------
    def _build_real_ping_controller(self):
        from . import storage as storage_module  # tests patch storage.CACHE_DIR

        return RealPingController(
            storage_module.CACHE_DIR,
            get_obj=lambda k: self._obj_by_key.get(k),
            write_ping=lambda obj, k, ms: DZLLWindow._real_ping_write(self, obj, k, ms),
            idle_add=GLib.idle_add,
            on_startup_check_done=lambda: DZLLWindow._real_ping_startup_check_done(self),
            log=lambda msg: print(msg, flush=True),
        )

    def _real_ping_register_row(self, k, ip, country, dbrow, ping_db):
        controller = getattr(self, "_real_ping", None)
        if controller is None:
            return ping_db
        try:
            controller.register_row(k, ip, country, dbrow.get("city"), dbrow.get("asn"))
            return controller.initial_ping(ip, ping_db)
        except Exception:
            return ping_db

    def _real_ping_effective(self, k, ping_ms):
        controller = getattr(self, "_real_ping", None)
        if controller is None:
            return ping_ms
        try:
            return int(controller.effective(k, ping_ms))
        except Exception:
            return ping_ms

    def _real_ping_last_raw(self, k, obj):
        controller = getattr(self, "_real_ping", None)
        if controller is not None:
            raw = controller.last_raw(k)
            if raw is not None:
                return int(raw)
        return int(getattr(obj, "ping", -1))

    def _real_ping_visible_tick(self, keys):
        controller = getattr(self, "_real_ping", None)
        if controller is None:
            return
        try:
            controller.visible_tick(keys)
        except Exception:
            pass

    def _real_ping_start_startup_check(self):
        controller = getattr(self, "_real_ping", None)
        if controller is None:
            return
        try:
            controller.start_startup_check()
        except Exception:
            pass

    def _real_ping_write(self, obj, k, ms):
        """Write a corrected ping to a row, the way a live result would."""
        if int(getattr(obj, "ping", -1)) == int(ms):
            return
        obj.ping = int(ms)
        self._update_row_sort_ping(obj)
        cut = int(getattr(self, "_ping_cutoff_ms", 250) or 250)
        self.live.setdefault(k, {})["hide_high_ping"] = (int(ms) > cut)

    def _real_ping_startup_check_done(self):
        """Re-sort by ping once (still ascending), unless the user has sorted."""
        if self._sort_changed_by_user or self.sort_key != "ping" or not self.sort_asc:
            return
        self.sort_asc = False  # _set_sort toggles the direction for the same key
        self._set_sort("ping", user_initiated=False)

    def _auto_sort_lowest_ping_after_startup(self):
        if self._sort_changed_by_user or self.sort_key != "ping" or self.sort_asc:
            return False

        self._set_sort("ping", user_initiated=False)
        return False

    def _update_sort_indicators(self):
        try:
            refresh_column_view_sort_indicators(self.list_view, self.sort_key, self.sort_asc)
        except Exception:
            pass

    # ----------------------------
    # Direct Connect
    # ----------------------------
    def _on_direct_connect_clicked(self, *_args):
        ui = getattr(self, "direct_connect_ui", None)
        if ui is not None:
            ui.open()

    def _custom_record_for_obj(self, obj) -> CustomServer | None:
        """The saved record behind a custom row, or None for any other row."""
        if not bool(getattr(obj, "custom", False)):
            return None
        try:
            key = fav_key(obj.ip, int(obj.gport))
        except (AttributeError, TypeError, ValueError):
            return None
        if key not in getattr(self, "_custom_server_injected_keys", frozenset()):
            return None
        store = getattr(self, "custom_servers", None)
        return store.get(key) if store is not None else None

    def _join_row_for_obj(self, obj) -> None:
        """Row and Companion Join. A custom server's identity and mods are
        checked again first; every other row joins as before. Mods without a
        Workshop ID (DB ``mods_unresolved``) are left out without asking."""
        ui = getattr(self, "direct_connect_ui", None)
        record = self._custom_record_for_obj(obj) if ui is not None else None
        if record is None:
            self._join_server_for_obj(obj)
            return
        ui.rejoin(record, obj)

    def _on_fav_star_clicked(self, obj) -> None:
        """Star click. Un-starring a saved custom server asks hide or forget."""
        ui = getattr(self, "direct_connect_ui", None)
        if ui is not None and bool(getattr(obj, "fav", False)):
            record = self._custom_record_for_obj(obj)
            if record is not None:
                ui.ask_remove(record, obj)
                return
        self._toggle_favorite_for_obj(obj)

    def _forget_custom_server(self, key: str) -> bool:
        """Delete a saved custom server: record, favourite and row.

        Server Companion evidence, last-played history and downloaded mods
        are kept. Returns False (nothing changed) when the list cannot be saved.
        """
        store = getattr(self, "custom_servers", None)
        if store is None or store.get(key) is None:
            return False
        record = store.get(key)
        store.remove(key)
        try:
            save_custom_servers(store)
        except (CustomServerStoreReadOnly, OSError) as exc:
            store.upsert(record)
            logger.warning("Could not forget custom server %s: %s", key, exc)
            self._set_server_companion_join_status("Could not update the saved server list.", flash=True)
            return False
        if self.favorites.pop(key, None) is not None:
            try:
                save_favorites(self.favorites)
            except Exception:
                logger.exception("Could not save favourites")
        injected = getattr(self, "_custom_server_injected_keys", frozenset())
        obj = self._obj_by_key.get(key)
        if obj is None or key not in injected:
            return True  # no custom row (a database row may own this key)
        try:
            if self._is_server_companion_monitoring_obj(obj):
                self.clear_server_companion()
        except Exception:
            logger.exception("Could not stop Server Companion for a forgotten server")
        obj.fav = False
        self._custom_server_injected_keys = frozenset(injected - {key})
        self._obj_by_key.pop(key, None)
        self.live.pop(key, None)
        for index in range(int(self.store.get_n_items())):
            if self.store.get_item(index) is obj:
                self.store.splice(index, 1, [])
                break
        self._on_filter_changed(reason="direct-connect-forget")
        try:
            self._apply_titlebar_counts()
        except Exception:
            pass
        return True

    def _build_custom_server_object(self, record: CustomServer):
        """One browser row for ``record``, built by the normal row builder."""
        state = defaultdict(int)
        state.update(
            records={}, cache_candidate={}, objects=[], obj_by_key={}, live_defaults={},
            cache_needs_repair=False, sort_snapshot_now_ts=int(time.time()),
        )
        DZLLWindow._build_startup_batched_row(self, state, record.to_db_row())
        obj = state["objects"][0]
        obj.custom = True
        live_default = state["live_defaults"].get(record.key, {"hide_high_ping": False, "offline": True})
        return obj, live_default

    def _apply_custom_record_to_row(self, obj: ServerObject, record: CustomServer) -> None:
        """Refresh a custom row's name, map and mods from a freshly checked record."""
        if record.name:
            obj.name = record.name
            obj.name_lc = record.name.strip().lower()
            obj.search_blob = f"{obj.name_lc}\n{getattr(obj, 'ipport_lc', record.key)}"
            obj.is_likely_test_server = self._is_likely_test_server_name(record.name)
        if record.map:
            obj.map_name = standardize_map(record.map)
        mods_json = record.mods_json()
        if mods_json != obj.mods_json:
            obj.mods_json = mods_json
            _count, preview = parse_mods_preview(mods_json, max_names=8)
            obj.mod_count = len(record.mods)
            obj.mods_preview = preview
            obj.mod_search_index = build_server_mod_index(mods_json)

    def _direct_connect_join(self, probe, qport_source: str, add_favorite: bool) -> None:
        """Join a server checked by the Direct Connect card through the normal Join."""
        key = fav_key(probe.ip, probe.gport)
        store = getattr(self, "custom_servers", None)
        previous = store.get(key) if store is not None else None
        now = int(time.time())
        try:
            record = CustomServer.create(
                ip=probe.ip, gport=probe.gport, qport=probe.qport, qport_source=qport_source,
                name=probe.name, map=probe.map, mods=probe.verdict.mods,
                added_at=previous.added_at if previous is not None and previous.added_at else now,
                last_verified_at=now,
            )
        except ValueError as exc:
            logger.warning("Direct Connect record rejected: %s", exc)
            self._set_server_companion_join_status("Could not use this server's details.", flash=True)
            return
        obj = self._obj_by_key.get(key)
        if obj is not None and key in getattr(self, "_custom_server_injected_keys", frozenset()):
            self._apply_custom_record_to_row(obj, record)
        else:
            obj, _live_default = self._build_custom_server_object(record)
        self._pending_direct_connect = None
        self._join_server_for_obj(obj)
        attempt_id = int(getattr(self, "_pending_join_attempt_id", 0) or 0)
        if attempt_id and getattr(self, "_pending_last_played_obj", None) is obj:
            self._pending_direct_connect = (attempt_id, record, bool(add_favorite))

    def _commit_direct_connect_join(self, record: CustomServer, add_favorite: bool) -> bool:
        """DayZ is running: save the server, favourite it if asked, show its row."""
        key = record.key
        store = getattr(self, "custom_servers", None)
        if store is not None:
            store.upsert(record)
            try:
                save_custom_servers(store)
            except (CustomServerStoreReadOnly, OSError) as exc:
                logger.warning("Direct Connect server not saved: %s", exc)
        if add_favorite and not bool(self.favorites.get(key, False)):
            self.favorites[key] = True
            try:
                save_favorites(self.favorites)
            except Exception:
                logger.exception("Could not save favourites")
        obj = self._obj_by_key.get(key)
        injected = getattr(self, "_custom_server_injected_keys", frozenset())
        if obj is None:
            self._custom_server_injected_keys = frozenset(injected | {key})
            obj, live_default = self._build_custom_server_object(record)
            self.store.splice(int(self.store.get_n_items()), 0, [obj])
            self._obj_by_key[key] = obj
            self.live.setdefault(key, live_default)
        elif key in injected:
            self._apply_custom_record_to_row(obj, record)
        else:
            return False  # a database row owns this key
        obj.fav = bool(self.favorites.get(key, False))
        self._on_filter_changed(reason="direct-connect")
        try:
            sorter = getattr(self, "sorter", None)
            if sorter is not None:
                sorter.changed(Gtk.SorterChange.DIFFERENT)
        except Exception:
            pass
        try:
            self._apply_titlebar_counts()
        except Exception:
            pass
        try:
            self._submit_live_batch([key], reason="direct-connect")
        except Exception:
            logger.exception("Direct Connect live refresh failed")
        return False

    # ----------------------------
    # Favorites
    # ----------------------------
    def _toggle_favorite_for_obj(self, obj: ServerObject):
        scroll_value = None
        try:
            vadj = self.scroller.get_vadjustment()
            if vadj:
                scroll_value = float(vadj.get_value())
        except Exception:
            scroll_value = None

        k = fav_key(obj.ip, obj.gport)
        obj.fav = not bool(obj.fav)
        if obj.fav:
            self.favorites[k] = True
        else:
            self.favorites.pop(k, None)
        try:
            save_favorites(self.favorites)
        except Exception:
            pass
        # Favourite membership is part of the visibility predicate: refresh so
        # the three ordinary-filter exemptions take effect (or are removed)
        # immediately. The existing row object and sort semantics are retained.
        self._on_filter_changed(reason="favourites")
        if scroll_value is not None:
            def restore_favourite_scroll(value=scroll_value):
                try:
                    vadj = self.scroller.get_vadjustment()
                    if vadj:
                        vadj.set_value(value)
                except Exception:
                    pass
                return False

            GLib.idle_add(restore_favourite_scroll)

    def _set_background_download_column_visible(self, visible: bool) -> None:
        view = getattr(self, "list_view", None)
        if view is not None:
            set_background_download_column_attached(view, bool(visible))

    # ----------------------------
    # Manual Refresh
    # ----------------------------
    def _refresh_server_for_obj(self, obj: ServerObject):
        k = fav_key(obj.ip, obj.gport)

        now = time.time()
        last = float(self._refresh_rl.get(k, 0.0) or 0.0)
        if (now - last) < REFRESH_RATE_LIMIT_SECS:
            return
        self._refresh_rl[k] = now

        def worker():
            info = query_server_live(
                obj.ip,
                obj.qport,
                gport=obj.gport,
                cycle_id=f"manual-row:{time.monotonic_ns()}:{k}",
                generation="untokened",
                row_id=id(obj),
                model_id=id(getattr(self, "column_view_store", None)),
            )
            GLib.idle_add(self._apply_live_results, [(k, info)], "manual-refresh")

        self._hi_executor.submit(worker)

    def _monitor_server_companion_for_obj(self, obj: ServerObject):
        # Clicking the eye of the server already being monitored stops
        # monitoring it (the panel's Clear path) but keeps the panel open.
        if self._is_server_companion_monitoring_obj(obj):
            self.clear_server_companion()
            return
        self.set_server_companion_server(obj)
        if not bool(self.settings.get("show_server_companion", False)):
            self.set_server_companion_enabled(True)

    # ----------------------------
    # Prepare to Join Server
    # ----------------------------
    def _steam_launch_prefix(self) -> list[str]:
        # Native-only for now.
        steam_cmd = resolve_native_steam_cmd()
        if not steam_cmd:
            raise RuntimeError("Native Steam executable was not found.")
        logger.debug("Using native Steam command for Join: %s", steam_cmd)
        return [steam_cmd, "-applaunch", "221100", "--"]

    def _get_dayz_proton_prefix(self) -> str:
        try:
            compatdata = dayz_compatdata_dir()
            if compatdata is not None:
                return str(compatdata / "pfx")
        except Exception:
            pass
        return os.path.expanduser("~/.local/share/Steam/steamapps/compatdata/221100/pfx")

    def _get_dayz_workshop_root(self) -> str:
        try:
            content_dir = dayz_workshop_content_dir()
            if content_dir is not None:
                return str(content_dir.parent.parent)
        except Exception:
            pass
        return ""

    def _log_join_resolved_dayz_paths(self, *, workshop_dir: str, proton_prefix: str) -> None:
        try:
            summary = dayz_paths_summary()
        except Exception as exc:
            logger.debug(
                "DayZ Steam library not detected; using configured/default paths: %s",
                exc,
            )
            return
        dayz_library = str(summary.get("dayz_library") or "")
        if not dayz_library:
            logger.debug("DayZ Steam library not detected; using configured/default paths")
        else:
            logger.debug("Resolved DayZ library: %s", dayz_library)
        logger.debug("Resolved Workshop path: %r", workshop_dir)
        logger.debug("Resolved Proton prefix: %r", proton_prefix)

    def _free_bytes_for_path(self, path: str) -> int:
        try:
            st = os.statvfs(path)
            return int(st.f_bavail) * int(st.f_frsize)
        except Exception:
            return 0

    def _get_dzll_watch_folder_linux(self) -> str:
        return os.path.join(self._get_dayz_proton_prefix(), "drive_c", "users", "steamuser", "DZLLMods")

    def _join_log(self, attempt_id: int, event: str, **fields) -> bool:
        return self._join_attempts.log(attempt_id, event, **fields)

    def _join_attempt_is_active(self, attempt_id: int) -> bool:
        return self._join_attempts.matches(attempt_id)

    def _clear_join_pending_state(self, attempt_id: int) -> bool:
        if int(getattr(self, "_pending_join_attempt_id", 0) or 0) != int(attempt_id):
            return False
        self._pending_server_companion_obj = None
        self._pending_last_played_obj = None
        self._pending_join_mod_ids = []
        self._pending_join_mod_names_by_id = {}
        self._pending_join_attempt_id = 0
        pending_dc = getattr(self, "_pending_direct_connect", None)
        if pending_dc is not None and int(pending_dc[0]) == int(attempt_id):
            self._pending_direct_connect = None
        return True

    def _remember_join_preparation_lease(self, attempt_id: int, lease) -> None:
        leases = getattr(self, "_join_preparation_leases", None)
        if leases is None:
            leases = {}
            self._join_preparation_leases = leases
        leases[int(attempt_id)] = lease

    def _release_join_preparation_lease(self, attempt_id: int) -> bool:
        leases = getattr(self, "_join_preparation_leases", None)
        lease = leases.pop(int(attempt_id), None) if leases is not None else None
        if lease is None:
            return False
        released = preparation_operation_gate(self).release(lease)
        if released and not bool(getattr(self, "_shutdown_cleanup_done", False)):
            refresh = getattr(self, "_refresh_background_prepare_action_states", None)
            if callable(refresh):
                try:
                    self.GLib.idle_add(refresh)
                except Exception:
                    logger.exception(
                        "Could not refresh preparation controls after Join release"
                    )
        return bool(released)

    def _block_join_preparation_lease(
            self, attempt_id: int, error: UGCHelperReapError) -> bool:
        leases = getattr(self, "_join_preparation_leases", None)
        lease = leases.get(int(attempt_id)) if leases is not None else None
        if lease is None:
            return False
        gate = preparation_operation_gate(self)
        if not gate.mark_reap_failure(lease, error):
            return False
        leases.pop(int(attempt_id), None)
        schedule_recovery = getattr(
            self, "_schedule_preparation_reap_recovery_poll", None,
        )
        if callable(schedule_recovery):
            schedule_recovery()
        return True

    def _cleanup_join_attempt(self, attempt_id: int, reason: str, *, clear_pending: bool = True) -> bool:
        cleaned = self._join_attempts.cleanup(attempt_id, reason)
        if cleaned:
            self._join_popup_item_activity.clear_attempt(attempt_id)
        if cleaned and clear_pending:
            self._clear_join_pending_state(attempt_id)
        if cleaned:
            reducer = getattr(self, "_join_preparation_reducer", None)
            if reducer is not None and reducer.operation_id == int(attempt_id):
                self._join_preparation_reducer = None
            self._join_preparation_cancel_event = threading.Event()
            self._steam_client_stop_waiting_event = threading.Event()
            self._steam_client_safe_cancel_requested = False
            self._steam_ugc_worker_in_progress = False
            self._mod_download_backend_active = ""
            self._refresh_background_prepare_action_states()
        return cleaned

    def _cleanup_active_join_attempt(self, reason: str) -> bool:
        active = self._join_attempts.active
        if active is None:
            return False
        return self._cleanup_join_attempt(active.attempt_id, reason)

    def _show_join_launch_error(self, attempt_id: int, reason: str, error_kind: str = "") -> None:
        message = JOIN_LAUNCH_ERROR_HEADING
        detail = str(reason or "Unknown launch-command error.").strip()
        code, status_text = join_launch_error_text(error_kind)
        error_codes.log_error(code, f"launch {error_kind or 'unknown'} failure: {detail}")
        self._join_log(attempt_id, "launch-command exception", reason=detail)
        try:
            self._show_join_progress_overlay(message)
            self._steam_ugc_render_status(status_text, error=True)
            self._mod_download_backend_active = ""
            self.join_preparation_cancel_button.set_label("Close")
            self.join_preparation_cancel_button.set_sensitive(True)
            self.join_preparation_cancel_button.set_visible(True)
        except Exception:
            self._set_updating(False, message)

    def _show_join_preparation_error(self, attempt_id: int, reason: str) -> None:
        detail = str(reason or "Join preparation failed.").strip()
        logger.error("Join preparation failed: %s", detail)
        self._join_log(attempt_id, "preparation exception", reason=detail)
        try:
            self._show_join_progress_overlay(detail)
            self._steam_ugc_render_status(detail, error=True)
            self.join_preparation_cancel_button.set_label("Close")
            self.join_preparation_cancel_button.set_visible(True)
        except Exception:
            self._set_updating(False, detail)

    def _join_worker_future_done(self, attempt_id: int, future) -> None:
        """Observe only exceptions which escaped the foreground Join worker."""
        try:
            if future.cancelled():
                DZLLWindow._release_join_preparation_lease(self, attempt_id)
                return
            error = future.exception()
        except Exception:
            logger.exception(
                "Join %d worker Future could not be inspected", int(attempt_id),
            )
            DZLLWindow._release_join_preparation_lease(self, attempt_id)
            return
        if error is None:
            DZLLWindow._release_join_preparation_lease(self, attempt_id)
            return

        logger.error(
            "Join %d worker failed with an uncaught exception",
            int(attempt_id),
            exc_info=(type(error), error, error.__traceback__),
        )
        if isinstance(error, UGCHelperReapError):
            error_codes.log_error(error_codes.E0310, f"Join {int(attempt_id)}: {error}")
            message = error_codes.with_code_suffix(
                "Steam preparation could not shut down cleanly. Join was aborted.",
                error_codes.E0310,
            )
            if error.primary_error:
                message = f"{error.primary_error} {message}"
            if error.helper_process_may_be_alive:
                if not DZLLWindow._block_join_preparation_lease(
                    self, attempt_id, error,
                ):
                    logger.error(
                        "Join %d could not register unresolved Steam helper ownership",
                        int(attempt_id),
                    )
            else:
                DZLLWindow._release_join_preparation_lease(self, attempt_id)
        else:
            DZLLWindow._release_join_preparation_lease(self, attempt_id)
            message = unexpected_join_error_text(f"Join {int(attempt_id)} worker", error)
        try:
            self.GLib.idle_add(
                self._handle_join_worker_exception,
                int(attempt_id),
                message,
            )
        except Exception:
            logger.exception(
                "Join %d worker failure could not be queued on the GTK thread",
                int(attempt_id),
            )

    def _handle_join_worker_exception(
            self, attempt_id: int, message: str) -> bool:
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False
        if not self._join_attempt_is_active(attempt_id):
            return False
        try:
            if getattr(self, "_discord", None):
                self._discord.set_menu()
        except Exception:
            pass
        self._show_join_preparation_error(attempt_id, message)
        self._cleanup_join_attempt(attempt_id, "uncaught Join worker exception")
        self._set_updating(False)
        self._on_filter_changed(reason="join")
        ensure_recovery = getattr(
            self, "_ensure_preparation_reap_recovery_poll", None
        )
        if callable(ensure_recovery):
            ensure_recovery()
        return False

    def _enter_join_launch_boundary(self, attempt_id: int) -> bool:
        """Seal the UI and revalidate an attempt immediately before Steam dispatch."""
        active = self._join_attempts.active
        cancel_event = getattr(self, "_join_preparation_cancel_event", None)
        if (
            active is None
            or active.attempt_id != int(attempt_id)
            or isinstance(cancel_event, threading.Event) and cancel_event.is_set()
        ):
            return False

        self._join_attempts.set_phase(attempt_id, "launching")
        try:
            self.join_preparation_cancel_button.set_sensitive(False)
            self.join_preparation_cancel_button.set_tooltip_text(
                "DayZ launch can no longer be cancelled."
            )
        except Exception:
            pass
        self._join_log(attempt_id, "non-cancellable Steam launch boundary entered")

        # Keep this as the last operation before the caller invokes Popen.  It
        # closes the small window for non-GTK cancellation sources as well as
        # rejecting an attempt invalidated during the UI transition above.
        active = self._join_attempts.active
        return bool(
            active is not None
            and active.attempt_id == int(attempt_id)
            and not (
                isinstance(cancel_event, threading.Event)
                and cancel_event.is_set()
            )
        )

    def _launch_direct_steam_url(self, obj: ServerObject, mod_win_paths=None, *, attempt_id: int = 0):
        active = self._join_attempts.active
        captured_skip_launcher = (
            bool(active.skip_dayz_launcher)
            if active is not None and active.attempt_id == int(attempt_id)
            else bool(self.settings.get("skip_dayz_launcher", True))
        )
        result = launch_direct_steam_url(
            self,
            obj,
            mod_win_paths=mod_win_paths,
            skip_dayz_launcher=captured_skip_launcher,
            before_dispatch=(
                lambda: self._enter_join_launch_boundary(attempt_id)
            ) if attempt_id else None,
        )
        if not result.submitted:
            if result.error_kind == "dispatch_guard":
                if attempt_id and self._join_attempt_is_active(attempt_id):
                    try:
                        self._steam_ugc_render_status("Join cancelled.", error=True)
                        self._mod_download_backend_active = ""
                        self.join_preparation_cancel_button.set_label("Close")
                        self.join_preparation_cancel_button.set_sensitive(True)
                        self.join_preparation_cancel_button.set_visible(True)
                    except Exception:
                        pass
                    self._cleanup_join_attempt(
                        attempt_id, "cancelled or stale at Steam launch boundary",
                    )
                return result
            if attempt_id:
                self._show_join_launch_error(attempt_id, result.error, result.error_kind)
                self._cleanup_join_attempt(attempt_id, f"launch {result.error_kind or 'construction'} failure")
            return result
        if attempt_id:
            self._join_log(attempt_id, "sanitized Steam launch command submitted",
                           command=" ".join(result.sanitized_command))
            self._join_log(attempt_id, "Steam handoff submitted", pid=result.pid)
            self._join_attempts.set_phase(attempt_id, "watching")
        self._start_dayz_session_watch(attempt_id=attempt_id)
        return result

    def _start_native_steam_for_join(self) -> tuple[bool, str]:
        from .steam_ugc_backend import STEAM_NOT_FOUND_TEXT, STEAM_START_FAILED_TEXT

        steam_cmd = resolve_native_steam_cmd()
        if not steam_cmd:
            error_codes.log_error(error_codes.E0202, "Start Steam for Join: no native Steam command")
            return False, error_codes.with_code_suffix(STEAM_NOT_FOUND_TEXT, error_codes.E0202)
        try:
            subprocess.Popen(
                [steam_cmd, "-silent"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception as exc:
            error_codes.log_error(error_codes.E0204, "Start Steam for Join", exc=exc)
            return False, error_codes.with_code_suffix(STEAM_START_FAILED_TEXT, error_codes.E0204)
        return True, ""

    def _finish_start_steam_join_consent(
            self, ok: bool, *, expected_loop=None,
            always: bool | None = None) -> bool:
        """Complete the one active Steam-start consent loop at most once."""

        loop = getattr(self, "_start_steam_join_loop", None)
        if loop is None:
            return False
        if expected_loop is not None and loop is not expected_loop:
            return False
        if getattr(self, "_start_steam_join_decision", None) is not None:
            return False

        if always is None:
            try:
                always = bool(self.start_steam_join_check.get_active())
            except Exception:
                always = False
        self._start_steam_join_decision = (bool(ok), bool(always))
        try:
            self.start_steam_join_box.set_visible(False)
            self.start_steam_join_scrim.set_visible(False)
        except Exception:
            pass
        try:
            loop.quit()
        except Exception:
            logger.exception("Could not quit Steam-start consent loop")
        return True

    def _show_start_steam_join_consent_blocking(
            self, *, caller: str = "join") -> tuple[bool, bool]:
        if getattr(self, "_start_steam_join_loop", None) is not None:
            logger.warning("Rejected overlapping Steam-start consent request")
            return False, False
        self._start_steam_join_decision = None
        try:
            loop = GLib.MainLoop()
        except Exception as exc:
            logger.error("Could not create Steam-start consent loop: %s", exc)
            return False, False
        self._start_steam_join_loop = loop
        try:
            try:
                background = str(caller) == "background"
                self.start_steam_join_title.set_text(
                    "Start Steam to download server mods?"
                    if background else "Start Steam to join server?"
                )
                self.start_steam_join_text.set_text(
                    "DZLL needs native Steam to download this server's Workshop mods."
                    if background else
                    "DZLL needs native Steam running before it can prepare mods and join."
                )
                self.start_steam_join_check.set_active(False)
                self.start_steam_join_scrim.set_visible(True)
                self.start_steam_join_box.set_visible(True)
                self.start_steam_join_start_btn.grab_focus()
            except Exception as exc:
                logger.error("Could not present Steam-start consent: %s", exc)
                self._finish_start_steam_join_consent(
                    False, expected_loop=loop, always=False,
                )
                return False, False

            try:
                loop.run()
            except Exception as exc:
                logger.error("Steam-start consent loop failed: %s", exc)
                return False, False

            decided = self._start_steam_join_decision
            if not isinstance(decided, tuple):
                return False, False
            return bool(decided[0]), bool(decided[1])
        finally:
            if getattr(self, "_start_steam_join_loop", None) is loop:
                self._start_steam_join_loop = None

    def _sync_start_steam_on_join_setting_widget(self) -> None:
        try:
            widget = getattr(self, "_settings_widgets", {}).get("start_steam_on_join")
            if isinstance(widget, (Gtk.Switch, Gtk.ToggleButton)):
                old_guard = bool(getattr(self, "_settings_update_guard", False))
                try:
                    self._settings_update_guard = True
                    widget.set_active(bool(self.settings.get("start_steam_on_join", False)))
                finally:
                    self._settings_update_guard = old_guard
        except Exception:
            pass

    def _ensure_join_steam_start_consent(
            self, attempt_id: int = 0, *, caller: str = "join",
            progress_cb=None) -> BackgroundConsentResult:
        self._join_steam_start_allowed = False
        self._steam_start_consent_result = BackgroundConsentResult(
            BackgroundConsentStatus.ERROR,
            error="Steam start permission did not complete.",
        )

        def finish(result: BackgroundConsentResult) -> BackgroundConsentResult:
            self._steam_start_consent_result = result
            return result

        def progress(message: str) -> None:
            if callable(progress_cb):
                progress_cb(str(message))

        def submit_native_start() -> tuple[bool, str]:
            try:
                return self._start_native_steam_for_join()
            except Exception as exc:
                from .steam_ugc_backend import STEAM_START_FAILED_TEXT

                error_codes.log_error(error_codes.E0204, "Start Steam for Join", exc=exc)
                return False, error_codes.with_code_suffix(STEAM_START_FAILED_TEXT, error_codes.E0204)

        try:
            if is_native_steam_client_running():
                if attempt_id:
                    self._join_log(attempt_id, "Steam-running detection", running=True)
                return finish(BackgroundConsentResult(
                    BackgroundConsentStatus.ALLOWED,
                    steam_was_running=True,
                    backend_may_launch=False,
                ))
            if attempt_id:
                self._join_log(attempt_id, "Steam-running detection", running=False)
        except Exception as exc:
            if attempt_id:
                self._join_log(attempt_id, "Steam-running detection", running=False, error=str(exc))

        if bool(self.settings.get("start_steam_on_join", False)):
            self._join_steam_start_allowed = True
            progress("Starting Steam…")
            ok, error = submit_native_start()
            if not ok:
                self._join_steam_start_allowed = False
                logger.error("Could not start Steam for Join: %s", error)
                self._set_updating(False, "Steam could not be started.")
                return finish(BackgroundConsentResult(
                    BackgroundConsentStatus.ERROR,
                    error=error or "Steam could not be started.",
                ))
            if attempt_id:
                self._join_log(attempt_id, "native Steam start submitted")
            progress("Waiting for Steam…")
            return finish(BackgroundConsentResult(
                BackgroundConsentStatus.ALLOWED,
                steam_start_submitted=True,
                backend_may_launch=False,
            ))

        start_now, always = self._show_start_steam_join_consent_blocking(caller=caller)
        if not start_now:
            cancelled_text = (
                "Server mod download cancelled."
                if str(caller) == "background" else "Join cancelled."
            )
            logger.debug("%s", cancelled_text)
            self._set_updating(False, cancelled_text)
            return finish(BackgroundConsentResult(
                BackgroundConsentStatus.DECLINED,
                error=cancelled_text,
            ))

        self._join_steam_start_allowed = True
        if always:
            self.settings["start_steam_on_join"] = True
            try:
                save_settings(self.settings)
            except Exception:
                pass
            self._sync_start_steam_on_join_setting_widget()

        progress("Starting Steam…")
        ok, error = submit_native_start()
        if not ok:
            self._join_steam_start_allowed = False
            logger.error("Could not start Steam for Join: %s", error)
            self._set_updating(False, "Steam could not be started.")
            return finish(BackgroundConsentResult(
                BackgroundConsentStatus.ERROR,
                error=error or "Steam could not be started.",
            ))
        if attempt_id:
            self._join_log(attempt_id, "native Steam start submitted")
        progress("Waiting for Steam…")
        return finish(BackgroundConsentResult(
            BackgroundConsentStatus.ALLOWED,
            steam_start_submitted=True,
            backend_may_launch=False,
        ))

    # ----------------------------
    # Watch Steam Game State
    # ----------------------------
    def _dayz_process_snapshot(self) -> DayZProcessSnapshot:
        try:
            return scan_dayz_processes()
        except Exception:
            return DayZProcessSnapshot()

    def _dayz_game_running(self) -> bool:
        return bool(self._dayz_process_snapshot().dayz_running)

    def _dayz_launcher_running(self) -> bool:
        return bool(self._dayz_process_snapshot().launcher_running)

    def _join_watcher_ui_call(self, callback, *args):
        """Run a watcher UI transition on GTK and wait briefly for ordering."""
        completed = threading.Event()
        result = {"value": False}

        def apply():
            try:
                result["value"] = bool(callback(*args))
            finally:
                completed.set()
            return False

        try:
            GLib.idle_add(apply)
            completed.wait(timeout=2.0)
        except Exception:
            completed.set()
        return bool(result["value"])

    def _start_dayz_session_watch(self, *, attempt_id: int = 0) -> None:
        try:
            with self._discord_watch_lock:
                if self._discord_watch_active:
                    return
        except Exception:
            pass
        try:
            if attempt_id:
                self._join_log(attempt_id, "DayZ watcher started")
                active = self._join_attempts.active
                skip_launcher = bool(active.skip_dayz_launcher) if active is not None else True
                self._join_log(
                    attempt_id,
                    "watcher mode",
                    mode="DayZ only" if skip_launcher else "DayZ Launcher or DayZ",
                )
            threading.Thread(target=self._watch_dayz_session_until_exit, args=(attempt_id,), daemon=True).start()
        except Exception:
            if attempt_id:
                logger.exception("Could not start the DayZ launch process watcher")
                error_codes.log_error(error_codes.E0503, "watcher thread did not start")
                self._join_popup_watcher_failure(attempt_id, WATCHER_START_FAILED_TEXT)

    def _watch_dayz_session_until_exit(self, attempt_id: int = 0) -> None:
        """
        Watch for actual DayZ game process (launcher may remain open).
        When the game starts, activate Companion and update Discord if available.
        When the game exits, reset Discord back to menus.

        Edge case handled:
        - if the DayZ Launcher appears
        - but the actual game never starts
        - and the launcher is then closed
        -> reset Discord back to menus
        """

        # Prevent multiple watcher threads
        try:
            if attempt_id and not self._join_attempt_is_active(attempt_id):
                return
            if attempt_id:
                try:
                    self._join_log(attempt_id, "watcher Steam process observation",
                                   running=bool(is_native_steam_running()))
                except Exception as exc:
                    self._join_log(attempt_id, "watcher Steam process observation", error=str(exc))

            with self._discord_watch_lock:
                if self._discord_watch_active:
                    return
                self._discord_watch_active = True
                self._discord_watch_generation = int(
                    getattr(self, "_discord_watch_generation", 0) or 0
                ) + 1
                watch_generation = self._discord_watch_generation
        except Exception:
            # If locking fails for any reason, fail-open (still try to run)
            watch_generation = None

        def queue_discord_watcher_callback(callback):
            try:
                with self._discord_watch_lock:
                    scheduled_owner = getattr(
                        self, "_discord_committed_watch_generation", None,
                    )
            except Exception:
                scheduled_owner = None

            def apply():
                shutdown_event = getattr(self, "_dayz_watch_shutdown_event", None)
                if (
                    bool(getattr(self, "_shutdown_cleanup_done", False))
                    or isinstance(shutdown_event, threading.Event)
                    and shutdown_event.is_set()
                ):
                    return False
                try:
                    with self._discord_watch_lock:
                        current_owner = getattr(
                            self, "_discord_committed_watch_generation", None,
                        )
                        if scheduled_owner is None:
                            if current_owner is not None:
                                return False
                        elif (
                            current_owner != scheduled_owner
                            or watch_generation != scheduled_owner
                        ):
                            return False
                    callback()
                except Exception:
                    pass
                return False
            return apply

        try:
            active = self._join_attempts.active
            skip_launcher = bool(active.skip_dayz_launcher) if active is not None else True
            saw_launcher = False
            saw_game = False
            launcher_ui_notified = False
            launcher_to_game_deadline = None

            # Wait up to 120s for the expected success process.  With the launcher
            # enabled, a detected launcher is success for popup ownership, while
            # this same watcher remains alive to consume metadata if DayZ follows.
            t0 = time.monotonic()
            while True:
                if attempt_id and not self._join_attempt_is_active(attempt_id):
                    return
                process_snapshot = self._dayz_process_snapshot()
                launcher_running = bool(process_snapshot.launcher_running)
                if launcher_running:
                    if not saw_launcher and attempt_id:
                        self._join_log(attempt_id, "first relevant process observation", process="DayZ Launcher")
                        self._join_log(attempt_id, "DayZ Launcher detected")
                    if not saw_launcher and not skip_launcher:
                        launcher_to_game_deadline = time.monotonic() + 1800.0
                    saw_launcher = True
                    if not skip_launcher and attempt_id and not launcher_ui_notified:
                        launcher_ui_notified = True
                        self._join_watcher_ui_call(
                            self._join_popup_process_detected, attempt_id, "DayZ Launcher"
                        )

                if (
                    launcher_running
                    and launcher_to_game_deadline is not None
                    and time.monotonic() >= launcher_to_game_deadline
                ):
                    if attempt_id and self._join_attempt_is_active(attempt_id):
                        self._join_log(
                            attempt_id,
                            "watcher launcher-to-game timeout",
                            timeout_seconds=1800,
                        )
                        self._join_watcher_ui_call(
                            self._join_popup_watcher_failure,
                            attempt_id,
                            (
                                "DayZ did not start after waiting 30 minutes for "
                                "DayZ Launcher. DZLL stopped waiting; you can try "
                                "joining again."
                            ),
                        )
                    return

                if process_snapshot.dayz_running:
                    saw_game = True
                    if attempt_id:
                        self._join_log(attempt_id, "DayZ detected")
                        self._join_watcher_ui_call(
                            self._join_popup_process_detected, attempt_id, "DayZ"
                        )
                    break

                # Launcher was opened, game never started, and launcher is now gone
                if saw_launcher and not skip_launcher and not launcher_running:
                    try:
                        if getattr(self, "_discord", None):
                            GLib.idle_add(
                                queue_discord_watcher_callback(self._discord.set_menu)
                            )
                    except Exception:
                        pass
                    if attempt_id:
                        logger.warning(
                            "DayZ watcher stopped after the launcher exited before DayZ started"
                        )
                        self._join_log(attempt_id, "watcher terminal condition", reason="launcher exited before DayZ")
                        self._cleanup_join_attempt(attempt_id, "launcher exited before DayZ")
                    return

                elapsed = time.monotonic() - t0
                if elapsed >= 120.0 and not (saw_launcher and not skip_launcher):
                    try:
                        if getattr(self, "_discord", None):
                            GLib.idle_add(
                                queue_discord_watcher_callback(self._discord.set_menu)
                            )
                    except Exception:
                        pass
                    if attempt_id:
                        self._join_log(attempt_id, "watcher timeout", timeout_seconds=120)
                        error_codes.log_error(
                            error_codes.E0504, "no DayZ process within 120 s of launch"
                        )
                        self._join_watcher_ui_call(
                            self._join_popup_watcher_failure,
                            attempt_id,
                            WATCHER_TIMEOUT_TEXT,
                        )
                    return

                time.sleep(1.0)

            if attempt_id and not self._join_attempt_is_active(attempt_id):
                return

            # GAME STARTED -> now count it as "played"
            try:
                obj = getattr(self, "_pending_last_played_obj", None)
                if obj is not None and int(getattr(self, "_pending_join_attempt_id", 0) or 0) == int(attempt_id):
                    ts = int(time.time())
                    self._pending_last_played_obj = None

                    def _mark_last_played(played_obj=obj, played_ts=ts):
                        try:
                            k = fav_key(played_obj.ip, played_obj.gport)
                            self.last_played[k] = played_ts
                            current_obj = getattr(self, "_obj_by_key", {}).get(k) or played_obj
                            was_played = bool((current_obj.played or "").strip())
                            now_ts = int(time.time())
                            current_obj.played = human_last_played(played_ts, now_ts=now_ts)
                            self._update_row_sort_played_days(current_obj, now_ts)
                            try:
                                save_last_played(self.last_played)
                            except Exception:
                                pass
                            played_only = bool((getattr(self, "_filter_state", None) or {}).get("played_only", False))
                            if getattr(self, "sort_key", None) == "played" or (
                                played_only and not was_played and bool(current_obj.played)
                            ):
                                self._rebuild_column_view_store(reorder_reason="last-played-rejoin")
                        except Exception:
                            pass
                        return False

                    GLib.idle_add(_mark_last_played)
            except Exception:
                pass

            # GAME STARTED -> save a Direct Connect server (after last played).
            try:
                pending_dc = getattr(self, "_pending_direct_connect", None)
                if pending_dc is not None and int(pending_dc[0]) == int(attempt_id):
                    self._pending_direct_connect = None
                    GLib.idle_add(self._commit_direct_connect_join, pending_dc[1], pending_dc[2])
            except Exception:
                logger.exception("Could not schedule the Direct Connect save")

            # GAME STARTED -> mark this join's required mods as used.
            try:
                matching_attempt = int(getattr(self, "_pending_join_attempt_id", 0) or 0) == int(attempt_id)
                mod_ids = list(getattr(self, "_pending_join_mod_ids", []) or []) if matching_attempt else []
                names_by_id = dict(getattr(self, "_pending_join_mod_names_by_id", {}) or {}) if matching_attempt else {}
                if mod_ids:
                    try:
                        mark_mods_used(mod_ids, names_by_id=names_by_id)
                    except Exception as exc:
                        logger.warning("Failed to mark joined mods used: %s", exc)
                if matching_attempt:
                    self._pending_join_mod_ids = []
                    self._pending_join_mod_names_by_id = {}
            except Exception:
                pass

            # GAME STARTED -> activate Companion for the pending join target
            try:
                obj = getattr(self, "_pending_server_companion_obj", None)
                if obj is not None and int(getattr(self, "_pending_join_attempt_id", 0) or 0) == int(attempt_id):
                    self._pending_server_companion_obj = None
                    GLib.idle_add(self.set_server_companion_server, obj)
            except Exception:
                if int(getattr(self, "_pending_join_attempt_id", 0) or 0) == int(attempt_id):
                    self._pending_server_companion_obj = None

            if attempt_id:
                self._join_log(attempt_id, "pending Join state consumed")
                self._pending_join_attempt_id = 0
                self._cleanup_join_attempt(attempt_id, "DayZ detected", clear_pending=False)
                # Queued after the last-played, Direct Connect and Companion
                # callbacks above, so they run before DZLL closes.
                try:
                    if bool((getattr(self, "settings", None) or {}).get("close_dzll_on_launch", False)):
                        self._join_log(attempt_id, "close DZLL on launch scheduled")
                        GLib.idle_add(self._close_dzll_after_dayz_launch, attempt_id, 0)
                except Exception:
                    logger.exception("Could not schedule Close DZLL on Launch")

            # Starting a watcher creates only provisional authority.  A watcher
            # becomes the Discord owner only after it has actually detected DayZ.
            try:
                with self._discord_watch_lock:
                    self._discord_committed_watch_generation = watch_generation
            except Exception:
                pass

            # Phase 1 owns launch/detection only.  Phase 2 continues monitoring
            # this game's process, but must not block a later Join watcher.
            try:
                with self._discord_watch_lock:
                    if (
                        watch_generation is None
                        or int(getattr(self, "_discord_watch_generation", 0) or 0)
                        == int(watch_generation)
                    ):
                        self._discord_watch_active = False
            except Exception:
                pass

            # GAME STARTED -> set Discord "playing" state according to user setting
            try:
                if getattr(self, "_discord", None):
                    detail = str(self.settings.get("discord_detail_level", "menus") or "menus").strip().lower()

                    if detail == "menus":
                        GLib.idle_add(
                            queue_discord_watcher_callback(self._discord.set_menu)
                        )

                    elif detail == "ingame":
                        def _set_ingame():
                            try:
                                self._discord._mode = "ingame"
                                self._discord.update()
                            except Exception:
                                pass
                            return False

                        GLib.idle_add(queue_discord_watcher_callback(_set_ingame))

                    else:
                        # detail == "server" (privacy handled inside discord_rpc.py)
                        def _set_server_from_info():
                            try:
                                info = self._discord_last_join or {}
                                self._discord.set_server(
                                    server_name=str(info.get("server_name") or ""),
                                    server_map=str(info.get("server_map") or ""),
                                    players="",
                                    ip_port=str(info.get("ip_port") or ""),
                                )
                            except Exception:
                                pass
                            return False

                        GLib.idle_add(
                            queue_discord_watcher_callback(_set_server_from_info)
                        )
            except Exception:
                pass

            # Wait until the actual game exits
            while self._dayz_process_snapshot().dayz_running:
                shutdown_event = getattr(self, "_dayz_watch_shutdown_event", None)
                if isinstance(shutdown_event, threading.Event):
                    if shutdown_event.wait(5.0):
                        return
                else:
                    time.sleep(5.0)

            # GAME EXITED -> reset presence
            try:
                shutdown_event = getattr(self, "_dayz_watch_shutdown_event", None)
                if (
                    bool(getattr(self, "_shutdown_cleanup_done", False))
                    or isinstance(shutdown_event, threading.Event)
                    and shutdown_event.is_set()
                ):
                    return

                with self._discord_watch_lock:
                    if (
                        watch_generation is None
                        or getattr(
                            self, "_discord_committed_watch_generation", None,
                        ) != watch_generation
                    ):
                        return
                    scheduled_owner = watch_generation

                def reset_discord_if_current(
                        generation=scheduled_owner,
                        shutdown_event=shutdown_event):
                    if bool(getattr(self, "_shutdown_cleanup_done", False)):
                        return False
                    if (
                        isinstance(shutdown_event, threading.Event)
                        and shutdown_event.is_set()
                    ):
                        return False
                    try:
                        with self._discord_watch_lock:
                            if getattr(
                                self, "_discord_committed_watch_generation", None,
                            ) != generation:
                                return False
                            self._discord_committed_watch_generation = None
                    except Exception:
                        return False
                    try:
                        discord = getattr(self, "_discord", None)
                        if discord:
                            discord.set_menu()
                    except Exception:
                        pass
                    return False

                GLib.idle_add(reset_discord_if_current)
            except Exception:
                pass

        finally:
            # Always release the watcher flag
            try:
                with self._discord_watch_lock:
                    if (
                        watch_generation is None
                        or int(getattr(self, "_discord_watch_generation", 0) or 0)
                        == int(watch_generation)
                    ):
                        self._discord_watch_active = False
            except Exception:
                pass

    # ----------------------------
    # Join server
    # ----------------------------
    def _background_prepare_download_available(self, obj=None) -> bool:
        queue = self._background_prepare_queue
        if (
            not queue.accepting
            or getattr(self._join_attempts, "active", None) is not None
            or preparation_operation_gate(self).blocked_reap_failure
        ):
            return False
        if not isinstance(obj, ServerObject):
            return True
        record = queue.record_for(fav_key(obj.ip, obj.gport))
        return record.state not in {
            BackgroundServerState.QUEUED,
            BackgroundServerState.PREPARING,
        }

    def _background_prepare_join_available(self, _obj=None) -> bool:
        return not shared_join_preparation_busy(self)

    def _background_prepare_download_presentation(self, obj=None) -> dict:
        if not isinstance(obj, ServerObject):
            return {}
        state = self._background_prepare_queue.record_for(
            fav_key(obj.ip, obj.gport)
        ).state
        return {
            BackgroundServerState.QUEUED: {
                "icon_name": "appointment-soon-symbolic",
                "tooltip": "Required mods queued for background preparation",
            },
            BackgroundServerState.PREPARING: {
                "icon_name": "emblem-synchronizing-symbolic",
                "tooltip": "Preparing required mods",
            },
            BackgroundServerState.READY: {
                "icon_name": "emblem-ok-symbolic",
                "tooltip": "Required mods are ready; click to revalidate",
            },
            BackgroundServerState.FAILED: {
                "icon_name": "dialog-error-symbolic",
                "tooltip": "Background preparation failed; click to retry",
            },
            BackgroundServerState.CANCELLED: {
                "icon_name": "process-stop-symbolic",
                "tooltip": "Background preparation was cancelled; click to retry",
            },
        }.get(state, {})

    def _background_prepare_join_presentation(self, _obj=None) -> dict:
        if shared_join_preparation_state(self) == "blocked_reap_failure":
            return {
                "icon_name": "dialog-error-symbolic",
                "tooltip": error_codes.with_code_suffix(
                    "Join unavailable because Steam preparation did not shut "
                    "down cleanly",
                    error_codes.E0310,
                ),
                "css_class": "dzll-join-blocked",
            }
        if not self._background_prepare_queue.busy:
            return {}
        return {
            "icon_name": "action-unavailable-symbolic",
            "tooltip": "Join unavailable while background\nmod preparation is running",
            "css_class": "dzll-join-blocked",
        }

    def _refresh_background_prepare_action_states(self) -> None:
        view = getattr(self, "list_view", None)
        for name in ("refresh_download_mods_states", "refresh_join_states"):
            refresh = getattr(view, name, None)
            if callable(refresh):
                refresh()
        refresh_companion = getattr(
            self, "_refresh_server_companion_join_sensitivity", None,
        )
        if callable(refresh_companion):
            refresh_companion()
        manager = getattr(
            getattr(self, "_settings_ui", None), "_mods_mgr_overlay", None,
        )
        refresh_manager = getattr(manager, "_update_batch_action_buttons", None)
        if callable(refresh_manager):
            refresh_manager()

    def _background_prepare_is_current(self, generation: int) -> bool:
        return bool(
            not getattr(self, "_shutdown_cleanup_done", False)
            and int(generation) == int(self._background_prepare_ui_generation)
        )

    def _background_prepare_request_is_current(
            self, request: BackgroundPreparationRequest, generation: int) -> bool:
        return bool(
            self._background_prepare_is_current(generation)
            and self._background_prepare_queue.is_current(request)
        )

    def _background_prepare_resolve_frozen(self, obj: ServerObject):
        mods = self._resolve_join_mods(obj)
        snapshot = BackgroundServerPreparationSnapshot.from_server(obj, mods)
        resolved = self._resolve_join_runtime(mods)
        runtime = BackgroundPreparationRuntime(
            workshop_dir=str(resolved["workshop_dir"] or ""),
            mod_management_enabled=bool(resolved["mod_management_enabled"]),
            auto_install_missing=bool(resolved["auto_install_missing"]),
        )
        return snapshot, runtime

    @staticmethod
    def _background_prepare_log_request(
            request: BackgroundPreparationRequest, stage: str, **fields) -> None:
        details = " ".join(
            f"{key}={value!r}" for key, value in fields.items()
        )
        logger.debug(
            "Background preparation request=%s batch=%s epoch=%s identity=%s "
            "server=%r stage=%s%s",
            request.request_id, request.batch_id, request.epoch, request.identity,
            request.display_name, stage, f" {details}" if details else "",
        )

    def _background_prepare_for_obj(self, obj: ServerObject) -> None:
        """Download a row's mods in the background. A saved custom server is
        checked again first, so its current mod list is used."""
        if not self._background_prepare_download_available(obj):
            return
        record = self._custom_record_for_obj(obj)
        if record is not None:
            self._recheck_custom_then_prepare(record, obj)
            return
        self._background_prepare_enqueue(obj)

    def _recheck_custom_then_prepare(self, record: CustomServer, obj: ServerObject) -> None:
        inflight = getattr(self, "_custom_prepare_rechecks", None)
        if inflight is None:
            inflight = self._custom_prepare_rechecks = set()
        key = record.key
        if key in inflight:
            return
        inflight.add(key)
        self._show_browser_toast("Checking the server before downloading its mods…", timeout_ms=2500)

        def finish(result):
            inflight.discard(key)
            if not bool(getattr(self, "_shutdown_cleanup_done", False)):
                self._finish_custom_prepare_recheck(key, obj, result)
            return False

        def run():
            try:
                result = dc.recheck_saved_server(record.ip, record.gport, record.qport, record.qport_source)
            except Exception:
                logger.exception("Custom server re-check before background prepare failed")
                result = None
            GLib.idle_add(finish, result)

        self._executor.submit(run)

    def _finish_custom_prepare_recheck(self, key: str, obj: ServerObject, result) -> None:
        """GTK: prepare with the freshly checked mods, the saved mods after a
        one-off mod-list glitch, or not at all when the check failed."""
        store = getattr(self, "custom_servers", None)
        record = store.get(key) if store is not None else None
        if record is None:
            return  # forgotten while it was being checked
        current = self._obj_by_key.get(key)
        injected = key in getattr(self, "_custom_server_injected_keys", frozenset())
        target = current if current is not None and injected else obj
        probe, source = result if isinstance(result, tuple) else (None, record.qport_source)
        name = str(getattr(target, "name", "") or record.name or key)
        if probe is not None and (probe.ok or joinable_with_warning(probe)):
            try:
                updated = CustomServer.create(
                    ip=record.ip, gport=record.gport, qport=probe.qport, qport_source=source,
                    name=probe.name or record.name, map=probe.map or record.map,
                    mods=probe.verdict.mods, added_at=record.added_at,
                    last_verified_at=int(time.time()),
                )
            except ValueError as exc:
                logger.warning("Custom server %s re-check rejected: %s", key, exc)
                self._show_browser_toast(f"Could not check {name}. Mods were not downloaded.", timeout_ms=3500)
                return
            changed = (updated.qport, updated.qport_source, updated.name, updated.map, updated.mods) != (
                record.qport, record.qport_source, record.name, record.map, record.mods)
            if changed and store.writable:
                store.upsert(updated)
                try:
                    save_custom_servers(store)
                except (CustomServerStoreReadOnly, OSError) as exc:
                    store.upsert(record)
                    logger.warning("Custom server %s not updated: %s", key, exc)
            if injected and current is not None:
                self._apply_custom_record_to_row(current, updated)
            self._background_prepare_enqueue(target)
            return
        if probe is not None and probe.status == dc.PROBE_MODS_UNAVAILABLE:
            # A missing chunk is a one-off glitch; the saved list was complete.
            logger.info("Background prepare re-check: mod list unavailable (%s); using the saved list",
                        probe.detail or "no detail")
            self._background_prepare_enqueue(target)
            return
        if probe is None or probe.status == dc.PROBE_NO_ANSWER:
            reason = "it did not answer"
        elif probe.status == dc.PROBE_WRONG_SERVER:
            reason = "its address now belongs to a different server"
        else:
            reason = "its mod list could not be used"
        self._show_browser_toast(f"Could not check {name}: {reason}. Mods were not downloaded.",
                                 timeout_ms=3500)

    def _background_prepare_enqueue(self, obj: ServerObject) -> None:
        if not self._background_prepare_download_available(obj):
            return
        try:
            snapshot, runtime = self._background_prepare_resolve_frozen(obj)
        except Exception as exc:
            print(f"[BACKGROUND PREPARE] Could not build server snapshot: {exc}")
            traceback.print_exc()
            return

        transition = self._background_prepare_queue.enqueue(snapshot, runtime)
        if not transition.accepted:
            return
        self._background_prepare_apply_queue_snapshot(transition.snapshot)
        if transition.dispatch is not None:
            self._background_prepare_start_frozen_request(transition.dispatch)

    def _background_prepare_apply_queue_snapshot(
            self, snapshot: BackgroundQueueSnapshot | None = None) -> None:
        current = self._background_prepare_queue.snapshot()
        if snapshot is not None and snapshot.epoch != current.epoch:
            snapshot = current
        else:
            snapshot = current
        self._background_prepare_active = snapshot.busy
        if snapshot.blocked_reap_failure:
            DZLLWindow._background_prepare_render_reap_blocked(self, snapshot)
        elif snapshot.cancelling:
            self._background_prepare_status_ui.present_cancelling()
        elif snapshot.active is not None:
            pending_count = len(snapshot.pending)
            self._background_prepare_status_ui.set_active_presentation(
                True,
                server_name=snapshot.active.display_name,
                queued_count=pending_count,
            )
            self.background_prepare_retry_btn.set_visible(False)
            self.background_prepare_failed_label.set_visible(False)
            self.background_prepare_action_btn.set_label("Cancel")
            self.background_prepare_status.set_visible(True)
        elif snapshot.completed_batch is not None:
            self._background_prepare_render_batch_summary(snapshot.completed_batch)
        elif not snapshot.busy:
            self._background_prepare_status_ui.set_active_presentation(False)
            self.background_prepare_status.set_visible(False)
        self._refresh_background_prepare_action_states()

    def _background_prepare_render_reap_blocked(
            self, snapshot: BackgroundQueueSnapshot) -> None:
        self._background_prepare_active = False
        self._background_prepare_status_ui.set_status_container(True)
        self.background_prepare_server_label.set_text(
            "Steam preparation is temporarily blocked"
        )
        self.background_prepare_detail_label.set_text(
            error_codes.with_code_suffix(
                "DZLL could not confirm that its Steam helper exited. "
                "No new Steam preparation will start until safe shutdown is confirmed.",
                error_codes.E0310,
            )
        )
        pending_count = len(snapshot.pending)
        self.background_prepare_queue_label.set_text(
            f"Queued Servers: {pending_count}" if pending_count else ""
        )
        self.background_prepare_queue_label.set_visible(bool(pending_count))
        self.background_prepare_queue_divider.set_visible(bool(pending_count))
        self.background_prepare_count_label.set_text("")
        self.background_prepare_count_label.set_visible(False)
        self._background_prepare_status_ui.set_progress_presentation(False)
        self.background_prepare_failed_label.set_text(
            "Steam helper shutdown was not confirmed"
        )
        self.background_prepare_failed_label.set_tooltip_text(
            snapshot.blocked_error or None
        )
        self.background_prepare_failed_label.set_visible(True)
        self.background_prepare_retry_btn.set_visible(False)
        self.background_prepare_action_btn.set_label(
            "Cancel Queue" if pending_count else "Close"
        )
        self._background_prepare_status_ui.set_action_presentation(True)
        self.background_prepare_right_status_label.set_text("Blocked")
        self.background_prepare_right_status_label.set_visible(True)
        self.background_prepare_status.set_visible(True)

    def _background_prepare_start_frozen_request(
            self, request: BackgroundPreparationRequest,
            previous: BackgroundBatchEntry | None = None) -> bool:
        queue = self._background_prepare_queue
        if not queue.is_current(request):
            return False
        try:
            self._background_prepare_ui_generation += 1
            generation = self._background_prepare_ui_generation
            self._background_prepare_active = True
            self._background_prepare_cancel_requested = False
            self._background_prepare_terminal_handled = False
            self._background_prepare_snapshot = request.snapshot
            controller = SingleServerBackgroundPreparation(self)
            self._background_prepare_controller = controller
            if not queue.attach_controller(request, controller):
                return False

            presenter = BrowserPreparationPresenter(
                generation=generation,
                schedule=lambda callback: GLib.idle_add(callback),
                is_current=lambda token: self._background_prepare_request_is_current(
                    request, token,
                ),
                reducer_factory=lambda operation_id: PreparationPresentationReducer(
                    operation_id=operation_id,
                    is_current=lambda _operation_id: (
                        self._background_prepare_request_is_current(request, generation)
                    ),
                ),
                render_snapshot=lambda progress: self._background_prepare_render_request_snapshot(
                    request, generation, progress,
                ),
                render_cancelling=lambda operation_id: self._background_prepare_render_cancelling(
                    generation, operation_id,
                ),
                render_terminal=lambda outcome: self._background_prepare_observe_terminal(
                    request, generation, outcome,
                ),
            )
            self._background_prepare_presenter = presenter

            if previous is not None and previous.state is BackgroundServerState.FAILED:
                self.background_prepare_detail_label.set_text(
                    f"{previous.display_name} failed: "
                    f"{previous.error or previous.outcome.reason}"
                )
            else:
                self.background_prepare_detail_label.set_text("Preparing…")
            self.background_prepare_count_label.set_text("")
            self.background_prepare_count_label.set_visible(False)
            self._background_prepare_status_ui.set_progress_presentation(False)
            self._background_prepare_apply_queue_snapshot(queue.snapshot())
            self._background_prepare_log_request(request, "worker-submit")

            def worker():
                started = time.monotonic()
                self._background_prepare_log_request(request, "worker-enter")
                try:
                    outcome = prepare_server_mods_without_joining(
                        self,
                        request.snapshot,
                        request.runtime,
                        presenter,
                        ensure_steam_consent=lambda: self._background_prepare_steam_consent_blocking(
                            generation, controller.cancel_event,
                        ),
                        controller=controller,
                    )
                except UGCHelperReapError as exc:
                    outcome = PreparationOutcome(
                        PreparationStatus.FAILED,
                        reason="ugc_helper_failure_to_reap",
                        error=error_codes.with_code_suffix(
                            "DZLL could not confirm that its Steam helper exited. "
                            "Preparation remains blocked to prevent overlapping Steam work.",
                            error_codes.E0310,
                        ),
                        backend="steam_client",
                    )
                    error_codes.log_error(error_codes.E0310, f"background preparation: {exc}")
                    presenter.on_terminal(outcome)
                    if exc.helper_process_may_be_alive:
                        transition = queue.finish_blocked_reap_failure(
                            request, outcome,
                        )
                    else:
                        transition = queue.finish(request, outcome)
                    self._background_prepare_log_request(
                        request,
                        (
                            "helper-reap-failed-blocked"
                            if exc.helper_process_may_be_alive
                            else "helper-reader-cleanup-failed-process-dead"
                        ),
                        elapsed=f"{time.monotonic() - started:.3f}s",
                        error=str(exc),
                    )
                    GLib.idle_add(
                        self._background_prepare_worker_returned,
                        request,
                        outcome,
                        transition,
                    )
                    return outcome
                except Exception as exc:
                    print(
                        "[BACKGROUND PREPARE] Worker exception "
                        f"request={request.request_id} identity={request.identity}: {exc}",
                        file=sys.stderr,
                    )
                    traceback.print_exc()
                    outcome = PreparationOutcome(
                        PreparationStatus.FAILED,
                        reason="background_prepare_exception",
                        error=(
                            f"Background preparation failed for "
                            f"{request.display_name or request.identity}: {exc}"
                        ),
                        backend="steam_client",
                    )
                elapsed = time.monotonic() - started
                transition = queue.finish(request, outcome)
                self._background_prepare_log_request(
                    request,
                    "worker-return",
                    elapsed=f"{elapsed:.3f}s",
                    outcome=outcome.status.value,
                    reason=outcome.reason,
                    advance=(
                        transition.dispatch.identity
                        if transition.dispatch is not None else "batch-finished"
                    ),
                )
                GLib.idle_add(
                    self._background_prepare_worker_returned,
                    request,
                    outcome,
                    transition,
                )
                return outcome

            try:
                self._hi_executor.submit(worker)
            except Exception as exc:
                print(
                    "[BACKGROUND PREPARE] Worker submission failed "
                    f"request={request.request_id} identity={request.identity}: {exc}",
                    file=sys.stderr,
                )
                traceback.print_exc()
                transition = queue.submission_failed(request, exc)
                self._background_prepare_worker_returned(
                    request,
                    transition.completed.outcome if transition.completed else PreparationOutcome(
                        PreparationStatus.FAILED,
                        reason="worker_submission_failed",
                        error=str(exc),
                    ),
                    transition,
                )
        except Exception as exc:
            print(
                "[BACKGROUND PREPARE] Request setup failed "
                f"request={request.request_id} identity={request.identity}: {exc}",
                file=sys.stderr,
            )
            traceback.print_exc()
            transition = queue.submission_failed(request, exc)
            self._background_prepare_worker_returned(
                request,
                transition.completed.outcome if transition.completed else PreparationOutcome(
                    PreparationStatus.FAILED,
                    reason="request_setup_failed",
                    error=str(exc),
                ),
                transition,
            )
        return False

    def _background_prepare_render_request_snapshot(
            self, request: BackgroundPreparationRequest, generation: int,
            snapshot) -> None:
        if not self._background_prepare_request_is_current(request, generation):
            return
        self._background_prepare_queue.update_progress(request, snapshot)
        self._background_prepare_render_snapshot(generation, snapshot)

    def _background_prepare_observe_terminal(
            self, request: BackgroundPreparationRequest, generation: int,
            outcome: PreparationOutcome) -> None:
        if not self._background_prepare_request_is_current(request, generation):
            return
        if self._background_prepare_queue.observe_terminal(request, outcome):
            self._background_prepare_log_request(
                request,
                "terminal-observed",
                outcome=outcome.status.value,
                reason=outcome.reason,
            )

    def _background_prepare_worker_returned(
            self, request: BackgroundPreparationRequest,
            _outcome: PreparationOutcome,
            transition: BackgroundQueueTransition) -> bool:
        if not transition.accepted or getattr(self, "_shutdown_cleanup_done", False):
            return False
        self._background_prepare_controller = None
        self._background_prepare_apply_queue_snapshot(transition.snapshot)
        if transition.snapshot.blocked_reap_failure:
            self._ensure_preparation_reap_recovery_poll()
        if transition.dispatch is not None:
            self._background_prepare_start_frozen_request(
                transition.dispatch,
                previous=transition.completed,
            )
        return False

    def _ensure_preparation_reap_recovery_poll(self) -> bool:
        if getattr(self, "_shutdown_cleanup_done", False):
            return False
        gate = preparation_operation_gate(self)
        if not gate.blocked_reap_failure:
            return False
        generation = int(gate.blocked_generation)
        source_id = int(
            getattr(self, "_preparation_reap_recovery_source_id", 0) or 0
        )
        source_generation = int(
            getattr(self, "_preparation_reap_recovery_generation", 0) or 0
        )
        if source_id and source_generation == generation:
            return True
        if source_id:
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
            self._preparation_reap_recovery_source_id = 0
        try:
            self._preparation_reap_recovery_generation = generation
            self._preparation_reap_recovery_source_id = GLib.timeout_add(
                1000,
                self._poll_preparation_reap_recovery,
                generation,
            )
            return True
        except Exception:
            logger.exception("Could not schedule Steam helper reap recovery polling")
            self._preparation_reap_recovery_source_id = 0
            self._preparation_reap_recovery_generation = 0
            return False

    def _schedule_preparation_reap_recovery_poll(self) -> bool:
        """Queue lifecycle recovery independently of operation presentation."""

        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False
        try:
            self.GLib.idle_add(self._start_preparation_reap_recovery_poll)
            return True
        except Exception:
            logger.exception("Could not queue Steam helper reap recovery lifecycle")
            return False

    def _start_preparation_reap_recovery_poll(self) -> bool:
        if bool(getattr(self, "_shutdown_cleanup_done", False)):
            return False
        self._ensure_preparation_reap_recovery_poll()
        self._refresh_background_prepare_action_states()
        return False

    def _poll_preparation_reap_recovery(
            self, expected_generation: int = 0) -> bool:
        if getattr(self, "_shutdown_cleanup_done", False):
            self._preparation_reap_recovery_source_id = 0
            self._preparation_reap_recovery_generation = 0
            return False
        gate = preparation_operation_gate(self)
        source_generation = int(
            getattr(self, "_preparation_reap_recovery_generation", 0) or 0
        )
        if (
            int(expected_generation or 0)
            and source_generation != int(expected_generation)
        ):
            return False
        if not gate.blocked_reap_failure:
            self._preparation_reap_recovery_source_id = 0
            self._preparation_reap_recovery_generation = 0
            return False
        if (
            int(expected_generation or 0)
            and gate.blocked_generation != int(expected_generation)
        ):
            self._preparation_reap_recovery_source_id = 0
            self._preparation_reap_recovery_generation = 0
            self._ensure_preparation_reap_recovery_poll()
            return False
        if not gate.try_recover_reap_failure(
            expected_generation=int(expected_generation or 0),
        ):
            return True
        logger.info(
            "Steam UGC helper exit was confirmed; shared preparation is available again"
        )
        self._preparation_reap_recovery_source_id = 0
        self._preparation_reap_recovery_generation = 0
        transition = self._background_prepare_queue.clear_reap_block()
        if transition.accepted:
            self._background_prepare_apply_queue_snapshot(transition.snapshot)
            if transition.dispatch is not None:
                self._background_prepare_start_frozen_request(
                    transition.dispatch,
                    previous=transition.completed,
                )
        else:
            self._refresh_background_prepare_action_states()
        return False

        self._background_prepare_ui_generation += 1
        generation = self._background_prepare_ui_generation
        self._background_prepare_active = True
        self._background_prepare_cancel_requested = False
        self._background_prepare_terminal_handled = False
        self._background_prepare_snapshot = snapshot
        self._background_prepare_controller = SingleServerBackgroundPreparation(self)
        presenter = BrowserPreparationPresenter(
            generation=generation,
            schedule=lambda callback: GLib.idle_add(callback),
            is_current=self._background_prepare_is_current,
            reducer_factory=lambda operation_id: PreparationPresentationReducer(
                operation_id=operation_id,
                is_current=lambda _operation_id: self._background_prepare_is_current(generation),
            ),
            render_snapshot=lambda snapshot: self._background_prepare_render_snapshot(
                generation, snapshot,
            ),
            render_cancelling=lambda operation_id: self._background_prepare_render_cancelling(
                generation, operation_id,
            ),
            render_terminal=lambda outcome: self._background_prepare_render_terminal(
                generation, outcome,
            ),
        )
        self._background_prepare_presenter = presenter

        self._background_prepare_status_ui.set_active_presentation(
            True, server_name=snapshot.name,
        )
        self.background_prepare_detail_label.set_text("Preparing…")
        self.background_prepare_count_label.set_text("")
        self.background_prepare_count_label.set_visible(False)
        self._background_prepare_status_ui.set_progress_presentation(False)
        self.background_prepare_action_btn.set_label("Cancel")
        self.background_prepare_status.set_visible(True)
        self._refresh_background_prepare_action_states()

        controller = self._background_prepare_controller

        def worker():
            return prepare_server_mods_without_joining(
                self,
                snapshot,
                runtime,
                presenter,
                ensure_steam_consent=lambda: self._background_prepare_steam_consent_blocking(
                    generation, controller.cancel_event,
                ),
                controller=controller,
            )

        try:
            self._hi_executor.submit(worker)
        except Exception as exc:
            presenter.on_terminal(PreparationOutcome(
                PreparationStatus.FAILED,
                reason="worker_submission_failed",
                error=f"Could not start mod preparation: {exc}",
            ))

    def _background_prepare_steam_consent_blocking(
            self, generation: int, cancel_event=None) -> BackgroundConsentResult:
        operation_cancel_event = (
            cancel_event
            if cancel_event is not None
            else self._join_preparation_cancel_event
        )
        consent_started = time.monotonic()
        completed = threading.Event()
        result_lock = threading.Lock()
        result = {"value": None}
        snapshot = getattr(self, "_background_prepare_snapshot", None)
        server_label = str(
            getattr(snapshot, "name", "")
            or getattr(snapshot, "identity", "")
            or "this server"
        )

        def settle(value: BackgroundConsentResult) -> bool:
            with result_lock:
                if result["value"] is not None:
                    return False
                result["value"] = value
                completed.set()
                return True

        def ask_on_main():
            try:
                if completed.is_set():
                    return False
                if operation_cancel_event.is_set():
                    settle(BackgroundConsentResult(
                        BackgroundConsentStatus.CANCELLED,
                        f"Steam start permission cancelled for {server_label}.",
                    ))
                elif not self._background_prepare_is_current(generation):
                    settle(BackgroundConsentResult(
                        BackgroundConsentStatus.STALE,
                        f"Steam start permission expired for {server_label}.",
                    ))
                else:
                    consent_result = self._ensure_join_steam_start_consent(
                        0,
                        caller="background",
                        progress_cb=lambda message: (
                            self.background_prepare_detail_label.set_text(message)
                        ),
                    )
                    if operation_cancel_event.is_set():
                        settle(BackgroundConsentResult(
                            BackgroundConsentStatus.CANCELLED,
                            f"Steam start permission cancelled for {server_label}.",
                        ))
                    else:
                        settle(consent_result)
            except Exception as exc:
                print(
                    "[BACKGROUND PREPARE] Steam consent callback failed "
                    f"server={server_label}: {exc}",
                    file=sys.stderr,
                )
                traceback.print_exc()
                settle(BackgroundConsentResult(
                    BackgroundConsentStatus.ERROR,
                    unexpected_join_error_text(f"Steam start permission for {server_label}", exc),
                ))
            finally:
                if not completed.is_set():
                    settle(BackgroundConsentResult(
                        BackgroundConsentStatus.ERROR,
                        f"Steam start permission did not complete for {server_label}.",
                    ))
            return False

        try:
            GLib.idle_add(ask_on_main)
        except Exception as exc:
            print(
                "[BACKGROUND PREPARE] Could not schedule Steam consent callback "
                f"server={server_label}: {exc}",
                file=sys.stderr,
            )
            traceback.print_exc()
            settle(BackgroundConsentResult(
                BackgroundConsentStatus.ERROR,
                f"Could not ask for Steam start permission for {server_label}.",
            ))

        timeout_s = max(
            0.01,
            float(getattr(self, "_background_prepare_consent_timeout_s", 300.0)),
        )
        deadline = time.monotonic() + timeout_s
        while not completed.wait(timeout=min(0.05, max(0.0, deadline - time.monotonic()))):
            if operation_cancel_event.is_set():
                settle(BackgroundConsentResult(
                    BackgroundConsentStatus.CANCELLED,
                    f"Steam start permission cancelled for {server_label}.",
                ))
                break
            if time.monotonic() >= deadline:
                settle(BackgroundConsentResult(
                    BackgroundConsentStatus.TIMEOUT,
                    f"Timed out waiting for Steam start permission for {server_label}.",
                ))
                break
        with result_lock:
            value = result["value"]
        if value is None:
            value = BackgroundConsentResult(
                BackgroundConsentStatus.ERROR,
                f"Steam start permission did not complete for {server_label}.",
            )
        queue = getattr(self, "_background_prepare_queue", None)
        request = queue.snapshot().active if queue is not None else None
        elapsed = time.monotonic() - consent_started
        log_request = getattr(self, "_background_prepare_log_request", None)
        if request is not None and callable(log_request):
            log_request(
                request,
                "consent-return",
                elapsed=f"{elapsed:.3f}s",
                result=value.status.value,
                startup_state=value.startup_state,
                steam_was_running=value.steam_was_running,
                steam_start_submitted=value.steam_start_submitted,
                backend_may_launch=value.backend_may_launch,
                error=value.error,
            )
        else:
            logger.debug(
                "Background preparation Steam consent returned server=%r "
                "elapsed=%.3fs result=%s startup_state=%s",
                server_label, elapsed, value.status.value, value.startup_state,
            )
        return value

    def _background_prepare_cancel_consent_ui(self) -> None:
        DZLLWindow._finish_start_steam_join_consent(
            self, False, always=False,
        )

    def _background_prepare_render_snapshot(self, generation: int, snapshot) -> None:
        if not self._background_prepare_is_current(generation):
            return
        if snapshot.current_mod_name:
            detail = f"Downloading Mod: {snapshot.current_mod_name}"
            if snapshot.item_total_bytes > 0:
                detail += f" ({self._steam_ugc_format_size(snapshot.item_total_bytes)})"
        else:
            # The single-line strip shows the more specific wait text.
            detail = getattr(snapshot, "detail", "") or snapshot.stage_text
        if detail:
            self.background_prepare_detail_label.set_text(detail)

        if snapshot.current > 0 and snapshot.total > 0:
            self.background_prepare_count_label.set_text(
                f"{snapshot.current}/{snapshot.total}"
            )
            self.background_prepare_count_label.set_visible(True)
        else:
            self.background_prepare_count_label.set_text("")
            self.background_prepare_count_label.set_visible(False)

        if snapshot.progress_mode is PreparationProgressMode.INDETERMINATE:
            self._background_prepare_status_ui.set_progress_presentation(False)
        elif snapshot.progress_mode is PreparationProgressMode.DETERMINATE:
            fraction = max(0.0, min(1.0, float(snapshot.fraction or 0.0)))
            self._background_prepare_status_ui.set_progress_presentation(
                True, fraction,
            )
            self.background_prepare_percent_label.set_text(
                f"{int(fraction * 100)}%"
            )

    def _background_prepare_render_cancelling(
            self, generation: int, _operation_id: int) -> None:
        if not self._background_prepare_is_current(generation):
            return
        self._background_prepare_status_ui.present_cancelling()

    def _background_prepare_render_batch_summary(self, batch) -> None:
        self._background_prepare_active = False
        self._background_prepare_status_ui.set_status_container(True)
        self.background_prepare_server_label.set_text(
            "Background mod preparation finished"
        )
        parts = [
            f"{batch.ready_count} ready",
            f"{batch.failed_count} failed",
        ]
        if batch.cancelled_count:
            parts.append(f"{batch.cancelled_count} cancelled")
        self.background_prepare_detail_label.set_text(" · ".join(parts))
        self.background_prepare_count_label.set_text("")
        self.background_prepare_count_label.set_visible(False)
        self._background_prepare_status_ui.set_progress_presentation(False)
        failed = batch.failed_entries
        if failed:
            prefix = "Failed server" if len(failed) == 1 else "Failed servers"
            names = ", ".join(entry.display_name or entry.identity for entry in failed)
            self.background_prepare_failed_label.set_text(f"{prefix}: {names}")
            self.background_prepare_failed_label.set_tooltip_text("\n".join(
                f"{entry.display_name or entry.identity}: "
                f"{entry.error or entry.outcome.reason or 'Preparation failed.'}"
                for entry in failed
            ))
            self.background_prepare_failed_label.set_visible(True)
            self.background_prepare_retry_btn.set_visible(True)
        else:
            self.background_prepare_failed_label.set_text("")
            self.background_prepare_failed_label.set_tooltip_text(None)
            self.background_prepare_failed_label.set_visible(False)
            self.background_prepare_retry_btn.set_visible(False)
        self.background_prepare_action_btn.set_label("Close")
        self._background_prepare_status_ui.set_action_presentation(True)
        right_status = getattr(self, "background_prepare_right_status_label", None)
        if right_status is not None:
            right_status.set_visible(False)
        self.background_prepare_status.set_visible(True)
        self._background_prepare_controller = None

    def _background_prepare_action_clicked(self, _button) -> None:
        queue = self._background_prepare_queue
        snapshot = queue.snapshot()
        if snapshot.blocked_reap_failure:
            if snapshot.pending:
                transition = queue.cancel_blocked_pending()
                if transition.accepted:
                    self._background_prepare_apply_queue_snapshot(
                        transition.snapshot
                    )
            else:
                self._background_prepare_close()
            return
        if not queue.busy:
            self._background_prepare_close()
            return
        transition = queue.cancel_all()
        if not transition.accepted:
            return
        self._background_prepare_cancel_requested = True
        self._background_prepare_apply_queue_snapshot(transition.snapshot)
        controller = transition.controller_to_cancel
        if controller is not None:
            controller.cancel()
        self._background_prepare_cancel_consent_ui()

    def _background_prepare_close(self) -> None:
        snapshot = self._background_prepare_queue.snapshot()
        if snapshot.busy:
            return
        self._background_prepare_queue.clear_completed_batch()
        self._background_prepare_ui_generation += 1
        self._background_prepare_snapshot = None
        self._background_prepare_controller = None
        self._background_prepare_cancel_requested = False
        self._background_prepare_terminal_handled = False
        self._background_prepare_status_ui.set_active_presentation(False)
        self.background_prepare_failed_label.set_text("")
        self.background_prepare_failed_label.set_tooltip_text(None)
        self.background_prepare_failed_label.set_visible(False)
        self.background_prepare_retry_btn.set_visible(False)
        self.background_prepare_status.set_visible(False)
        self._refresh_background_prepare_action_states()

    def _background_prepare_retry_failed_clicked(self, _button) -> None:
        completed = self._background_prepare_queue.snapshot().completed_batch
        if completed is None or not completed.failed_entries:
            return
        failed_entries = tuple(completed.failed_entries)
        items = []
        setup_failures = []
        for entry in failed_entries:
            obj = getattr(self, "_obj_by_key", {}).get(entry.identity)
            if not isinstance(obj, ServerObject):
                setup_failures.append(BackgroundRetrySetupFailure(
                    batch_order=entry.batch_order,
                    identity=entry.identity,
                    display_name=entry.display_name,
                    error=(
                        f"Could not retry {entry.display_name or entry.identity}: "
                        "the server is no longer available in the current list."
                    ),
                ))
                continue
            try:
                snapshot, runtime = self._background_prepare_resolve_frozen(obj)
            except Exception as exc:
                print(
                    "[BACKGROUND PREPARE] Retry snapshot failed "
                    f"identity={entry.identity}: {exc}",
                    file=sys.stderr,
                )
                traceback.print_exc()
                setup_failures.append(BackgroundRetrySetupFailure(
                    batch_order=entry.batch_order,
                    identity=entry.identity,
                    display_name=entry.display_name,
                    error=f"Could not resolve retry request: {exc}",
                ))
                continue
            items.append(BackgroundRetryItem(
                batch_order=entry.batch_order,
                snapshot=snapshot,
                runtime=runtime,
            ))

        transition = self._background_prepare_queue.enqueue_retry_batch(
            tuple(items), tuple(setup_failures),
        )
        if not transition.accepted:
            return
        self._background_prepare_ui_generation += 1
        self._background_prepare_apply_queue_snapshot(transition.snapshot)
        if transition.dispatch is not None:
            self._background_prepare_start_frozen_request(transition.dispatch)

    def _resolve_join_mods(self, obj: ServerObject):
        raw_mods_json = getattr(obj, "mods_json", "") or ""
        server_mods = parse_mods_from_db(raw_mods_json)
        logger.debug("Join server mods parsed: %d", len(server_mods))

        extra_ids = parse_additional_mod_ids(str(self.settings.get("additional_mod_ids") or ""))
        mods = merge_mod_lists_with_additional(server_mods, extra_ids)
        logger.debug("Join total mods after extras: %d", len(mods))
        return mods

    def _resolve_join_runtime(self, mods):
        workshop_dir = self._get_dayz_workshop_root() or str(self.settings.get("workshop_dir") or "").strip()
        if not workshop_dir:
            workshop_dir = autodetect_workshop_dir() or ""

        logger.debug("Join Workshop path: %r", workshop_dir)

        proton_prefix = self._get_dayz_proton_prefix()
        watch_folder_linux = self._get_dzll_watch_folder_linux()
        self._log_join_resolved_dayz_paths(workshop_dir=workshop_dir, proton_prefix=proton_prefix)

        mod_management_enabled = bool(
            self.settings.get("enable_steamcmd_mod_handling", True)
        )

        # Preserve compatibility with the old combined install/update toggle.
        auto_install_missing = bool(self.settings.get("auto_install_missing_mods", True))
        if "auto_install_missing_mods" not in self.settings:
            auto_install_missing = bool(self.settings.get("auto_install_update_mods", True))

        return {
            "workshop_dir": workshop_dir,
            "proton_prefix": proton_prefix,
            "watch_folder_linux": watch_folder_linux,
            "mod_management_enabled": mod_management_enabled,
            "auto_install_missing": auto_install_missing,
        }

    def _join_server_for_obj(self, obj: ServerObject):
        try:
            join_ip, join_gport, join_qport = normalize_server_endpoint(
                getattr(obj, "ip", None),
                getattr(obj, "gport", None),
                getattr(obj, "qport", None),
            )
        except ServerEndpointValidationError as exc:
            logger.warning("Rejected Join for invalid server endpoint: %s", exc)
            self._set_server_companion_join_status(
                "The selected server has an invalid address or port.", flash=True,
            )
            return

        active = self._join_attempts.active
        if shared_join_preparation_busy(self):
            if active is not None:
                self._join_log(
                    active.attempt_id,
                    "duplicate Join click blocked",
                    requested_server=f"{obj.ip}:{int(obj.gport)}",
                )
                message = "Join already in progress…"
            elif shared_join_preparation_state(self) == "blocked_reap_failure":
                reason = preparation_operation_gate(self).blocked_reason
                message = REAP_BLOCKED_TEXT
                if reason:
                    logger.warning("Blocked Join request: %s", reason)
            else:
                message = "Mod preparation already in progress…"
            self._set_server_companion_join_status(message, flash=True)
            return

        gate = preparation_operation_gate(self)
        join_lease = gate.try_acquire("foreground_join")
        if join_lease is None:
            message = (
                REAP_BLOCKED_TEXT
                if gate.blocked_reap_failure
                else "Mod preparation already in progress…"
            )
            self._set_server_companion_join_status(message, flash=True)
            return

        attempt = self._join_attempts.begin(
            ip=join_ip,
            game_port=join_gport,
            query_port=join_qport,
            name=str(getattr(obj, "name", "") or ""),
            skip_dayz_launcher=bool(self.settings.get("skip_dayz_launcher", True)),
        )
        if attempt is None:
            gate.release(join_lease)
            return
        self._remember_join_preparation_lease(attempt.attempt_id, join_lease)
        # Cancellation belongs to this Join attempt. Background preparation and
        # earlier Join attempts must never donate a set event to a new attempt.
        self._join_preparation_cancel_event = threading.Event()
        self._refresh_background_prepare_action_states()
        attempt_id = attempt.attempt_id
        self._join_popup_enter_checking(attempt_id)

        try:
            consent_ready = self._ensure_join_steam_start_consent(attempt_id)
        except Exception as exc:
            logger.exception("Join %d Steam consent failed", int(attempt_id))
            self._show_join_preparation_error(
                attempt_id, unexpected_join_error_text("Join Steam start permission", exc),
            )
            self._cleanup_join_attempt(attempt_id, "Steam start consent exception")
            self._release_join_preparation_lease(attempt_id)
            return
        if not consent_ready:
            self._hide_join_preparation_overlay()
            self._cleanup_join_attempt(attempt_id, "Steam start declined or failed")
            self._release_join_preparation_lease(attempt_id)
            self._on_filter_changed(reason="join")
            return

        self._pending_join_attempt_id = attempt_id
        self._pending_server_companion_obj = obj

        # Defer "last played" until DayZ process is actually detected.
        try:
            self._pending_last_played_obj = obj
        except Exception:
            self._pending_last_played_obj = None

        try:
            raw_mods_json = getattr(obj, "mods_json", "") or ""
            server_mods = parse_mods_from_db(raw_mods_json)
            logger.debug("Join server mods parsed: %d", len(server_mods))

            extra_ids = parse_additional_mod_ids(str(self.settings.get("additional_mod_ids") or ""))
            mods = merge_mod_lists_with_additional(server_mods, extra_ids)
            logger.debug("Join total mods after extras: %d", len(mods))
            self._join_log(attempt_id, "required mods resolved", count=len(mods))
        except Exception as exc:
            self._show_join_preparation_error(
                attempt_id, unexpected_join_error_text("Join required mod list", exc),
            )
            self._cleanup_join_attempt(attempt_id, "required mod resolution failure")
            self._release_join_preparation_lease(attempt_id)
            return

        try:
            self._pending_join_mod_ids = [int(mid) for mid, _name in (mods or []) if int(mid) > 0]
            self._pending_join_mod_names_by_id = {
                int(mid): str(name or "").strip()
                for mid, name in (mods or [])
                if int(mid) > 0 and str(name or "").strip()
            }
        except Exception:
            self._pending_join_mod_ids = []
            self._pending_join_mod_names_by_id = {}

        try:
            runtime = self._resolve_join_runtime(mods)
            workshop_dir = runtime["workshop_dir"]
            proton_prefix = runtime["proton_prefix"]
            watch_folder_linux = runtime["watch_folder_linux"]
            mod_management_enabled = runtime["mod_management_enabled"]
            auto_install_missing = runtime["auto_install_missing"]
        except Exception as exc:
            self._show_join_preparation_error(
                attempt_id, unexpected_join_error_text("Join preparation settings", exc),
            )
            self._cleanup_join_attempt(attempt_id, "Join runtime resolution failure")
            self._release_join_preparation_lease(attempt_id)
            return

        def do_prepare_and_launch():
            self._join_log(attempt_id, "worker started")
            return join_prepare_and_launch(
                self,
                obj,
                mods,
                workshop_dir,
                proton_prefix,
                watch_folder_linux,
                mod_management_enabled,
                auto_install_missing,
                attempt_id=attempt_id,
            )

        try:
            self._show_join_progress_overlay("Checking & Preparing Mods for Join...")
            future = self._hi_executor.submit(do_prepare_and_launch)
            future.add_done_callback(
                lambda completed, owner=attempt_id: self._join_worker_future_done(
                    owner, completed,
                )
            )
            self._join_log(attempt_id, "worker submitted")
        except Exception as exc:
            self._show_join_preparation_error(
                attempt_id, unexpected_join_error_text("Join worker submission", exc),
            )
            self._cleanup_join_attempt(attempt_id, "worker submission failure")
            self._release_join_preparation_lease(attempt_id)

    # ----------------------------
    # Settings helpers (required by settings_ui.py)
    # ----------------------------
    def _set_widget_sensitive(self, *a, **kw):
        return self._settings_ui._set_widget_sensitive(*a, **kw)

    # ----------------------------
    # News ticker
    # ----------------------------
    def _build_news_ticker(self):
        self._news_ticker = NewsTickerSection(
            on_dismiss=lambda: DZLLWindow._on_news_dismiss_clicked(self)
        )
        self._visible_refresh_indicator.set_leading(self._news_ticker.widget)
        self._news_feed = NewsFeedController(
            is_hidden=lambda: bool(self.settings.get("hide_news_ticker", False)),
            submit=lambda work: self._executor.submit(work),
            schedule_idle=GLib.idle_add,
            timeout_add_seconds=GLib.timeout_add_seconds,
            source_remove=GLib.source_remove,
            on_changed=lambda: DZLLWindow._apply_news_items(self),
            # Looked up per call so tests can replace the network fetch.
            fetch=lambda etag: news_feed_module.fetch_bulletin(etag),
            cache_path=NEWS_CACHE_PATH,
            state_path=NEWS_STATE_PATH,
        )
        # Cache load and the GitHub check start after the window is up.
        self._news_startup_source_id = int(
            GLib.timeout_add_seconds(
                NEWS_STARTUP_DELAY_SECS, lambda: DZLLWindow._news_startup_tick(self)
            ) or 0
        )

    def _news_startup_tick(self):
        self._news_startup_source_id = 0
        if not getattr(self, "_shutdown_cleanup_done", False):
            news_feed = getattr(self, "_news_feed", None)
            if news_feed is not None:
                news_feed.start()
        return False

    def _apply_news_items(self):
        news_ticker = getattr(self, "_news_ticker", None)
        news_feed = getattr(self, "_news_feed", None)
        if news_ticker is None or news_feed is None:
            return
        news_ticker.set_items(news_feed.items)

    def _on_news_dismiss_clicked(self):
        news_feed = getattr(self, "_news_feed", None)
        if news_feed is not None:
            news_feed.dismiss()
        DZLLWindow._apply_news_items(self)

    def _apply_news_ticker_setting(self):
        news_feed = getattr(self, "_news_feed", None)
        if news_feed is not None:
            news_feed.set_hidden(bool(self.settings.get("hide_news_ticker", False)))

    def _apply_setting_runtime_effects(self, *a, **kw):
        return self._settings_ui._apply_setting_runtime_effects(*a, **kw)

    def _clear_played_history(self, *a, **kw):
        return self._settings_ui._clear_played_history(*a, **kw)

    # ----------------------------
    # Settings panel open/close
    # ----------------------------
    def _open_settings_panel(self, *a, **kw):
        return self._settings_ui._open_settings_panel(*a, **kw)

    def _close_settings_panel(self, *a, **kw):
        return self._settings_ui._close_settings_panel(*a, **kw)

    def _toggle_settings_panel(self, *a, **kw):
        return self._settings_ui._toggle_settings_panel(*a, **kw)

    def _on_settings_clicked(self, *a, **kw):
        return self._settings_ui._on_settings_clicked(*a, **kw)

    def _on_key_pressed(self, _ctrl, keyval, _keycode, _state):
        try:
            if keyval == Gdk.KEY_Escape and self._settings_open:
                self._close_settings_panel()
                return True
        except Exception:
            pass
        return False
