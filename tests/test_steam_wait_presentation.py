"""Phase 3: the download watchdog's waits and timeouts in the Join popup."""

from pathlib import Path

from dzll_launcher.join_popup_presentation import JoinPopupPhase
from dzll_launcher.preparation_contracts import PreparationProgressEvent
from dzll_launcher.preparation_presentation import PreparationPresentationReducer

ROOT = Path(__file__).resolve().parents[1]
WINDOW_SOURCE = (ROOT / "src/dzll_launcher/window.py").read_text(encoding="utf-8")


def raw(**payload):
    return PreparationProgressEvent.from_authoritative_payload({
        "backend": "steam_ugc",
        "backend_owner": "steam_client",
        "join_attempt_id": 7,
    } | payload)


def new_reducer():
    return PreparationPresentationReducer(
        operation_id=7, is_current=lambda operation_id: operation_id == 7,
    )


def item(mid, *, source, downloaded=0, total_bytes=1000):
    return raw(
        type="session", id=mid, name=f"Mod {mid}", event_source=source,
        installed=False, ready=False, request_attempted=source != "initial",
        request_accepted=source != "initial", was_installed_before=False,
        download_bytes=downloaded, total_bytes=total_bytes, index=1, total=1,
    )


def downloading(reducer, mid=11):
    reducer.apply(raw(type="presentation_work_set", work_ids=[mid]))
    reducer.apply(item(mid, source="initial"))
    reducer.apply(item(mid, source="request"))
    return reducer.apply(item(mid, source="poll", downloaded=100)).snapshot


def test_steam_busy_waiting_shows_detail():
    reducer = new_reducer()
    snapshot = reducer.apply(raw(
        type="steam_busy", phase="waiting_for_steam",
        message="Steam is updating Proton 11.0, please wait...",
    )).snapshot
    assert snapshot.phase is JoinPopupPhase.WAITING_STEAM
    assert snapshot.stage_text == "Waiting for Steam…"
    assert snapshot.detail == "Steam is updating Proton 11.0, please wait..."


def test_steam_busy_not_started_shows_detail():
    snapshot = new_reducer().apply(raw(
        type="steam_busy", phase="not_started", message="Steam hasn't started your mods yet.",
    )).snapshot
    assert snapshot.phase is JoinPopupPhase.WAITING_STEAM
    assert snapshot.detail == "Steam hasn't started your mods yet."


def test_steam_busy_downloading_phase_is_ignored():
    reducer = new_reducer()
    assert reducer.apply(raw(type="steam_busy", phase="downloading", message="")).snapshot is None


def test_wait_mid_download_shows_then_progress_returns():
    reducer = new_reducer()
    first = downloading(reducer)
    assert first.phase is JoinPopupPhase.DOWNLOADING
    waiting = reducer.apply(raw(
        type="steam_busy", phase="waiting_for_steam",
        message="Steam is updating DayZ, please wait...",
    )).snapshot
    assert waiting is not None and waiting.phase is JoinPopupPhase.WAITING_STEAM
    back = reducer.apply(item(11, source="poll", downloaded=300)).snapshot
    assert back is not None and back.phase is JoinPopupPhase.DOWNLOADING
    assert back.detail == ""


def test_preflight_detail_shown_only_while_waiting():
    reducer = new_reducer()
    snapshot = reducer.apply(raw(
        type="preflight", message="Waiting for Steam...",
        detail="Steam is updating itself (53 of 153 MB)…",
    )).snapshot
    assert snapshot.phase is JoinPopupPhase.WAITING_STEAM
    assert snapshot.detail == "Steam is updating itself (53 of 153 MB)…"
    checking = new_reducer().apply(raw(
        type="preflight", message="Checking Steam...", detail="ignored",
    )).snapshot
    assert checking.detail == ""


def test_repeated_identical_wait_is_not_rerendered():
    reducer = new_reducer()
    event = dict(type="preflight", message="Waiting for Steam login...",
                 detail="If Steam is showing a login window, log in to continue.")
    assert reducer.apply(raw(**event)).snapshot is not None
    assert reducer.apply(raw(**event)).snapshot is None


def test_timeout_error_message_becomes_popup_error():
    reducer = new_reducer()
    downloading(reducer)
    snapshot = reducer.apply(raw(
        type="error", ok=False, reason="stalled",
        message="Steam stopped downloading your mods for 15 minutes. Check Steam's Downloads page, then press Join again.",
    )).snapshot
    assert snapshot.phase is JoinPopupPhase.ERROR
    assert snapshot.stage_text.startswith("Steam stopped downloading your mods")


def test_renderers_use_the_detail():
    # Join popup: a second line under "Waiting for Steam…".
    assert 'text = f"{text}\\n{wait_detail}"' in WINDOW_SOURCE
    # Background strip (single line): the more specific text.
    assert 'detail = getattr(snapshot, "detail", "") or snapshot.stage_text' in WINDOW_SOURCE


def test_window_renderer_sends_two_line_wait_text():
    from types import SimpleNamespace

    from dzll_launcher.preparation_presentation import PreparationPresentationSnapshot
    from dzll_launcher.window import DZLLWindow

    requests = []
    rendered = []
    fake = SimpleNamespace(
        _join_popup_request=lambda phase, text, **kw: requests.append((phase, text, kw)),
        _join_preparation_overlay_ui=SimpleNamespace(render_progress=rendered.append),
    )
    snapshot = PreparationPresentationSnapshot(
        7, "steam_client", JoinPopupPhase.WAITING_STEAM, "Waiting for Steam…",
        detail="Steam is verifying DayZ files, please wait...",
    )
    DZLLWindow._render_join_preparation_snapshot(fake, snapshot)
    phase, text, kw = requests[0]
    assert phase is JoinPopupPhase.WAITING_STEAM
    assert text == "Waiting for Steam…\nSteam is verifying DayZ files, please wait..."
    assert kw["immediate"] is True
    assert rendered == [snapshot]


def test_detail_never_repeats_the_heading():
    snapshot = new_reducer().apply(raw(
        type="preflight", message="Waiting for Steam...", detail="Waiting for Steam…",
    )).snapshot
    assert snapshot.stage_text == "Waiting for Steam…"
    assert snapshot.detail == ""


def test_server_companion_gets_only_the_first_line():
    from types import SimpleNamespace

    from dzll_launcher.window import DZLLWindow

    statuses = []
    rendered = []
    fake = SimpleNamespace(
        _join_preparation_overlay_ui=SimpleNamespace(
            render_status=lambda text, error=False: rendered.append(text),
        ),
        _set_server_companion_join_status=lambda text, flash=False: statuses.append(text),
    )
    DZLLWindow._steam_ugc_render_status(
        fake, "Waiting for Steam…\nSteam is updating Proton 11.0, please wait...",
    )
    assert rendered == ["Waiting for Steam…\nSteam is updating Proton 11.0, please wait..."]
    assert statuses == ["Waiting for Steam…"]
