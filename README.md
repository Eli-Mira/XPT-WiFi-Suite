# XPT Wi-Fi Suite

Cross-platform Wi-Fi intelligence dashboard — scan networks, pull saved credentials, and decode Wi-Fi QR codes from screenshots, from one codebase.

## Platforms

| Platform | Scan backend | Credentials backend |
|---|---|---|
| Windows 10/11 | `WlanScan` + `WlanGetNetworkBssList` (locale-independent, ctypes) | `WlanGetProfile` + `WLAN_PROFILE_GET_PLAINTEXT_KEY`, XML parsed (auto UAC elevation) |
| Android (Kivy APK) | `WifiManager.getScanResults()` via pyjnius | root → Wi-Fi QR from screenshot |
| Android (Termux script) | `termux-wifi-scaninfo` → `cmd wifi` (Shizuku) → `iwlist` | tiered fallbacks |
| Linux | `nmcli` | — |
| macOS | `airport` | — |

The engine imports no Kivy symbols; all blocking work runs on a worker thread and returns through `Clock.schedule_once`.

## Features

- Live network scan with signal, band, channel and security info
- Export saved Windows Wi-Fi passwords (plaintext, with elevation)
- Decode Wi-Fi QR codes from screenshots (Windows QR API / optional OpenCV / Android 13+ media)
- Rate-limited Android scanning (4 foreground scans per 120 s window) to respect platform throttling

## Install

See **[INSTALL.md](INSTALL.md)**.

## Build

- **Windows exe**: see the "Windows exe" section of INSTALL.md (PyInstaller, `--onedir --windowed --uac-admin`).
- **Android APK**: see the "Android APK" section of INSTALL.md (buildozer; the included `buildozer.spec` is ready to use — run it on Linux or WSL, not Windows).

## Repo layout

```
xpt_wifi_suite.py   # the whole app: engine + UI, single file
buildozer.spec      # ready-to-use Android build config
run_windows.bat     # one-click Windows launcher (creates venv, installs deps, runs)
INSTALL.md          # installation guide for every platform
packaging-notes.txt # original packaging notes from the author
```

## License

MIT — see [LICENSE](LICENSE).
