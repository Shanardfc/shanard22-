# Real-hardware test plan and results log

Nothing below has been run on real hardware yet. Each result is filled in only from a real run, with the saved `diagnostics/` file named next to it.

## Test 1: passive scan (no risk to pairing)

Prerequisites: Windows 11 PC with Bluetooth on, the Bee Eclipse within 1 m, and the iPhone nearby as usual.

```powershell
python -m beeplaud doctor
python -m beeplaud scan --all --timeout 30
```

Then repeat with the iPhone's Bluetooth switched off in Settings (not Control Center):

```powershell
python -m beeplaud scan --all --timeout 30
```

What this answers:

- Does the Eclipse advertise at all when its phone is present? When it's absent?
- Does it use the documented Bee identifiers (name `Bee`, service `0xD5C4`, company `0xBEEE`/`0xBEEF`), or new Eclipse values?
- Does `doctor` report peripheral-role support on this adapter? (Documentation only; it doesn't change the verdict.)

Writes nothing to any device. Doesn't pair.

## Test 2: GATT listing (optional; may require re-pairing the Bee with the iPhone)

Only if Test 1 found the Eclipse and you accept re-pairing it in the Bee app afterwards:

```powershell
python -m beeplaud inspect <ADDRESS-FROM-SCAN> --yes-connect
python -m beeplaud analyze diagnostics\inspect-<timestamp>.json
```

What this answers: which services the Eclipse exposes, and whether any standard (non-proprietary) audio service exists. It doesn't write, subscribe or touch firmware.

## Test 3: Bee export → Plaud import (no Bluetooth involved)

```powershell
bee me
python -m beeplaud feed --limit 3 --tts --out "$env:USERPROFILE\Documents\Bee-for-Plaud"
```

Then in Plaud Web, choose **Import audio** and select one `_SYNTHESIZED.wav`. Check that it transcribes and summarizes.

## Results

| Test | Date | Result | Evidence file |
|---|---|---|---|
| 1a scan, iPhone present | | not run | |
| 1b scan, iPhone Bluetooth off | | not run | |
| doctor: peripheral role | | not run | |
| 2 GATT listing | | not run | |
| 3 Bee CLI export | | not run | |
| 3 Plaud Web import of synthesized WAV | | not run | |
