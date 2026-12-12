# Troubleshooting, and platform limits

## Scan fails immediately

- Turn on Bluetooth: Settings → Bluetooth & devices → Bluetooth **On**.
- Run `python -m beeplaud doctor`.
  - It should show `[ OK ] Bluetooth Low Energy supported` and `Central role`.
  - "No default adapter" means Windows can't see a Bluetooth radio. Check Device Manager, or plug in a BLE 4.0+ dongle.
- Use a normal (non-admin) PowerShell with Python from python.org or `winget install Python.Python.3.12`. The Microsoft Store Python sometimes can't load Bleak's WinRT modules. Reinstall with `pip install --force-reinstall bleak`.
- On a remote desktop or VM, Bluetooth usually isn't passed through. Run on the physical PC.

## Scanner doesn't see my Bee

This is **expected** while the Bee is paired with your iPhone. Community testing on Pioneer and Frontier shows a bonded Bee advertises only to its own phone. Try these in order:

1. Run `python -m beeplaud scan --all --timeout 30` with the PC close to the Bee (under 1 m). Look for any device whose RSSI climbs as you bring the Bee closer. On Eclipse the name and IDs may differ from the documented Pioneer and Frontier values. That's what this test is for.
2. Put the iPhone in Airplane mode, or switch its Bluetooth off in Settings (not Control Center), then scan again. The Bee may start advertising when its phone disappears.
3. Use pairing mode **only if you accept re-pairing the Bee with your iPhone afterwards.** Use Bee's own instructions for pairing to a new phone.
   - Don't guess button sequences. On Frontier, community notes say five presses can reset pairing *and* sealing.

## Connect fails or times out (`inspect`)

- The Bee must be advertising to the PC (see above). A bonded Bee refuses new centrals outside pairing mode.
- Windows caches GATT tables. If you see stale services, go to Settings → Bluetooth & devices → the device → **Remove**, then try again.
- Windows may show a pairing pop-up. Approving it bonds the Bee to the PC, which can unpair it from the iPhone.
- A "read failed: … insufficient authentication/encryption" message on a characteristic is normal. The tool reads only standard characteristics and moves on.

## `feed` errors

| Message | Fix |
|---|---|
| `Bee CLI not found` | `npm i -g @beeai/cli`, then open a **new** terminal so PATH updates. Or pass `--bee C:\path\to\bee.cmd`. |
| `did not return JSON` / `Please run bee login` | Run `bee login` and approve it in the Bee app. Check with `bee me`. |
| Developer Mode missing | Bee iPhone app → Settings → tap the version number 5 times. |
| `skipped (Bee still processing…)` | Bee hasn't finished that conversation. The next run picks it up. |
| `speech failed: voice output formats differ` | Install voices of the same type, or remove an odd third-party voice. The text files are still written. |
| `pyttsx3` import error | `pip install pyttsx3`. It's only needed for `--tts`. |
| Plaud rejects a file | Plaud's limit is 5 h per file. Very long conversations are refused before synthesis. |

## Platform limits that shape this project

### Windows (Bleak / WinRT)

- **Central only:** Bleak can scan and connect, but can't act as a device (peripheral). WinRT can, but only on adapters that report peripheral-role support (`doctor` shows this).
- **No raw radio access:** Windows doesn't expose HCI snooping or other devices' connections. Seeing the iPhone ↔ Bee traffic would need a dedicated sniffer (e.g. nRF52840 dongle + nRF Sniffer), and the audio would still be encrypted.
- **Address handling:** devices using resolvable private addresses can appear under a new address between scans. The tool records the advertisement contents too, so the device ID still matches.
- **Pairing is OS-controlled:** Windows decides when to show pairing pop-ups. The tool never requests pairing itself.

### iPhone (iOS)

- Apps can't see or join another app's BLE connection. Only the Bee app talks to your Bee, and only the Plaud app talks to Plaud devices.
- A custom iPhone app can advertise only a name and service UUIDs, with no manufacturer data, so it can't carry a Plaud-format advertisement.
- No Python and no background BLE scanning without an installed app. That's why the tooling runs on the Windows PC.
