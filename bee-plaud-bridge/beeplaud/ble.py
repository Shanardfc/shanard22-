"""Read-only BLE discovery and GATT inspection.

Safety rules (enforced in code, not just documented):
  * Never write a characteristic or descriptor.
  * Never subscribe to notifications (that writes the CCCD descriptor on the device).
  * Read only the standard characteristics in signatures.SAFE_READ_CHARS.
  * Connecting is opt-in, because on Bee hardware a connection from a new central
    requires pairing mode, which can unpair the Bee from your iPhone.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from . import signatures as sig


# ----------------------------------------------------------------- data model

@dataclass
class Advert:
    address: str
    name: str | None
    rssi: int | None
    service_uuids: list[str] = field(default_factory=list)
    manufacturer_data: dict[int, str] = field(default_factory=dict)  # company id -> hex
    service_data: dict[str, str] = field(default_factory=dict)      # uuid -> hex
    tx_power: int | None = None


@dataclass
class Classification:
    kind: str                 # "bee-candidate" | "plaud-candidate" | "other"
    confidence: str           # "high" | "medium" | "low" | "none"
    reasons: list[str] = field(default_factory=list)
    bee_device_id: str | None = None
    bee_extras: dict | None = None
    plaud_model_hint: str | None = None


@dataclass
class CharInfo:
    uuid: str
    handle: int | None
    properties: list[str]
    description: str
    known_as: str | None = None
    note: str | None = None
    value_hex: str | None = None
    value_text: str | None = None
    read_error: str | None = None
    descriptors: list[str] = field(default_factory=list)


@dataclass
class ServiceInfo:
    uuid: str
    description: str
    known_as: str | None
    characteristics: list[CharInfo] = field(default_factory=list)


# ------------------------------------------------------------- classification

def classify(ad: Advert) -> Classification:
    reasons: list[str] = []
    score = 0
    dev_id = extras = None
    svc = {u.lower() for u in ad.service_uuids}

    if sig.BEE_ADVERTISED_SERVICE in svc:
        score += 3
        reasons.append("advertises Bee service 0xD5C4")
    for cid, payload_hex in ad.manufacturer_data.items():
        if cid in sig.BEE_COMPANY_IDS:
            score += 3
            reasons.append(f"manufacturer data company 0x{cid:04X} ({sig.BEE_COMPANY_IDS[cid]})")
            payload = bytes.fromhex(payload_hex)
            dev_id = sig.bee_device_id(cid, payload) or dev_id
            extras = sig.bee_frontier_extras(cid, payload) or extras
    name = (ad.name or "").strip()
    if name == sig.BEE_LOCAL_NAME:
        score += 1
        reasons.append('local name is exactly "Bee"')
    elif name.lower().startswith("bee"):
        score += 1
        reasons.append(f'local name starts with "Bee" ({name!r})')

    if score:
        conf = "high" if score >= 4 else "medium" if score >= 3 else "low"
        return Classification("bee-candidate", conf, reasons, dev_id, extras)

    if sig.PLAUD_NAME_HINT in name.lower():
        matches = [m for m in sig.PLAUD_SN_PREFIXES.values() if m.lower() in name.lower()]
        hint = max(matches, key=len) if matches else None  # "NotePin S" beats "Note"
        return Classification("plaud-candidate", "low",
                              [f"name contains 'plaud' ({name!r}); name-only heuristic"],
                              plaud_model_hint=hint)
    return Classification("other", "none")


# ---------------------------------------------------------------- backends

class Backend(Protocol):
    name: str
    simulated: bool

    async def scan(self, timeout: float) -> list[Advert]: ...
    async def gatt(self, address: str, timeout: float, read_safe: bool) -> list[ServiceInfo]: ...


def _hex(b: bytes | bytearray | None) -> str:
    return bytes(b or b"").hex()


def _label(uuid: str) -> tuple[str | None, str | None]:
    u = uuid.lower()
    if u in sig.BEE_GATT:
        k = sig.BEE_GATT[u]
        return k.name, k.note
    if u in sig.STANDARD_AUDIO_SERVICES:
        return sig.STANDARD_AUDIO_SERVICES[u], "Bluetooth SIG standard audio service"
    if u in sig.SAFE_READ_CHARS:
        return sig.SAFE_READ_CHARS[u], "Bluetooth SIG standard"
    return None, None


def _decode_text(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if text.isprintable() else None


class BleakBackend:
    """Real hardware via Bleak (WinRT on Windows, CoreBluetooth on macOS, BlueZ on Linux)."""

    name = "bleak"
    simulated = False

    async def scan(self, timeout: float) -> list[Advert]:
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for device, adv in found.values():
            out.append(Advert(
                address=device.address,
                name=adv.local_name or device.name,
                rssi=adv.rssi,
                service_uuids=[u.lower() for u in (adv.service_uuids or [])],
                manufacturer_data={int(k): _hex(v) for k, v in (adv.manufacturer_data or {}).items()},
                service_data={k.lower(): _hex(v) for k, v in (adv.service_data or {}).items()},
                tx_power=adv.tx_power,
            ))
        return out

    async def gatt(self, address: str, timeout: float, read_safe: bool) -> list[ServiceInfo]:
        from bleak import BleakClient

        services: list[ServiceInfo] = []
        async with BleakClient(address, timeout=timeout) as client:
            for s in client.services:
                known, _ = _label(s.uuid)
                si = ServiceInfo(s.uuid.lower(), s.description, known)
                for c in s.characteristics:
                    known_c, note = _label(c.uuid)
                    ci = CharInfo(c.uuid.lower(), c.handle, list(c.properties), c.description,
                                  known_c, note, descriptors=[d.uuid.lower() for d in c.descriptors])
                    if read_safe and c.uuid.lower() in sig.SAFE_READ_CHARS and "read" in c.properties:
                        try:
                            raw = bytes(await client.read_gatt_char(c))
                            ci.value_hex, ci.value_text = raw.hex(), _decode_text(raw)
                        except Exception as e:  # encrypted/auth-required reads end up here
                            ci.read_error = f"{type(e).__name__}: {e}"
                    si.characteristics.append(ci)
                services.append(si)
        return services


def get_backend(mock: bool) -> Backend:
    if mock:
        from .mock import MockBackend
        return MockBackend()
    return BleakBackend()


# ------------------------------------------------------------- high level ops

async def scan(backend: Backend, timeout: float = 10.0) -> list[dict[str, Any]]:
    adverts = await backend.scan(timeout)
    rows = []
    for ad in adverts:
        c = classify(ad)
        rows.append({"advert": asdict(ad), "classification": asdict(c)})
    order = {"bee-candidate": 0, "plaud-candidate": 1, "other": 2}
    rows.sort(key=lambda r: (order[r["classification"]["kind"]], -(r["advert"]["rssi"] or -999)))
    return rows


def audio_assessment(services: list[ServiceInfo]) -> dict[str, Any]:
    """What kind of audio/data path, if any, the GATT table exposes."""
    std = [s.known_as for s in services if s.uuid in sig.STANDARD_AUDIO_SERVICES]
    bee_audio = any(c.uuid == sig.BEE_AUDIO_CHAR for s in services for c in s.characteristics)
    proprietary_notify = [
        {"service": s.uuid, "char": c.uuid}
        for s in services if not s.uuid.endswith(sig.SIG_BASE)
        for c in s.characteristics if {"notify", "indicate"} & set(c.properties)
    ]
    if std:
        verdict = "Standard audio service exposed: a generic client could use it."
    elif bee_audio:
        verdict = ("Bee's proprietary encrypted audio characteristic is present. Audio needs the "
                   "per-device key Bee's backend provisions, so it is not usable as a generic interface.")
    elif proprietary_notify:
        verdict = "Only proprietary notify characteristics: format unknown, no standard audio interface."
    else:
        verdict = "No audio or streaming interface visible."
    return {"standard_audio_services": std, "bee_encrypted_audio_char": bee_audio,
            "proprietary_notify_chars": proprietary_notify, "verdict": verdict}


async def inspect(backend: Backend, address: str, timeout: float = 20.0,
                  read_safe: bool = True) -> dict[str, Any]:
    services = await backend.gatt(address, timeout, read_safe)
    return {"address": address,
            "services": [asdict(s) for s in services],
            "audio": audio_assessment(services)}


def run(coro):
    """asyncio.run wrapper (Windows' default Proactor loop works with Bleak's WinRT backend)."""
    return asyncio.run(coro)
