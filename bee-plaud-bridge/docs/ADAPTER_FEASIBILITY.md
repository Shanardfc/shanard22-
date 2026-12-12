# Phase 4: adapter feasibility (Plaud sees a Bee as a device)

**Verdict: not buildable legitimately. No adapter is shipped, so none is claimed to work.**

## What the adapter would have to do

```
Bee Eclipse --(1) authorized audio--> Bridge (PC or iPhone) --(2) look like a Plaud--> Plaud app
```

### (1) Getting audio out of Bee through an authorized interface

| Path | Status |
|---|---|
| Bee official API / CLI | ✅ Authorized, but **text only**. Bee discards audio. |
| Bee BLE audio characteristic | ❌ AES-128-CTR. The key comes from Bee's backend at pairing. The only known way to get it is logging your own pairing traffic. You excluded that, and it's unverified on Eclipse. |
| Bee BLE without the key | ❌ Ciphertext only. |

So even the input half has no audio source under your rules.

### (2) Being recognized by the Plaud app

Every gate is listed in [COMPATIBILITY.md](COMPATIBILITY.md). In short, the Plaud app:

1. Scans for its own advertisement format, with the serial carried in the advert.
2. Rejects serial prefixes that aren't Plaud models.
3. Gets a **server signature** for that serial.
4. Runs an **RSA pre-handshake** with a key from Plaud's server.
5. Runs an **E2EE handshake** against secrets inside Plaud firmware.
6. **Cloud-binds** the serial to your account.
7. Syncs files over its proprietary BLE or Wi-Fi transfer.

Steps 3–6 can only be passed with credentials Plaud issues to its own hardware. Emulating them means forging device credentials or defeating encryption, both explicitly excluded.

## Peripheral emulation: checked anyway

| Platform | Can it act as a BLE peripheral? | Could it carry a Plaud-style advertisement? |
|---|---|---|
| iPhone (CoreBluetooth) | Yes, a limited peripheral | **No.** Apps may advertise only a local name and service UUIDs, with no manufacturer data. In the background the UUIDs move to an Apple-only overflow area. |
| Windows 11 (WinRT `GattServiceProvider` / `BluetoothLEAdvertisementPublisher`) | Only if the adapter reports `IsPeripheralRoleSupported`. Run `python -m beeplaud doctor`. | Manufacturer data can be published. Bleak is central-only, so this would need the WinRT APIs directly. |

Even if your adapter supports the peripheral role, the emulator still fails at gate 3. Hardware support doesn't change the verdict, so I didn't build a peripheral emulator: it could only ever demonstrate impersonation.

## What would change the verdict

- **Plaud opening its device programme to third-party hardware.** Today the SDK's model enum is closed (Plaud-made devices only). That's a request for Plaud, not a technical fix.
- **Bee adding audio export.** That would make the input half possible. Plaud import would then carry the *original* recording instead of synthesized speech.

Both are worth a feature request to the vendors. Nothing else on this list is legitimately within reach.
