# Plaud Note Pro integration

**Status: the import-folder workflow is built and tested with sample files (TXT, SRT, DOCX, JSON, and MP3/WAV via local transcription). It has not been tested with real Plaud exports, because you don't have the device yet.**

## What Plaud officially supports (researched Dec 2026)

| Question | Answer |
|---|---|
| Public API for your own recordings? | ❌ **No.** Plaud's help center says there is no public API for personal data. The "Plaud Developer Platform" is a business SDK for building your own apps around Plaud devices; whether an individual can use it to pull their own recordings is unverified. |
| USB access to files? | ❌ The Note Pro's USB port is charge-only (Plaud support). |
| Automatic download to a PC? | Not officially documented. Recordings go device → Plaud phone app (Bluetooth/Wi-Fi) → Plaud cloud. |
| Export formats | Audio: MP3, WAV. Transcript: TXT, SRT, DOCX, PDF (with speaker labels/timestamps). From the iPhone app or web.plaud.ai. |
| Official integrations | Zapier (trigger when a transcript or summary is ready), email "AutoFlow", Notion. Plus an official **Plaud MCP** connector for Claude (tools: list_files, get_file, get_note, get_transcript). |

So Nexus does **not** pretend it can download recordings automatically. It gives you the least effort path that's officially supported:

## Workflow (the simplest supported one)

1. Record on the Plaud, then stop when you choose.
2. Let it sync to the Plaud app, which transcribes it.
3. Get the transcript into Nexus. Pick whichever is easiest:
   - **From iPhone, best:** in the Plaud app, export the transcript as TXT (or audio as MP3) and **Share → Telegram → your Nexus bot**. Nexus imports it, analyses it, and replies with feedback.
     - Telegram bots can only download files up to 20 MB.
     - The transcript passes through Telegram's servers. Plaud already has it in its cloud anyway.
   - **From your PC:** on web.plaud.ai, export TXT/SRT/DOCX (or MP3/WAV) and save it into `data\inbox\plaud\`.
     - Nexus picks it up within about 10 seconds.
     - If you export both audio and a transcript with the same file name, Nexus uses the transcript and just archives the audio.
   - **Audio only:** if you'd rather not use Plaud's cloud transcription, export just the MP3/WAV. Nexus transcribes it **locally** with faster-whisper on your GPU, and the audio never leaves your PC.
     - Plaud's own transcription still happens if Plaud cloud sync is on. That's a Plaud app setting.
4. Nexus analyses it, saves memories, and messages your iPhone.

Processed files move to `data\archive\plaud\YYYY-MM\`. Files that fail to import go to `data\archive\failed\`, and Nexus messages you.

## Possible later automation (needs your accounts, not built yet)

- **Email AutoFlow:** Plaud can email each transcript automatically. A small IMAP poller could import those emails. That needs access to your mailbox, so it's opt-in. Tell me if you want it.
- **Zapier:** Zapier's "transcript ready" trigger could save the transcript to Dropbox or OneDrive, synced into `data\inbox\plaud\`. That's fully automatic, but Zapier's free tier has task limits, so check the cost first.

Once you have the device, try each and tell me what the exports look like. The parsers are easy to adjust.
