"""Environment checks: Python, Bleak, Bluetooth adapter roles, Bee CLI, speech engine."""

from __future__ import annotations

import asyncio
import platform
import shutil
import sys


def _check(ok: bool | None, label: str, detail: str = "") -> dict:
    return {"status": {True: "OK", False: "FAIL", None: "INFO"}[ok], "check": label, "detail": detail}


async def _windows_adapter() -> list[dict]:
    """Ask WinRT what the default adapter supports (central role, peripheral role, LE)."""
    try:
        from winrt.windows.devices.bluetooth import BluetoothAdapter  # installed with bleak on Windows
    except Exception as e:
        return [_check(None, "Adapter roles", f"WinRT Bluetooth API not importable: {e}")]
    adapter = await BluetoothAdapter.get_default_async()
    if adapter is None:
        return [_check(False, "Bluetooth adapter", "No default adapter. Is Bluetooth on / a dongle plugged in?")]
    return [
        _check(bool(adapter.is_low_energy_supported), "Bluetooth Low Energy supported"),
        _check(bool(adapter.is_central_role_supported), "Central role (needed for scan/inspect)"),
        _check(None, "Peripheral role (needed only to *emulate* a device)",
               "supported" if adapter.is_peripheral_role_supported else "NOT supported by this adapter"),
    ]


def run_checks() -> list[dict]:
    out = [_check(sys.version_info >= (3, 10), "Python >= 3.10", sys.version.split()[0]),
           _check(None, "OS", f"{platform.system()} {platform.release()}")]
    try:
        from importlib.metadata import version
        out.append(_check(True, "bleak installed", version("bleak")))
    except Exception:
        out.append(_check(False, "bleak installed", "pip install -r requirements.txt"))
    if platform.system() == "Windows":
        out += asyncio.run(_windows_adapter())
    else:
        out.append(_check(None, "Adapter roles", "role check implemented for Windows only"))
    bee = shutil.which("bee")
    out.append(_check(True if bee else None, "Bee CLI on PATH (only needed for `feed`)",
                      bee or "npm i -g @beeai/cli, then `bee login` (needs Bee app Developer Mode)"))
    try:
        import pyttsx3  # noqa: F401
        out.append(_check(True, "pyttsx3 (for `feed --tts`)"))
    except Exception:
        out.append(_check(None, "pyttsx3 (for `feed --tts`)", "optional: pip install pyttsx3"))
    return out
