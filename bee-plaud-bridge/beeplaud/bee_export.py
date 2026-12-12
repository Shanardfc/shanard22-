"""Read your Bee conversations through Bee's official CLI (`npm i -g @beeai/cli`).

Field names follow the CLI source (bee-computer/bee-cli, sources/resources/conversations):
  `bee conversations list --json`  -> {"conversations": [{id, start_time, end_time, summary, ...}],
                                       "next_cursor": str|null, "timezone": str}
  `bee conversations get <id> --json` -> {"conversation": {id, start_time, end_time, device_type,
                                       state, summary, short_summary,
                                       transcriptions: [{utterances: [{speaker, text, start,
                                       end, spoken_at}]}]}, ...}
Bee does not provide audio: it discards audio after processing. Only text comes out.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

Runner = Callable[[list[str]], str]
UNFINISHED_STATES = {"CAPTURING", "PREPARING", "ANALYZING"}


class BeeCliError(RuntimeError):
    pass


def _to_ms(value) -> int | None:
    if not isinstance(value, (int, float)):
        return None
    return int(value * 1000) if value < 1e12 else int(value)  # tolerate seconds or ms


@dataclass
class Utterance:
    speaker: str
    text: str
    t_ms: int | None


@dataclass
class Conversation:
    id: int
    start_ms: int | None
    end_ms: int | None
    state: str | None
    device_type: str | None
    summary: str | None
    short_summary: str | None
    utterances: list[Utterance] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return (self.state or "").upper() not in UNFINISHED_STATES

    @property
    def started(self) -> datetime | None:
        return datetime.fromtimestamp(self.start_ms / 1000, tz=timezone.utc) if self.start_ms else None


def parse_conversation(payload: dict) -> Conversation:
    conv = payload.get("conversation", payload)
    utts = []
    for tr in conv.get("transcriptions") or []:
        for u in tr.get("utterances") or []:
            text = (u.get("text") or "").strip()
            if text:
                utts.append(Utterance(u.get("speaker") or "unknown", text,
                                      _to_ms(u.get("spoken_at")) or _to_ms(u.get("start"))))
    utts.sort(key=lambda u: u.t_ms or 0)
    return Conversation(int(conv["id"]), _to_ms(conv.get("start_time")), _to_ms(conv.get("end_time")),
                        conv.get("state"), conv.get("device_type"), conv.get("summary"),
                        conv.get("short_summary"), utts)


def default_runner(bee_path: str | None = None) -> Runner:
    exe = bee_path or shutil.which("bee")  # finds bee.cmd on Windows via PATHEXT
    if not exe:
        raise BeeCliError("Bee CLI not found. Install Node.js, then: npm i -g @beeai/cli && bee login")

    def run(args: list[str]) -> str:
        proc = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8",
                              timeout=120)
        if proc.returncode != 0:
            raise BeeCliError(f"bee {' '.join(args)} failed ({proc.returncode}): "
                              f"{(proc.stderr or proc.stdout).strip()[:500]}")
        return proc.stdout

    return run


class BeeClient:
    def __init__(self, runner: Runner):
        self.run = runner

    def _json(self, args: list[str]) -> dict:
        out = self.run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise BeeCliError(f"bee {' '.join(args)} did not return JSON: {out[:200]!r}") from e

    def list_ids(self, limit: int = 10) -> list[int]:
        ids: list[int] = []
        cursor = None
        while len(ids) < limit:
            # The CLI caps --limit at 20 (limitSchema(20) in bee-cli).
            args = ["conversations", "list", "--json", "--limit", str(min(20, limit - len(ids)))]
            if cursor:
                args += ["--cursor", cursor]
            page = self._json(args)
            ids += [int(c["id"]) for c in page.get("conversations") or []]
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return ids[:limit]

    def get(self, conv_id: int) -> Conversation:
        return parse_conversation(self._json(["conversations", "get", str(int(conv_id)), "--json"]))


def load_json_dir(path: Path) -> list[Conversation]:
    """Offline input: a folder of saved `bee conversations get <id> --json` outputs."""
    return [parse_conversation(json.loads(p.read_text(encoding="utf-8")))
            for p in sorted(Path(path).glob("*.json"))]
