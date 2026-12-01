# XPT Wi-Fi Suite — Installation Guide

## Windows 10/11 (end user, no git)

1. Download **`XPT-WiFi-Suite-Windows.zip`** from the repo's Releases page (or the one-line download in the release notes).
2. Right-click the zip → *Extract All*.
3. Double-click **`run_windows.bat`**.
   - First run creates a private Python venv and installs `kivy` automatically (needs internet, one time).
   - The app then launches and asks for UAC elevation when you use the credential-export feature.
4. Optional: `pip install opencv-python` inside the same venv to enable OpenCV QR decoding (the Windows QR API already works without it).

Requirements: Python 3.9–3.13 on PATH (Kivy has no wheels for 3.14 yet — the launcher picks the newest compatible Python it can find). If no compatible Python is found, install Python 3.12 from python.org and tick *Add to PATH*.

## Windows (from source)

```powershell
git clone <repo-url>
cd XPT-WiFi-Suite
python -m venv .venv
.venv\Scripts\activate
pip install kivy
python xpt_wifi_suite.py
```

Optional: `pip install opencv-python` for QR decoding.

## Windows exe (packaging)

```powershell
pip install pyinstaller kivy
pyinstaller --noconfirm --onedir --windowed --uac-admin --name XPT-WiFi-Suite xpt_wifi_suite.py
```

`--uac-admin` embeds a manifest that always requests elevation, so `is_admin()` is True and key extraction just works. Use `--onedir`, not `--onefile` — onefile unpacks Kivy's data files to temp on every launch, adding several seconds and a real failure mode on locked-down machines. Ship the whole `dist/XPT-WiFi-Suite/` folder.

## Android APK (buildozer)

Needs Linux or WSL — buildozer does not run on Windows natively.

```bash
pip install buildozer cython
buildozer -v android debug
```

A ready-to-use `buildozer.spec` is included in the repo — drop your code into a folder with `buildozer.spec` and run the command above. The APK lands in `bin/`.

Key spec settings (already set):

```ini
requirements = python3,kivy,pyjnius
android.permissions = ACCESS_FINE_LOCATION,ACCESS_COARSE_LOCATION,ACCESS_WIFI_STATE,CHANGE_WIFI_STATE,ACCESS_NETWORK_STATE,READ_MEDIA_IMAGES
android.api = 33
android.minapi = 24
android.archs = arm64-v8a,armeabi-v7a
```

On first launch the APK asks for location permission itself. `READ_MEDIA_IMAGES` lets `newest_screenshot()` see your screenshots on Android 13+ — without it the DECODE SCREENSHOT button reports "No screenshot" and the HOW TO sheet appears. Leave `opencv` out of the APK (huge wheel); decode by eye instead.

## Android (Termux script, no APK)

```bash
pkg install python
pip install kivy
python xpt_wifi_suite.py
```

Scan uses `termux-wifi-scaninfo` → `cmd wifi` (Shizuku) → `iwlist` in that order. Install `termux-api` (`pkg install termux-api` + the Termux:API app) for the first backend.

## Linux / macOS

```bash
pip install kivy
python xpt_wifi_suite.py
```

Linux scans via `nmcli` (install `network-manager` if missing); macOS uses the built-in `airport` utility.

## Troubleshooting

- **Garbage SSIDs on Windows**: the `WLAN_*` struct layouts are ABI-sensitive; `_WLAN_BSS_ENTRY` field order is the first suspect — check it against `wlanapi.h`.
- **Stale scan results on Windows**: `WlanGetNetworkBssList` returns cached data if `WlanScan` hasn't completed (the 2.5 s settle is intentional — don't remove it).
- **APK shows "No screenshot"**: grant Photos/media permission (Android 13+ needs `READ_MEDIA_IMAGES`).
