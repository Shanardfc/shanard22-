"""Local speech-to-text with faster-whisper (runs on your NVIDIA GPU if available, else CPU).

Audio never leaves your computer.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

log = logging.getLogger(__name__)

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".webm", ".mp4", ".amr"}


class TranscriptionUnavailable(RuntimeError):
    pass


def _fmt(ts: float) -> str:
    m, s = divmod(int(ts), 60)
    h, m = divmod(m, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class Transcriber:
    def __init__(self, model: str = "small", device: str = "auto", compute_type: str = "auto",
                 language: str | None = None, download_root: Path | None = None):
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.download_root = str(download_root) if download_root else None
        self._model = None
        self._lock = threading.Lock()
        self.active_device = None

    @staticmethod
    def available() -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    @staticmethod
    def cuda_available() -> bool:
        try:
            import ctranslate2
            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise TranscriptionUnavailable("faster-whisper is not installed (pip install faster-whisper)") from exc
        attempts = []
        if self.device in ("auto", "cuda") and self.cuda_available():
            attempts.append(("cuda", "float16" if self.compute_type == "auto" else self.compute_type))
        if self.device in ("auto", "cpu") or not attempts:
            attempts.append(("cpu", "int8" if self.compute_type == "auto" else self.compute_type))
        last = None
        for dev, ct in attempts:
            try:
                self._model = WhisperModel(self.model_name, device=dev, compute_type=ct,
                                           download_root=self.download_root)
                self.active_device = f"{dev}/{ct}"
                log.info("faster-whisper %s loaded on %s", self.model_name, self.active_device)
                return self._model
            except Exception as exc:  # e.g. missing cuDNN on Windows -> fall back to CPU
                log.warning("Could not load whisper on %s (%s)", dev, exc)
                last = exc
        raise TranscriptionUnavailable(f"Could not load whisper model: {last}")

    def transcribe(self, path: Path) -> str:
        with self._lock:
            model = self._load()
            segments, info = model.transcribe(str(path), language=self.language, vad_filter=True,
                                              beam_size=5)
            lines = [f"[{_fmt(s.start)}] {s.text.strip()}" for s in segments if s.text.strip()]
        log.info("Transcribed %s (%s, %.0fs audio)", path.name, info.language, info.duration)
        return "\n".join(lines)
