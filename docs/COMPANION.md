# Nexus companion personality

## Where it lives

| What | File |
|---|---|
| Identity, modes, dials, style feedback, emotional-cue and memory patterns | `nexus/companion.py` |
| Chat replies and `/reflect` | `nexus/assistant.py` (`Assistant.reply`, `Assistant.reflect`) |
| Telegram commands | `nexus/telegram.py` (`TelegramBot._handle_text` and the `_chat`, `_set_mode`, `_personality`, `_memory`, `_goals`, `_birth` helpers) |
| Conversation-analysis tone (the messages about your recordings) | `nexus/persona.py` and `nexus/analysis.py` (`tone` and `humor` settings) |
| Tests | `tests/test_companion.py` |

AI provider: a local **Ollama** model (`OLLAMA_MODEL`, currently `llama3.1:8b`), called through `nexus/llm.py`.
No cloud AI is used.

## Personality

Nexus is an original character. The balance is roughly:

- 30% spiritual philosopher
- 25% funny, authentic friend
- 25% calm, confident older brother
- 20% strategic advisor

It is described by traits only. It does not imitate or name any real creator.

The **ground rules** are added to the end of every prompt, and no mode or preference can override them:

- No mind-reading.
- Spirituality is presented as perspective, not fact.
- No invented memories or astrology placements.
- Support first, then reason.
- No diagnoses.
- Crisis wording gets a serious answer that points to 988 (US) or local emergency help.

## Modes and dials

Each mode adds one focus paragraph to the prompt:

| Command | Focus |
|---|---|
| `/default` | Balanced |
| `/bro` | Banter |
| `/mentor` | Discipline and confidence |
| `/spiritual` | Spirituality and self-reflection |
| `/deep` | Philosophy |

There are five dials, each 0–10. Defaults: humour 6, spirituality 5, directness 6, depth 5, pushback 6. They are stored as `dial_*` settings in SQLite, so they survive restarts.

## Feedback without self-modification

Plain-language style feedback is recognised with fixed patterns in Python, never by the model. A matching message has to be short, contain no question mark, and start like a request ("be…", "stop…", "talk…").

| You say | What changes |
|---|---|
| "be more funny" / "less jokes" | humour ±2 |
| "be more spiritual" | spirituality ±2 |
| "be more direct" / "be nicer" | directness ±2 |
| "deeper advice" / "keep it short" | depth ±2 |
| "stop agreeing with everything" | pushback ±2 |
| "talk more naturally" | saves a visible preference memory |

The model's replies are only ever sent as text. Nothing it writes changes settings, memories or prompts; a test checks this.

## Memory

Memory is SQLite on your PC and persists across restarts.

| Kind | How it gets there |
|---|---|
| Goal, habit, progress, event, preference, fact | Command, or auto-saved |
| Note | `/remember` |

- **Auto-saved** memories come from clear statements such as "my goal is…", "I'm trying to…", "today I finally…". Each one is announced in the reply with its id.
- **Chat history:** the last 16 messages are sent with each reply. Older chats are not searched yet.
- **Editing:** use `/memory`, `/fix <id> <text>` and `/forget <id>`, or the dashboard's Memory tab (edit and delete).

## Emotional cues

Simple wording patterns flag possible cues: frustration, excitement, sadness, uncertainty, overthinking, humour, confidence and crisis. They are passed to the model as "possible, could be wrong", so it adapts its tone without claiming to know how you feel.

## Nexus texts first (check-ins)

`nexus/checkins.py` runs every 30 s from the scheduler. Python decides when a check-in goes out; the model only writes the text.

- **Morning:** one check-in at `checkin_morning` (default 09:00). It covers anything due soon and a goal nudge, then asks about your day.
- **Follow-ups:** after `checkin_gap_hours` (default 4) without any chat, one message that follows up on something real: a thing you mentioned, a conversation Bee just recorded, or a goal or habit.

Limits:

- At most `checkins_per_day` (default 3).
- Never during quiet hours or in the hour before them.
- **No double-texting:** once a check-in is unanswered, no new one goes out until you reply.

Telegram commands: `/checkins`, `/checkins off`, `/checkins on`, `/checkins 5`, `/checkins morning 8:30`.

## Optional: Claude (cloud) instead of the local AI

You approved sending conversation transcripts to a cloud AI (Dec 2026). Run on the PC:

    powershell -ExecutionPolicy Bypass -File scripts\windows\setup-claude.ps1

It asks for an Anthropic API key (console.anthropic.com → API Keys; hidden input), checks it, saves it to `.env`,
sets `NEXUS_AI=claude` and restarts Nexus. Chat, check-ins, live checks (cleanup + coaching) and debriefs then use
`CLAUDE_MODEL` (default `claude-opus-5-5`; set `CLAUDE_LIVE_MODEL` to use a different one for live checks and chat).
If Claude is unreachable, the local model answers instead. What's sent: transcript text with Bee's speaker names,
your chats, and memory snippets — never audio. `/privacy` shows which mode is on. Back to local:
`setup-claude.ps1 -Off`.

### Claude live next to the local AI (`NEXUS_AI=both`)

    powershell -ExecutionPolicy Bypass -File scripts\windows\setup-claude.ps1 -Both

Everything stays local (chat, check-ins, debriefs), and a second live coach runs on Claude. Both hear the same Bee
conversation; the local coach's pings start with `⚡ Live`, Claude's with `🟠 Claude Live`. They share one list of
sent heads-ups, so the same thing is never sent twice, and they share the hourly ping cap (`/live` settings).
Claude live has no local fallback (the local coach is already running). What's sent to Anthropic: the lines Bee hears
during a conversation while live mode is on, your `/here` note and Bee's GPS place. `/live status` shows both coaches.
Cost: every check sends the conversation so far (cached) plus the new lines; `CLAUDE_LIVE_MODEL=claude-haiku-5-5`
makes it much cheaper.

No API key? With Claude Code installed and signed in on the PC (`claude auth login`, your Claude plan), set
`NEXUS_AI=both` and `CLAUDE_VIA=code` in `.env`. Each live check is then one `claude -p` run with no tools (it can only
read the transcript and answer), on `CLAUDE_LIVE_MODEL` (default `haiku`). It counts against your plan's usage limits.
