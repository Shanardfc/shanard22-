"""Simulated BLE backend for tests and dry runs. Everything here is SIMULATED.

The Bee devices are built only from the documented Pioneer/Frontier formats in
signatures.py (no Eclipse data exists publicly, so none is invented). Reports produced
with this backend carry "simulated": true and must never be read as hardware results.
"""

from __future__ import annotations

from . import signatures as sig
from .ble import Advert, CharInfo, ServiceInfo

GAP = sig.uuid16(0x1800)
GATT_SVC = sig.uuid16(0x1801)


def _bee_id_payload(hi: int, lo: int) -> bytes:
    # Inverse of signatures.bee_device_id: bytes 0..3 = LE32(lo), 4..7 = LE32(hi).
    return lo.to_bytes(4, "little") + hi.to_bytes(4, "little")


MOCK_ADVERTS = [
    Advert("AA:BB:CC:00:00:01", "Bee", -52, [sig.BEE_ADVERTISED_SERVICE],
           {0xBEEF: (_bee_id_payload(0x0011AABB, 0xCCDDEEFF) + bytes([0x01, 0x04, 0x01])).hex()}),
    Advert("AA:BB:CC:00:00:02", "Bee", -77, [sig.BEE_ADVERTISED_SERVICE],
           {0xBEEE: _bee_id_payload(0x01020304, 0x05060708).hex()}),
    Advert("AA:BB:CC:00:00:03", "Plaud NotePin S", -68, []),
    Advert("AA:BB:CC:00:00:04", "Some Headphones", -60, [sig.uuid16(0x180F)], {0x004C: "0215"}),
    Advert("AA:BB:CC:00:00:05", None, -90, []),
]


def _bee_services() -> list[ServiceInfo]:
    return [
        ServiceInfo(GAP, "Generic Access Profile", None, [
            CharInfo(sig.uuid16(0x2A00), 3, ["read"], "Device Name", "Device Name",
                     "Bluetooth SIG standard"),
        ]),
        ServiceInfo(GATT_SVC, "Generic Attribute Profile", None, []),
        ServiceInfo("03d5d5c4-a86c-11ee-9d89-8f2089a49e7e", "Unknown", "Bee control service", [
            CharInfo("05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e", 10,
                     ["write", "write-without-response", "notify"], "Unknown",
                     *_known("05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e"), descriptors=[sig.uuid16(0x2902)]),
            CharInfo(sig.BEE_AUDIO_CHAR, 13, ["notify"], "Unknown",
                     *_known(sig.BEE_AUDIO_CHAR), descriptors=[sig.uuid16(0x2902)]),
        ]),
        ServiceInfo("8d53dc1d-1db7-4cd3-868b-8a527460aa84", "Unknown", "MCUmgr SMP service", [
            CharInfo("da2e7828-fbce-4e01-ae9e-261174997c48", 17,
                     ["write-without-response", "notify"], "Unknown",
                     *_known("da2e7828-fbce-4e01-ae9e-261174997c48"), descriptors=[sig.uuid16(0x2902)]),
        ]),
    ]


def _known(uuid: str) -> tuple[str, str]:
    k = sig.BEE_GATT[uuid]
    return k.name, k.note


class MockBackend:
    name = "mock"
    simulated = True

    async def scan(self, timeout: float) -> list[Advert]:
        return [Advert(**vars(a)) for a in MOCK_ADVERTS]

    async def gatt(self, address: str, timeout: float, read_safe: bool) -> list[ServiceInfo]:
        if address not in {"AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"}:
            raise ConnectionError(f"[simulated] device {address} not connectable")
        services = _bee_services()
        if read_safe:
            services[0].characteristics[0].value_hex = b"Bee".hex()
            services[0].characteristics[0].value_text = "Bee"
        return services
