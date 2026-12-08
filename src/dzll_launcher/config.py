# config.py
import os
import re

APP_ID = "com.bdingle.dzll"

# ----------------------------
# VERSION / UPDATES
# ----------------------------
APP_VERSION = "v0.6.0-rc1"


def display_version(version=None) -> str:
    """A version as users read it: an rc stage in capitals (``v0.6.0-rc1`` ->
    ``v0.6.0-RC1``). Display only; parsing and logs keep the raw tag."""
    raw = str(APP_VERSION if version is None else version)
    return re.sub(r"-rc(?=[-.]?\d|$)", "-RC", raw, flags=re.IGNORECASE)

RELEASES_URL = "https://github.com/Berry-Dingle/DayZ-Linux-Launcher/releases"
# The release list includes pre-releases ("releases/latest" ignores them).
GITHUB_RELEASES_API = "https://api.github.com/repos/Berry-Dingle/DayZ-Linux-Launcher/releases?per_page=20"
# One release by tag, with its assets (in-app update download).
GITHUB_RELEASE_BY_TAG_API = "https://api.github.com/repos/Berry-Dingle/DayZ-Linux-Launcher/releases/tags/{tag}"
# Every downloadable asset URL must start with this.
GITHUB_RELEASE_DOWNLOAD_PREFIX = "https://github.com/Berry-Dingle/DayZ-Linux-Launcher/releases/download/"
# Primary-key fingerprint of the DZLL release signing key (40 hex digits).
# SHA256SUMS must carry a valid signature from it (keys/dzll-release.gpg)
# before any in-app install.  "DZLL Release Signing", Ed25519, created
# 2026-12-02; private key held by the operator only.
RELEASE_SIGNING_FINGERPRINT = "77FCFE27CEFB4BC4024BC6AD46D98116BBFF886A"

# ----------------------------
# WINDOW (LOCKED)
# ----------------------------
WINDOW_DEFAULT_SIZE = (1240, 754)

# ----------------------------
# TWEAKABLES (LOCKED LAYOUT)
# ----------------------------
RIGHT_BLOCK_WIDTH = 450
NAME_BLOCK_MIN_WIDTH = 100   # minimum width for NAME / IP / MODS block

LOGO_WIDTH_RATIO = 0.5
LOGO_MIN_HEIGHT = 60

FAV_STAR_WIDTH = 40
DIVIDER_COLOR = "#56575a"

SIDEBAR_WIDTH = 220          # HARD fixed sidebar width (px)
SIDEBAR_INNER_PADDING = 10   # padding implemented as margins inside sidebar frame (px)

DISCLAIMER_GAP_ABOVE = 4    # gap between logo/BMC and disclaimer (px)
DISCLAIMER_COLOR = "#717171"

ICON_COL_WIDTH = 18          # width for lock/3pp icon column

PING_MAX = 250  # app “max acceptable” (servers often cap ~300)

# thresholds (ms)
PING_GOOD = 60
PING_OK_GREENY = 100
PING_MED_YELLOW = 140
PING_MED_ORANGEY = 190

# Fixed right-block column widths (single source of truth)
# TIME, PLAYED, MAP, PLAYERS, PING, REFRESH, JOIN
RIGHT_COL_PX = (60, 40, 140, 70, 50, 40, 40)

# Favorites file (canonical)
CFG_DIR = os.path.expanduser("~/.config/dzll")
FAV_PATH = os.path.join(CFG_DIR, "favorites.json")

# Servers added by IP (Direct Connect), local
CUSTOM_SERVERS_PATH = os.path.join(CFG_DIR, "custom_servers.json")

# Last played file (local)
LAST_PLAYED_PATH = os.path.join(CFG_DIR, "last_played.json")
LAST_PLAYED_PRUNE_DAYS = 90

# Last Companion server (local app state)
LAST_COMPANION_SERVER_PATH = os.path.join(CFG_DIR, "last_companion_server.json")
COMPANION_RESTART_LEARNING_PATH = os.path.join(CFG_DIR, "companion_restart_learning.json")
# Active Phase 2 restart-learning state. The Phase 1 path above is retained only
# as the one-time verified migration input and for rollback compatibility.
COMPANION_RESTART_LEARNING_PHASE2_PATH = os.path.join(
    CFG_DIR,
    "companion_restart_learning_phase2.json",
)
# Authoritative schema-4 persistence.  Startup orchestration must prepare a
# verified schema-4 active file before the strict runtime backend is opened.
AUTHORITATIVE_SCHEMA4_RUNTIME_ENABLED = True
# Consumer comparison and production presentation/action cutover remain
# separately gated.  These are production constants, not user settings.
SCHEMA4_AUTHORITY_CONSUMER_SHADOW_ENABLED = True
SCHEMA4_AUTHORITY_PRODUCTION_CUTOVER_ENABLED = True

# Dead server cache (local)
CACHE_DIR = os.path.expanduser("~/.cache/dzll")
DEAD_PATH = os.path.join(CACHE_DIR, "dead.json")

# Steam global player count (official endpoint)
STEAM_CURRENT_PLAYERS_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid=221100"
# How often we poll Steam for global players (seconds)
GLOBAL_PLAYERS_POLL_SECS = 60

# Companion server polling
COMPANION_POLL_ONLINE_SECONDS = 10
COMPANION_POLL_OFFLINE_SECONDS = 3
COMPANION_ALERT_REARM_OFFLINE_SECONDS = 60
COMPANION_RECOVERY_CONFIRM_DELAY_MS = 2000
COMPANION_RECOVERY_STABLE_ONLINE_SECONDS = 120

# Offline behavior:
# - offline recheck runs every 5 minutes
# - repeated failures keep a server marked OFFLINE; Online Only is the user-visible hide control
DEAD_MAX_FAILS = 6

# DB Github Paths
DATA_BRANCH = "data"
REPO_RAW_BASE = "https://raw.githubusercontent.com/Berry-Dingle/DayZ-Linux-Launcher"

# DB fetch (canonical from GitHub)
DB_URL = f"{REPO_RAW_BASE}/{DATA_BRANCH}/data/dzll-servers.db"
DB_LOCAL_DIR = os.path.expanduser("~/.local/share/dzll")
DB_LOCAL_PATH = os.path.join(DB_LOCAL_DIR, "dzll-servers.db")

# News ticker (bottom status bar). The bulletin lives on its own branch.
NEWS_BRANCH = "news"
NEWS_URL = f"{REPO_RAW_BASE}/{NEWS_BRANCH}/news.json"
NEWS_CACHE_PATH = os.path.join(CACHE_DIR, "news_cache.json")
# Dismissal is user state, not cache: it must survive a cleared cache.
NEWS_STATE_PATH = os.path.join(CFG_DIR, "news_state.json")
NEWS_POLL_SECS = 45 * 60
NEWS_STARTUP_DELAY_SECS = 2
NEWS_FETCH_TIMEOUT_SECS = 8.0

# Live refresh rules
STARTUP_WARMUP_READY_PERCENT = 65
STARTUP_WARMUP_MAX_WAIT_SECS = 20
STARTUP_LIVE_REST_WORKERS = 32
STARTUP_LIVE_REST_TIMEOUT_SECS = 0.9
STARTUP_LIVE_FLUSH_MAX = 75
STARTUP_LIVE_FLUSH_MS = 150
MAX_WORKERS = 20
# High-priority executor for manual refresh
HI_WORKERS = 4

OFFLINE_RECHECK_SECS = 300      # 5 minutes
REFRESH_RATE_LIMIT_SECS = 1.0   # per-server

# Browser live-refresh: only visible rows plus a small lookahead, non-structural.
BROWSER_LIVE_INTERVAL_SECS = 5
BROWSER_LIVE_AHEAD_ROWS = 20
BROWSER_LIVE_AHEAD_PER_TICK = 8
BROWSER_LIVE_WORKERS = 8
BROWSER_LIVE_TIMEOUT_SECS = 1.25
BROWSER_LIVE_PING_DAMPEN_MS = 3
BROWSER_LIVE_FALLBACK_ROW_HEIGHT_PX = 64

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(BASE_DIR, "images")

DISCLAIMER_TEXT = (
    "DayZ® is a registered trademark of Bohemia Interactive.\n"
    "DZLL is an unofficial community-made launcher and is not affiliated with or endorsed by Bohemia Interactive."
)

# Test server identification
# See likely_test_server.py. Names are split into lowercase word tokens first
# (CamelCase and every non-alphanumeric character separate words).
# Whole-word markers.
TEST_SERVER_WORDS = frozenset((
    "test",
    "tests",
    "testing",
    "tester",
    "testers",
    "testserver",
    "testservers",
    "teste",
    "testes",
    "testy",  # Polish plural ("Strefa Testy")
    "playtest",
    "playtesting",
    "betatest",
    "dev",
    "devserver",
    "devbuild",
    "devbranch",
    "development",
    "developpement",
))
# Unambiguous markers that also count inside a longer token (sentinaltestserver).
TEST_SERVER_SUBSTRINGS = (
    "testserver",
    "testing",
    "testbuild",
    "testphase",
    "playtest",
    "devserver",
    "devbuild",
    "development",
    "developpement",
)
# English words that contain those substrings.
TEST_SERVER_ENGLISH_PREFIX_EXCLUSIONS = ("contest", "protest", "detest", "attest")
# English words ending in "test" that are not a glued "<name>test".
TEST_SERVER_ENGLISH_SUFFIX_EXCLUSIONS = (
    "latest", "fittest", "fattest", "greatest", "bestest", "contest",
    "protest", "attest", "detest", "fastest", "hottest", "wettest",
    "biggest", "smartest", "shortest", "strictest", "tightest", "lightest",
    "brightest", "sweetest", "quietest", "cutest", "softest", "neatest",
    "flattest", "politest",
)
# "In Development" / "Under Development" marks a public server being built.
TEST_SERVER_IN_PROGRESS_WORDS = frozenset(("in", "under", "en"))
TEST_SERVER_IN_PROGRESS_MARKERS = frozenset(("dev", "development", "developpement"))
