# XPT Wi-Fi Suite

Cross-platform Wi-Fi intelligence dashboard — scan networks, pull saved credentials, and decode Wi-Fi QR codes from screenshots, from one codebase.

![Dashboard preview](https://img.shields.io/badge/license-MIT-green.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Android-lightgrey.svg)
![Kivy](https://img.shields.io/badge/framework-Kivy-orange.svg)

## Overview

XPT Wi-Fi Suite is a cross-platform tool for Wi-Fi network discovery and analysis. It works on:

- **Windows 10/11** — native WLAN API integration
- **Linux** — Kivy-based UI with platform-appropriate scan backends
- **Android** — APK built with Buildozer, using `wlan` APIs and optional Termux integration

## Platforms

| Platform | Scan backend | Saved credentials |
|---|---|---|
| Windows 10/11 | Native WLAN API (`WlanScan` + `WlanGetNetworkBssList`) | Native WLAN API (`WlanGetProfile`) |
| Linux | `nmcli dev wifi list` | `nmcli` saved connections (NetworkManager) |
| macOS | `airport -s` | — |
| Android (APK) | `pyjnius` / `WifiManager.getScanResults()` | — (Termux script mode can use `termux-wifi-connectioninfo`) |
| Android (Termux script) | `termux-wifi-scaninfo` → `cmd wifi` (Shizuku) → `iwlist` | `termux-wifi-connectioninfo` / `nmcli` where available |

## Quick Start

### Windows (recommended)

**Option A: Using the Windows launcher (easiest)**

1. Download `XPT-WiFi-Suite-Windows.zip` from the [Releases page](https://github.com/Eli-Mira/XPT-WiFi-Suite/releases).
2. Right-click the zip → *Extract All*.
3. Double-click `run_windows.bat` — this creates a virtual environment, installs Kivy, and runs the app.

**Option B: From source with Git**

```powershell
git clone https://github.com/Eli-Mira/XPT-WiFi-Suite.git
cd XPT-WiFi-Suite
.\run_windows.bat
```

**Option C: Manual setup (Windows)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install kivy
# optional: QR decoding from screenshots
pip install opencv-python
python xpt_wifi_suite.py
```

### Linux

```bash
git clone https://github.com/Eli-Mira/XPT-WiFi-Suite.git
cd XPT-WiFi-Suite
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install kivy
# optional: QR decoding
pip install opencv-python
python xpt_wifi_suite.py
```

### Android (APK)

The APK is built with [Buildozer](https://buildozer.readthedocs.io/) inside a WSL/Ubuntu environment. See `build_apk.sh` for the build script.

A pre-built APK is available on the [Releases page](https://github.com/Eli-Mira/XPT-WiFi-Suite/releases).

**Important:** The APK uses `pyjnius` for Android Wi-Fi scanning. On Android 13+, grant **Photos/Media permission** for screenshot-based QR decoding to work (`READ_MEDIA_IMAGES`).

## Features

- **Network scanning** — discover nearby Wi-Fi networks with signal strength, frequency, and encryption info
- **Saved credentials** — retrieve stored Wi-Fi passwords where the platform allows it (Windows via WLAN API, Linux via NetworkManager/nmcli)
- **QR code decoding** — decode Wi-Fi QR codes from screenshots (requires `opencv-python` on desktop)
- **Cross-platform** — single Python/Kivy codebase with platform-specific backends for Windows, Linux, macOS, Android APK, and Termux script mode

## Building from Source

### Windows

See `run_windows.bat` — it automates venv creation and Kivy installation.

### Android APK

The project includes a `buildozer.spec` configuration. To build:

1. Install Buildozer: `pip install buildozer`
2. Set up a WSL Ubuntu environment
3. Run: `bash build_apk.sh`

The APK will be output to `bin/` directory inside your WSL home.

## License

MIT — see [LICENSE](LICENSE) for details.

## Credits

Built with [Kivy](https://kivy.org) for cross-platform UI, using Windows WLAN API, `pyjnius` for Android, and `termux-wifi-scaninfo` as a Termux fallback.

---

*For support, open an issue on the [GitHub repository](https://github.com/Eli-Mira/XPT-WiFi-Suite/issues).*