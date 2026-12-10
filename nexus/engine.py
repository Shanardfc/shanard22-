"""The Nexus engine: wires everything together and runs the background loops.

Recording -> Transcript -> AI analysis -> Memory -> Advice -> iPhone (Telegram)
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from .analysis import Analyzer
from .assistant import Assistant
from .config import Config
from .crypto import Cipher
from .db import Store
from .integrations.bee import BeeClient, BeeSync, stream_enabled, stream_loop
from .checkins import CheckIns
from .live import LiveCoach
from .situation import BeeLocator
from .integrations.files import InboxWatcher, read_transcript_file, TEXT_EXTS
from .llm import LLM, BackgroundLLM, ChatModelWithFallback, ForegroundLLM, Gate, LLMError, OllamaLLM
from .notify import Notifier
from .telegram import TelegramAPI, TelegramBot
from .transcribe import AUDIO_EXTS, TranscriptionUnavailable, Transcriber

log = logging.getLogger("nexus")


class Engine:
    def __init__(self, cfg: Config, llm: LLM | None = None, transcriber=None, telegram_api=None,
                 bee_client: BeeClient | None = None, use_keyring: bool = True):
        self.cfg = cfg
        cfg.ensure_dirs()
        self.cipher = Cipher(cfg.home, enabled=cfg.encrypt_at_rest, use_keyring=use_keyring)
        self.store = Store(cfg.db_path, self.cipher)
        self.llm = llm or OllamaLLM(cfg.ollama_url, cfg.ollama_model, cfg.ollama_num_ctx, cfg.ollama_timeout,
                                      cfg.ollama_num_gpu)
        self.gate = Gate()
        self.analyzer = Analyzer(self.store, BackgroundLLM(self.llm, self.gate))
        chat_llm = self.llm
        if cfg.ollama_chat_model and llm is None and cfg.ollama_chat_model != cfg.ollama_model:
            chat_llm = ChatModelWithFallback(
                OllamaLLM(cfg.ollama_url, cfg.ollama_chat_model, cfg.ollama_num_ctx, cfg.ollama_timeout,
                          cfg.ollama_num_gpu), self.llm)
        self.cloud = False
        if cfg.ai == "claude" and llm is None:
            try:
                from .cloud_llm import ClaudeLLM
                analysis_llm = ClaudeLLM(cfg.claude_model, effort="medium", fallback=self.llm)
                chat_llm = ClaudeLLM(cfg.claude_live_model or cfg.claude_model, effort="low", fallback=chat_llm)
                self.analyzer = Analyzer(self.store, BackgroundLLM(analysis_llm, self.gate))
                self.cloud = True
                log.info("AI: Claude (%s) with the local model as fallback", cfg.claude_model)
            except Exception as exc:   # SDK missing or no credential: stay fully local
                log.warning("NEXUS_AI=claude but Claude can't start (%s); staying on the local model", exc)
        self.assistant = Assistant(self.store, ForegroundLLM(chat_llm, self.gate))
        self._chat_llm = chat_llm
        self.checkins = CheckIns(self.store, ForegroundLLM(chat_llm, self.gate), lambda t: self._send(t, None))
        self.transcriber = transcriber or Transcriber(cfg.whisper_model, cfg.whisper_device, cfg.whisper_compute_type,
                                                      cfg.whisper_language, download_root=cfg.home / "models")
        self.bot: TelegramBot | None = None
        if cfg.telegram_token or telegram_api:
            api = telegram_api or TelegramAPI(cfg.telegram_token, cfg.telegram_api_base)
            self.bot = TelegramBot(self.store, api, self.assistant, configured_chat_id=cfg.telegram_chat_id,
                                   upload_dir=cfg.home / "uploads", on_upload=self.ingest_path,
                                   status_fn=self.status_text, today_fn=self.assistant.daily_summary)
            self.bot.cloud_ai = self.cloud
        else:
            self.store.set_device("telegram", "not configured", "Set TELEGRAM_BOT_TOKEN in .env")
        self.notifier = Notifier(self.store, self._send, lambda: bool(self.bot and self.bot.chat_id))
        self.bee: BeeSync | None = None
        self.live: LiveCoach | None = None
        self.claude_live: LiveCoach | None = None   # NEXUS_AI=both: a second live coach running on Claude
        bee_on = os.environ.get("BEE_ENABLED", "0") == "1" or bee_client is not None
        if bee_on:
            self.bee = BeeSync(self.store, bee_client or BeeClient(cfg.bee_api_base, cfg.bee_api_key))
            self.locator = BeeLocator(self.bee.client, self.store)
            self.assistant.locate = self.locator.now
            self.live = LiveCoach(self.store, ForegroundLLM(self._chat_llm, self.gate), lambda t: self._send(t, None),
                                  locate=self.locator.now, speakers=self.bee.client.live_utterances)
            if cfg.ai == "both":
                # Claude coaches live too, side by side with the local coach; everything else stays local
                try:
                    from .cloud_llm import ClaudeCodeLLM, ClaudeLLM
                    if cfg.claude_via == "code":   # the user's Claude plan via the Claude Code CLI, no API key
                        claude = ClaudeCodeLLM(cfg.claude_live_model or "haiku")
                    else:
                        claude = ClaudeLLM(cfg.claude_live_model or cfg.claude_model, effort="low", fallback=None)
                    self.claude_live = LiveCoach(self.store, claude, lambda t: self._send(t, None),
                                                 locate=self.locator.now, speakers=self.bee.client.live_utterances,
                                                 label="🟠 Claude Live")
                    log.info("Live: Claude (%s) coaches live next to the local model", claude.model)
                except Exception as exc:
                    log.warning("NEXUS_AI=both but Claude can't start (%s); live mode stays local only", exc)
            if self.bot:
                self.bot.live_status = self.live_status
                self.bot.claude_live = self.claude_live is not None
        else:
            self.store.set_device("bee", "not configured", "Set BEE_ENABLED=1 and run `bee proxy` (see docs/BEE.md)")
        self.store.set_device("plaud", "import folder", f"Drop exports into {cfg.inbox_dir / 'plaud'}")
        self.inbox = InboxWatcher(cfg.inbox_dir, cfg.archive_dir, self.ingest_text, self.ingest_audio,
                                  keep_audio=lambda: self.store.get_setting("keep_audio") == "1")
        self._stop = threading.Event()
        self._wake_worker = threading.Event()
        self._wake_bee = threading.Event()
        self.threads: list[threading.Thread] = []

    # ------------------------------------------------------------ messaging
    def _send(self, text: str, analysis_id: int | None) -> bool:
        return self.bot.send(text, analysis_id) if self.bot else False

    # ------------------------------------------------------------- ingestion
    def ingest_text(self, source: str, text: str, title: str | None = None, started_at: str | None = None,
                    external_id: str | None = None, consent: str = "unknown") -> int | None:
        text = (text or "").strip()
        if not text:
            raise ValueError("Transcript is empty")
        cid = self.store.add_conversation(source, text, external_id=external_id, title=title,
                                          started_at=started_at, consent=consent)
        if cid:
            self.store.log("ingest", f"Imported conversation #{cid} from {source}")
            self._wake_worker.set()
        return cid

    def ingest_audio(self, source: str, path: Path, title: str | None = None, started_at: str | None = None,
                     external_id: str | None = None) -> int | None:
        if external_id and self.store.q("SELECT 1 FROM conversations WHERE source=? AND external_id=?",
                                        (source, external_id)):
            return None
        self.store.set_device("whisper", "busy", f"Transcribing {Path(path).name}")
        t0 = time.time()
        try:
            text = self.transcriber.transcribe(Path(path))
        except TranscriptionUnavailable as exc:
            self.store.set_device("whisper", "error", str(exc))
            raise
        self.store.set_device("whisper", "ready", f"{getattr(self.transcriber, 'active_device', '') or ''} — "
                                                  f"last file took {time.time() - t0:.0f}s")
        if not text.strip():
            self.store.log("ingest", f"No speech found in {Path(path).name}", "warning")
            return None
        return self.ingest_text(source, text, title, started_at, external_id)

    def ingest_path(self, path: Path, source: str = "upload") -> int | None:
        """Import a single file right now (used by Telegram + dashboard uploads)."""
        path = Path(path)
        ext = path.suffix.lower()
        ext_id = f"file:{path.name}:{path.stat().st_size}"
        title = path.stem.split("-", 1)[-1].replace("_", " ")
        if ext in AUDIO_EXTS or ext in {".oga"}:
            return self.ingest_audio(source, path, title, None, ext_id)
        if ext in TEXT_EXTS:
            return self.ingest_text(source, read_transcript_file(path), title, None, ext_id)
        raise ValueError(f"Unsupported file type {ext}")

    # ------------------------------------------------------------- processing
    def process_one(self) -> bool:
        """Analyse the next queued conversation. Returns True if one was processed."""
        if self.store.get_setting("processing_paused") == "1":
            return False
        conv = self.store.claim_next_conversation()
        if not conv:
            return False
        if conv.get("consent") == "denied":
            self.store.update_conversation(conv["id"], status="skipped")
            return True
        try:
            aid, result = self.analyzer.analyze(conv)
            self.store.set_device("ollama", "ready", f"Model {getattr(self.llm, 'model', '?')}")
            status = self.notifier.handle_analysis(aid)
            self.store.log("analysis", f"Conversation #{conv['id']} analysed (importance {result['importance']}, "
                                       f"notification {status})")
        except LLMError as exc:
            msg = str(exc)
            if "Cannot reach" in msg or "Ollama error 5" in msg:
                # AI offline: put it back in the queue and retry later instead of failing it
                self.store.update_conversation(conv["id"], status="new", error=msg)
                self.store.set_device("ollama", "error", msg[:200])
                raise
            self.store.update_conversation(conv["id"], status="error", error=msg[:500])
            self.store.log("analysis", f"Conversation #{conv['id']} failed: {msg}", "error")
        except Exception as exc:
            log.exception("Analysis crashed")
            self.store.update_conversation(conv["id"], status="error", error=str(exc)[:500])
            self.store.log("analysis", f"Conversation #{conv['id']} crashed: {exc}", "error")
        return True

    def retry(self, cid: int) -> None:
        self.store.update_conversation(cid, status="new", error=None)
        self._wake_worker.set()

    # ------------------------------------------------------------- loops
    def _loop(self, name: str, fn, interval: float, wake: threading.Event | None = None):
        def run():
            while not self._stop.is_set():
                try:
                    fn()
                except LLMError:
                    pass  # already recorded; back off
                except Exception:
                    log.exception("%s loop error", name)
                if wake is not None:
                    wake.wait(interval)
                    wake.clear()
                else:
                    self._stop.wait(interval)
        t = threading.Thread(target=run, name=name, daemon=True)
        self.threads.append(t)
        t.start()

    def _worker_tick(self):
        while not self._stop.is_set() and self.process_one():
            pass

    def _inbox_tick(self):
        ids = self.inbox.scan_once()
        for err in self.inbox.errors:
            self.store.log("inbox", f"Import failed: {err}", "error")
            if self.bot:
                self.bot.send(f"Heads up: I couldn't import {err}. The file is in archive/failed.")

    def _bee_tick(self):
        if not self.bee:
            return
        try:
            for cid in self.bee.sync():
                conv = self.store.get_conversation(cid) if self.live else None
                if conv and conv.get("external_id"):
                    for coach in self.coaches():
                        coach.coverage(conv["external_id"], conv.get("transcript") or "")
            if self.store.get_setting("bee_sync_todos") == "1":
                self.bee.sync_todos()
            self._wake_worker.set()
        except Exception as exc:
            self.store.set_device("bee", "error", str(exc)[:200])
            log.warning("Bee sync failed: %s", exc)

    def _scheduler_tick(self):
        s = self.store.get_settings()
        self.notifier.flush_outbox()
        # reminders for things due within the next hour
        for m in self.store.due_reminders(within_hours=1):
            due_local = datetime.fromisoformat(m["due_at"]).astimezone().strftime("%a %H:%M")
            self.notifier.remind(f"Reminder: {m['content']} (due {due_local}). Reply /done {m['id']} when finished.")
            self.store.update_memory(m["id"], reminded_at=datetime.now().isoformat())
        # daily summary
        today = datetime.now().strftime("%Y-%m-%d")
        if (s.get("daily_summary_enabled") == "1" and s.get("last_daily_summary") != today
                and datetime.now().strftime("%H:%M") >= s.get("daily_summary_time", "20:30")):
            self.store.set_setting("last_daily_summary", today)
            text = self.assistant.daily_summary()
            if text:
                self.notifier.remind("Your day in review:\n" + text, importance=3)
        # proactive check-ins (only when Telegram is paired)
        if self.bot and self.bot.chat_id:
            self.checkins.tick()
        # retention
        if s.get("last_retention") != today:
            self.store.set_setting("last_retention", today)
            n = self.store.purge_old_transcripts(int(s.get("keep_transcripts_days") or 0))
            if n:
                self.store.log("privacy", f"Auto-deleted {n} old raw transcripts (retention setting)")

    def coaches(self) -> list:
        return [c for c in (self.live, self.claude_live) if c is not None]

    def _live_event(self, event: str, payload: dict) -> None:
        for coach in self.coaches():
            try:
                coach.on_event(event, payload)
            except Exception:
                log.exception("Live event handling failed")

    def live_status(self) -> str:
        return "\n\n".join(c.status() for c in self.coaches()) or "Live mode needs Bee."

    def check_ollama(self) -> dict:
        h = self.llm.health() if hasattr(self.llm, "health") else {"ok": True, "model_present": True}
        if not h["ok"]:
            self.store.set_device("ollama", "error", "Ollama not running: " + h.get("error", "")[:150])
            if self._restart_ollama():
                time.sleep(10)
                h = self.llm.health() if hasattr(self.llm, "health") else h
                if h["ok"]:
                    self.store.log("ollama", "Ollama had stopped; Nexus restarted it")
                    self.store.set_device("ollama", "ready", f"Model {self.llm.model} (restarted automatically)")
            return h
        elif not h["model_present"]:
            self.store.set_device("ollama", "error", f"Model missing — run: ollama pull {self.llm.model}")
        else:
            chat = getattr(self.assistant.llm, "model", self.llm.model)
            if self.cloud:
                self.store.set_device("ollama", "ready", f"Claude ({chat}) in the cloud; local {self.llm.model} "
                                                         "as backup")
            else:
                self.store.set_device("ollama", "ready", f"Model {self.llm.model}" +
                                      (f", chat {chat}" if chat != self.llm.model else ""))
        return h

    def _restart_ollama(self) -> bool:
        """Windows: if the local AI stopped (closed, crashed), start the Ollama app again. Only for a local URL."""
        if os.name != "nt" or "127.0.0.1" not in self.cfg.ollama_url and "localhost" not in self.cfg.ollama_url:
            return False
        base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
        for exe, args in ((base / "ollama app.exe", []), (base / "ollama.exe", ["serve"])):
            if exe.exists():
                try:
                    import subprocess
                    subprocess.Popen([str(exe), *args], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    log.warning("Ollama wasn't running; started %s", exe.name)
                    return True
                except OSError as exc:
                    log.warning("Couldn't start Ollama: %s", exc)
        return False

    def start(self) -> None:
        # reset conversations stuck in 'processing' from a previous crash
        self.store.x("UPDATE conversations SET status='new' WHERE status='processing'")
        self.check_ollama()
        self.store.set_device("whisper", "ready" if Transcriber.available() else "not installed",
                              ("CUDA GPU available" if Transcriber.cuda_available() else "CPU mode")
                              if Transcriber.available() else "pip install faster-whisper")
        self._loop("worker", self._worker_tick, 60, self._wake_worker)
        self._loop("inbox", self._inbox_tick, 10)
        self._loop("scheduler", self._scheduler_tick, 30)
        self._loop("ollama-health", self.check_ollama, 60)
        if self.bee:
            self.bee.test_connection()
            self._loop("bee", self._bee_tick, self.cfg.bee_poll_minutes * 60, self._wake_bee)
            if stream_enabled():
                t = threading.Thread(target=stream_loop, args=(self.bee.client, self._wake_bee.set, self._stop),
                                     kwargs={"on_event": self._live_event if self.live else None},
                                     name="bee-stream", daemon=True)
                self.threads.append(t)
                t.start()
                for coach in self.coaches():
                    name = "bee-live-claude" if coach is self.claude_live else "bee-live"
                    t = threading.Thread(target=coach.run, args=(self._stop,), name=name, daemon=True)
                    self.threads.append(t)
                    t.start()
        if self.bot:
            t = threading.Thread(target=self.bot.run, args=(self._stop,), name="telegram", daemon=True)
            self.threads.append(t)
            t.start()
        self.store.log("engine", "Nexus started")

    def stop(self) -> None:
        self._stop.set()
        self._wake_worker.set()
        self._wake_bee.set()

    # ------------------------------------------------------------- status
    def status_text(self) -> str:
        st = self.store.stats()
        devs = "\n".join(f"- {d['device']}: {d['status']} ({d['detail']})" for d in self.store.devices())
        paused = " (PAUSED)" if self.store.get_setting("processing_paused") == "1" else ""
        return (f"Nexus is running{paused}.\nConversations: {st['conversations']} (queued {st['pending']}, "
                f"errors {st['errors']})\nOpen memory items: {st['memories']}\n{devs}")
