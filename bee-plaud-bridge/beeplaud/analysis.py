"""Plaud compatibility analysis: what the Plaud app requires vs. what a Bee can legitimately offer.

Evidence levels used below:
  documented   - stated in Plaud's official public source (Plaud-AI/plaud-template-app).
  inferred     - follows from that source, but the consumer Plaud app itself is closed and
                 was not inspected (the template app uses Plaud's partner SDK).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

T = "Plaud-AI/plaud-template-app, android/.../managers/DeviceManager.kt"
W = "Plaud-AI/plaud-template-app, android/.../DeviceModelWhitelistTest.kt"


@dataclass(frozen=True)
class Requirement:
    key: str
    question: str
    plaud_requires: str
    evidence: str
    level: str
    bee_can_provide: str
    fixable_by_advertising: bool
    legit_path: str


REQUIREMENTS = [
    Requirement(
        "advertisement", "Specific Bluetooth advertisement data?",
        "Yes. Scan results already carry the device serial number (device.getSerialNumber() is read "
        "from scan hits before any connection), in a format only Plaud's closed SDK knows.",
        T, "documented",
        "No. Bee advertises its own service 0xD5C4 and company id 0xBEEE/0xBEEF.",
        True,
        "Copying a Plaud advertisement means claiming a real Plaud serial: impersonation, and it "
        "only gets past the first of seven gates.",
    ),
    Requirement(
        "model", "Supported hardware model identifier?",
        "Yes. The model is derived from the serial prefix (888 Note, 880 NotePin, 881 NotePro, "
        "882 NotePin S, 860 One); unknown prefixes resolve to null and are rejected by a whitelist "
        "enforced 'during scan and connect'.",
        W, "documented",
        "No. Bee has no Plaud model or serial.",
        True,
        "None. A Plaud-prefixed serial would be a forged device identity.",
    ),
    Requirement(
        "gatt", "Proprietary GATT services?",
        "Yes. All device traffic goes through Plaud's binary BLE library (PlaudBleSDK / plaud-sdk.aar); "
        "its services and commands are not published.",
        "Plaud-AI/plaud-template-app README (sdk/ layout)", "documented",
        "No. Bee exposes only Bee's own proprietary control/audio services.",
        False,
        "None without reverse-engineering Plaud's closed SDK, and that alone would not pass the gates below.",
    ),
    Requirement(
        "serial", "Device serial number (server-signed)?",
        "Yes. The app obtains a server signature for the serial ('sn-sign', "
        "NiceBuildSdk.signAndStoreDeviceSn) and sends it as X-Device-Signature.",
        T, "documented",
        "No. Plaud's servers sign only serials of devices Plaud made.",
        False,
        "None. Plaud's servers would have to sign a serial for non-Plaud hardware.",
    ),
    Requirement(
        "crypto", "Cryptographic authentication?",
        "Yes. Connection runs an RSA pre-handshake (user RSA public key fetched from Plaud's server, "
        "'preHandshake / sendRsaPublic / firstHandshake') then an end-to-end-encrypted handshake. "
        "A GATT connection alone 'is NOT success'.",
        T, "documented",
        "No. The device side of the handshake lives in Plaud firmware; Bee firmware doesn't implement it.",
        False,
        "None. Emulating it would require Plaud device keys: forging credentials / defeating encryption.",
    ),
    Requirement(
        "binding", "Account-based device binding?",
        "Yes. After the handshake the app 'cloud-binds' the serial to the account (cloudBind(sn)); "
        "firmware can be 'locked by a previous account' and recovery uses server-side bind_history.",
        T, "documented",
        "No. Binding is a server-side record for a genuine Plaud serial.",
        False,
        "None. This is Plaud's account system; bypassing it is out of scope.",
    ),
    Requirement(
        "transfer", "Proprietary recording-transfer protocol?",
        "Yes. Files sync over the SDK's BLE file transfer or Wi-Fi fast transfer; audio is Opus "
        "(the template ships an OpusRepair helper).",
        "Plaud-AI/plaud-template-app README + common/OpusRepair.kt", "documented",
        "No. Bee streams AES-encrypted AAC live to its own app and doesn't store recordings for transfer.",
        False,
        "None directly. Plaud's supported audio import (app or web) is the legitimate entry point.",
    ),
]

CONSUMER_APP_NOTE = (
    "The evidence above comes from Plaud's partner SDK and template app. The consumer Plaud iPhone "
    "app is closed source; that it uses the same handshake is an inference (level 'inferred'), but "
    "it is the same SDK family and the same cloud, and nothing suggests the consumer app is looser."
)


def verdict() -> dict[str, Any]:
    gates_after_ad = [r.key for r in REQUIREMENTS if not r.fixable_by_advertising]
    return {
        "direct_plaud_pairing_feasible": False,
        "advertising_change_sufficient": False,
        "gates_not_fixable_by_advertising": gates_after_ad,
        "summary": (
            "Not feasible legitimately. Changing the advertisement could at most make a Bee *look* like "
            "a Plaud in a scan list. The connection then needs a server-signed Plaud serial, Plaud's "
            "RSA + E2EE handshake keys inside Plaud firmware, and a cloud binding to your account. Each "
            "of those requires forged credentials or defeated encryption, which this project excludes."
        ),
        "closest_alternative": (
            "Keep Bee as the microphone, export via Bee's official CLI, and bring the content into "
            "Plaud through Plaud's supported audio import (Plaud app 'Import Audio' or Plaud Web). "
            "Bee does not keep audio, so the feeder renders transcripts to files and, optionally, "
            "to clearly labelled synthesized speech. See `beeplaud feed`."
        ),
    }


def peripheral_emulation_notes() -> list[str]:
    return [
        "iOS (CoreBluetooth peripheral role): an app may advertise only a local name and service "
        "UUIDs. No manufacturer data, and while backgrounded the UUIDs move to an Apple-only "
        "overflow area. An iPhone cannot carry a Plaud-format advertisement.",
        "Windows 11 (WinRT GattServiceProvider + BluetoothLEAdvertisementPublisher): peripheral "
        "role works only if the adapter reports IsPeripheralRoleSupported (`beeplaud doctor` checks). "
        "Bleak is central-only, so a Windows GATT server would need the WinRT APIs directly.",
        "Even with a perfect peripheral, the emulator would still have to complete Plaud's RSA/E2EE "
        "handshake and present a server-signed serial. Hardware support doesn't change the verdict.",
    ]


def to_markdown(hardware: dict[str, Any] | None = None) -> str:
    v = verdict()
    lines = ["# Plaud compatibility analysis", ""]
    if hardware is not None:
        sim = hardware.get("simulated")
        lines += ["## Device evidence", "",
                  f"- Source report: `{hardware.get('_path', '(in memory)')}`",
                  f"- **{'SIMULATED (mock backend), not hardware' if sim else 'Real hardware scan'}**", ""]
        bees = [r for r in hardware.get("devices", [])
                if r["classification"]["kind"] == "bee-candidate"]
        if "devices" in hardware:
            lines.append(f"- Bee candidates found: {len(bees)}")
            for r in bees:
                c, a = r["classification"], r["advert"]
                lines.append(f"  - {a['address']} name={a['name']!r} confidence={c['confidence']} "
                             f"id={c['bee_device_id']} ({'; '.join(c['reasons'])})")
        if "audio" in hardware:
            lines.append(f"- Audio interface: {hardware['audio']['verdict']}")
        lines.append("")
    lines += ["## Requirement matrix", "",
              "| Plaud requires… | Required? | Evidence | Bee can provide? | Fixed by changing advertisement? |",
              "|---|---|---|---|---|"]
    for r in REQUIREMENTS:
        lines.append(f"| {r.question} | {r.plaud_requires} | {r.evidence} ({r.level}) | "
                     f"{r.bee_can_provide} | {'Would at most pass this gate' if r.fixable_by_advertising else 'No'} |")
    lines += ["", f"_{CONSUMER_APP_NOTE}_", "", "## Verdict", "", v["summary"], "",
              "## Peripheral emulation", ""]
    lines += [f"- {n}" for n in peripheral_emulation_notes()]
    lines += ["", "## Closest working alternative", "", v["closest_alternative"], ""]
    return "\n".join(lines)
