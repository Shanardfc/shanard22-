# Architecture

One Python process (`python -m nexus run`) runs the dashboard and a few background threads.

```
             ┌──────────── sources ────────────┐
 Bee API ──► │ integrations/bee.py  (poll/SSE) │
 Plaud/any ─►│ integrations/files.py (inbox)   │──► conversations (SQLite, transcript encrypted)
 Telegram ──►│ telegram.py (voice/file upload) │          │ status=new
 Dashboard ─►│ web/app.py  (upload/paste)      │          ▼
             └─────────────────────────────────┘   worker thread: analysis.py
   audio ─► transcribe.py (faster-whisper, local)         │  Ollama (llm.py), persona.py, safety.py
                                                          ▼
                                              analyses + memories (FTS5)
                                                          │
                                                notify.py policy ─► telegram.py ─► iPhone
                                    (importance threshold, hourly cap, quiet hours → outbox)
 scheduler thread: outbox flush · deadline reminders · daily summary · retention purge
 assistant.py: answers your questions from memory (Telegram + dashboard chat)
```

| File | Role |
|---|---|
| `nexus/config.py` | `.env` settings, plus the defaults for preferences you can edit |
| `nexus/db.py` | SQLite schema, FTS5 search, create/read/update/delete, permanent deletion with VACUUM |
| `nexus/crypto.py` | Fernet encryption; key kept in the OS keyring or a key file |
| `nexus/llm.py` | Ollama client and tolerant JSON parsing |
| `nexus/analysis.py` | Coaching prompt, chunking long transcripts, saving memories, date calendar |
| `nexus/persona.py` | Personality, honesty rules, coaching themes |
| `nexus/safety.py` | Wraps untrusted data and flags injected instructions |
| `nexus/notify.py` | Decides whether and when to message you |
| `nexus/assistant.py` | Answers your questions from memory; daily summary |
| `nexus/telegram.py` | Bot: pairing, commands, feedback buttons, uploads |
| `nexus/transcribe.py` | faster-whisper; tries CUDA, falls back to CPU |
| `nexus/integrations/bee.py` | Official Bee API through `bee proxy` |
| `nexus/integrations/files.py` | Inbox folder, and parsers for TXT, SRT, VTT, DOCX, JSON and PDF |
| `nexus/engine.py` | Connects all the pieces and runs the background threads |
| `nexus/web/` | FastAPI JSON API and the dark-mode single-page dashboard |

## How memory and learning work

- Each analysis saves:
  - **instructions** (who gave them, and when they're due)
  - **commitments** (yours)
  - **appointments**
  - **facts**
  - **lessons**, each tagged with a coaching theme
- **Recurring patterns:** if the same coaching theme shows up twice or more in 30 days, it goes into the next analysis's prompt. Then the AI can say "this came up again" or "you've improved on this". These are counts of observable behaviour, not psychological conclusions.
- **Your preferences:** from `/pref` and the 👍/👎/Shorter/More detail buttons. They go into every prompt, and they adjust message length and the importance threshold for notifications.
