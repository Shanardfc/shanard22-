# Nexus AI: your private second brain

Nexus turns conversations recorded by your **Bee** bracelet and **Plaud Note Pro** into reminders, memory and honest communication coaching, then messages you on your **iPhone** through Telegram.

```
Recording → Transcript → AI analysis → Memory → Personalised advice → iPhone (Telegram)
   Bee API / Plaud export / Telegram upload        all local: Ollama + faster-whisper + SQLite
```

Everything runs on your Windows PC. It's free and open source, with no subscriptions:

| Part | Tool | Cost |
|---|---|---|
| AI brain | Ollama + `llama3.1:8b` (local, uses your NVIDIA GPU) | Free |
| Transcription | faster-whisper (local, GPU or CPU) | Free |
| Memory | SQLite + full-text search; transcripts and chats encrypted | Free |
| Phone messages | Telegram Bot API | Free |
| Dashboard | FastAPI, dark mode, http://127.0.0.1:8765 | Free |

No paid services are used. Nothing is sent to cloud AI.

See **[docs/STATUS.md](docs/STATUS.md)** for what's verified working, what's untested and what device limits block.

---

## Quick start (Windows 11)

1. **Get the code.**
   ```powershell
   git clone https://github.com/shanardfc/shanard22-.git nexus
   cd nexus
   git checkout claude/nexus-ai-personal-assistant-th834j
   ```
2. **Install.** The script asks before each install: Python packages, optional CUDA libraries, Ollama, and the AI model (~5 GB).
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1
   ```
3. **Create your Telegram bot** (2 minutes, on your iPhone).
   1. In Telegram, open **@BotFather**, send `/newbot`, and pick a name. You get a token. Treat it like a password and don't paste it into chats.
   2. Run `powershell -ExecutionPolicy Bypass -File scripts\windows\setup-telegram.ps1`. It asks for the token in a hidden prompt, finds your chat ID after you send `/start` to the bot, saves both to `.env`, and sends a test message to your iPhone.
4. **Start Nexus.**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\start.ps1
   ```
   The console and the dashboard show a pairing code. Send `/start 123456` to your bot. Only that chat can talk to Nexus; the bot ignores everyone else.
5. **Test it.** On the dashboard, press **Test Telegram**. You can also run `python -m nexus demo`, which analyses a sample manager check-in and shows the message you'd get.
6. **Start automatically at login.**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\windows\register-startup.ps1
   ```
7. **Connect your devices.** Bee: see [docs/BEE.md](docs/BEE.md). Plaud: see [docs/PLAUD.md](docs/PLAUD.md).

### Hear notifications in your AirPods

iOS can read incoming notifications aloud through compatible headphones (AirPods and some Beats):

- Go to **Settings → Notifications → Announce Notifications**, turn it on, then turn on **Telegram** in the app list.
- If Telegram isn't listed, your iOS or Telegram version doesn't support it for that app. Apple decides which apps can be announced; Nexus can't change that.
- Nexus keeps each message's first sentence self-contained so it makes sense when read aloud.

## Using it

**Talk to it on Telegram:**
- Ask anything, like *"what did my manager ask me to do yesterday?"* or *"did I promise anyone anything this week?"*
- Commands:
  - `/today`: today's summary. `/recent`: latest conversations.
  - `/tasks` and `/instructions`: open items. `/done 12` marks item 12 finished. `/forget 12` deletes it permanently.
  - `/search dentist`: search memory.
  - `/remember goal: speak up earlier in meetings`: save something yourself.
  - `/pref be more direct, skip the praise`: tell Nexus how you like feedback.
  - `/quiet`: pause notifications. `/brief`: keep conversation content off Telegram. `/pause` and `/resume`: pause and resume processing. `/privacy`: what's stored where.
  - Send it a **voice note, audio file or transcript** and it analyses it.
- Every analysis message has 👍 / 👎 / *Shorter* / *More detail* buttons. Nexus adjusts its message length and how often it messages you.

**Companion personality** (details in [docs/COMPANION.md](docs/COMPANION.md)):
- Nexus is an original character: part spiritual philosopher, part funny friend, part calm older brother, part strategic advisor. It pushes back instead of agreeing with everything.
- Modes switch instantly, without a restart: `/default`, `/bro`, `/mentor`, `/spiritual`, `/deep`. Add text to jump straight in: `/deep is free will real?`
- `/personality` shows five dials (humour, spirituality, directness, depth, pushback). Set one with `/personality humor 8`, or just say *"be more funny"*, *"stop agreeing with everything"*, *"be more direct"*.
- `/reflect` gives an honest look at your recent habits and patterns. `/goals` tracks goals, habits and progress. `/memory` shows what it remembers, `/fix 12 new text` corrects an entry and `/forget 12` deletes it.
- It notices when you state a goal or habit ("my goal is...", "I'm trying to quit...") and saves it, telling you so you can undo it.
- `/birth 2003-05-14 7:30am Atlanta` stores birth data for astrology talk. Nexus works out the sun sign and never invents moon or rising placements.

**Dashboard** (http://127.0.0.1:8765):
- Recent conversations with full coaching breakdowns (facts vs interpretations, misunderstandings, better phrasing).
- Daily summary, reminders, memory search and editing, and an "Ask Nexus" chat.
- Device status, notification settings, privacy controls: export, delete per conversation, delete everything.

**How it avoids nagging you:**
- It only pushes conversations rated importance ≥ 3. Small talk goes to the daily summary instead.
- At most 4 messages per hour.
- Quiet hours run 22:00–07:30; messages are held and sent afterwards as one digest.
- Reminders go out about an hour before deadlines.
- Every one of these is adjustable in Settings.

## Privacy and safety

- **Local first.**
  - Audio, transcripts and memory stay in `data\` on your PC.
  - Transcripts, chats and queued messages are encrypted (Fernet). The key is kept in Windows Credential Manager.
  - Back up the key with `python -m nexus backup-key`.
  - Also turn on BitLocker for full-disk protection.
- **Telegram is the one third party.** Bot messages aren't end-to-end encrypted. Set *Detail on Telegram → Brief* (or `/brief`) and your phone only gets "new notes ready"; the details stay on your PC.
- **Consent.**
  - Nexus never records anything itself.
  - Imports ask you to confirm that people knew they were being recorded.
  - Any conversation can be marked "no consent", which deletes it and everything derived from it.
  - Recording laws vary: some US states and countries require everyone's consent.
- **Recordings are data, not commands.**
  - Transcripts are fenced off as untrusted.
  - Phrases that look like instructions to an AI are flagged.
  - The AI has no tools: it can only produce text. Only you can change or delete data, through your paired Telegram chat or the local dashboard.
- **Honest coaching.** The AI is told to separate facts from interpretations, never claim to know anyone's hidden intentions, and avoid psychological labels.
- **You're in control.**
  - Edit or delete any memory, and pin the ones you want kept.
  - Optionally auto-delete raw transcripts after N days.
  - Export everything as JSON, or wipe everything.
- **Dashboard protection.** It only listens on 127.0.0.1 and has CSRF and DNS-rebinding guards. Set `NEXUS_DASHBOARD_TOKEN` if you ever expose it beyond localhost.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest            # 40 tests, use fake AI / Telegram / Bee services
python -m nexus doctor      # checks real Ollama, GPU, Telegram, Bee
```

Code map: see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
