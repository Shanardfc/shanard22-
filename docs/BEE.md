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
| Facts, daily summaries, locations, journals | ✅ (`/v1/facts`, `/v1/daily`, `/v1/locations/*`, `/v1/journals`) | Not used yet. Locations are deliberately left out for privacy. |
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
