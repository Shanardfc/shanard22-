"""Known identifiers, each with its source and how far it has been verified.

Nothing in this file is guessed. Every value comes from a source named next to it.
"Verified" here means verified by *that source* on *that hardware*; none of these
values has yet been confirmed on a Bee Eclipse. The scanner treats them as hints and
reports exactly which hint matched, so a real Eclipse scan can confirm or refute them.
"""

from __future__ import annotations

from dataclasses import dataclass

SIG_BASE = "-0000-1000-8000-00805f9b34fb"


def uuid16(short: int) -> str:
    """Expand a 16-bit Bluetooth SIG UUID to the 128-bit form Bleak reports."""
    return f"0000{short:04x}{SIG_BASE}"


# --------------------------------------------------------------------------- Bee

BEE_SOURCE = (
    "Community reverse engineering: lucataco/beefree docs/PROTOCOL.md (MIT), derived from "
    "jkmills/bee-wearable-ble (MIT); checked on Bee Pioneer (fw 0.6.1) and, per "
    "lukeslp/beeholder, Bee Frontier (fw 1.0.12). NOT yet observed on a Bee Eclipse."
)

BEE_LOCAL_NAME = "Bee"
BEE_ADVERTISED_SERVICE = uuid16(0xD5C4)  # 16-bit service in the advertisement
BEE_COMPANY_IDS = {
    0xBEEE: "Bee legacy / Pioneer (manufacturer data = 8-byte device id)",
    0xBEEF: "Bee Frontier (device id + 0x01 + hardware rev + bonded flag)",
}


@dataclass(frozen=True)
class KnownChar:
    uuid: str
    name: str
    note: str


BEE_GATT = {
    "03d5d5c4-a86c-11ee-9d89-8f2089a49e7e": KnownChar(
        "03d5d5c4-a86c-11ee-9d89-8f2089a49e7e", "Bee control service", "proprietary"),
    "05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e": KnownChar(
        "05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e", "Bee control channel",
        "write/notify; proprietary command protocol. This tool never writes to it."),
    "b189a505-a86c-11ee-a5fb-8f2089a49e7e": KnownChar(
        "b189a505-a86c-11ee-a5fb-8f2089a49e7e", "Bee audio stream",
        "notify; AES-128-CTR encrypted AAC, key provisioned by Bee's backend at pairing."),
    "8d53dc1d-1db7-4cd3-868b-8a527460aa84": KnownChar(
        "8d53dc1d-1db7-4cd3-868b-8a527460aa84", "MCUmgr SMP service",
        "firmware management. This tool never touches it."),
    "da2e7828-fbce-4e01-ae9e-261174997c48": KnownChar(
        "da2e7828-fbce-4e01-ae9e-261174997c48", "MCUmgr SMP characteristic",
        "firmware management. This tool never touches it."),
}

BEE_AUDIO_CHAR = "b189a505-a86c-11ee-a5fb-8f2089a49e7e"


def bee_device_id(company_id: int, payload: bytes) -> str | None:
    """Device id string as documented: LE32(bytes 4..7) then LE32(bytes 0..3), 16 hex digits."""
    if company_id not in BEE_COMPANY_IDS or len(payload) < 8:
        return None
    hi = int.from_bytes(payload[4:8], "little")
    lo = int.from_bytes(payload[0:4], "little")
    return f"{hi:08X}{lo:08X}"


def bee_frontier_extras(company_id: int, payload: bytes) -> dict | None:
    """Frontier trailer after the id: 0x01, hardware revision, bonded flag (per beefree)."""
    if company_id != 0xBEEF or len(payload) < 11:
        return None
    return {"marker": payload[8], "hardware_rev": payload[9], "bonded": bool(payload[10])}


# ------------------------------------------------------------------------- Plaud

PLAUD_SOURCE = (
    "Plaud-AI/plaud-template-app (official, Apache-2.0): DeviceModelWhitelistTest.kt and "
    "DeviceManager.kt. The BLE wire protocol itself is inside Plaud's closed binary SDK "
    "(plaud-sdk.aar / PlaudBleSDK.framework) and is NOT publicly documented."
)

# Serial-number prefixes -> model, exactly as asserted in Plaud's own SDK contract test.
PLAUD_SN_PREFIXES = {
    "888": "Plaud Note",
    "880": "Plaud NotePin",
    "881": "Plaud NotePro",
    "882": "Plaud NotePin S",
    "860": "Plaud One",
}
# Plaud does not publish its GATT UUIDs or advertisement layout. We deliberately list none.
# Name matching below is a low-confidence heuristic (the template app shows names like
# "Plaud NotePin S"), used only to label devices in a scan, never to imitate them.
PLAUD_NAME_HINT = "plaud"


# ------------------------------------------------------- Bluetooth SIG standards

# Standard (SIG-assigned) services. If a device exposed these, a generic app could
# use them without any vendor secret. Names from the Bluetooth Assigned Numbers.
STANDARD_AUDIO_SERVICES = {
    uuid16(0x1844): "Volume Control",
    uuid16(0x184D): "Microphone Control",
    uuid16(0x184E): "Audio Stream Control (LE Audio)",
    uuid16(0x184F): "Broadcast Audio Scan (LE Audio)",
    uuid16(0x1850): "Published Audio Capabilities (LE Audio)",
    uuid16(0x1853): "Common Audio",
    uuid16(0x1855): "Telephony and Media Audio",
}

# Characteristics that are safe to READ: standard, read-only identity/battery values.
SAFE_READ_CHARS = {
    uuid16(0x2A00): "Device Name",
    uuid16(0x2A01): "Appearance",
    uuid16(0x2A19): "Battery Level",
    uuid16(0x2A24): "Model Number",
    uuid16(0x2A25): "Serial Number",
    uuid16(0x2A26): "Firmware Revision",
    uuid16(0x2A27): "Hardware Revision",
    uuid16(0x2A28): "Software Revision",
    uuid16(0x2A29): "Manufacturer Name",
    uuid16(0x2A50): "PnP ID",
}
# Values that identify the physical unit: kept in local logs, masked in shareable reports.
SENSITIVE_CHARS = {uuid16(0x2A25)}
