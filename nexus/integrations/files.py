"""Import folder workflow (used for Plaud Note Pro and any other recorder).

Drop exported files into  data/inbox/<source>/  (e.g. data/inbox/plaud/).
Supported:
  * transcripts: .txt .md .srt .vtt .docx .json (.pdf if `pypdf` is installed)
  * audio: .mp3 .wav .m4a ... -> transcribed locally with faster-whisper
If an audio file and a transcript share the same name, the transcript is used
and the audio is just archived (saves GPU time and keeps the vendor's speaker labels).
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from ..transcribe import AUDIO_EXTS

log = logging.getLogger(__name__)

TEXT_EXTS = {".txt", ".md", ".srt", ".vtt", ".docx", ".json", ".pdf"}
KNOWN_SOURCES = {"plaud", "bee", "phone", "other", "upload", "telegram"}

_SRT_TIME = re.compile(r"^\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}.*$")


def parse_subtitles(text: str) -> str:
    out, ts = [], None
    for line in text.splitlines():
        line = line.strip().lstrip("﻿")
        if not line or line == "WEBVTT" or line.isdigit() or line.startswith("NOTE"):
            continue
        if _SRT_TIME.match(line):
            ts = line.split("-->")[0].strip().split(",")[0].split(".")[0]
            continue
        out.append(f"[{ts}] {line}" if ts else line)
        ts = None
    return "\n".join(out)


def parse_docx(path: Path) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(f"{ns}p"):
        t = "".join(n.text or "" for n in p.iter(f"{ns}t"))
        if t.strip():
            paras.append(t)
    return "\n".join(paras)


def parse_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF import needs `pip install pypdf` (or export TXT/DOCX instead)") from exc
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)


def parse_json_transcript(text: str) -> str:
    data = json.loads(text)
    if isinstance(data, dict):
        for k in ("transcript", "text", "content"):
            if isinstance(data.get(k), str):
                return data[k]
        segs = data.get("segments") or data.get("utterances")
    else:
        segs = data
    if isinstance(segs, list):
        lines = []
        for s in segs:
            if isinstance(s, dict):
                spk = s.get("speaker") or s.get("speaker_name")
                t = s.get("text") or s.get("content") or ""
                lines.append(f"{spk}: {t}" if spk else t)
        return "\n".join(lines)
    raise ValueError("Unrecognised JSON transcript format")


def read_transcript_file(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".docx":
        return parse_docx(path)
    if ext == ".pdf":
        return parse_pdf(path)
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    if ext in (".srt", ".vtt"):
        return parse_subtitles(raw)
    if ext == ".json":
        return parse_json_transcript(raw)
    return raw


def file_time_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")


class InboxWatcher:
    """Polls the inbox folder; a file is processed once its size is stable between two scans."""

    def __init__(self, inbox: Path, archive: Path, ingest_text, ingest_audio, keep_audio=lambda: True):
        self.inbox = Path(inbox)
        self.archive = Path(archive)
        self.ingest_text = ingest_text      # (source, text, title, started_at, external_id) -> id|None
        self.ingest_audio = ingest_audio    # (source, path, title, started_at, external_id) -> id|None
        self.keep_audio = keep_audio
        self._sizes: dict[Path, int] = {}
        for s in ("plaud", "other"):
            (self.inbox / s).mkdir(parents=True, exist_ok=True)

    def _source_for(self, path: Path) -> str:
        rel = path.relative_to(self.inbox)
        src = rel.parts[0].lower() if len(rel.parts) > 1 else "other"
        return src if src in KNOWN_SOURCES else "other"

    def _archive(self, path: Path, source: str, failed: bool = False) -> Path:
        dest_dir = self.archive / ("failed" if failed else source) / datetime.now().strftime("%Y-%m")
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / path.name
        if dest.exists():
            dest = dest_dir / f"{path.stem}-{int(time.time())}{path.suffix}"
        shutil.move(str(path), dest)
        return dest

    def _stable_files(self) -> list[Path]:
        ready, current = [], {}
        for p in self.inbox.rglob("*"):
            if not p.is_file() or p.name.startswith((".", "~$")) or p.suffix.lower() not in TEXT_EXTS | AUDIO_EXTS:
                continue
            size = p.stat().st_size
            current[p] = size
            if self._sizes.get(p) == size and size > 0:
                ready.append(p)
        self._sizes = current
        return sorted(ready)

    def scan_once(self) -> list[int]:
        """Import stable files. Returns new conversation ids; failures are appended to self.errors."""
        self.errors: list[str] = []
        new_ids: list[int] = []
        files = self._stable_files()
        by_stem: dict[tuple[Path, str], list[Path]] = {}
        for p in files:
            by_stem.setdefault((p.parent, p.stem.lower()), []).append(p)
        for (_, _), group in by_stem.items():
            texts = [p for p in group if p.suffix.lower() in TEXT_EXTS]
            audios = [p for p in group if p.suffix.lower() in AUDIO_EXTS]
            primary = texts[0] if texts else audios[0]
            source = self._source_for(primary)
            ext_id = f"file:{primary.stem}:{primary.stat().st_size}"
            title = primary.stem.replace("_", " ").replace("-", " ").strip()
            started = file_time_iso(primary)
            try:
                if texts:
                    text = read_transcript_file(primary)
                    cid = self.ingest_text(source, text, title, started, ext_id)
                else:
                    cid = self.ingest_audio(source, primary, title, started, ext_id)
                if cid:
                    new_ids.append(cid)
                for p in group:
                    if p.suffix.lower() in AUDIO_EXTS and not self.keep_audio():
                        p.unlink()
                    else:
                        self._archive(p, source)
            except Exception as exc:
                log.exception("Import failed for %s", primary)
                for p in group:
                    try:
                        self._archive(p, source, failed=True)
                    except OSError:
                        pass
                self.errors.append(f"{primary.name}: {exc}")
        return new_ids
