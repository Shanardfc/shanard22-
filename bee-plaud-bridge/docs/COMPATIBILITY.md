# Plaud compatibility analysis

## Requirement matrix

| Plaud requires… | Required? | Evidence | Bee can provide? | Fixed by changing advertisement? |
|---|---|---|---|---|
| Specific Bluetooth advertisement data? | Yes. Scan results already carry the device serial number (device.getSerialNumber() is read from scan hits before any connection), in a format only Plaud's closed SDK knows. | Plaud-AI/plaud-template-app, android/.../managers/DeviceManager.kt (documented) | No. Bee advertises its own service 0xD5C4 and company id 0xBEEE/0xBEEF. | Would at most pass this gate |
| Supported hardware model identifier? | Yes. The model is derived from the serial prefix (888 Note, 880 NotePin, 881 NotePro, 882 NotePin S, 860 One); unknown prefixes resolve to null and are rejected by a whitelist enforced 'during scan and connect'. | Plaud-AI/plaud-template-app, android/.../DeviceModelWhitelistTest.kt (documented) | No. Bee has no Plaud model or serial. | Would at most pass this gate |
| Proprietary GATT services? | Yes. All device traffic goes through Plaud's binary BLE library (PlaudBleSDK / plaud-sdk.aar); its services and commands are not published. | Plaud-AI/plaud-template-app README (sdk/ layout) (documented) | No. Bee exposes only Bee's own proprietary control/audio services. | No |
| Device serial number (server-signed)? | Yes. The app obtains a server signature for the serial ('sn-sign', NiceBuildSdk.signAndStoreDeviceSn) and sends it as X-Device-Signature. | Plaud-AI/plaud-template-app, android/.../managers/DeviceManager.kt (documented) | No. Plaud's servers sign only serials of devices Plaud made. | No |
| Cryptographic authentication? | Yes. Connection runs an RSA pre-handshake (user RSA public key fetched from Plaud's server, 'preHandshake / sendRsaPublic / firstHandshake') then an end-to-end-encrypted handshake. A GATT connection alone 'is NOT success'. | Plaud-AI/plaud-template-app, android/.../managers/DeviceManager.kt (documented) | No. The device side of the handshake lives in Plaud firmware; Bee firmware doesn't implement it. | No |
| Account-based device binding? | Yes. After the handshake the app 'cloud-binds' the serial to the account (cloudBind(sn)); firmware can be 'locked by a previous account' and recovery uses server-side bind_history. | Plaud-AI/plaud-template-app, android/.../managers/DeviceManager.kt (documented) | No. Binding is a server-side record for a genuine Plaud serial. | No |
| Proprietary recording-transfer protocol? | Yes. Files sync over the SDK's BLE file transfer or Wi-Fi fast transfer; audio is Opus (the template ships an OpusRepair helper). | Plaud-AI/plaud-template-app README + common/OpusRepair.kt (documented) | No. Bee streams AES-encrypted AAC live to its own app and doesn't store recordings for transfer. | No |

_The evidence above comes from Plaud's partner SDK and template app. The consumer Plaud iPhone app is closed source; that it uses the same handshake is an inference (level 'inferred'), but it is the same SDK family and the same cloud, and nothing suggests the consumer app is looser._

## Verdict

Not feasible legitimately. Changing the advertisement could at most make a Bee *look* like a Plaud in a scan list. The connection then needs a server-signed Plaud serial, Plaud's RSA + E2EE handshake keys inside Plaud firmware, and a cloud binding to your account. Each of those requires forged credentials or defeated encryption, which this project excludes.

## Peripheral emulation

- iOS (CoreBluetooth peripheral role): an app may advertise only a local name and service UUIDs. No manufacturer data, and while backgrounded the UUIDs move to an Apple-only overflow area. An iPhone cannot carry a Plaud-format advertisement.
- Windows 11 (WinRT GattServiceProvider + BluetoothLEAdvertisementPublisher): peripheral role works only if the adapter reports IsPeripheralRoleSupported (`beeplaud doctor` checks). Bleak is central-only, so a Windows GATT server would need the WinRT APIs directly.
- Even with a perfect peripheral, the emulator would still have to complete Plaud's RSA/E2EE handshake and present a server-signed serial. Hardware support doesn't change the verdict.

## Closest working alternative

Keep Bee as the microphone, export via Bee's official CLI, and bring the content into Plaud through Plaud's supported audio import (Plaud app 'Import Audio' or Plaud Web). Bee does not keep audio, so the feeder renders transcripts to files and, optionally, to clearly labelled synthesized speech. See `beeplaud feed`.
