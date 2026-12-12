# Phase 1 & 3 research: Bee Eclipse and Plaud (December 2026)

How to read the evidence labels:

- **Read**: I read the source code or document myself.
- **Summary**: The fact comes from web-search summaries of a page that this research environment couldn't open (Amazon, CNBC, Plaud support and docs.plaud.ai were blocked). Treat these as likely but unconfirmed.
- **Inferred**: My reasoning from the sources above, not stated by any of them.
- **Hardware**: Measured on a real device. **Nothing in this project has this label yet.** See [HARDWARE_TEST.md](HARDWARE_TEST.md).

## 1. Bee Eclipse

| Finding | Evidence |
|---|---|
| Amazon announced Bee Frontier ($74.99 wristband) and **Bee Eclipse** ($99.99) on 2026-10-15. The Eclipse attaches magnetically to the back of a phone and records calls and conversations. | Summary: aboutamazon.com, CNBC, Yahoo review |
| Amazon says Bee **does not store recorded audio**. | Summary: Amazon / press |
| The Bee family is a BLE peripheral that streams audio to the phone. The Bee app relays it to Bee's cloud (attested AWS confidential VMs) for transcription. | Read: lukeslp/beeholder `docs/RESEARCH.md`, citing Bee's Private Compute white paper |
| **No public BLE data exists for the Eclipse itself.** Every community protocol finding is from Pioneer (legacy) or Frontier hardware. | Read: beeholder, beefree |

### Bee BLE layout (Pioneer and Frontier; Eclipse unverified)

From `lucataco/beefree docs/PROTOCOL.md` (MIT, derived from `jkmills/bee-wearable-ble`). Read.

- **Advertisement:** the name is `Bee`, the 16-bit service is `0xD5C4`, and the manufacturer company ID is `0xBEEE` (legacy) or `0xBEEF` (Frontier). The 8-byte device ID is in the manufacturer data.
- **Visibility:** while bonded, a Bee **advertises only to its last central** (the phone it's paired with). A new central can connect only in pairing mode, and pairing a new device "bumps" the old one.
- **GATT:**
  - Control service `03d5d5c4-a86c-11ee-9d89-8f2089a49e7e`
  - Control characteristic `05e1f93c-…` (write/notify)
  - Audio characteristic `b189a505-…` (notify)
  - MCUmgr SMP (firmware management) `8d53dc1d-…`
- **Audio encryption:** audio is AES-128-CTR encrypted AAC at 16 kHz. The key is a per-device token that **Bee's backend issues** and the app writes at pairing (`SetEncryptionKey`).

Community projects (FreeBee, Release-the-Bee, Beeholder) capture local audio by logging their *own* phone's Bluetooth traffic to extract that token. This project **does not** do that: you ruled out working around encryption, and it hasn't been shown to work on an Eclipse anyway.

All of these identifiers are in `beeplaud/signatures.py` as *hints*. The scanner reports which hint matched, so a real Eclipse scan will confirm or refute them.

### Bee's official developer access

The official Bee CLI (`@beeai/cli`, MIT, `bee-computer/bee-cli`) provides the following. Read.

- **Setup:** it needs Developer Mode in the Bee iPhone app (Settings → tap the version number 5 times), then `bee login`.
- **Data available:** conversations, verbatim utterance transcripts (speaker, text, timestamps), summaries, facts, todos, journals, daily summaries, locations, photos, a live event stream, `bee sync` markdown export, and `bee mcp serve`.
- **What's missing: there is no audio endpoint.** The conversation detail type has `transcriptions[].utterances[]` and no audio field.

This repository's Nexus app already uses this API ([../../docs/BEE.md](../../docs/BEE.md)).

## 2. Plaud

| Finding | Evidence |
|---|---|
| Plaud's **consumer app has no public API** for personal recordings. | Summary (via this repo's [docs/PLAUD.md](../../docs/PLAUD.md) research) |
| The **Plaud Developer Platform** is a B2B programme: an Embedded SDK (iOS/Android) for building partner apps *around Plaud hardware*, plus a Transcription API. Access requires onboarding approval. | Summary: docs.plaud.ai. Read: Plaud-AI/plaud-template-app README |
| The SDK only drives **Plaud-made devices**. `PlaudDeviceModel` has exactly Note, NotePin, NotePro, NotePin S and One, keyed by serial prefix (888/880/881/882/860). Unknown prefixes resolve to null, and a whitelist is enforced "during scan and connect". | Read: `DeviceModelWhitelistTest.kt`, `DeviceManager.kt` |
| Connecting: the serial is read from the advertisement, the server signs the serial ("sn-sign"), then an RSA pre-handshake uses a user key fetched from Plaud's server, then an **E2EE handshake**. A bare GATT connection "is NOT success". | Read: `DeviceManager.kt` |
| Binding: after the handshake the app **cloud-binds** the serial to the account. Firmware can be "locked by a previous account". | Read: `DeviceManager.kt` |
| Transfer: BLE file sync or Wi-Fi fast transfer, with Opus audio. | Read: README, `OpusRepair.kt` |
| The BLE wire protocol is inside closed binaries (`PlaudBleSDK.framework`, `plaud-sdk.aar`). | Read: README |
| **Supported import:** Plaud app → Record → Import Audio → From Files / From Photos, or the iOS share sheet → Plaud. Plaud Web → Import audio. Formats are MP3, MP4, WAV, AAC and similar, **up to 5 h per file**. Imported files get the same transcription, summaries and templates as device recordings. | Summary: support.plaud.ai "Audio import" |

Caveat: the template app uses Plaud's *partner* SDK. That the closed consumer app performs the same handshake is **inferred**: it's the same SDK family and the same cloud, and nothing suggests the consumer app is more permissive.

## 3. Can a software bridge translate between them?

There are two halves:

- **Bee → bridge.** The only authorized interface is Bee's official API/CLI, and it yields **text, not audio**. The BLE audio stream is encrypted with a key Bee's backend controls.
- **Bridge → Plaud app as a "device".** This would mean passing seven gates. Changing the advertisement could at most get past the first one or two, and only by claiming a real Plaud serial. The serial signature, RSA/E2EE handshake and account binding each need credentials only Plaud can issue. Full matrix: [COMPATIBILITY.md](COMPATIBILITY.md).

**Conclusion:** direct pairing isn't technically possible within your rules (no forged credentials, no defeated encryption, no server changes). The workable path is Plaud's supported **audio import**. See [ALTERNATIVE.md](ALTERNATIVE.md).

## Sources

- Bee CLI and skill: <https://github.com/bee-computer/bee-cli>, <https://github.com/bee-computer/bee-skill>
- Bee BLE protocol (community): <https://github.com/lucataco/beefree> (`docs/PROTOCOL.md`), <https://github.com/jkmills/bee-wearable-ble>, <https://github.com/lukeslp/beeholder>, <https://github.com/pablo-collantes/Release-the-Bee>
- Plaud SDK template app (official): <https://github.com/Plaud-AI/plaud-template-app>
- Plaud developer docs: <https://docs.plaud.ai> (search summary only)
- Plaud audio import: <https://support.plaud.ai/hc/en-us/articles/50609466994713-Audio-import> (search summary only)
- Amazon announcement: <https://www.aboutamazon.com/news/devices/amazon-personal-ai-bee-frontier-bee-eclipse> (search summary only)
- CNBC: <https://www.cnbc.com/2026/10/15/amazon-bee-frontier-eclipse-ai-devices.html> (search summary only)
- Yahoo review: <https://tech.yahoo.com/wearables/articles/bee-eclipse-review-100-ai-140000583.html> (search summary only)
