# XPT Wi-Fi Suite

Cross-platform Wi-Fi intelligence dashboard — scan networks, inspect saved credentials, and decode Wi-Fi QR codes from screenshots, from one Python/Kivy codebase.

![License](https://img.shields.io/badge/license-MIT-green.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS%20%7C%20Android-lightgrey.svg)
![Framework](https://img.shields.io/badge/framework-Kivy-orange.svg)

## Overview

XPT Wi-Fi Suite is a cross-platform Wi-Fi intelligence tool with a shared Kivy UI and platform-specific backends:

- **Windows 10/11** — native WLAN API scanning and saved-profile credential extraction.
- **Linux / macOS** — scan via platform tools (`nmcli`, `airport`).
- **Android APK** — native scan via `pyjnius` / `WifiManager.getScanResults()`.
- **Android (Termux script mode)** — scan via `termux-wifi-scaninfo`, `cmd wifi` (Shizuku), or `iwlist` fallbacks.

> **Private repository:** this repo is private. Downloading release assets with `gh` requires `gh auth login` (or a `GH_TOKEN` with repo access).

## One-line downloads

### Windows (release zip)

```powershell
gh release download v1.0.0 --repo Eli-Mira/XPT-WiFi-Suite -p "XPT-WiFi-Suite-Windows.zip" -D . --clobber
```

After downloading, extract and run:

```powershell
Expand-Archive -Path .\XPT-WiFi-Suite-Windows.zip -DestinationPath .\XPT-WiFi-Suite -Force; cd .\XPT-WiFi-Suite; .\run_windows.bat
```

### Android (APK)

```powershell
gh release download v1.0.0 --repo Eli-Mira/XPT-WiFi-Suite -p "xptwifi-1.0-arm64-v8a_armeabi-v7a-debug.apk" -D . --clobber
```

Install on a connected device with ADB:

```powershell
adb install -r .\xptwifi-1.0-arm64-v8a_armeabi-v7a-debug.apk
```

> If you prefer `curl`, authenticate with a GitHub token that has repo access:
> Windows zip (asset 818917997): `curl -L -H "Authorization: token $env:GITHUB_TOKEN" -H "Accept: application/octet-stream" "https://api.github.com/repos/Eli-Mira/XPT-WiFi-Suite/releases/assets/818917997" -o XPT-WiFi-Suite-Windows.zip`
> Android APK (asset 820294813): `curl -L -H "Authorization: token $env:GITHUB_TOKEN" -H "Accept: application/octet-stream" "https://api.github.com/repos/Eli-Mira/XPT-WiFi-Suite/releases/assets/820294813" -o xptwifi-1.0-arm64-v8a_armeabi-v7a-debug.apk`

## Features

- **Network scanning** — discover nearby Wi-Fi networks with SSID, BSSID, signal, channel/frequency, and security details.
- **Saved credentials** — retrieve stored Wi-Fi passwords where the platform allows it (Windows WLAN profile API; Linux NetworkManager/nmcli).
- **QR code decoding** — decode Wi-Fi QR codes from screenshots (`opencv-python` optional on desktop).
- **Cross-platform** — single codebase with platform-specific backends for Windows, Linux, macOS, Android APK, and Termux script mode.
- **Clean separation** — engine imports no Kivy symbols; blocking work runs on worker threads and returns through `Clock.schedule_once`.

## Platform support

| Platform | Scan backend | Saved credentials | Notes |
|---|---|---|---|
| Windows 10/11 | `WlanScan` + `WlanGetNetworkBssList` (WLAN API) | `WlanGetProfile` (plaintext key, admin/UAC) | Locale-independent native API. |
| Linux | `nmcli dev wifi list` | `nmcli` / NetworkManager saved connections | Requires Wi-Fi scan permissions. |
| macOS | `airport -s` | — | Airport utility path varies by macOS version. |
| Android (APK) | `WifiManager.getScanResults()` via `pyjnius` | — | Requires location permission; `READ_MEDIA_IMAGES` for screenshot QR decode on Android 13+. |
| Android (Termux) | `termux-wifi-scaninfo` → `cmd wifi` (Shizuku) → `iwlist` | `termux-wifi-connectioninfo` / `nmcli` where available | Run as script inside Termux, not inside APK. |

## Quick start

### Windows (recommended)

**Option A — one-line download (requires `gh` auth):**

```powershell
gh release download v1.0.0 --repo Eli-Mira/XPT-WiFi-Suite -p "XPT-WiFi-Suite-Windows.zip" -D . --clobber
Expand-Archive -Path .\XPT-WiFi-Suite-Windows.zip -DestinationPath .\XPT-WiFi-Suite -Force
cd .\XPT-WiFi-Suite
.\run_windows.bat
```

**Option B — from source:**

```powershell
git clone https://github.com/Eli-Mira/XPT-WiFi-Suite.git
cd XPT-WiFi-Suite
.\run_windows.bat
```

**Option C — manual setup:**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install kivy
# optional: QR decoding from screenshots
pip install opencv-python
python xpt_wifi_suite.py
```

> Use Python 3.9–3.13. Kivy wheels are not available for Python 3.14 yet. `run_windows.bat` auto-detects a compatible version via the `py` launcher.

### Linux

```bash
git clone https://github.com/Eli-Mira/XPT-WiFi-Suite.git
cd XPT-WiFi-Suite
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install kivy
# optional
pip install opencv-python
python xpt_wifi_suite.py
```

### Android

- **APK:** download the prebuilt APK from [Releases](https://github.com/Eli-Mira/XPT-WiFi-Suite/releases/tag/v1.0.0) or use the one-liner above. Grant location/Wi-Fi permissions on first launch; grant Photos/Media on Android 13+ for screenshot QR decoding.
- **Termux script mode:** install Termux + Termux:API, then run `python main.py` from the repo. See [INSTALL.md](INSTALL.md#option-c-run-as-termux-script).

## Building

### Windows executable (PyInstaller)

```powershell
pip install pyinstaller kivy
pyinstaller --noconfirm --onedir --windowed --uac-admin --name XPT-WiFi-Suite xpt_wifi_suite.py
```

Use `--onedir`, not `--onefile`: onefile unpacks Kivy data files to temp on every launch and adds startup cost/failure modes. Ship the whole `dist/XPT-WiFi-Suite/` folder.

### Android APK (Buildozer / WSL)

Buildozer requires Linux or WSL (not native Windows). The included `buildozer.spec` is configured for this project.

```bash
pip install buildozer cython
buildozer -v android debug
```

Or use the helper script:

```bash
bash build_apk.sh
```

The APK lands in `bin/`. The `READ_MEDIA_IMAGES` permission is required on Android 13+ for screenshot QR decoding.

## Project structure

```text
XPT-WiFi-Suite/
├── .gitignore
├── INSTALL.md              # Detailed installation guide
├── LICENSE                 # MIT license
├── README.md               # This file
├── build_apk.sh            # Buildozer APK helper (WSL/Linux)
├── buildozer.spec          # Android build configuration
├── main.py                 # Android/launcher entry point
├── packaging-notes.txt     # Packaging notes
├── run_windows.bat         # Windows launcher (venv + deps + run)
└── xpt_wifi_suite.py       # Main app: engine + Kivy UI + platform backends
```

## Notes for maintainers

- `WLAN_*` struct layouts are ABI-sensitive. If a scan returns garbage SSIDs on a future Windows build, check `_WLAN_BSS_ENTRY` field order against `wlanapi.h` first.
- `WlanGetNetworkBssList` can return cached data if `WlanScan` has not completed; the 2.5s settle delay is intentional — do not remove it.

## License

MIT — see [LICENSE](LICENSE).

## Credits

Built with [Kivy](https://kivy.org). Windows scanning uses the native WLAN API; Android APK scanning uses `pyjnius`; Termux script mode uses `termux-wifi-scaninfo` / Shizuku / `iwlist` fallbacks.
