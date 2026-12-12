# Bee Eclipse × Plaud: investigation toolkit

Can an Amazon **Bee Eclipse** work as a device inside the official **Plaud** app? This project researches that question, provides read-only Bluetooth diagnostics for Windows, and builds the closest working alternative.

> **Status (December 2026):** everything is tested against **simulated** devices only. Nothing has run against a real Bee Eclipse, Bee account or Plaud account yet. See [docs/HARDWARE_TEST.md](docs/HARDWARE_TEST.md).

## The answer, by phase

| Phase | Result |
|---|---|
| 1. Research | Bee is a BLE peripheral. Its audio is AES-encrypted with a key Bee's backend issues, and Bee keeps **no audio**. Bee's official CLI gives transcripts and summaries. Plaud's SDK only accepts **Plaud-made** devices. [RESEARCH.md](docs/RESEARCH.md) |
| 2. BLE investigation | `scan`, `inspect`, `doctor`: read-only, with logs saved locally. **Ready; not yet run on your Eclipse.** |
| 3. Compatibility | Plaud needs a whitelisted serial, a **server-signed** serial, an **RSA + E2EE handshake** and **cloud binding**. Changing the advertisement alone can never be enough. [COMPATIBILITY.md](docs/COMPATIBILITY.md) |
| 4. Adapter | **Not feasible legitimately.** Every remaining gate needs forged Plaud credentials or defeated encryption. No adapter is shipped or claimed. [ADAPTER_FEASIBILITY.md](docs/ADAPTER_FEASIBILITY.md) |
| 5. Build and test | 20 tests (simulated), a self-test, and a real speech-engine run. |
| 6. Alternative | Bee CLI → `feed` → Plaud Web **Import audio**. Bee stays the microphone, and no iPhone is needed for the upload. Audio is synthesized from Bee's transcript, because Bee keeps none. [ALTERNATIVE.md](docs/ALTERNATIVE.md) |

## Install (Windows 11)

```powershell
cd bee-plaud-bridge
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m beeplaud doctor
python -m beeplaud selftest        # simulated end-to-end check
```

Requires Python 3.10+ and a Bluetooth LE adapter. `bleak` handles BLE (WinRT on Windows). `pyttsx3` is optional, for `feed --tts`.

## Commands

| Command | What it does | Touches the Bee? |
|---|---|---|
| `python -m beeplaud doctor` | Checks Python, Bleak, adapter (LE, central and peripheral roles), Bee CLI and speech engine | No |
| `python -m beeplaud scan [--all] [--timeout 30]` | Lists nearby BLE devices and flags Bee/Plaud candidates, with the reason for each match | Passive listening only |
| `python -m beeplaud inspect ADDRESS --yes-connect` | Connects and lists GATT services and characteristics. Reads standard values only and judges the audio interface. | Connects; **never writes or subscribes** |
| `python -m beeplaud analyze [report.json]` | Writes the Plaud compatibility matrix, optionally with your scan/inspect evidence | No |
| `python -m beeplaud feed [--tts] [--limit N]` | Bee conversations → `.txt`/`.md` (and `_SYNTHESIZED.wav`) for Plaud import | No (uses Bee's official API) |
| `python -m beeplaud selftest` | End-to-end run on mock devices | No (simulated) |

Add `--mock` to `scan` or `inspect` to use simulated devices, and `--shareable` to mask addresses and IDs in saved reports. Reports go to `diagnostics/`. Simulated ones are named `…-SIMULATED.json/.md` and marked `"simulated": true`.

## Safety rules (enforced in code and tests)

- No characteristic or descriptor writes, and no notification subscriptions (a subscription writes to the device). `tests/test_ble.py::test_real_backend_is_read_only` fails if any are added.
- Reads only standard Bluetooth SIG identity and battery characteristics.
- `inspect` refuses to connect without `--yes-connect`, because pairing a Bee to a new device can unpair it from your iPhone.
- No firmware access, no key extraction, no Plaud impersonation.

## Layout

```
beeplaud/
  signatures.py   sourced identifiers (Bee community RE, Plaud SDK), each with provenance
  ble.py          scanner, classifier, read-only GATT inspector, audio-interface assessment
  mock.py         simulated devices built only from documented formats
  analysis.py     Plaud requirement matrix + verdict
  bee_export.py   official Bee CLI wrapper (field names from the CLI source)
  plaud_feed.py   transcript files + optional synthesized speech for Plaud import
  report.py       JSON/Markdown diagnostic logs, redaction
  doctor.py       environment and adapter checks
docs/             research, compatibility, feasibility, alternative, troubleshooting, hardware test plan
tests/            pytest (all simulated)
```

## Development

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Related: this repository's Nexus app already reads Bee transcripts through the same official API ([../docs/BEE.md](../docs/BEE.md)) and imports Plaud exports ([../docs/PLAUD.md](../docs/PLAUD.md)).

## License and credits

The Bee BLE identifiers come from MIT-licensed community research ([beefree](https://github.com/lucataco/beefree), [jkmills/bee-wearable-ble](https://github.com/jkmills/bee-wearable-ble)). The Plaud facts come from Plaud's Apache-2.0 [template app](https://github.com/Plaud-AI/plaud-template-app). No code was copied from either. Bee and Plaud are trademarks of their owners, and this project isn't affiliated with either.
