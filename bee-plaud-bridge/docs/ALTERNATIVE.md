# Phase 6: closest working alternative

**Goal:** keep the Bee Eclipse as your microphone and get its conversations into Plaud with as little iPhone handling as possible.

## The pipeline

```
Bee Eclipse ─► Bee app/cloud ─► Bee official CLI (Windows) ─► beeplaud feed ─► Plaud Web "Import audio" ─► Plaud app (same account)
   (records)     (transcribes)     (text + summary, no audio)    (.txt/.md, and          (PC browser, no iPhone)     (transcribe,
                                                                  _SYNTHESIZED.wav)                                 summarize, Ask)
```

| Your priority | How it's met |
|---|---|
| 1. Bee stays the primary microphone | Unchanged. Bee records and processes as normal. |
| 2. Authorized Bee integration | Only Bee's official CLI and Developer Mode. Nothing touches the Bee's Bluetooth. |
| 3. Supported Plaud import | Plaud's own "Import audio" (Web or app). |
| 4. Automation | `feed` only exports conversations it hasn't exported before. Schedule it with Task Scheduler (below). |
| 5. Minimal iPhone use | Upload from the PC via **Plaud Web**. Imports show up in the Plaud iPhone app on the same account. |

## The honest trade-off

**Bee keeps no audio, so the original recording can't reach Plaud.** `feed --tts` reads Bee's transcript aloud with Windows' voices, one voice per speaker, and saves `…_SYNTHESIZED.wav` for Plaud to import.

- **What you get:** Plaud's AI features (summaries, templates, Ask Plaud, its library and search) on your Bee conversations, inside the official Plaud app.
- **What you lose:** real voices, tone and timing.
  - Plaud transcribes a synthetic voice, so its transcript is a copy of Bee's transcript, including Bee's recognition errors.
  - Speaker separation depends on Windows having at least two distinct voices installed (Settings → Time & language → Speech → Add voices).
- **Labelling:** files are always named `_SYNTHESIZED` so they're never mistaken for real recordings.

If you only want the content, skip `--tts` and keep the `.txt`/`.md` files. They're readable anywhere, and this repo's Nexus app already analyzes Bee transcripts directly.

## Setup (Windows 11, PowerShell)

```powershell
# 1. Bee CLI (once). In the Bee iPhone app: Settings → tap the version number 5x → Developer Mode.
winget install OpenJS.NodeJS.LTS
npm i -g @beeai/cli
bee login                  # approve the link in the Bee app
bee me                     # should print your profile

# 2. This toolkit
cd bee-plaud-bridge
py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Export the 10 most recent finished conversations
python -m beeplaud feed --limit 10 --tts --out "$env:USERPROFILE\Documents\Bee-for-Plaud"
```

Then import:

- **From the PC (no iPhone):** open Plaud Web, choose **Import audio**, and select the `_SYNTHESIZED.wav` files. Plaud Web skips duplicates ("file already exists").
- **From the iPhone:** put the output folder in iCloud Drive or OneDrive, then in the Plaud app go to **Record → Import Audio → From Files**.

## Automate it (daily at 21:00)

```powershell
$py  = (Resolve-Path .venv\Scripts\python.exe).Path
$dir = (Get-Location).Path
$act = New-ScheduledTaskAction -Execute $py -Argument "-m beeplaud feed --limit 20 --tts --out `"$env:USERPROFILE\Documents\Bee-for-Plaud`"" -WorkingDirectory $dir
$trg = New-ScheduledTaskTrigger -Daily -At 21:00
Register-ScheduledTask -TaskName "Bee to Plaud export" -Action $act -Trigger $trg
```

**The upload to Plaud stays manual** (a few clicks in Plaud Web). The only programmatic upload options are an unofficial, reverse-engineered web API and Plaud's B2B Transcription API. The B2B API needs partner approval and its results don't appear in your consumer Plaud app. I didn't use either.

## Status

| Part | Tested how |
|---|---|
| Bee JSON parsing, paging, dedup, text output | Unit tests with payloads shaped from the Bee CLI source (**simulated**) |
| Speech output and WAV joining | Real `pyttsx3` engine (espeak on Linux, **not** Windows SAPI yet) plus unit tests |
| `bee` CLI against your account | **Not yet run.** Needs your PC and your Bee login. |
| Plaud import of the WAV | **Not yet run.** Needs your Plaud account. |
