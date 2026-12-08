# 🧠 DZLL (DayZ Linux Launcher) — Python Version

A native Linux launcher for DayZ. Required mods are prepared through the native Steam Client Workshop/UGC integration; SteamCMD fallback support has been removed.

🌐 Website: https://dzllauncher.uk/

Join the DZLL Discord for help, feedback, testing, and community discussion: https://discord.gg/vhd6SbvAqS

![DZLL main launcher screen](src/dzll_launcher/images/dzll_main_screen.png)

---

## 📦 Requirements

- 64-bit x86_64 Linux (packages are provided for Fedora 44 and 45, Ubuntu 24.04 and 26.04, Debian 13, and Arch Linux; other distributions may use the source install below)
- Python 3.12 or newer
- GTK 4.14 or newer (with its Python bindings, PyGObject)
- Native Steam (with DayZ installed)
- Flatpak Steam is unsupported — use native Steam
- DayZ must have been launched at least once to create the files DZLL needs
- Steam Client Workshop/UGC is the supported path for preparing and downloading required mods
- DZLL does not store your Steam password

---

## 🚀 Install DZLL

Prebuilt packages are provided in the GitHub release for Fedora 44 and 45
x86_64 (RPM), Ubuntu 24.04 LTS, Ubuntu 26.04 LTS and Debian 13 amd64 (one DEB;
Debian 12 is not supported), and Arch Linux x86_64. Verify downloads with
`SHA256SUMS` before installing. The Fedora source RPM is for rebuilding the
Fedora package. Distribution package installation is preferred where available;
the source installation steps below are for users installing from a source
archive.

### 🔐 Release signing key

Every release from v0.6.0 includes `SHA256SUMS.asc`, a signature of
`SHA256SUMS` made with the DZLL release signing key:

> **DZLL Release Signing** (Ed25519)
>
> **Fingerprint: `77FC FE27 CEFB 4BC4 024B  C6AD 46D9 8116 BBFF 886A`**

DZLL's in-app updater checks this signature itself and refuses any update that
is not signed by this key. To verify a manual download, put the downloaded
packages, `SHA256SUMS` and `SHA256SUMS.asc` in one folder and run:

```sh
curl -LO https://raw.githubusercontent.com/Berry-Dingle/DayZ-Linux-Launcher/main/src/dzll_launcher/keys/dzll-release.gpg
gpg --show-keys dzll-release.gpg
gpgv --keyring ./dzll-release.gpg SHA256SUMS.asc SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS
```

`gpg --show-keys` must print the fingerprint above (without the spaces), and
`gpgv` must report `Good signature from "DZLL Release Signing"`. If the
fingerprint ever differs, do not install the download.

### 🔄 In-app updates

From v0.6.0, when DZLL was installed from one of the packages above, the update
notice installs new versions for you: DZLL downloads the right package, checks
its signature and checksums, and your system asks you to approve the install.
DZLL then closes, installs the update and reopens. Other installs (source, Fedora
Atomic) open the release page instead.

## 🛠️ Source Install Guide (Step-by-Step)

**Follow everything in order — do not skip steps.**

---

## 🧩 1. Install system packages

These install GTK + Python bindings (required for the UI).

### 🟥 Fedora / Nobara / Bazzite

```bash
sudo dnf install python3 python3-pip python3-gobject gtk4
```

### 🟧 Ubuntu / Debian / Mint / Pop!_OS

```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv python3-gi python3-gi-cairo gir1.2-gtk-4.0
```

### 🟦 Arch / EndeavourOS / CachyOS

```bash
sudo pacman -Syu
sudo pacman -S python python-pip python-gobject gtk4
```

### 🟩 openSUSE

```bash
sudo zypper refresh
sudo zypper install python3 python3-pip python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-4_0 libgtk-4-1
```

---

## 📁 2. Extract DZLL

```bash
mkdir -p ~/DayZLinuxLauncher
cd ~/DayZLinuxLauncher

# Replace with the downloaded tagged source archive path
tar -xzf ~/Downloads/dzll-tagged-source.tar.gz

cd DayZ-Linux-Launcher-0.6.0-rc1
```

---

## 🐍 3. Create Python virtual environment

⚠️ **IMPORTANT:** we use `--system-site-packages` so GTK works properly

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
```

---

## 📦 4. Install Python dependencies

```bash
python -m pip install --upgrade pip setuptools wheel
python -m pip install -r requirements.txt
```

---

## 📦 5. Install DZLL (editable mode)

This makes the package runnable correctly.

```bash
python -m pip install -e .
```

---

## 🧪 6. Verify everything works

```bash
python - <<'PY'
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk
print("✅ Required dependencies OK")
PY
```

`pypresence` does not need to be installed separately for normal use. DZLL includes a bundled Rich Presence fallback. To test an external/system `pypresence` provider instead, install the optional `discord-system` extra or uncomment the optional line in `requirements.txt`.

If you see `✅ Required dependencies OK`, continue.

---

## 🎮 7. Install Steam (if not already installed)

### Fedora

```bash
sudo dnf install steam
```

*(May require RPM Fusion enabled)*

### Ubuntu / Debian

```bash
sudo apt install steam-installer
```

### Arch

```bash
sudo pacman -S steam
```

Launch Steam once and install **DayZ**, then launch DayZ at least once before continuing.

---

## 🚀 8. Launch DZLL

```bash
source .venv/bin/activate
python -m dzll_launcher
```

---

## ⚙️ First Launch Setup (IMPORTANT)

When DZLL opens:

- Do **NOT** change settings yet
- Just try joining a server first

DZLL should:

- use native Steam to check and download required Workshop mods
- auto-detect the DayZ Steam library and Workshop paths
- launch DayZ

---

## 🧠 How DZLL Works

When you click **Join**:

1. Reads server mod list
2. Uses the Steam Client Workshop backend to check and download required mods
   - If DZLL has to start Steam, it waits while Steam starts, updates itself
     or waits for you to log in (up to 15 minutes).
   - If Steam is busy with something else first (verifying DayZ, updating
     another game or Proton), DZLL shows "Waiting for Steam…" with what Steam
     is doing, and the mods download after it.
   - DZLL stops waiting, and says why, if Steam doesn't start the mods within
     10 minutes, makes no download progress for 15 minutes, or takes far
     longer than the download size needs.
3. Creates symlinks into DayZ Launcher watch folder
4. Updates preset (`dayz.defaultpreset2`)
5. Launches DayZ via Steam
6. If **Close DZLL on Launch** is on (Settings > Launch), DZLL closes once
   DayZ itself has started. If DayZ doesn't start, DZLL stays open.

### 🔌 Direct Connect

To join a server that isn't in the server list, click the **Direct Connect** icon (the plug, just before the refresh icon at the top of the sidebar) and enter its `IP:Port` (the game port).

- DZLL asks Steam for the server's query port. If Steam has no record of the server, DZLL asks you for it.
- DZLL checks it is the right server, reads its mod list, shows its name and asks you to confirm before the normal Join.
- Mods the server lists without a Workshop ID can't be downloaded. DZLL names them on the card and joins with the server's other mods; most servers don't need them. A server that sends an incomplete mod list can't be joined this way.
- Once DayZ starts, the server is saved and, if you ticked **Add to favourites**, shown in your favourites with a **blue** star. Yellow stars stay above blue ones when favourites are pinned or shown.
- Joining a saved server, or downloading its mods in the background, checks it and its mods again first.
- Clicking a blue star asks whether to **hide** the server (its details are kept) or **forget** it. Saved servers are in `~/.config/dzll/custom_servers.json`.

---

## 🧪 Troubleshooting

### 🔎 Error codes and the log file

When something fails, DZLL shows an error code such as `DZLL-E0401`. Look it
up in [docs/ERROR_CODES.md](docs/ERROR_CODES.md) to see what it means and
what to try.

DZLL writes a log to `~/.local/state/dzll/dzll.log` (it keeps up to three
files of about 1 MB each). Your home folder appears in it as `~`, so your user
name is not included; the addresses of servers you used are. When you report
a problem, include the error code, your DZLL version and the log file.

### ❌ Mods not loading / kicked from server

Likely causes:

- broken mod (DZLL should auto-fix)
- Steam not running or not logged in
- Workshop path wrong

Try:

- leave settings blank (use autodetect)
- make sure native Steam is running and logged in
- rejoin server

---

### ❌ Mod download stopped with a message about Steam

DZLL stops a mod download when Steam doesn't start it, stops making progress,
or Steam doesn't finish starting. The message says which.

Try:

- open Steam's **Downloads** page and check nothing is paused
- finish any Steam login or update window
- press **Join** again

---

### ❌ GTK / gi import errors

You likely missed system packages.

Reinstall your distro section above.

DZLL needs **GTK 4.14+**. Check the version with:

```bash
python3 -c "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk; print(Gtk.get_major_version(), Gtk.get_minor_version())"
```

Older releases such as Debian 12 (GTK 4.8) are not supported.

---

### ❌ Python version too old

```bash
python3 --version
```

Must be **3.12+**

---

### ❌ Steam launches but does not join server

Make sure DayZ has been launched at least once from Steam.

This creates required launcher files DZLL depends on.

---

## 🧼 Resetting DZLL safely

DZLL Reset button:

- resets settings only ✅
- does **NOT** delete mods or files ❌

To fully wipe DZLL state manually:

```bash
rm -rf ~/.config/dzll ~/.cache/dzll ~/.local/share/dzll ~/.local/state/dzll
```

---

## 💬 Final Notes

- Autodetect is preferred and safer
- Reset is non-destructive and safe to use

---

## Community / Support

## Licence

DZLL is free, source-available community software under the DZLL Community
Source Licence v1.0.

The source is public for inspection, auditing, and community improvement. DZLL
may not be sold, paywalled, monetised, bundled into paid services, or used for
paid server promotion, paid placement, advertising, affiliate schemes, or
referral schemes.

Modified versions must remain free, include the licence, keep attribution, and
clearly state that they are unofficial. See [LICENSE](LICENSE) for the full
terms.

### Third-Party Components

DZLL includes a modified vendored snapshot of
[python-a2s](https://github.com/Yepoleb/python-a2s), which is licensed under the
MIT License. Its licence and notice are included at
[`src/dzll_launcher/a2s/LICENSE`](src/dzll_launcher/a2s/LICENSE) and
[`src/dzll_launcher/a2s/NOTICE`](src/dzll_launcher/a2s/NOTICE). python-a2s is
not covered by the DZLL Community Source Licence.

DZLL also includes an unmodified vendored snapshot of
[pypresence 4.6.1](https://github.com/qwertyquerty/pypresence/tree/v4.6.1),
which is licensed under the MIT License. Its licence and notice are included at
[`src/dzll_launcher/vendor/pypresence/LICENSE`](src/dzll_launcher/vendor/pypresence/LICENSE)
and
[`src/dzll_launcher/vendor/pypresence/NOTICE`](src/dzll_launcher/vendor/pypresence/NOTICE).
pypresence is not covered by the DZLL Community Source Licence.

### Server Data

The server database DZLL downloads includes server location data derived from
GeoLite Data. This product includes GeoLite Data created by MaxMind, available
from [https://www.maxmind.com](https://www.maxmind.com). City names come from
[GeoNames](https://www.geonames.org), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Disclaimer

DZLL is an independent community project and is not affiliated with, endorsed
by, sponsored by, or authorized by Bohemia Interactive a.s.

Bohemia Interactive, DAYZ, and all associated logos and designs are trademarks
or registered trademarks of Bohemia Interactive a.s. All other trademarks are
the property of their respective owners.
