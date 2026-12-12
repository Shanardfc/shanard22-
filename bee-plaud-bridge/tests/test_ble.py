"""BLE discovery/inspection tests. All SIMULATED (mock backend); no hardware involved."""

import asyncio
import inspect as pyinspect
import re

from beeplaud import ble, signatures as sig
from beeplaud.ble import Advert, CharInfo, ServiceInfo
from beeplaud.mock import MockBackend, _bee_id_payload


def test_device_id_matches_documented_byte_order():
    payload = bytes([0x08, 0x07, 0x06, 0x05, 0x04, 0x03, 0x02, 0x01])
    # LE32(bytes 4..7) = 0x01020304, then LE32(bytes 0..3) = 0x05060708
    assert sig.bee_device_id(0xBEEE, payload) == "0102030405060708"
    assert sig.bee_device_id(0x004C, payload) is None
    assert sig.bee_device_id(0xBEEE, payload[:7]) is None


def test_frontier_trailer():
    payload = _bee_id_payload(1, 2) + bytes([0x01, 0x04, 0x00])
    assert sig.bee_frontier_extras(0xBEEF, payload) == {"marker": 1, "hardware_rev": 4, "bonded": False}
    assert sig.bee_frontier_extras(0xBEEE, payload) is None


def test_classify_levels():
    full = Advert("x", "Bee", -50, [sig.BEE_ADVERTISED_SERVICE], {0xBEEE: _bee_id_payload(1, 2).hex()})
    c = ble.classify(full)
    assert (c.kind, c.confidence) == ("bee-candidate", "high")
    assert c.bee_device_id == "0000000100000002"

    svc_only = ble.classify(Advert("x", None, -50, [sig.BEE_ADVERTISED_SERVICE.upper()]))
    assert (svc_only.kind, svc_only.confidence) == ("bee-candidate", "medium")

    name_only = ble.classify(Advert("x", "Bee Eclipse", -50))
    assert (name_only.kind, name_only.confidence) == ("bee-candidate", "low")

    plaud = ble.classify(Advert("x", "Plaud NotePin S", -50))
    assert plaud.kind == "plaud-candidate" and plaud.plaud_model_hint == "Plaud NotePin S"

    # Name-only matching is deliberately weak: unrelated "Bee…" names are flagged, but only as "low".
    assert ble.classify(Advert("x", "Beeline Speaker", -50)).confidence == "low"
    assert ble.classify(Advert("x", "Headphones", -50)).kind == "other"


def test_scan_sorts_bee_first():
    rows = asyncio.run(ble.scan(MockBackend(), 1))
    kinds = [r["classification"]["kind"] for r in rows]
    assert kinds[:2] == ["bee-candidate", "bee-candidate"]
    assert kinds.index("plaud-candidate") < kinds.index("other")
    assert rows[0]["advert"]["rssi"] >= rows[1]["advert"]["rssi"]


def test_inspect_mock_bee():
    res = asyncio.run(ble.inspect(MockBackend(), "AA:BB:CC:00:00:01"))
    assert res["audio"]["bee_encrypted_audio_char"] is True
    assert res["audio"]["standard_audio_services"] == []
    names = {c["known_as"] for s in res["services"] for c in s["characteristics"]}
    assert "Bee audio stream" in names


def test_audio_assessment_standard_and_none():
    std = [ServiceInfo(sig.uuid16(0x1850), "PACS", "Published Audio Capabilities (LE Audio)")]
    assert "Standard audio" in ble.audio_assessment(std)["verdict"]
    empty = [ServiceInfo(sig.uuid16(0x1800), "GAP", None,
                         [CharInfo(sig.uuid16(0x2A00), 1, ["read"], "Device Name")])]
    assert ble.audio_assessment(empty)["verdict"].startswith("No audio")
    custom = [ServiceInfo("12345678-1234-1234-1234-123456789abc", "?", None,
                          [CharInfo("12345678-1234-1234-1234-123456789abd", 2, ["notify"], "?")])]
    assert "proprietary notify" in ble.audio_assessment(custom)["verdict"]


def test_real_backend_is_read_only():
    """Guard: the hardware backend must never write, subscribe, pair or touch firmware."""
    src = pyinspect.getsource(ble.BleakBackend)
    forbidden = ["write_gatt_char", "write_gatt_descriptor", "start_notify", "pair(", "unpair("]
    for word in forbidden:
        assert word not in src, word
    reads = re.findall(r"read_gatt_char\(", src)
    assert len(reads) == 1 and "SAFE_READ_CHARS" in src
