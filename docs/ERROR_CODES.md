# DZLL error codes

When something goes wrong, DZLL shows a code such as `DZLL-E0401`, either at
the end of the message or on a last line "Error code: DZLL-E0401". Find the
code below to see what it means and what to try.

If you report a problem, please include:

- the error code
- your DZLL version
- the log file `~/.local/state/dzll/dzll.log`

In the log, your home folder is written as `~`, so it does not contain your
user name. It does contain the addresses of servers you used.

Codes are never reused. The tests in `tests/test_error_codes_catalogue.py`
keep this page and `src/dzll_launcher/error_codes.py` in step.

For developers: start DZLL with `DZLL_DEV_ERROR_PREVIEW=1` to step through
every message where users see it (`src/dzll_launcher/error_preview.py`). The
preview only displays messages; it never joins, downloads or changes saved
data. Every new code needs a preview (`tests/test_error_preview.py`).

| Range | Area |
|---|---|
| E01xx | Startup and configuration |
| E02xx | Steam |
| E03xx | Mod downloads for Join, and Mod Manager |
| E04xx | Server list, Direct Connect and saved servers |
| E05xx | Game launch |
| E06xx | Server Companion |
| E07xx | Updates |
| E09xx | Unexpected errors |

## E01xx: Startup and configuration

### DZLL-E0101: DZLL could not start

- **Means:** DZLL hit a problem while opening its main window.
- **Try:** start DZLL again. If it keeps happening, report it with the log
  file, which has the technical details.
- **Source:** `app.py`, `DZLLApp._handle_window_startup_failure` /
  `_present_startup_failure`.

### DZLL-E0102: Settings file could not be read

- **Means:** `~/.config/dzll/settings.json` was damaged or could not be
  opened, so DZLL started with the default settings. A damaged file is moved
  aside as `settings.json.broken-<date>-<time>` so it is not overwritten.
- **Try:** check your settings (Steam, mods, filters) before you join a
  server. You can open the kept copy in a text editor to see your old values.
- **Source:** `settings.py`, `_read_json`; notice in `app_notices.py`.

### DZLL-E0103: Settings could not be saved

- **Means:** DZLL could not write `~/.config/dzll/settings.json`, so changes
  made now will be lost when DZLL closes. Shown once per session.
- **Try:** check that `~/.config/dzll` is writable and the disk has free
  space, then change the setting again.
- **Source:** `settings.py`, `save_settings`; notice in `app_notices.py`.

## E02xx: Steam

DZLL checks that native Steam is running and ready before it downloads mods
for a Join, a background download or the Mod Manager.

### DZLL-E0201: Steam is not running

- **Means:** Steam was not running, and Start Steam on Join is off.
- **Try:** open Steam, or turn on Start Steam on Join in Settings, then try
  again.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `native_steam_not_running`).

### DZLL-E0202: Native Steam not found

- **Means:** DZLL could not find the native Steam app (`~/.local/share/Steam`
  or `~/.steam/steam`). DZLL does not use Flatpak Steam to download mods.
- **Try:** install your distribution's native Steam package and log in once,
  then try again.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `native_steam_not_found`);
  `window.py`, `DZLLWindow._start_native_steam_for_join`.

### DZLL-E0203: Flatpak Steam is running

- **Means:** the Flatpak version of Steam is running. DZLL needs the native
  Steam app to download mods.
- **Try:** close Flatpak Steam, start native Steam, then try again.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `flatpak_steam_running`).

### DZLL-E0204: Steam could not be started

- **Means:** DZLL found native Steam but could not start it.
- **Try:** open Steam yourself, then try again. The log has the system error.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `native_steam_start_failed`);
  `window.py`, `DZLLWindow._start_native_steam_for_join`.

### DZLL-E0205: Steam did not become ready

- **Means:** Steam was starting or running but did not answer DZLL's mod
  check in time. It may be waiting for a login, an update or another prompt.
- **Try:** look at the Steam window, finish any login or update, then try
  again. The log has the helper's last answer.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `steam_not_ready`); `join_prepare.py`,
  `join_prepare_and_launch` (readiness failure).

### DZLL-E0206: Steam could not be checked

- **Means:** DZLL could not tell whether Steam was running.
- **Try:** try again. If it keeps happening, report it with the log file.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reasons `steam_native_unavailable`,
  `steam_process_check_failed`).

### DZLL-E0207: No mod to check Steam with

- **Means:** an internal problem: DZLL was asked to check Steam without a
  mod to check.
- **Try:** try again, and report it with the log file.
- **Source:** `steam_ugc_backend.py`, `_run_ugc_native_steam_preflight` (reason `no_probe_item`).

### DZLL-E0208: Steam helper failed

- **Means:** DZLL's small Steam helper program could not work with Steam
  while checking or downloading mods.
- **Try:** make sure Steam is running and you are logged in, then try again.
  If it keeps happening, report it with the log file, which has the helper's
  own error.
- **Source:** `join_prepare.py`, `prepare_required_mods` (`UGCSessionError`).

### DZLL-E0209: Steam library not compatible

- **Means:** the Steam library on this system does not have what DZLL's
  helper needs (helper error `missing_symbols`).
- **Try:** update Steam and DZLL, then try again.
- **Source:** `join_prepare.py`, `prepare_required_mods` (`UGCSessionError.helper_code`).

## E03xx: Mod downloads for Join

### DZLL-E0301: Steam did not report every required mod

- **Means:** Steam did not tell DZLL the state of every mod the server needs.
- **Try:** try Join again in a moment. The log lists the mods.
- **Source:** `join_prepare.py`, `prepare_required_mods`.

### DZLL-E0302: Required mods not installed

- **Means:** the server needs mods that are not installed, and Auto-install
  Missing Mods is turned off.
- **Try:** turn on Auto-install Missing Mods in Settings, or subscribe to the
  mods in Steam. The log lists the mods.
- **Source:** `join_prepare.py`, `prepare_required_mods`.

### DZLL-E0303: Not enough disk space for mods

- **Means:** the drive with your Steam Workshop folder has less than 5 GB
  free.
- **Try:** free some space on that drive, then try again.
- **Source:** `join_prepare.py`, `prepare_required_mods`.

### DZLL-E0304: Mod download failed

- **Means:** Steam could not download one or more required mods. Steam's own
  reason is in the log file.
- **Try:** check Steam's Downloads page and your free disk space, then try
  again.
- **Source:** `join_prepare.py`, `prepare_required_mods`; `download_watchdog.py`, `timeout_message` (fallback).

### DZLL-E0305: Mod updates did not finish

- **Means:** after downloading, Steam still reports some required mods as
  outdated or unfinished.
- **Try:** open Steam's Downloads page, let the updates finish, then try Join
  again.
- **Source:** `join_prepare.py`, `prepare_required_mods` (terminal check).

### DZLL-E0306: Mods missing after download

- **Means:** Steam finished, but some required mods are still missing from
  the Workshop folder.
- **Try:** try Join again. If it repeats, use Repair in Mod Manager. The log
  lists the mods.
- **Source:** `join_prepare.py`, `prepare_required_mods`.

### DZLL-E0307: Mod links could not be created

- **Means:** DZLL could not link the server's mods into the DayZ folder.
- **Try:** check that the DayZ folder is writable, then try again. The log
  has the details.
- **Source:** `join_prepare.py`, `join_prepare_and_launch`.

### DZLL-E0308: Mod files not usable

- **Means:** a required mod's files are missing or unreadable just before
  launch.
- **Try:** use Repair in Mod Manager for the mods named in the log, then try
  again.
- **Source:** `join_prepare.py`, `join_prepare_and_launch`.

### DZLL-E0310: Steam preparation blocked

- **Means:** DZLL could not confirm that its Steam helper closed, so new Steam
  work (Join downloads, background downloads, Mod Manager) is paused to keep
  your mods safe.
- **Try:** wait a moment; it normally clears by itself. If it does not,
  restart DZLL.
- **Source:** `window.py` (Join, background preparation), `mods_ui.py`
  (repair); `PreparationOperationGate.blocked_reap_failure`.

### DZLL-E0311: Steam helper could not be tracked

- **Means:** after a repair, DZLL could not safely record that its Steam
  helper might still be running, so Steam preparation stays unavailable.
- **Try:** restart DZLL.
- **Source:** `mods_ui.py`, repair completion.

### DZLL-E0312: Steam start permission timed out

- **Means:** background preparation asked whether DZLL may start Steam, and no answer came in time.
- **Try:** start Steam yourself, or press Join and answer the question.
- **Source:** `background_prepare.py`; `window.py`, background Steam consent.

### DZLL-E0313: Steam start permission failed

- **Means:** background preparation could not ask whether DZLL may start Steam.
- **Try:** start Steam yourself, or press Join. Report it with the log file if it repeats.
- **Source:** `background_prepare.py`; `window.py`, background Steam consent.

### DZLL-E0320: Mod download stalled

- **Means:** Steam started downloading the server's mods but made no
  progress for 15 minutes.
- **Try:** open Steam's Downloads page. Check whether downloads are paused,
  and check your disk space and connection. Then press Join again.
- **Source:** `download_watchdog.py`, `timeout_message` (`TimeoutReason.STALLED`).

### DZLL-E0321: Mod download took too long

- **Means:** the download kept going, but much more slowly than its size
  allows for (at least 30 minutes).
- **Try:** check Steam's Downloads page and your connection speed, then press
  Join again. Already downloaded parts are kept.
- **Source:** `download_watchdog.py`, `timeout_message` (`TimeoutReason.CAP_REACHED`).

### DZLL-E0322: Steam did not start the mod download

- **Means:** Steam did not begin downloading the mods within 10 minutes,
  often because it was busy updating DayZ or another game.
- **Try:** let Steam finish what it is doing (see its Downloads page), then
  press Join again.
- **Source:** `download_watchdog.py`, `timeout_message` (`TimeoutReason.STEAM_NOT_STARTED`).

### Mod Manager (E035x–E038x)

### DZLL-E0350: Mod list could not be loaded

- **Means:** Mod Manager could not read your installed mods.
- **Try:** press Refresh in Mod Manager. If it keeps happening, report it with the log file.
- **Source:** `mods_ui.py`, `_apply_load_error`.

### DZLL-E0351: Could not check mods with Steam

- **Means:** Steam did not answer DZLL's check of your Workshop subscriptions. Nothing was changed.
- **Try:** make sure Steam is running and you are logged in, then try again.
- **Source:** `mods_ui.py` (unsubscribe, cleanup and refresh checks).

### DZLL-E0352: Steam closed during unsubscribe

- **Means:** Steam closed or went offline while DZLL was unsubscribing mods. DZLL stopped safely; some mods may still be subscribed.
- **Try:** start Steam, open Mod Manager and check the list again.
- **Source:** `mods_ui.py`, `_show_batch_steam_offline_interruption`.

### DZLL-E0353: Workshop page could not be opened

- **Means:** Steam did not open the mod's Workshop page.
- **Try:** make sure Steam is running, then try again.
- **Source:** `mods_ui.py`, `_open_workshop_page`.

### DZLL-E0360: Repair needs native Steam

- **Means:** Repair Mod needs the native Steam app running, and it was not available.
- **Try:** start native Steam, then press Repair Mod again.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `unsupported_steam`).

### DZLL-E0361: Repair could not unsubscribe the mod

- **Means:** Steam did not accept, or did not finish, unsubscribing the mod during the repair.
- **Try:** check Steam is online, then press Repair Mod again.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `unsubscribe_failed`).

### DZLL-E0362: Repair timed out removing the mod

- **Means:** Steam unsubscribed the mod but did not remove its files in time.
- **Try:** wait a moment, then press Repair Mod again.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `removal_timeout`).

### DZLL-E0363: Repair could not resubscribe the mod

- **Means:** Steam did not subscribe to the mod again after removing it. The mod is not installed now.
- **Try:** subscribe to it in Steam, or press Repair Mod again.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `subscribe_failed`).

### DZLL-E0364: Repair could not reinstall the mod

- **Means:** Steam did not finish downloading the mod again.
- **Try:** check Steam's Downloads page and your free disk space, then press Repair Mod again.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `download_failed`).

### DZLL-E0365: Repair could not confirm the mod

- **Means:** Steam finished, but did not report a final state DZLL could check.
- **Try:** press Refresh in Mod Manager, then Repair Mod again if needed.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `terminal_unresolved`).

### DZLL-E0366: Repaired mod folder missing

- **Means:** Steam reports the mod as ready, but its Workshop folder is missing.
- **Try:** press Repair Mod again. If it repeats, report it with the log file.
- **Source:** `steam_ugc_backend.py`, `repair_ugc_item`; `mods_ui.py`, `_finish_repair` (reason `missing_directory`).

### DZLL-E0367: Repair failed unexpectedly

- **Means:** Something DZLL did not expect went wrong during the repair.
- **Try:** press Repair Mod again. If it keeps happening, report it with the log file.
- **Source:** `mods_ui.py`, repair worker.

### DZLL-E0370: Steam state could not be confirmed for cleanup

- **Means:** DZLL could not confirm that Steam was stopped, so it did not delete any local files.
- **Try:** close Steam fully, then try the cleanup again.
- **Source:** `mods_ui.py`, `_run_batch_local_cleanup`.

### DZLL-E0371: Cleanup check out of date

- **Means:** The Steam subscription check that allowed the cleanup is too old, or the selected mods changed. No files were deleted.
- **Try:** open Mod Manager again and repeat the cleanup.
- **Source:** `mods_ui.py`, `_run_batch_local_cleanup`.

### DZLL-E0372: Steam could not be closed for cleanup

- **Means:** DZLL could not close Steam, or Steam did not close in time, so no local files were deleted.
- **Try:** close Steam yourself, then try the cleanup again.
- **Source:** `mods_ui.py`, `_run_batch_local_cleanup`.

### DZLL-E0373: Local mod files could not be deleted

- **Means:** DZLL could not delete the local files of one or more mods. Its safety checks may have refused a folder.
- **Try:** check the log for the folder and reason, then try again.
- **Source:** `mods_ui.py`, `_run_batch_local_cleanup`; `steam_ugc_backend.py`, `delete_ugc_mod_local_files_after_unsubscribe`.

### DZLL-E0374: Steam could not be restarted after cleanup

- **Means:** The cleanup finished, but DZLL could not start Steam again.
- **Try:** start Steam yourself.
- **Source:** `mods_ui.py`, `_run_batch_local_cleanup`.

### DZLL-E0375: Mod shortcuts could not be removed

- **Means:** the mods were unsubscribed, but DZLL could not remove its links to them in the DayZ folder.
- **Try:** press Refresh in Mod Manager. Leftover links are harmless and are replaced at the next Join.
- **Source:** `mods_ui.py`, batch unsubscribe.

### DZLL-E0380: Steam switch could not check Steam

- **Means:** while switching from Flatpak Steam to native Steam, DZLL could not read Steam's state.
- **Try:** press Retry.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`).

### DZLL-E0381: Flatpak Steam did not close

- **Means:** Flatpak Steam is still running, so DZLL cannot switch to native Steam.
- **Try:** close Flatpak Steam fully, then press Retry or Recheck.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`); `mod_manager_recovery.py`, `wait_for_flatpak_steam_exit`.

### DZLL-E0382: Steam could not be reset for the switch

- **Means:** DZLL could not stop its own Steam helper or Steam check before switching.
- **Try:** press Retry. Restart DZLL if it repeats.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`).

### DZLL-E0383: Steam started again during the switch

- **Means:** Steam was started again before DZLL could start native Steam.
- **Try:** close Steam, then press Retry.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`).

### DZLL-E0384: Flatpak Steam opened instead of native Steam

- **Means:** DZLL tried to start native Steam, but Flatpak Steam opened.
- **Try:** check that native Steam is installed and is the default Steam, then press Retry.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`); `mod_manager_recovery.py`, `wait_for_native_mod_manager_ready`.

### DZLL-E0385: Native Steam could not be started for the switch

- **Means:** DZLL could not start native Steam.
- **Try:** check native Steam is installed, then press Retry.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`).

### DZLL-E0386: Native Steam not ready after the switch

- **Means:** native Steam started but was not signed in and ready in time.
- **Try:** sign in to Steam, then press Retry.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`); `mod_manager_recovery.py`, `wait_for_native_mod_manager_ready`.

### DZLL-E0387: Steam switch failed unexpectedly

- **Means:** something DZLL did not expect went wrong while switching to native Steam.
- **Try:** close Steam, then press Retry. Report it with the log file if it repeats.
- **Source:** `settings_ui.py`, Flatpak Steam switch (`_start_flatpak_mod_manager_recovery`).

## E04xx: Server list, Direct Connect and saved servers

### DZLL-E0401: Server list unavailable

- **Means:** DZLL could not download the server list, and there is no saved
  copy from an earlier start.
- **Try:** check your internet connection, then press Refresh, or use
  Settings → Update Server Database.
- **Source:** `window.py`, `DZLLWindow._finish_db_rows_application`.

### DZLL-E0403: Server list could not be updated

- **Means:** Settings → Update Server Database could not download a new
  server list. DZLL keeps showing the previous list.
- **Try:** check your internet connection, then try again later.
- **Source:** `window.py`, `DZLLWindow._manual_update_server_database`.

### DZLL-E0404: Server list could not be shown

- **Means:** the server list was loaded, but building the list on screen
  failed.
- **Try:** restart DZLL. Report it with the log file if it happens again.
- **Source:** `window.py`, startup row batching.

### DZLL-E0410: Direct Connect could not reach Steam

- **Means:** Direct Connect asks Steam for the server's query port, and
  Steam could not be reached or gave an unusable answer.
- **Try:** check your connection and press TRY AGAIN. You can also enter
  the query port yourself when asked.
- **Source:** `direct_connect.py`, `lookup_query_port`; `direct_connect_ui.py`.

### DZLL-E0411: Server not responding

- **Means:** the server did not answer. It may be offline or restarting.
- **Try:** wait a minute and press TRY AGAIN.
- **Source:** `direct_connect_ui.py`, `DirectConnectUI._on_probe_result`.

### DZLL-E0412: Steam lists a different server

- **Means:** the query port Steam gave belongs to a different server, so
  Steam's entry is out of date.
- **Try:** press TRY AGAIN later, or ask the server owner for the query port.
- **Source:** `direct_connect_ui.py`, `DirectConnectUI._on_probe_result`.

### DZLL-E0413: Server mod list unavailable

- **Means:** the server did not send a complete, readable mod list after
  several tries.
- **Try:** press TRY AGAIN in a moment.
- **Source:** `direct_connect_ui.py`, `DirectConnectUI._on_probe_result`.

### DZLL-E0414: Server uses mods that are not on the Workshop

- **Means:** the server needs mods that are not on the Steam Workshop, so
  DZLL cannot download them.
- **Try:** ask the server owner how to get these mods.
- **Source:** `direct_connect_ui.py`, `mods_blocked_code`.

### DZLL-E0415: Server sent an incomplete mod list

- **Means:** the server's mod list was cut off or arrived incomplete, so
  DZLL cannot be sure which mods it needs.
- **Try:** try again later. This is a problem on the server's side.
- **Source:** `direct_connect_ui.py`, `mods_blocked_code`.

### DZLL-E0416: Server did not send its mod list

- **Means:** the server answered, but did not include its mod list.
- **Try:** try again later. This is a problem on the server's side.
- **Source:** `direct_connect_ui.py`, `mods_blocked_code`.

### DZLL-E0417: Saved server list could not be read

- **Means:** DZLL's saved Direct Connect servers file
  (`~/.config/dzll/custom_servers.json`) is damaged or from a newer DZLL.
  DZLL never overwrites it, so saved servers cannot be changed.
- **Try:** report it with the file attached. Do not delete the file if you
  want to keep your saved servers.
- **Source:** `custom_servers.py`; `direct_connect_ui.py`.

## E05xx: Game launch

### DZLL-E0501: Steam did not accept the launch

- **Means:** DZLL could not hand the game launch to Steam.
- **Try:** make sure Steam is running and logged in, then press Join again.
- **Source:** `window.py`, `DZLLWindow._show_join_launch_error`
  (`SteamLaunchResult.error_kind == "popen"`).

### DZLL-E0502: Launch command could not be built

- **Means:** DZLL could not build the launch command for this server.
- **Try:** press Join again. Report it with the log file if it repeats.
- **Source:** `window.py`, `DZLLWindow._show_join_launch_error`
  (`command_construction` or `invalid_endpoint`).

### DZLL-E0503: DZLL could not watch for DayZ

- **Means:** DayZ may still start, but DZLL cannot follow it, so Server
  Companion and Discord status won't update for this session.
- **Try:** restart DZLL before the next Join.
- **Source:** `window.py`, `DZLLWindow._start_dayz_session_watch`.

### DZLL-E0504: DayZ did not start

- **Means:** DZLL did not see DayZ start within 2 minutes of the launch.
- **Try:** check Steam for a prompt or an error (for example a first-run
  Proton setup or an update), then press Join again.
- **Source:** `window.py`, `DZLLWindow._watch_dayz_session_until_exit`.

## E06xx: Server Companion

### DZLL-E0601: Companion learning not saved (retrying)

- **Means:** saving Server Companion learning failed. DZLL keeps the changes
  and retries at the next safe point.
- **Try:** check free disk space in your home folder.
- **Source:** `companion_restart_phase2_runtime.py`, `Phase2RestartRuntime.pending_notice`.

### DZLL-E0602: Companion learning not saved

- **Means:** saving Server Companion learning failed and is off for this
  run. Existing learning files are untouched.
- **Try:** check free disk space and permissions in `~/.config/dzll`, then
  restart DZLL.
- **Source:** `companion_restart_phase2_runtime.py`, `Phase2RestartRuntime.pending_notice`.

### DZLL-E0603: Companion learning unavailable

- **Means:** restart learning could not start safely, so it is off for this
  run. Browsing and joining still work. Existing files were not used or
  deleted.
- **Try:** restart DZLL. Report it with the log file if it repeats.
- **Source:** `companion_restart_phase2_runtime.py`, `Phase2RestartRuntime.pending_notice`.

### DZLL-E0608: Companion learning file recovered

- **Means:** the learning file could not be read. It was kept as a backup
  (path shown on the card) and learning started fresh.
- **Try:** nothing needed. Attach the backup if you report it.
- **Source:** `companion_restart_phase2_runtime.py`, `Phase2RestartRuntime.pending_notice`.

### DZLL-E0609: Learning blocked for this server

- **Means:** this server's saved learning failed validation and is protected
  from changes. Other servers are not affected.
- **Try:** export the learning data (Settings) for a bug report, or delete
  this server's learning with the bin button in the panel.
- **Source:** `server_companion_ui.py`, `LEARNING_BLOCKED_TOOLTIP`.

### DZLL-E0620: Learning export failed

- **Means:** the learning data could not be exported or the export file
  could not be written. Nothing was changed.
- **Try:** choose a folder that is writable and has free space, then try again.
- **Source:** `companion_learning_transfer_ui.py`, `choose_export` / `_present_export_dialog`.

### DZLL-E0621: Export destination is not a local file

- **Means:** the chosen destination is not a file on this computer.
- **Try:** choose a folder on this computer.
- **Source:** `companion_learning_transfer_ui.py`, `_present_export_dialog`.

### DZLL-E0631: Selected learning file failed validation

- **Means:** the chosen file is not a valid DZLL learning export, or it could
  not be read. The exact reason is in the log file.
- **Try:** choose a file created by DZLL's Export.
- **Source:** `companion_learning_transfer.py`, `validate_external_learning_bytes`.

### DZLL-E0632: Learning import could not be staged

- **Means:** the replacement could not be prepared.
- **Try:** check free disk space in `~/.config/dzll`, then try again.
- **Source:** `companion_learning_transfer_ui.py`, `_staging_finished`.

### DZLL-E0633: Learning import could not be confirmed

- **Means:** the file was valid, but the confirmation could not be shown.
- **Try:** try again.
- **Source:** `companion_learning_transfer_ui.py`, `_validation_complete`.

### DZLL-E0634: Learning import action failed

- **Means:** a step of the import (file chooser, opening or checking the
  file, or a button action) failed unexpectedly.
- **Try:** try again. Report it with the log file if it repeats.
- **Source:** `companion_learning_transfer_ui.py`.

### DZLL-E0635: Pending learning import could not be cancelled

- **Means:** the staged replacement could not be removed.
- **Try:** try again, or restart DZLL.
- **Source:** `companion_learning_transfer_ui.py`, `cancel_pending`.

### DZLL-E0636: Pending learning import not applied

- **Means:** at startup the staged replacement could not be read or
  applied. The current learning database was left unchanged.
- **Try:** import the file again. Report it with the log file if it repeats.
- **Source:** `window.py`, `_server_companion_import_startup_notice`.

### DZLL-E0637: Learning import rolled back

- **Means:** the replacement could not be installed, so the previous
  learning database was restored.
- **Try:** import the file again. Report it with the log file if it repeats.
- **Source:** `window.py`, `_server_companion_import_startup_notice`.

### DZLL-E0638: Learning import rollback failed

- **Means:** the replacement failed and the previous database could not be
  verified, so learning is off for this run.
- **Try:** report it with the log file before changing anything in
  `~/.config/dzll`.
- **Source:** `window.py`, `_server_companion_import_startup_notice`.

### DZLL-E0640: Learning deletion could not be staged

- **Means:** the deletion could not be prepared, so no learning data was
  deleted.
- **Try:** check free disk space in `~/.config/dzll`, then try again.
- **Source:** `companion_learning_transfer_ui.py`, `_deletion_staged`.

### DZLL-E0641: Learning deletion not completed

- **Means:** a staged deletion could not be read or completed at startup.
  DZLL tries again at the next start.
- **Try:** restart DZLL. Report it with the log file if it repeats.
- **Source:** `window.py`, `_server_companion_import_startup_notice`.

### DZLL-E0642: Learning deletion and import both pending

- **Means:** a learning deletion and a database replacement were both
  waiting, so neither was applied.
- **Try:** cancel the pending replacement in Settings, then restart DZLL.
- **Source:** `window.py`, `_server_companion_import_startup_notice`.

### DZLL-E0650: No alert sound player

- **Means:** neither `ffplay` (FFmpeg) nor `mpg123` is installed, or it
  could not be started, so alerts are silent.
- **Try:** install FFmpeg (or mpg123) with your package manager.
- **Source:** `server_companion_audio.py`, `play_alert_sound`.

### DZLL-E0651: Alert sound file missing

- **Means:** the selected alert sound, and the default one, are missing
  from the DZLL installation.
- **Try:** reinstall DZLL.
- **Source:** `server_companion_audio.py`, `play_alert_sound`.

## E07xx: Updates

### DZLL-E0701: Update check failed

- **Means:** DZLL could not reach GitHub to check for updates.
- **Try:** check your connection and try again later.
- **Source:** `window.py`, manual update check.

### DZLL-E0702: No update package for this system

- **Means:** the new release has no package for your system (for example
  your Fedora version).
- **Try:** use OPEN RELEASE PAGE and install manually, or wait for a later
  release.
- **Source:** `update_package.py`.

### DZLL-E0703: Release is incomplete or unreadable

- **Means:** the release is missing a file DZLL needs (for example the
  checksum file or signature), or GitHub sent something unexpected.
- **Try:** try again later. Report it if it repeats.
- **Source:** `update_package.py`.

### DZLL-E0704: Update download failed

- **Means:** the download failed, was interrupted or was redirected
  somewhere unexpected.
- **Try:** check your connection, then TRY AGAIN.
- **Source:** `update_package.py`.

### DZLL-E0705: Update could not be saved

- **Means:** the download could not be written to `~/.cache/dzll/updates`.
- **Try:** check free disk space in your home folder, then TRY AGAIN.
- **Source:** `update_package.py`.

### DZLL-E0706: Release signature could not be checked

- **Means:** DZLL could not check the release signature, for example
  because `gpgv` is not installed.
- **Try:** install `gpgv` (it comes with GnuPG; on Debian and Ubuntu the package is `gpgv`), then TRY AGAIN.
- **Source:** `update_package.py`.

### DZLL-E0707: Release signature not valid

- **Means:** the release is not signed by the DZLL release key. DZLL refuses
  to install it.
- **Try:** do not install it manually. Report it.
- **Source:** `update_package.py`.

### DZLL-E0708: Downloaded update failed its checks

- **Means:** the downloaded package was unreadable, the wrong size, did not
  match its checksum, or was not the expected DZLL version. It was not used.
- **Try:** TRY AGAIN. Report it if it repeats.
- **Source:** `update_package.py`.

### DZLL-E0709: Unexpected update download error

- **Means:** something unexpected went wrong while preparing the update.
- **Try:** TRY AGAIN, or use OPEN RELEASE PAGE. Report it with the log file.
- **Source:** `update_ui.py`, `start_update` worker.

### DZLL-E0710: Update changed before install

- **Means:** the downloaded package changed between download and install,
  so it was not used.
- **Try:** TRY AGAIN.
- **Source:** `update_ui.py`, `show_result`.

### DZLL-E0711: System could not approve the update install

- **Means:** your system's approval prompt (polkit) is missing or not
  available.
- **Try:** copy the command shown and run it in a terminal.
- **Source:** `update_ui.py`, `show_result`.

### DZLL-E0712: Package manager reported an error

- **Means:** the package manager failed while installing the update.
- **Try:** copy the command shown and run it in a terminal to see the error.
  The details file path is shown on the card.
- **Source:** `update_ui.py`, `show_result`.

## E09xx: Unexpected errors

### DZLL-E0901: Unexpected error while preparing mods

- **Means:** something DZLL did not expect went wrong while preparing a Join
  or a background download.
- **Try:** try again. If it keeps happening, report it with the log file,
  which has the technical details.
- **Source:** `join_prepare.py`, `_unexpected_preparation_error`;
  `window.py`, `unexpected_join_error_text`.
