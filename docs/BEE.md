# Bee bracelet integration

**Status: implemented against Bee's official developer API, but not yet tested against your real Bee account.**
The client is tested against a mock server built from the official CLI's source. The first real run happens on your PC (see "Verify" below).

## What's officially available (researched Dec 2026)

Sources: docs.bee.computer (API, CLI, MCP pages) and the official open-source CLI, github.com/bee-computer/bee-cli (source read directly).

| Capability | Available? | How Nexus uses it |
|---|---|---|
| Previous conversations | ✅ `GET /v1/conversations` (paged with `cursor`) | Polled every 15 minutes |
| Summaries | ✅ `summary` / `short_summary` on each conversation | Saved as the "device summary" and given to the AI as context |
| Transcripts | ✅ `GET /v1/conversations/{id}` → `transcriptions[].utterances[]` (speaker, text, timestamps) | Turned into `Speaker: text` lines and analysed |
| Reminders/todos | ✅ `GET /v1/todos` | Optional: copied into your tasks (setting "Copy Bee todos"). Read-only: Nexus never changes your Bee data. |
| Locations | ✅ `GET /v1/locations/current`; `primary_location.address` on each conversation | Used (you approved, Dec 2026): live checks, chat and debriefs know where you are. Stays on your PC. `/here gps off` turns it off. |
| Facts, daily summaries, journals | ✅ (`/v1/facts`, `/v1/daily`, `/v1/journals`) | Not used yet. |
| Real-time events | ✅ `GET /v1/stream` (Server-Sent Events: `new-conversation`, `update-conversation`, `new-utterance`, todo events…) | Optional: `BEE_USE_STREAM=1` triggers an early sync. **Experimental.** |
| Server webhooks | ❌ None. (The CLI can forward stream events with `bee stream --webhook-endpoint`.) | Not needed; Nexus polls or listens to the stream. |
| Raw audio | ❌ Bee discards audio after processing | Nexus analyses Bee's transcripts instead |
| MCP server | ✅ `bee mcp serve` (built into the CLI) | Not used by Nexus. It gives Claude Desktop or Claude Code on-demand access to Bee; it is **not** a live stream. |
| Rate limits | Not documented | Nexus polls gently: every 15 minutes, one page per poll |

Notes:
- The production API (`app-api-developer.ce.bee.amazon.dev`) uses a **private certificate authority**. Normal HTTPS clients reject it, and Nexus won't turn off certificate checking. So Nexus uses the officially supported **`bee proxy`**, which handles TLS and your login and serves the API on `http://127.0.0.1:8787` (your own machine only).
- Nexus only imports conversations whose state is finished (it skips `CAPTURING`, `PREPARING` and `ANALYZING`).

## Setup (Windows)

1. **Turn on Developer Mode in the Bee iPhone app:** Settings → tap the app version 5 times.
2. **Install Node.js:** `winget install OpenJS.NodeJS.LTS`
3. **Install the Bee CLI and log in:**
   ```powershell
   npm i -g @beeai/cli
   bee login          # opens a pairing link; approve it in the Bee app
   bee me             # should print your profile
   ```
4. **Start the proxy:** run `bee proxy` and leave that window open. It listens on 127.0.0.1:8787.
   - To start it at login: `powershell -ExecutionPolicy Bypass -File scripts\windows\register-bee-proxy.ps1`
5. **In `.env`:** set `BEE_ENABLED=1` (and `BEE_API_BASE=http://127.0.0.1:8787`).
6. **Check it:** run `python -m nexus doctor`. It should say `[ OK ] Bee API reachable`.
   - Then press **Sync Bee now** on the dashboard. On the first run, Nexus imports your 10 most recent finished conversations.

## Verify (please report back)

- Did `doctor` pass?
- Did the conversations' transcripts and summaries show up?
- Optional: try `BEE_USE_STREAM=1` and restart Nexus. After your next Bee conversation, the activity log should show a sync within a minute or two instead of 15.
  - Start the proxy with `bee proxy --idle-timeout 0` (no idle timeout). The default is 120 s, and values above 255 are rejected; with a timeout, the live stream gets cut whenever it's quiet.

## Live mode (`/live`)

Live mode needs `BEE_USE_STREAM=1` and the `bee proxy` running with `--idle-timeout 0`.

**What arrives.** Bee's stream sends a `new-utterance` event for each sentence:
`{"utterance": {"text", "speaker"}, "conversation_uuid"}`. This shape comes from the official bee-cli source and README.

**How Nexus uses it** (`nexus/live.py`):

1. **Same format as the debrief.** Sentences are kept in memory only and formatted with the same `format_utterances` function used when a finished conversation is imported. Live mode therefore reads the transcript in exactly the same form as the full analysis.
2. **Checks.** As soon as a new sentence arrives (at most every 5 s), the fast chat model checks the newest part. The fixed instructions and the transcript (which only grows) come first, so the model reuses its cache and only reads the new sentences. Each check and each ping is timed in the log. It checks for the same categories as the full analysis (instructions, deadlines, your commitments, possible misunderstandings, tone) plus one in-the-moment **advice** tip on what to say or do next.
3. **Grounding.** Every alert must quote the transcript. Alerts whose quote isn't actually in what was said are dropped.
4. **Limits.** At most `live_max_per_hour` (default 15), 30 s apart, nothing during quiet hours, no repeats.
5. **Debrief handoff.** Sent alerts are stored in `live_alerts`. The full analysis afterwards is told about them, so it doesn't repeat them and corrects any that were wrong.
6. **Coverage check.** When Bee's finished transcript is imported, Nexus logs how much of what live mode heard matches it, e.g. "live mode heard 412 words, 97% match…".

**Status:** built and tested against the documented payloads. It still needs confirming against a real conversation on your account, i.e. that `new-utterance` events actually arrive and that the coverage line shows up in the dashboard's activity log.

### Knowing where you are and what you're doing

Live checks and the debrief get a "WHAT'S GOING ON" block so they read the scene correctly (staff vs. friend vs. boss,
what's background noise):

- **What you tell Nexus** – `/here at IKEA buying a couch with my girl`, or just text "I'm at the barbershop…".
  It counts for 4 hours or until you send a new one; `/here` shows it, `/here clear` resets it.
- **The scene** the live check works out from the conversation itself (only from clear evidence), carried from check
  to check and passed to the debrief as a guess.
- **Bee's own running title/summary** of the conversation, when the stream sends one.

- **Bee's GPS**: the phone's current place (`/v1/locations/current`, refreshed at most every 2 minutes, ignored when Bee says it's stale) and each finished conversation's `primary_location`.

Stored on your PC only. `/here gps off` stops using Bee location.
