"""Turn Bee conversations into files Plaud's *supported* import accepts.

Plaud imports audio (MP3, WAV, AAC, ...; max 5 h per file) via the iPhone app
(Record > Import Audio > From Files) or Plaud Web (Import audio). Bee keeps no audio,
so there are two outputs:

  1. Text (always): `<stamp>_bee-<id>.txt` (speaker-labelled transcript) and `.md`
     (with Bee's summary). Readable anywhere; Plaud itself does not import text.
  2. Synthesized speech (opt-in, --tts): `<stamp>_bee-<id>_SYNTHESIZED.wav`. The transcript
     is read aloud by Windows' built-in voices (SAPI5 via pyttsx3), one voice per speaker
     so Plaud's speaker detection has something to separate. This is NOT the original
     recording: tone and timing are lost and Plaud re-transcribes a robot voice. The file
     name says so, so it is never mistaken for a real recording.
"""

from __future__ import annotations

import json
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .bee_export import Conversation

PLAUD_MAX_SECONDS = 5 * 3600
WORDS_PER_MINUTE = 160  # rough SAPI default speaking rate, for the 5 h check only


def stamp(c: Conversation) -> str:
    return c.started.strftime("%Y-%m-%d_%H%M") if c.started else "undated"


def base_name(c: Conversation) -> str:
    return f"{stamp(c)}_bee-{c.id}"


def transcript_text(c: Conversation) -> str:
    lines, last = [], None
    for u in c.utterances:
        if u.speaker != last:
            lines.append(f"\n{u.speaker}:")
            last = u.speaker
        lines.append(u.text)
    return "\n".join(lines).strip() + "\n"


def write_text(c: Conversation, out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    txt = out / f"{base_name(c)}.txt"
    md = out / f"{base_name(c)}.md"
    txt.write_text(transcript_text(c), encoding="utf-8")
    when = c.started.isoformat() if c.started else "unknown time"
    md.write_text(
        f"# Bee conversation {c.id}\n\n- Recorded: {when} (UTC)\n- Device: {c.device_type or 'unknown'}\n"
        f"- Source: Bee official CLI export (text only; Bee keeps no audio)\n\n"
        f"## Bee summary\n\n{(c.summary or c.short_summary or '(none)').strip()}\n\n"
        f"## Transcript\n\n{transcript_text(c)}", encoding="utf-8")
    return [txt, md]


def estimated_seconds(c: Conversation) -> float:
    words = sum(len(u.text.split()) for u in c.utterances)
    return words / WORDS_PER_MINUTE * 60


# ------------------------------------------------------------------- speech

@dataclass
class Pyttsx3Speaker:
    """Windows SAPI5 (or espeak/nsss elsewhere) through pyttsx3."""

    rate: int | None = None

    def __post_init__(self):
        import pyttsx3  # optional dependency: pip install pyttsx3
        self.engine = pyttsx3.init()
        if self.rate:
            self.engine.setProperty("rate", self.rate)
        self.voices = [v.id for v in self.engine.getProperty("voices")] or [None]

    def say_to_file(self, text: str, voice_index: int, path: Path) -> None:
        voice = self.voices[voice_index % len(self.voices)]
        if voice:
            self.engine.setProperty("voice", voice)
        self.engine.save_to_file(text, str(path))
        self.engine.runAndWait()


def _concat_wavs(parts: list[Path], dest: Path, gap_s: float = 0.4) -> None:
    params = None
    with wave.open(str(dest), "wb") as out:
        for p in parts:
            with wave.open(str(p), "rb") as w:
                if params is None:
                    params = w.getparams()
                    out.setparams(params)
                elif (w.getnchannels(), w.getsampwidth(), w.getframerate()) != \
                        (params.nchannels, params.sampwidth, params.framerate):
                    raise ValueError(f"voice output formats differ ({p.name}); use a single voice")
                out.writeframes(w.readframes(w.getnframes()))
                out.writeframes(b"\x00" * int(params.framerate * gap_s) * params.sampwidth * params.nchannels)


def synthesize(c: Conversation, out: Path, speaker_factory: Callable[[], object]) -> Path:
    if estimated_seconds(c) > PLAUD_MAX_SECONDS:
        raise ValueError(f"conversation {c.id} would exceed Plaud's 5-hour import limit")
    engine = speaker_factory()
    voice_of: dict[str, int] = {}
    dest = out / f"{base_name(c)}_SYNTHESIZED.wav"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        parts = []
        # Group consecutive utterances by speaker: fewer, longer clips.
        groups: list[tuple[str, str]] = []
        for u in c.utterances:
            if groups and groups[-1][0] == u.speaker:
                groups[-1] = (u.speaker, groups[-1][1] + " " + u.text)
            else:
                groups.append((u.speaker, u.text))
        for i, (spk, text) in enumerate(groups):
            idx = voice_of.setdefault(spk, len(voice_of))
            part = Path(tmp) / f"{i:05d}.wav"
            engine.say_to_file(text, idx, part)
            parts.append(part)
        if not parts:
            raise ValueError(f"conversation {c.id} has no utterances to synthesize")
        _concat_wavs(parts, dest)
    return dest


# -------------------------------------------------------------------- state

class FeedState:
    """Remembers which Bee conversations were already exported, so reruns only add new ones."""

    def __init__(self, path: Path):
        self.path = path
        self.done: set[int] = set(json.loads(path.read_text())) if path.exists() else set()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(sorted(self.done)))


def feed(conversations: Iterable[Conversation], out: Path, *, tts: bool = False,
         speaker_factory: Callable[[], object] | None = None,
         state: FeedState | None = None) -> list[dict]:
    results = []
    for c in conversations:
        if state and c.id in state.done:
            results.append({"id": c.id, "status": "skipped (already exported)"})
            continue
        if not c.finished:
            results.append({"id": c.id, "status": f"skipped (Bee still processing: {c.state})"})
            continue
        if not c.utterances:
            results.append({"id": c.id, "status": "skipped (no transcript)"})
            continue
        files = [str(p) for p in write_text(c, out)]
        if tts:
            try:
                files.append(str(synthesize(c, out, speaker_factory or Pyttsx3Speaker)))
            except Exception as e:
                results.append({"id": c.id, "status": f"text written; speech failed: {e}", "files": files})
                continue
        if state:
            state.done.add(c.id)
        results.append({"id": c.id, "status": "exported", "files": files})
    if state:
        state.save()
    return results
