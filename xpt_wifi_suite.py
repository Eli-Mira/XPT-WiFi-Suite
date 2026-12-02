#!/usr/bin/env python3
"""XPT Wi-Fi Suite - cross-platform Wi-Fi intelligence dashboard.

Backends by platform
--------------------
Windows 10/11
    scan        WlanScan + WlanGetNetworkBssList (locale-independent)
    credentials WlanGetProfile + WLAN_PROFILE_GET_PLAINTEXT_KEY, XML parsed
                (UAC elevation required, requested automatically)
Android (Kivy APK)
    scan        WifiManager.getScanResults via pyjnius
    credentials tiered: root -> QR from screenshot
Android (Termux script)
    scan        termux-wifi-scaninfo -> cmd wifi (Shizuku) -> iwlist
Linux / macOS
    scan        nmcli / airport

The engine imports no Kivy symbols. All blocking work runs on a worker
thread and returns through Clock.schedule_once.

License: MIT
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Any

# --------------------------------------------------------------------------
# Platform detection
# --------------------------------------------------------------------------
IS_WINDOWS = platform.system() == "Windows"
IS_MACOS = platform.system() == "Darwin"
IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "")
IS_ANDROID = IS_TERMUX or "ANDROID_ROOT" in os.environ
IS_LINUX = platform.system() == "Linux" and not IS_ANDROID

SCAN_TIMEOUT = 30
CRED_TIMEOUT = 20
ANDROID_SCAN_WINDOW = 120  # seconds
ANDROID_SCAN_QUOTA = 4     # foreground scans allowed per window

ROOT_BINARIES = ("tsu", "su", "sudo")
ANDROID_CRED_FILES = (
    "/data/misc/apexdata/com.android.wifi/WifiConfigStore.xml",
    "/data/misc/wifi/WifiConfigStore.xml",
    "/data/misc/wifi/wpa_supplicant.conf",
)
SCREENSHOT_DIRS = (
    "/sdcard/Pictures/Screenshots",
    "/sdcard/DCIM/Screenshots",
    "/storage/emulated/0/Pictures/Screenshots",
    "/storage/emulated/0/DCIM/Screenshots",
)

CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


class EngineError(RuntimeError):
    """Recoverable hardware or tooling failure."""


class PrivilegeRequired(EngineError):
    """An operation needs elevation (UAC) or root."""


def _pick(mapping: dict[str, Any], *names: str, default: Any = "") -> Any:
    """First present, non-empty key. Tolerates key-case drift between APIs."""
    for name in names:
        value = mapping.get(name)
        if value not in (None, ""):
            return value
    return default


# --------------------------------------------------------------------------
# Windows WlanAPI bindings
# --------------------------------------------------------------------------
class _GUID(ctypes.Structure):
    _fields_ = [("Data", ctypes.c_ubyte * 16)]


class _DOT11_SSID(ctypes.Structure):
    _fields_ = [("uSSIDLength", ctypes.c_ulong), ("ucSSID", ctypes.c_ubyte * 32)]


class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", _GUID),
        ("strInterfaceDescription", ctypes.c_wchar * 256),
        ("isState", ctypes.c_uint),
    ]


class _WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", ctypes.c_ulong),
        ("dwIndex", ctypes.c_ulong),
        ("InterfaceInfo", _WLAN_INTERFACE_INFO * 1),
    ]


class _WLAN_PROFILE_INFO(ctypes.Structure):
    _fields_ = [
        ("strProfileName", ctypes.c_wchar * 256),
        ("dwFlags", ctypes.c_ulong),
    ]


class _WLAN_PROFILE_INFO_LIST(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", ctypes.c_ulong),
        ("dwIndex", ctypes.c_ulong),
        ("ProfileInfo", _WLAN_PROFILE_INFO * 1),
    ]


class _WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [("uRateSetLength", ctypes.c_ulong),
                ("usRateSet", ctypes.c_ushort * 126)]


class _WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", _DOT11_SSID),
        ("uPhyId", ctypes.c_ulong),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11BssType", ctypes.c_uint),
        ("dot11BssPhyType", ctypes.c_uint),
        ("lRssi", ctypes.c_long),
        ("uLinkQuality", ctypes.c_ulong),
        ("bInRegDomain", ctypes.c_ubyte),
        ("usBeaconPeriod", ctypes.c_ushort),
        ("ullTimestamp", ctypes.c_ulonglong),
        ("ullHostTimestamp", ctypes.c_ulonglong),
        ("usCapabilityInformation", ctypes.c_ushort),
        ("ulChCenterFrequency", ctypes.c_ulong),
        ("wlanRateSet", _WLAN_RATE_SET),
        ("ulIeOffset", ctypes.c_ulong),
        ("ulIeSize", ctypes.c_ulong),
    ]


class _WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [("dwTotalSize", ctypes.c_ulong),
                ("dwNumberOfItems", ctypes.c_ulong),
                ("wlanBssEntries", _WLAN_BSS_ENTRY * 1)]


class _WLAN_AVAILABLE_NETWORK(ctypes.Structure):
    _fields_ = [
        ("strProfileName", ctypes.c_wchar * 256),
        ("dot11Ssid", _DOT11_SSID),
        ("dot11BssType", ctypes.c_uint),
        ("uNumberOfBssids", ctypes.c_ulong),
        ("bNetworkConnectable", ctypes.c_int),
        ("wlanNotConnectableReason", ctypes.c_ulong),
        ("uNumberOfPhyTypes", ctypes.c_ulong),
        ("dot11PhyTypes", ctypes.c_uint * 8),
        ("bMorePhyTypes", ctypes.c_int),
        ("wlanSignalQuality", ctypes.c_ulong),
        ("bSecurityEnabled", ctypes.c_int),
        ("dot11DefaultAuthAlgorithm", ctypes.c_uint),
        ("dot11DefaultCipherAlgorithm", ctypes.c_uint),
        ("dwFlags", ctypes.c_ulong),
        ("dwReserved", ctypes.c_ulong),
    ]


class _WLAN_AVAILABLE_NETWORK_LIST(ctypes.Structure):
    _fields_ = [("dwNumberOfItems", ctypes.c_ulong),
                ("dwIndex", ctypes.c_ulong),
                ("Network", _WLAN_AVAILABLE_NETWORK * 1)]


WLAN_PROFILE_GET_PLAINTEXT_KEY = 4
DOT11_BSS_TYPE_ANY = 3

# dot11DefaultAuthAlgorithm -> label
AUTH_MAP = {1: "OPEN", 2: "WEP", 3: "WPA", 4: "WPA", 5: "WPA",
            6: "WPA2", 7: "WPA2", 8: "WPA3", 9: "WPA3", 10: "WPA3", 11: "OPEN"}

FREQ_TO_CHANNEL = {2407 + 5 * ch: ch for ch in range(1, 14)}
FREQ_TO_CHANNEL[2484] = 14


def _freq_to_channel(freq: int) -> str:
    """Map a centre frequency in MHz (or kHz from Windows WLAN API) to a channel label."""
    if freq > 100_000:
        freq //= 1000
    if freq in FREQ_TO_CHANNEL:
        return str(FREQ_TO_CHANNEL[freq])
    if 5000 <= freq < 5900:
        return str((freq - 5000) // 5)
    if 5955 <= freq <= 7115:
        return str((freq - 5950) // 5)
    return ""


class WlanApi:
    """ctypes wrapper over wlanapi.dll.

    Enum-typed fields mean the auth algorithm is never translated by the OS
    display language, and the plaintext key arrives inside profile XML.
    """

    def __init__(self) -> None:
        self.dll = ctypes.WinDLL("wlanapi.dll")
        self.dll.WlanOpenHandle.argtypes = [
            ctypes.c_ulong, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.dll.WlanOpenHandle.restype = ctypes.c_ulong
        self.dll.WlanCloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.dll.WlanFreeMemory.argtypes = [ctypes.c_void_p]
        self.dll.WlanEnumInterfaces.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)),
        ]
        self.dll.WlanGetProfileList.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_void_p,
            ctypes.POINTER(ctypes.POINTER(_WLAN_PROFILE_INFO_LIST)),
        ]
        self.dll.WlanGetProfile.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_wchar_p,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
        ]
        self.dll.WlanScan.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        self.dll.WlanGetNetworkBssList.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID),
            ctypes.POINTER(_DOT11_SSID), ctypes.c_uint, ctypes.c_int,
            ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_WLAN_BSS_LIST)),
        ]
        self.dll.WlanGetAvailableNetworkList.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.POINTER(_WLAN_AVAILABLE_NETWORK_LIST)),
        ]
        self.handle = ctypes.c_void_p()
        negotiated = ctypes.c_ulong()
        if self.dll.WlanOpenHandle(2, None, ctypes.byref(negotiated),
                                   ctypes.byref(self.handle)) != 0:
            raise EngineError("WLAN service unreachable. Is it running?")

    def close(self) -> None:
        if self.handle:
            self.dll.WlanCloseHandle(self.handle, None)
            self.handle = ctypes.c_void_p()

    def interfaces(self) -> list[_WLAN_INTERFACE_INFO]:
        out = ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST)()
        if self.dll.WlanEnumInterfaces(self.handle, None, ctypes.byref(out)) != 0:
            raise EngineError("Could not enumerate wireless interfaces.")
        try:
            base = ctypes.addressof(out.contents.InterfaceInfo)
            size = ctypes.sizeof(_WLAN_INTERFACE_INFO)
            return [_WLAN_INTERFACE_INFO.from_address(base + i * size)
                    for i in range(out.contents.dwNumberOfItems)]
        finally:
            self.dll.WlanFreeMemory(out)

    def profiles(self, guid: _GUID) -> list[str]:
        out = ctypes.POINTER(_WLAN_PROFILE_INFO_LIST)()
        if self.dll.WlanGetProfileList(self.handle, ctypes.byref(guid), None,
                                       ctypes.byref(out)) != 0:
            raise EngineError("Could not list saved profiles.")
        try:
            base = ctypes.addressof(out.contents.ProfileInfo)
            size = ctypes.sizeof(_WLAN_PROFILE_INFO)
            return [_WLAN_PROFILE_INFO.from_address(base + i * size).strProfileName
                    for i in range(out.contents.dwNumberOfItems)]
        finally:
            self.dll.WlanFreeMemory(out)

    def profile_xml(self, guid: _GUID, name: str) -> str:
        xml = ctypes.c_wchar_p()
        flags = ctypes.c_ulong(WLAN_PROFILE_GET_PLAINTEXT_KEY)
        granted = ctypes.c_ulong()
        code = self.dll.WlanGetProfile(
            self.handle, ctypes.byref(guid), name, None,
            ctypes.byref(xml), ctypes.byref(flags), ctypes.byref(granted),
        )
        if code != 0 or not xml.value:
            raise EngineError("WlanGetProfile failed for %r (0x%X)" % (name, code))
        try:
            return xml.value
        finally:
            self.dll.WlanFreeMemory(xml)

    def auth_by_ssid(self, guid: _GUID) -> dict[str, str]:
        out = ctypes.POINTER(_WLAN_AVAILABLE_NETWORK_LIST)()
        if self.dll.WlanGetAvailableNetworkList(
            self.handle, ctypes.byref(guid), DOT11_BSS_TYPE_ANY, None,
            ctypes.byref(out),
        ) != 0:
            return {}
        try:
            base = ctypes.addressof(out.contents.Network)
            size = ctypes.sizeof(_WLAN_AVAILABLE_NETWORK)
            mapping: dict[str, str] = {}
            for i in range(out.contents.dwNumberOfItems):
                entry = _WLAN_AVAILABLE_NETWORK.from_address(base + i * size)
                raw = bytes(entry.dot11Ssid.ucSSID[:entry.dot11Ssid.uSSIDLength])
                mapping[raw.decode("utf-8", "replace")] = AUTH_MAP.get(
                    entry.dot11DefaultAuthAlgorithm, "OPEN"
                )
            return mapping
        finally:
            self.dll.WlanFreeMemory(out)

    def scan(self, guid: _GUID, settle: float = 2.5) -> list[dict[str, Any]]:
        """Trigger a scan, let the radio settle, decode the BSS table."""
        self.dll.WlanScan(self.handle, ctypes.byref(guid), None, None, None)
        time.sleep(settle)
        auth = self.auth_by_ssid(guid)
        out = ctypes.POINTER(_WLAN_BSS_LIST)()
        if self.dll.WlanGetNetworkBssList(
            self.handle, ctypes.byref(guid), None, DOT11_BSS_TYPE_ANY, 0,
            None, ctypes.byref(out),
        ) != 0:
            raise EngineError("WlanGetNetworkBssList failed")
        try:
            base = ctypes.addressof(out.contents.wlanBssEntries)
            size = ctypes.sizeof(_WLAN_BSS_ENTRY)
            rows = []
            for i in range(out.contents.dwNumberOfItems):
                entry = _WLAN_BSS_ENTRY.from_address(base + i * size)
                raw = bytes(entry.dot11Ssid.ucSSID[:entry.dot11Ssid.uSSIDLength])
                ssid = raw.decode("utf-8", "replace")
                rows.append({
                    "ssid": ssid or "<hidden>",
                    "bssid": ":".join("%02x" % b for b in entry.dot11Bssid),
                    "signal": max(0, min(100, 2 * (entry.lRssi + 100))),
                    "security": auth.get(ssid, "OPEN"),
                    "channel": _freq_to_channel(entry.ulChCenterFrequency),
                })
            return rows
        finally:
            self.dll.WlanFreeMemory(out)


# --------------------------------------------------------------------------
# Engine
# --------------------------------------------------------------------------
class WiFiEngine:
    """OS-aware discovery and credential extraction."""

    def __init__(self) -> None:
        self._root_cache: bool | None = None
        self._scan_stamps: deque[float] = deque(maxlen=ANDROID_SCAN_QUOTA)

    # -- plumbing ------------------------------------------------------------
    @staticmethod
    def _decode(raw: bytes) -> str:
        if IS_WINDOWS:
            try:
                enc = "cp%d" % ctypes.windll.kernel32.GetOEMCP()
                return raw.decode(enc, "replace")
            except Exception:  # noqa: BLE001
                pass
        for enc in ("utf-8", "cp1252"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "replace")

    def _run(self, cmd: list[str], timeout: int = SCAN_TIMEOUT) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=timeout, check=False,
                creationflags=CREATE_NO_WINDOW,
            )
        except FileNotFoundError as exc:
            raise EngineError("Missing binary: %s" % cmd[0]) from exc
        except subprocess.TimeoutExpired as exc:
            raise EngineError("Timed out after %ds: %s" % (timeout, cmd[0])) from exc
        return proc.returncode, self._decode((proc.stdout or b"") + (proc.stderr or b""))

    # -- privilege -----------------------------------------------------------
    def _root_binary(self) -> str | None:
        for binary in ROOT_BINARIES:
            if shutil.which(binary):
                return binary
        for path in ("/system/xbin/su", "/system/bin/su", "/sbin/su",
                     "/system/bin/magisk", "/sbin/magisk"):
            if os.path.exists(path):
                return path
        return None

    def has_root(self) -> bool:
        if self._root_cache is not None:
            return self._root_cache
        binary = self._root_binary()
        if binary is None:
            self._root_cache = False
            return False
        try:
            code, out = self._run([binary, "-c", "id"], timeout=CRED_TIMEOUT)
            self._root_cache = code == 0 and "uid=0" in out
        except EngineError:
            self._root_cache = False
        return self._root_cache

    def _run_root(self, command: str, timeout: int = CRED_TIMEOUT) -> str:
        binary = self._root_binary()
        if binary is None or not self.has_root():
            raise PrivilegeRequired("Root unavailable")
        code, out = self._run([binary, "-c", command], timeout=timeout)
        if code != 0:
            raise EngineError("Root command failed: %s" % out.strip()[:200])
        return out

    def clear_root_cache(self) -> None:
        """Reset the root detection cache to re-check on next call."""
        self._root_cache = None

    def attempt_root(self) -> dict[str, Any]:
        """Attempt to gain root access on Android devices.

        This is safe: it only invokes ``su -c id`` which triggers the
        device's installed root manager (Magisk/SuperSU/etc.) prompt.
        It does NOT run exploits, flash partitions, or unlock bootloaders.
        """
        if not IS_ANDROID:
            return {
                "ok": False,
                "status": "unsupported",
                "message": "Automated root is only applicable on Android devices.",
            }

        binary = self._root_binary()
        # Also probe common absolute paths on Android
        if not binary:
            for p in ("/system/xbin/su", "/system/bin/su", "/sbin/su",
                      "/system/bin/magisk", "/sbin/magisk"):
                if os.path.exists(p):
                    binary = p
                    break

        if not binary:
            return {
                "ok": False,
                "status": "no_root_manager",
                "message": (
                    "No su/Magisk binary found. This device does not appear to be rooted. "
                    "Rooting requires device-specific steps (bootloader unlock + Magisk patch) "
                    "and cannot be performed safely or universally by an app. "
                    "Use the DECODE SCREENSHOT flow to read Wi-Fi keys without root."
                ),
            }

        try:
            rc, out = self._run([binary, "-c", "id -u"], timeout=CRED_TIMEOUT)
        except EngineError as e:
            return {
                "ok": False,
                "status": "error",
                "message": "Root request failed: %s" % str(e)[:200],
            }

        self.clear_root_cache()
        if rc == 0 and "0" in out.strip().split():
            self._root_cache = True
            return {
                "ok": True,
                "status": "granted",
                "message": "Root access granted. Root-gated features are now available.",
            }

        # su exists but permission denied or not granted
        self._root_cache = False
        return {
            "ok": False,
            "status": "denied",
            "message": (
                "Root binary found (%s) but access was not granted. "
                "If you saw a Magisk/SuperSU prompt, tap Allow and try again. "
                "If the device is not rooted, use DECODE SCREENSHOT instead."
            ) % binary,
        }

    @staticmethod
    def is_admin() -> bool:
        if not IS_WINDOWS:
            return True
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def elevate() -> None:
        if not IS_WINDOWS:
            return
        if getattr(sys, "frozen", False):
            ctypes.windll.shell32.ShellExecuteW(
                None, "runas", sys.executable, "", None, 1
            )
            return
        script = os.path.abspath(sys.argv[0])
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, '"%s"' % script, None, 1
        )

    # -- diagnostics ---------------------------------------------------------
    def diagnostics(self) -> list[tuple[str, bool, str]]:
        rows: list[tuple[str, bool, str]] = []
        if IS_WINDOWS:
            rows.append(("wlanapi", self._wlan_ok(),
                         "WLAN AutoConfig service must be running"))
            rows.append(("adapter", bool(self._wireless_interfaces()),
                         "No wireless adapter detected"))
            rows.append(("elevated", self.is_admin(),
                         "Needed for plaintext keys - UAC prompt will appear"))
        elif IS_ANDROID:
            rows.append(("native wifi", self._jnius_ok(),
                         "pyjnius unavailable - install it for APK builds"))
            rows.append(("termux-api", bool(shutil.which("termux-wifi-scaninfo")),
                         "pkg install termux-api (script mode only)"))
            rows.append(("location", self.location_enabled(),
                         "Enable Location and grant permission"))
            rows.append(("root (optional)", self.has_root(), "Unlocks bulk keys"))
        else:
            rows.append(("nmcli", bool(shutil.which("nmcli")),
                         "Install NetworkManager"))
        return rows

    @staticmethod
    def _jnius_ok() -> bool:
        if not IS_ANDROID:
            return False
        try:
            import jnius  # noqa: F401,PLC0415
            return True
        except ImportError:
            return False

    @staticmethod
    def _wlan_ok() -> bool:
        if not IS_WINDOWS:
            return False
        try:
            WlanApi().close()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _wireless_interfaces(self) -> list[str]:
        if not IS_WINDOWS:
            return []
        code, out = self._run(["netsh", "wlan", "show", "interfaces"], timeout=10)
        if code != 0:
            return []
        return re.findall(r"^\s*Name\s*:\s*(.+)$", out, re.MULTILINE)

    def location_enabled(self) -> bool:
        if not IS_ANDROID:
            return False
        if self._jnius_ok():
            try:
                from jnius import autoclass  # noqa: PLC0415
                activity = autoclass("org.kivy.android.PythonActivity").mActivity
                context = autoclass("android.content.Context")
                manager = activity.getSystemService(context.LOCATION_SERVICE)
                return bool(manager.isLocationEnabled())
            except Exception:  # noqa: BLE001
                pass
        if shutil.which("termux-location"):
            try:
                code, out = self._run(["termux-location", "-p", "network"],
                                      timeout=12)
                return code == 0 and "latitude" in out
            except EngineError:
                return False
        return False

    def request_permissions(self) -> None:
        """Ask Android for the runtime permissions the scan needs."""
        if not IS_ANDROID:
            return
        try:
            from android.permissions import (  # noqa: PLC0415
                Permission, request_permissions,
            )
            perms = [
                Permission.ACCESS_FINE_LOCATION,
                Permission.ACCESS_COARSE_LOCATION,
            ]
            if hasattr(Permission, "READ_MEDIA_IMAGES"):
                perms.append(Permission.READ_MEDIA_IMAGES)
            request_permissions(perms)
        except Exception:  # noqa: BLE001
            pass

    def open_location_settings(self) -> None:
        if not IS_ANDROID:
            return
        if self._jnius_ok():
            try:
                from jnius import autoclass, cast  # noqa: PLC0415
                activity = autoclass("org.kivy.android.PythonActivity").mActivity
                intent = autoclass("android.content.Intent")
                settings = autoclass("android.provider.Settings")
                action = cast("java.lang.String",
                              settings.ACTION_LOCATION_SOURCE_SETTINGS)
                activity.startActivity(intent(action))
                return
            except Exception:  # noqa: BLE001
                pass
        self._run(["am", "start", "-a",
                   "android.settings.LOCATION_SOURCE_SETTINGS"], timeout=10)

    # -- discovery -----------------------------------------------------------
    def scan(self) -> list[dict[str, Any]]:
        if IS_WINDOWS:
            rows = self._scan_windows()
        elif IS_ANDROID:
            rows = self._scan_android()
        elif IS_MACOS:
            rows = self._scan_macos()
        elif IS_LINUX:
            rows = self._scan_nmcli()
        else:
            raise EngineError("Unsupported platform: %s" % platform.system())

        self._scan_stamps.append(time.time())
        deduped: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = row["bssid"] or row["ssid"]
            if key and (key not in deduped or row["signal"] > deduped[key]["signal"]):
                deduped[key] = row
        return sorted(deduped.values(), key=lambda r: r["signal"], reverse=True)

    def cooldown_remaining(self) -> int:
        """Seconds until the Android scan quota frees a slot."""
        if not IS_ANDROID or len(self._scan_stamps) < ANDROID_SCAN_QUOTA:
            return 0
        return max(0, int(ANDROID_SCAN_WINDOW
                          - (time.time() - self._scan_stamps[0])) + 1)

    @staticmethod
    def _classify(auth: str) -> str:
        upper = auth.upper()
        if "WPA3" in upper or "SAE" in upper:
            return "WPA3"
        if "WPA2" in upper or "RSN" in upper:
            return "WPA2"
        if "WPA" in upper:
            return "WPA"
        if "WEP" in upper:
            return "WEP"
        return "OPEN"

    def _scan_windows(self) -> list[dict[str, Any]]:
        if not self._wireless_interfaces():
            raise EngineError("No wireless adapter found.")
        api = WlanApi()
        try:
            rows: list[dict[str, Any]] = []
            for interface in api.interfaces():
                rows.extend(api.scan(interface.InterfaceGuid))
            if not rows:
                raise EngineError("Radio returned no entries. Is Wi-Fi on?")
            return rows
        finally:
            api.close()

    def _scan_android(self) -> list[dict[str, Any]]:
        errors: list[str] = []
        if self._jnius_ok():
            try:
                return self._scan_android_native()
            except EngineError as exc:
                errors.append(str(exc))
        if shutil.which("termux-wifi-scaninfo"):
            try:
                code, out = self._run(["termux-wifi-scaninfo"])
                if code == 0:
                    return self._parse_termux(out)
                errors.append("termux-wifi-scaninfo rc=%d" % code)
            except EngineError as exc:
                errors.append(str(exc))
        if shutil.which("rish"):
            try:
                return self._scan_cmd_wifi()
            except EngineError as exc:
                errors.append(str(exc))
        if shutil.which("iwlist"):
            try:
                return self._parse_iwlist(
                    self._run(["iwlist", "wlan0", "scan"])[1])
            except EngineError as exc:
                errors.append(str(exc))
        raise EngineError(
            "No working scan backend. Grant Location, enable Location services, "
            "and install pyjnius (APK) or termux-api (script).\n"
            + "\n".join(errors)
        )

    def _scan_android_native(self) -> list[dict[str, Any]]:
        """WifiManager.getScanResults via pyjnius (Kivy APK path)."""
        try:
            from jnius import autoclass, cast  # noqa: PLC0415
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            context = autoclass("android.content.Context")
            manager = cast(
                "android.net.wifi.WifiManager",
                activity.getSystemService(context.WIFI_SERVICE),
            )
            results = manager.getScanResults()
        except Exception as exc:  # noqa: BLE001
            raise EngineError("WifiManager scan failed: %s" % exc) from exc

        rows = []
        for index in range(results.size()):
            result = results.get(index)
            level = int(result.level)
            rows.append({
                "ssid": result.SSID or "<hidden>",
                "bssid": (result.BSSID or "").lower(),
                "signal": max(0, min(100, 2 * (level + 100))),
                "security": self._classify(str(result.capabilities)),
                "channel": _freq_to_channel(int(result.frequency)) or str(result.frequency),
            })
        if not rows:
            raise EngineError("WifiManager returned 0 results (Location off?)")
        return rows

    def _parse_termux(self, out: str) -> list[dict[str, Any]]:
        try:
            payload = json.loads(out)
        except json.JSONDecodeError as exc:
            raise EngineError("termux-wifi-scaninfo returned invalid JSON") from exc
        rows = []
        for ap in payload:
            try:
                level = int(_pick(ap, "level", "RSSI", "rssi", default=-100))
            except (TypeError, ValueError):
                level = -100
            rows.append({
                "ssid": _pick(ap, "SSID", "ssid", default="<hidden>"),
                "bssid": str(_pick(ap, "BSSID", "bssid", default="")).lower(),
                "signal": max(0, min(100, 2 * (level + 100))),
                "security": self._classify(
                    str(_pick(ap, "capabilities", "capability", default=""))),
                "channel": str(_pick(ap, "frequency", "freq", default="")),
            })
        return rows

    def _scan_cmd_wifi(self) -> list[dict[str, Any]]:
        code, out = self._run(["rish", "-c", "cmd wifi list-scan-results"],
                              timeout=25)
        if code != 0:
            raise EngineError("Shizuku cmd wifi failed")
        rows = []
        for line in out.splitlines():
            ssid = re.search(r'SSID:\s*"?([^"]*)"?', line)
            bssid = re.search(r"BSSID:\s*([0-9a-fA-F:]{17})", line)
            level = re.search(r"level:\s*(-?\d+)", line)
            if not (ssid and bssid):
                continue
            dbm = int(level.group(1)) if level else -100
            rows.append({
                "ssid": ssid.group(1) or "<hidden>",
                "bssid": bssid.group(1).lower(),
                "signal": max(0, min(100, 2 * (dbm + 100))),
                "security": "WPA2", "channel": "",
            })
        return rows

    def _scan_nmcli(self) -> list[dict[str, Any]]:
        code, out = self._run(
            ["nmcli", "-t", "-f", "SSID,BSSID,SIGNAL,SECURITY", "dev", "wifi", "list"]
        )
        if code != 0:
            raise EngineError("nmcli scan failed")
        rows = []
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) < 4:
                continue
            try:
                signal = int(parts[2])
            except ValueError:
                signal = 0
            rows.append({
                "ssid": parts[0].replace("\\:", ":").strip() or "<hidden>",
                "bssid": parts[1].replace("\\:", ":").strip().lower(),
                "signal": signal, "security": self._classify(parts[3]),
                "channel": "",
            })
        return rows

    def _parse_iwlist(self, out: str) -> list[dict[str, Any]]:
        rows, ssid, bssid, signal, security = [], "", "", 0, "OPEN"
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("Cell"):
                if bssid:
                    rows.append({"ssid": ssid or "<hidden>", "bssid": bssid,
                                 "signal": signal, "security": security,
                                 "channel": ""})
                ssid, bssid, signal, security = "", "", 0, "OPEN"
                mac = re.search(r"Address:\s*([0-9A-Fa-f:]{17})", line)
                if mac:
                    bssid = mac.group(1).lower()
            elif line.startswith("ESSID:"):
                ssid = line.split(":", 1)[1].strip('"')
            elif line.startswith("Quality="):
                qual = re.search(r"Quality=(\d+)/(\d+)", line)
                if qual:
                    signal = int(100 * int(qual.group(1))
                                 / max(1, int(qual.group(2))))
            elif "Encryption key:on" in line:
                security = "WPA2"
        if bssid:
            rows.append({"ssid": ssid or "<hidden>", "bssid": bssid,
                         "signal": signal, "security": security, "channel": ""})
        return rows

    def _scan_macos(self) -> list[dict[str, Any]]:
        airport = ("/System/Library/PrivateFrameworks/Apple80211.framework/"
                   "Versions/Current/Resources/airport")
        code, out = self._run([airport, "-s"])
        if code != 0:
            raise EngineError("airport scan failed")
        rows = []
        for line in out.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 5:
                continue
            rows.append({"ssid": cols[0], "bssid": cols[1].lower(),
                         "signal": max(0, min(100, int(cols[2]) + 100)),
                         "security": self._classify(cols[-1]),
                         "channel": cols[3]})
        return rows

    # -- current connection --------------------------------------------------
    def current_connection(self) -> dict[str, Any]:
        if IS_ANDROID and shutil.which("termux-wifi-connectioninfo"):
            code, out = self._run(["termux-wifi-connectioninfo"], timeout=15)
            if code == 0:
                try:
                    data = json.loads(out)
                except json.JSONDecodeError:
                    return {}
                return {"ssid": _pick(data, "ssid", "SSID", default=""),
                        "bssid": str(_pick(data, "bssid", "BSSID", default="")).lower(),
                        "rssi": _pick(data, "rssi", "RSSI", default="")}
        if IS_WINDOWS:
            _, out = self._run(["netsh", "wlan", "show", "interfaces"], timeout=10)
            ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.MULTILINE)
            bssid = re.search(r"^\s*BSSID\s*:\s*(.+)$", out, re.MULTILINE)
            return {"ssid": ssid.group(1).strip() if ssid else "",
                    "bssid": bssid.group(1).strip().lower() if bssid else ""}
        return {}

    # -- credentials ---------------------------------------------------------
    def credentials(self) -> list[dict[str, Any]]:
        if IS_WINDOWS:
            return self._creds_windows()
        if IS_ANDROID:
            return self._creds_android()
        if IS_LINUX:
            return self._creds_linux()
        raise EngineError("Credential extraction unsupported on %s"
                          % platform.system())

    def _creds_windows(self) -> list[dict[str, Any]]:
        if not self.is_admin():
            raise PrivilegeRequired(
                "Plaintext keys need elevation. Use RESTART AS ADMIN, then retry."
            )
        api = WlanApi()
        results: list[dict[str, Any]] = []
        try:
            for interface in api.interfaces():
                for name in api.profiles(interface.InterfaceGuid):
                    try:
                        xml = api.profile_xml(interface.InterfaceGuid, name)
                    except EngineError:
                        continue
                    key = re.search(r"<keyMaterial>(.*?)</keyMaterial>", xml,
                                    re.DOTALL)
                    auth = re.search(r"<authentication>(.*?)</authentication>", xml)
                    results.append({
                        "ssid": name,
                        "password": key.group(1) if key else "(no key)",
                        "security": self._classify(
                            auth.group(1) if auth else "OPEN"),
                    })
        finally:
            api.close()
        return sorted(results, key=lambda r: r["ssid"].lower())

    def _creds_android(self) -> list[dict[str, Any]]:
        if self.has_root():
            for path in ANDROID_CRED_FILES:
                try:
                    blob = self._run_root("cat %s" % path)
                except EngineError:
                    continue
                if not blob.strip():
                    continue
                parsed = (self._parse_supplicant(blob) if path.endswith(".conf")
                          else self._parse_wifi_config_store(blob))
                if parsed:
                    return sorted(parsed, key=lambda r: r["ssid"].lower())
            raise EngineError("Root granted but no readable WifiConfigStore found.")
        raise PrivilegeRequired(
            "No root detected. Android keeps Wi-Fi keys in a root-only store. "
            "Use DECODE SCREENSHOT: share the network in Settings, screenshot "
            "the QR, then decode it here."
        )

    @staticmethod
    def _parse_wifi_config_store(xml: str) -> list[dict[str, Any]]:
        results = []
        for block in re.findall(r"<Network>(.*?)</Network>", xml, re.DOTALL):
            ssid = re.search(r'<string name="SSID">(.*?)</string>', block, re.DOTALL)
            psk = re.search(r'<string name="PreSharedKey">(.*?)</string>',
                            block, re.DOTALL)
            if not ssid:
                continue
            clean = ssid.group(1).strip().strip('"').replace("&quot;", "")
            results.append({
                "ssid": clean,
                "password": (psk.group(1).strip().strip('"') if psk
                             else "(enterprise/open)"),
                "security": "WPA2",
            })
        return results

    @staticmethod
    def _parse_supplicant(conf: str) -> list[dict[str, Any]]:
        results = []
        for block in re.findall(r"network=\{(.*?)\}", conf, re.DOTALL):
            ssid = re.search(r'ssid="(.*?)"', block)
            psk = re.search(r'psk="(.*?)"', block)
            if ssid:
                results.append({"ssid": ssid.group(1),
                                "password": psk.group(1) if psk else "(no key)",
                                "security": "WPA2" if psk else "OPEN"})
        return results

    def _creds_linux(self) -> list[dict[str, Any]]:
        if not shutil.which("nmcli"):
            raise EngineError("Install NetworkManager to read saved keys.")
        _, out = self._run(
            ["nmcli", "-s", "-t", "-f", "NAME,TYPE", "connection", "show"]
        )
        results = []
        for line in out.splitlines():
            name, _, kind = line.partition(":")
            if kind.strip() != "802-11-wireless":
                continue
            _, dump = self._run(["nmcli", "-s", "-t", "connection", "show", name])
            psk = re.search(r"^802-11-wireless-security\.psk:(.*)$", dump,
                            re.MULTILINE)
            results.append({"ssid": name,
                            "password": psk.group(1) if psk else "(no key)",
                            "security": "WPA2"})
        return results

    # -- QR recovery ---------------------------------------------------------
    def newest_screenshot(self) -> str:
        candidates = []
        for folder in SCREENSHOT_DIRS:
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    full = os.path.join(folder, name)
                    try:
                        candidates.append((os.path.getmtime(full), full))
                    except OSError:
                        continue
        if not candidates:
            raise EngineError(
                "No screenshot found. Share the network in Settings, screenshot "
                "the QR (Power + Volume Down), then retry."
            )
        return max(candidates)[1]

    @staticmethod
    def decode_qr(path: str) -> str | None:
        try:
            import cv2  # noqa: PLC0415 - optional
        except ImportError:
            return None
        image = cv2.imread(path)
        if image is None:
            return None
        detector = cv2.QRCodeDetector()
        data, _, _ = detector.detectAndDecode(image)
        return data or None

    @staticmethod
    def parse_wifi_qr(payload: str) -> dict[str, Any]:
        fields = dict(re.findall(r"([TSPHO]):((?:[^;\\]|\\.)*)", payload))
        unescape = lambda s: re.sub(r"\\([;:,\"\\])", r"\1", s)
        return {
            "ssid": unescape(fields.get("S", "")),
            "password": unescape(fields.get("P", "")),
            "security": {"WPA": "WPA2", "WEP": "WEP",
                         "nopass": "OPEN"}.get(fields.get("T", ""), "WPA2"),
        }


# ==========================================================================
# UI
# ==========================================================================
from kivy.config import Config  # noqa: E402

Config.set("graphics", "width", "1180")
Config.set("graphics", "height", "780")
Config.set("graphics", "minimum_width", "340")
Config.set("graphics", "minimum_height", "520")

from kivy.animation import Animation  # noqa: E402
from kivy.app import App  # noqa: E402
from kivy.clock import Clock  # noqa: E402
from kivy.core.clipboard import Clipboard  # noqa: E402
from kivy.core.window import Window  # noqa: E402
from kivy.graphics import (  # noqa: E402
    Color, Line, PopMatrix, PushMatrix, Rotate, RoundedRectangle,
)
from kivy.metrics import dp, sp  # noqa: E402
from kivy.properties import ListProperty, NumericProperty  # noqa: E402
from kivy.uix.behaviors import ButtonBehavior  # noqa: E402
from kivy.uix.boxlayout import BoxLayout  # noqa: E402
from kivy.uix.gridlayout import GridLayout  # noqa: E402
from kivy.uix.label import Label  # noqa: E402
from kivy.uix.modalview import ModalView  # noqa: E402
from kivy.uix.scrollview import ScrollView  # noqa: E402
from kivy.uix.widget import Widget  # noqa: E402

BG = (0.020, 0.027, 0.039, 1)
PANEL = (0.055, 0.075, 0.098, 1)
CARD = (0.071, 0.094, 0.122, 1)
CYAN = (0.0, 0.898, 1.0, 1)
MAGENTA = (1.0, 0.180, 0.592, 1)
LIME = (0.224, 1.0, 0.078, 1)
AMBER = (1.0, 0.702, 0.0, 1)
TEXT = (0.902, 0.929, 0.953, 1)
MUTED = (0.478, 0.541, 0.600, 1)
SEC_COLORS = {"WPA3": LIME, "WPA2": CYAN, "WPA": AMBER, "WEP": AMBER,
              "OPEN": MAGENTA}

Window.clearcolor = BG
Window.softinput_mode = "below_target"


class Toast(Label):
    """Transient bottom flash."""

    _instance: "Toast | None" = None

    @classmethod
    def push(cls, message: str) -> None:
        if cls._instance is None:
            return
        cls._instance.text = message
        Animation.cancel_all(cls._instance)
        cls._instance.opacity = 1
        Animation(opacity=0, duration=2.6, t="in_quad").start(cls._instance)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(text="", font_size=sp(12), color=CYAN, **kwargs)
        self.opacity = 0
        Toast._instance = self


class NeonButton(ButtonBehavior, Label):
    """Flat neon-outlined action button."""

    accent = ListProperty(CYAN)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.bold = True
        self.font_size = sp(14)
        self.color = self.accent
        with self.canvas.before:
            self._fill = Color(*CARD)
            self._rect = RoundedRectangle(radius=[dp(6)])
            self._lc = Color(*self.accent[:3], 0.85)
            self._line = Line(width=dp(1.4), rounded_rectangle=(0, 0, 0, 0, dp(6)))
        self.bind(pos=self._sync, size=self._sync, accent=self._sync_accent)

    def _sync(self, *_: Any) -> None:
        self._rect.pos, self._rect.size = self.pos, self.size
        self._line.rounded_rectangle = (self.x, self.y, self.width,
                                        self.height, dp(6))

    def _sync_accent(self, *_: Any) -> None:
        self.color = self.accent
        self._lc.rgba = self.accent[:3] + [0.85]

    def on_press(self) -> None:
        self._fill.rgba = self.accent[:3] + [0.18]
        self._line.width = dp(2.6)

    def on_release(self) -> None:
        self._fill.rgba = CARD
        self._line.width = dp(1.4)


class SignalBars(Widget):
    """Five-segment RSSI meter."""

    value = NumericProperty(0)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (dp(52), dp(22))
        with self.canvas:
            self._colors = [Color(*MUTED) for _ in range(5)]
            self._bars = [Line(width=dp(1.5),
                               rounded_rectangle=(0, 0, 0, 0, dp(1)))
                          for _ in range(5)]
        self.bind(pos=self._sync, size=self._sync, value=self._paint)

    def _tint(self) -> tuple[float, ...]:
        return LIME if self.value >= 70 else CYAN if self.value >= 40 else MAGENTA

    def _sync(self, *_: Any) -> None:
        step = self.width / 5.0
        for idx, bar in enumerate(self._bars):
            bar.rounded_rectangle = (self.x + idx * step, self.y,
                                     step * 0.62, self.height, dp(1))
        self._paint()

    def _paint(self, *_: Any) -> None:
        lit, tint = int(self.value / 20.0 + 0.5), self._tint()
        for idx, color in enumerate(self._colors):
            color.rgba = (tint if idx < lit
                          else (MUTED[0], MUTED[1], MUTED[2], 0.35))


class Chip(Label):
    """Small tag."""

    def __init__(self, label: str, tint: tuple[float, ...], **kwargs: Any) -> None:
        super().__init__(text=label, **kwargs)
        self.size_hint = (None, None)
        self.font_size = sp(10)
        self.bold = True
        self.color = tint
        self.padding = (dp(7), dp(3))
        with self.canvas.before:
            self._c = Color(*tint[:3], 0.13)
            self._r = RoundedRectangle(radius=[dp(3)])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_: Any) -> None:
        self._r.pos, self._r.size = self.pos, self.size


class NetworkCard(BoxLayout):
    """One access point."""

    def __init__(self, data: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(orientation="vertical", **kwargs)
        self.size_hint_y = None
        self.height = dp(96)
        self.padding = dp(12)
        self.spacing = dp(6)
        tint = SEC_COLORS.get(data["security"], CYAN)
        with self.canvas.before:
            self._c = Color(*CARD)
            self._r = RoundedRectangle(radius=[dp(8)])
            self._bc = Color(*tint[:3], 0.9)
            self._stripe = RoundedRectangle(radius=[dp(2)])
        self.bind(pos=self._sync, size=self._sync)

        top = BoxLayout(size_hint_y=None, height=dp(24), spacing=dp(8))
        ssid = Label(text=data["ssid"], bold=True, font_size=sp(15), color=TEXT,
                     halign="left", valign="middle", shorten=True,
                     shorten_from="right")
        ssid.bind(size=lambda w, *_: setattr(w, "text_size", (w.width, None)))
        top.add_widget(ssid)
        top.add_widget(Chip(data["security"], tint))
        self.add_widget(top)

        meta = Label(text="%s   ch %s" % (data["bssid"] or "unknown bssid",
                                          data["channel"] or "-"),
                     font_size=sp(11), color=MUTED, halign="left",
                     valign="middle")
        meta.bind(size=lambda w, *_: setattr(w, "text_size", (w.width, None)))
        self.add_widget(meta)

        bottom = BoxLayout(size_hint_y=None, height=dp(24), spacing=dp(8))
        bottom.add_widget(SignalBars(value=data["signal"]))
        bottom.add_widget(Label(text="%d%%" % data["signal"], font_size=sp(11),
                                color=tint, size_hint_x=None, width=dp(48),
                                halign="left", valign="middle"))
        self.add_widget(bottom)

    def _sync(self, *_: Any) -> None:
        self._r.pos, self._r.size = self.pos, self.size
        self._stripe.rounded_rectangle = (self.x, self.y + dp(8), dp(3),
                                          self.height - dp(16), dp(2))


class CredentialCard(ButtonBehavior, BoxLayout):
    """Saved profile, tap to copy."""

    def __init__(self, data: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(orientation="vertical", **kwargs)
        self.size_hint_y = None
        self.height = dp(84)
        self.padding = dp(12)
        self.spacing = dp(4)
        self._password = data["password"]
        with self.canvas.before:
            self._c = Color(*CARD)
            self._r = RoundedRectangle(radius=[dp(8)])
        self.bind(pos=self._sync, size=self._sync)

        self.add_widget(Label(text=data["ssid"], bold=True, font_size=sp(15),
                              color=TEXT, halign="left", valign="middle",
                              size_hint_y=None, height=dp(24), shorten=True,
                              shorten_from="right"))
        self.add_widget(Label(text=self._password, font_size=sp(13), color=CYAN,
                              halign="left", valign="middle", shorten=True,
                              shorten_from="right"))
        self.add_widget(Label(text="tap to copy", font_size=sp(9), color=MUTED,
                              halign="left", valign="middle",
                              size_hint_y=None, height=dp(16)))

    def _sync(self, *_: Any) -> None:
        self._r.pos, self._r.size = self.pos, self.size

    def on_release(self) -> None:
        Clipboard.copy(self._password)
        Toast.push("Key copied to clipboard")


class Spinner(Widget):
    """Rotating arc shown during work."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.size_hint = (None, None)
        self.size = (dp(52), dp(52))
        self._angle = 0.0
        with self.canvas:
            Color(*MUTED[:3], 0.2)
            self._ring = Line(circle=(0, 0, dp(20), 0, 360), width=dp(2))
            PushMatrix()
            self._rot = Rotate(angle=0, origin=self.center)
            Color(*CYAN)
            self._arc = Line(circle=(0, 0, dp(20), 0, 100), width=dp(3))
            PopMatrix()
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_: Any) -> None:
        self._ring.circle = (self.center_x, self.center_y, dp(20), 0, 360)
        self._arc.circle = (self.center_x, self.center_y, dp(20), 0, 100)
        self._rot.origin = self.center

    def start(self) -> None:
        Clock.schedule_interval(self._spin, 1 / 60.0)

    def stop(self) -> None:
        Clock.unschedule(self._spin)

    def _spin(self, dt: float) -> None:
        self._angle = (self._angle + dt * 320) % 360
        self._rot.angle = self._angle


class Modal(ModalView):
    """Dialog with an optional extra action."""

    def __init__(self, title: str, body: str, accent: tuple[float, ...] = CYAN,
                 extra: tuple[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(size_hint=(0.88, None), height=dp(270),
                         auto_dismiss=True, **kwargs)
        self.background_color = (0, 0, 0, 0.72)
        panel = BoxLayout(orientation="vertical", padding=dp(20), spacing=dp(10))
        with panel.canvas.before:
            Color(*PANEL)
            self._r = RoundedRectangle(radius=[dp(10)])
            Color(*accent[:3], 0.9)
            self._l = Line(width=dp(1.4), rounded_rectangle=(0, 0, 0, 0, dp(10)))
        panel.bind(pos=lambda w, *_: self._draw(w),
                   size=lambda w, *_: self._draw(w))

        title_lbl = Label(text=title.upper(), bold=True, font_size=sp(14),
                          color=accent, size_hint_y=None, height=dp(24),
                          halign="left", valign="middle")
        title_lbl.bind(size=lambda w, *_: setattr(w, "text_size", (w.width, None)))
        panel.add_widget(title_lbl)
        body_lbl = Label(text=body, font_size=sp(12), color=TEXT,
                         halign="left", valign="top")
        body_lbl.bind(size=lambda w, *_: setattr(w, "text_size", (w.width, w.height)))
        panel.add_widget(body_lbl)
        if extra is not None:
            label, callback = extra
            button = NeonButton(text=label, accent=accent,
                                size_hint_y=None, height=dp(42))
            button.bind(on_release=lambda *_: (callback(), self.dismiss()))
            panel.add_widget(button)
        close = NeonButton(text="DISMISS", accent=MUTED, size_hint_y=None,
                           height=dp(38))
        close.bind(on_release=lambda *_: self.dismiss())
        panel.add_widget(close)
        self.add_widget(panel)

    def _draw(self, widget: Widget) -> None:
        self._r.pos, self._r.size = widget.pos, widget.size
        self._l.rounded_rectangle = (widget.x, widget.y, widget.width,
                                     widget.height, dp(10))


class CapRow(BoxLayout):
    """Capability probe row."""

    def __init__(self, label: str, ok: bool, hint: str, **kwargs: Any) -> None:
        super().__init__(size_hint_y=None, height=dp(22), spacing=dp(8), **kwargs)
        tint = LIME if ok else MAGENTA
        self.add_widget(Label(text="OK" if ok else "--", font_size=sp(10),
                              bold=True, color=tint, size_hint_x=None,
                              width=dp(24), halign="left"))
        self.add_widget(Label(text=label, font_size=sp(11), color=TEXT,
                              halign="left", valign="middle",
                              size_hint_x=None, width=dp(150)))
        self.add_widget(Label(text="" if ok else hint, font_size=sp(10),
                              color=MUTED, halign="left", valign="middle"))


class XPTRoot(BoxLayout):
    """Dashboard shell."""

    def __init__(self, engine: WiFiEngine, **kwargs: Any) -> None:
        super().__init__(orientation="vertical", **kwargs)
        self.engine = engine
        self._busy = False

        header = BoxLayout(orientation="vertical", size_hint_y=None,
                           height=dp(88), padding=(dp(20), dp(12)))
        header.add_widget(Label(text="XPT // WIFI SUITE", bold=True,
                                font_size=sp(22), color=CYAN,
                                halign="left", valign="bottom"))
        self.status = Label(text="probing hardware...", font_size=sp(11),
                            color=MUTED, halign="left", valign="top")
        header.add_widget(self.status)
        self.add_widget(header)

        self.caps = BoxLayout(orientation="vertical", size_hint_y=None,
                              height=dp(96), padding=(dp(20), 0), spacing=dp(1))
        self.add_widget(self.caps)

        self.actions = BoxLayout(size_hint_y=None, height=dp(58),
                                 padding=(dp(20), 0), spacing=dp(10))
        self.btn_scan = NeonButton(text="SCAN NETWORKS", accent=CYAN)
        self.btn_creds = NeonButton(text="RETRIEVE KEYS", accent=MAGENTA)
        self.btn_qr = NeonButton(text="DECODE SCREENSHOT", accent=AMBER)
        self.btn_root = NeonButton(text="ROOT DEVICE", accent=LIME)
        self.btn_scan.bind(on_release=lambda *_: self.run_job("scan"))
        self.btn_creds.bind(on_release=lambda *_: self.run_job("creds"))
        self.btn_qr.bind(on_release=lambda *_: self.decode_latest())
        self.btn_root.bind(on_release=lambda *_: self.run_job("root"))
        for button in (self.btn_scan, self.btn_creds, self.btn_qr, self.btn_root):
            self.actions.add_widget(button)
        self.add_widget(self.actions)

        self.spinner_row = BoxLayout(size_hint_y=None, height=dp(60))
        self.spinner = Spinner()
        self.spinner.opacity = 0
        self.spinner_row.add_widget(Widget())
        self.spinner_row.add_widget(self.spinner)
        self.spinner_row.add_widget(Widget())
        self.add_widget(self.spinner_row)

        self.scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self.grid = GridLayout(cols=1, spacing=dp(10), padding=dp(20),
                               size_hint_y=None)
        self.grid.bind(minimum_height=self.grid.setter("height"))
        self.scroll.add_widget(self.grid)
        self.add_widget(self.scroll)

        self.count = Label(text="0 results", font_size=sp(11), color=MUTED,
                           size_hint_y=None, height=dp(28))
        self.add_widget(self.count)
        self.toast = Toast(size_hint_y=None, height=dp(22))
        self.add_widget(self.toast)

        self.bind(width=self._relayout)
        self._relayout()
        Clock.schedule_once(lambda dt: self.refresh_caps(), 0.3)
        if IS_ANDROID:
            Clock.schedule_once(lambda dt: self.engine.request_permissions(), 0.8)

    def _relayout(self, *_: Any) -> None:
        wide = self.width >= dp(760)
        self.actions.orientation = "horizontal" if wide else "vertical"
        self.actions.height = dp(58) if wide else dp(186)
        self.grid.cols = max(1, int(self.width // dp(340)))

    def refresh_caps(self) -> None:
        self.caps.clear_widgets()
        rows = self.engine.diagnostics()
        for label, ok, hint in rows:
            self.caps.add_widget(CapRow(label, ok, hint))
        self.caps.height = dp(22 * len(rows) + 4)
        usable = sum(1 for _, ok, _ in rows if ok)
        self.set_status("%d/%d capabilities ready" % (usable, len(rows)))

    def run_job(self, kind: str) -> None:
        if self._busy:
            return
        if kind == "scan":
            remaining = self.engine.cooldown_remaining()
            if remaining:
                Toast.push("Scan cooling down (%ds)" % remaining)
                return
        self._busy = True
        for button in (self.btn_scan, self.btn_creds, self.btn_qr, self.btn_root):
            button.disabled = True
        self.spinner.opacity = 1
        self.spinner.start()
        self.set_status("working...")
        threading.Thread(target=self._worker, args=(kind,), daemon=True).start()

    def _worker(self, kind: str) -> None:
        try:
            if kind == "scan":
                payload = self.engine.scan()
            elif kind == "creds":
                payload = self.engine.credentials()
            else:
                payload = self.engine.attempt_root()
            Clock.schedule_once(lambda dt: self._done(kind, payload, None))
        except PrivilegeRequired as exc:
            Clock.schedule_once(lambda dt: self._done(kind, None, (exc, "priv")))
        except Exception as exc:  # noqa: BLE001
            Clock.schedule_once(lambda dt: self._done(kind, None, (exc, "err")))

    def _done(self, kind: str, payload: Any,
              error: tuple[Exception, str] | None) -> None:
        self._busy = False
        for button in (self.btn_scan, self.btn_creds, self.btn_qr, self.btn_root):
            button.disabled = False
        self.spinner.stop()
        self.spinner.opacity = 0

        if error is not None:
            exc, mode = error
            self.set_status("blocked")
            if mode == "priv" and IS_WINDOWS:
                Modal("Elevation needed", str(exc), MAGENTA,
                      extra=("RESTART AS ADMIN", self._elevate)).open()
            elif mode == "priv":
                Modal("Root not available", str(exc), MAGENTA,
                      extra=("DECODE SCREENSHOT", self.decode_latest)).open()
            else:
                extra_btn = (
                    ("OPEN LOCATION SETTINGS", self.engine.open_location_settings)
                    if IS_ANDROID else None
                )
                Modal("Operation failed", str(exc), MAGENTA,
                      extra=extra_btn).open()
            return

        if kind == "root":
            if payload.get("ok"):
                self.refresh_caps()
                self.set_status("root granted")
                Toast.push("Root access granted")
            else:
                msg = str(payload.get("message") or "Root attempt failed")
                self.set_status("root not available")
                Modal("Root access", msg, AMBER).open()
            return

        self.grid.clear_widgets()
        if kind == "scan":
            for row in payload:
                self.grid.add_widget(NetworkCard(row))
            self.count.text = "%d networks" % len(payload)
            self.set_status("scan complete")
            Toast.push("%d networks found" % len(payload))
        else:
            for row in payload:
                self.grid.add_widget(CredentialCard(row))
            self.count.text = "%d saved profiles" % len(payload)
            self.set_status("keys recovered via root" if IS_ANDROID else "keys recovered")
            Toast.push("%d keys recovered" % len(payload))

    def _elevate(self) -> None:
        self.engine.elevate()
        Clock.schedule_once(lambda dt: App.get_running_app().stop(), 0.4)

    def decode_latest(self) -> None:
        try:
            path = self.engine.newest_screenshot()
        except EngineError as exc:
            Modal("No screenshot", str(exc), AMBER,
                  extra=("HOW TO", self.show_qr_flow)).open()
            return
        payload = self.engine.decode_qr(path)
        if not payload:
            Modal("Decode failed",
                  "OpenCV missing, or the QR was not readable. Install "
                  "opencv-python, or read the key off the QR by eye.",
                  MAGENTA).open()
            return
        if not payload.startswith("WIFI:"):
            Modal("Not a Wi-Fi QR", "Payload: %s" % payload[:80], MAGENTA).open()
            return
        entry = self.engine.parse_wifi_qr(payload)
        self.grid.clear_widgets()
        self.grid.add_widget(CredentialCard(entry))
        self.count.text = "1 profile from QR"
        self.set_status("key decoded from screenshot")

    def show_qr_flow(self) -> None:
        Modal("Read a key without root",
              "1. Settings > Network > Internet.\n"
              "2. Tap the gear beside the saved network.\n"
              "3. Tap SHARE, authenticate.\n"
              "4. Screenshot the QR (Power + Volume Down).\n"
              "5. Return here and tap DECODE SCREENSHOT.\n\n"
              "The QR encodes WIFI:T:WPA;S:<ssid>;P:<key>;;",
              AMBER).open()

    def set_status(self, text: str) -> None:
        self.status.text = text


class XPTApp(App):
    """Entry point."""

    title = "XPT Wi-Fi Suite"

    def build(self) -> XPTRoot:
        return XPTRoot(WiFiEngine())


if __name__ == "__main__":
    XPTApp().run()
