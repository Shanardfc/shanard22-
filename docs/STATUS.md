# Status: what works, what's untested, and what's blocked

Last updated: 2026-12-09. "Verified" means tested by actually running it, not just by the mocked tests.

## ✅ Working: verified end to end with real components

These were tested in a Linux cloud test machine with 4 CPU cores and no GPU, using **real Ollama 0.40 + `llama3.1:8b`** and **real faster-whisper**:

| Feature | How it was verified |
|---|---|
| Phase 1: local AI + memory database | `python -m nexus demo`: a sample manager check-in → real llama3.1:8b → JSON analysis. It correctly found 3 instructions, the deadline (Thursday 12:00 → 2026-12-10), the meeting (Friday 2pm → 2026-12-11 14:00), a possible misunderstanding about the comparison slide, a coaching point, and sorted facts from interpretations. Everything was saved to SQLite with search and encrypted transcripts. |
| Audio → transcript | A generated MP3 was transcribed locally (CPU int8, ~4 s for 10 s of audio). |
| Plaud import folder | An MP3 dropped into `inbox/plaud/` was picked up, transcribed, analysed and notified automatically, then archived. |
| Phase 2: Telegram bot logic | The bot's real HTTP code was run against a local stand-in Telegram server. Verified: pairing code, messages from unauthorized chats ignored, analysis notification with feedback buttons, `/tasks`, and a free-text question answered from memory with a conversation reference. |
| Phase 4: coaching + memory | Instructions, commitments, appointments, facts and lessons are saved. Duplicates are prevented. Recurring coaching themes feed back into later analyses. 👍/👎/Shorter/More detail change behaviour. |
| Phase 6: dashboard | All tabs load with no console errors (see the screenshots in this folder). |
| Notification policy | Importance threshold, hourly cap, quiet hours with a held-then-flushed digest, brief mode, deadline reminders, daily summary. |
| Privacy controls | Encryption at rest, per-conversation and per-memory permanent delete (with VACUUM), "no consent → delete", export, wipe-all, prompt-injection flagging. |
| Automated tests | 40 passing (`python -m pytest`). They use fake AI, Telegram and Bee services. |

**Bugs found and fixed through real testing:**
- PyAV 19 breaks faster-whisper (pinned `av<19`).
- The 8B model got weekday arithmetic wrong (fixed by giving it an explicit calendar).
- The 8B model repeated items and mislabelled who made a commitment (fixed by normalizing and deduplicating its output).

## ⚠️ Built but not yet verified on your hardware or accounts

| Item | Why it's unverified | How to verify |
|---|---|---|
| Real Telegram delivery to your iPhone | I can't create a bot or reach your phone from here | `python -m nexus telegram-test`, or the dashboard's **Test Telegram** button |
| Announce Notifications on AirPods | It's an iOS setting; Apple decides which apps it supports | iPhone **Settings → Notifications → Announce Notifications → Telegram** |
| NVIDIA GPU (CUDA) transcription on Windows | No GPU or Windows here. The code falls back to CPU automatically if CUDA libraries are missing. | `python -m nexus doctor` should report "NVIDIA CUDA available" |
| Windows install, start and startup-at-login scripts | Written for Windows 11 PowerShell but not run here | Run `scripts\windows\install.ps1` |
| **Bee integration (Phase 3)** | Built against the official API shapes taken from Bee's official CLI source, and tested only against a mock | Follow [BEE.md](BEE.md); `doctor` + **Sync Bee now** |
| Bee live event stream (`BEE_USE_STREAM=1`) | Experimental; based on the documented `/v1/stream` | See [BEE.md](BEE.md) |
| Analysis speed | It took ~3.5 min on CPU here. On a typical NVIDIA GPU with 8 GB+ VRAM it should take seconds, but that's not measured. | Time `python -m nexus demo` |

## ⛔ Blocked or limited by the devices

| Limitation | Source | What Nexus does instead |
|---|---|---|
| Bee raw audio isn't available (Bee discards it) | Amazon Bee FAQ/terms | Uses Bee's transcripts and summaries |
| Bee has no server webhooks | Bee docs/CLI | Polls every 15 minutes, optionally plus the event stream |
| Bee's API certificate isn't publicly trusted | bee-cli source / GitHub issue | Uses the official `bee proxy` instead of disabling TLS checks |
| Plaud has no public API for your own recordings | Plaud help center | Import folder plus sharing from the Plaud app to your Telegram bot |
| Plaud Note Pro has no USB file access | Plaud support | Export from the Plaud app or web.plaud.ai |
| Telegram bots can't download files over 20 MB | Telegram Bot API | Put large audio in the PC inbox folder, or export the transcript instead |
| Telegram bot chats aren't end-to-end encrypted | Telegram | Brief mode keeps conversation content off Telegram |

## Known quality limits (8B local model)

- It sometimes misses soft commitments, like "yeah, I'll get to it".
- It sometimes labels a schedule change as an "instruction".
- If your GPU has 12 GB+ VRAM, try `OLLAMA_MODEL=gemma3:12b` or `qwen2.5:14b` for better coaching.
- Speech-recognition errors carry through into the analysis. The prompt tells the AI to keep that in mind, and `WHISPER_MODEL=medium` or `large-v3` improves accuracy on a GPU.

## Phase 5 (Plaud)

The workflow is ready ([PLAUD.md](PLAUD.md)). When the device arrives:
1. Export one recording as TXT, SRT, DOCX and MP3.
2. Drop them in `data\inbox\plaud\`.
3. Tell me how they look; the parsers can be adjusted to the exact export format.
