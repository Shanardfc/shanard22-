"""Telegram bot (free) — notifications to your iPhone + two-way chat.

Security: the bot only talks to ONE authorized chat. Until a chat is set,
it is in pairing mode and accepts `/start <pairing code>` (code shown in the
dashboard and console). All other chats are ignored.

Privacy note: Telegram bot messages are not end-to-end encrypted; Telegram's
servers can see message text. Use detail_level=brief to keep conversation
content off Telegram (you then read details on the local dashboard).
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
from pathlib import Path
from typing import Callable

import httpx

from .db import MEMORY_KINDS, Store
from .llm import LLMError

log = logging.getLogger(__name__)
MAX_LEN = 4000

HELP = """Here's what I can do:
- Just talk to me: "what did my manager ask me to do yesterday?"
/today – today's summary
/recent – last few conversations
/instructions – open instructions
/tasks – open tasks, commitments, appointments
/search <words> – search memory
/remember <text> – save something (e.g. /remember goal: speak up more in meetings)
/pref <text> – tell me how you like feedback (e.g. /pref be more direct)
/done <id> – mark an item done
/forget <id> – permanently delete a memory
/quiet – toggle notifications on/off
/brief – toggle brief mode (keep content off Telegram)
/pause, /resume – pause/resume processing
/status – system status
/privacy – what is stored and where
You can also send me a voice note, audio file or transcript file to analyse."""

PRIVACY = """Privacy summary:
- Recordings, transcripts and memory are stored only on your PC (SQLite, transcripts + chats encrypted).
- AI runs locally (Ollama); transcription runs locally (faster-whisper).
- Telegram carries these chat messages (not end-to-end encrypted). Use /brief to keep conversation details off Telegram.
- Delete anything: /forget <id> here, or the dashboard (conversation delete / wipe all).
- Only record people where it's legal and they know. Nexus never records on its own."""


def split_text(text: str, n: int = MAX_LEN) -> list[str]:
    parts = []
    while len(text) > n:
        cut = text.rfind("\n", 0, n)
        cut = cut if cut > n // 2 else n
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return [p for p in parts if p.strip()]


class TelegramAPI:
    def __init__(self, token: str, base: str = "https://api.telegram.org"):
        self.base = f"{base.rstrip('/')}/bot{token}"
        self.file_base = f"{base.rstrip('/')}/file/bot{token}"
        self.http = httpx.Client(timeout=70)

    def call(self, method: str, **params) -> dict | list | bool:
        r = self.http.post(f"{self.base}/{method}", json=params)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data["result"]

    def download(self, file_id: str, dest: Path) -> Path:
        info = self.call("getFile", file_id=file_id)
        with self.http.stream("GET", f"{self.file_base}/{info['file_path']}") as r:
            r.raise_for_status()
            with open(dest, "wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
        return dest


class TelegramBot:
    def __init__(self, store: Store, api: TelegramAPI, assistant, *, configured_chat_id: str = "",
                 upload_dir: Path | None = None, on_upload: Callable[[Path, str], int | None] | None = None,
                 status_fn: Callable[[], str] | None = None, today_fn: Callable[[], str | None] | None = None):
        self.store = store
        self.api = api
        self.assistant = assistant
        self.upload_dir = upload_dir
        self.on_upload = on_upload
        self.status_fn = status_fn
        self.today_fn = today_fn
        if configured_chat_id:
            store.set_setting("telegram_chat_id", configured_chat_id)
        if not self.chat_id and not store.get_setting("telegram_pair_code"):
            store.set_setting("telegram_pair_code", f"{secrets.randbelow(10**6):06d}")

    # ---------------------------------------------------------------- props
    @property
    def chat_id(self) -> str:
        return self.store.get_setting("telegram_chat_id") or ""

    @property
    def pair_code(self) -> str:
        return self.store.get_setting("telegram_pair_code") or ""

    # ----------------------------------------------------------------- send
    def send(self, text: str, analysis_id: int | None = None, chat_id: str | None = None) -> bool:
        chat = chat_id or self.chat_id
        if not chat:
            return False
        try:
            parts = split_text(text)
            for i, part in enumerate(parts):
                params = {"chat_id": chat, "text": part, "disable_web_page_preview": True}
                if analysis_id and i == len(parts) - 1:
                    params["reply_markup"] = {"inline_keyboard": [[
                        {"text": "👍 Helpful", "callback_data": f"fb:{analysis_id}:up"},
                        {"text": "👎 Not useful", "callback_data": f"fb:{analysis_id}:down"},
                    ], [
                        {"text": "Shorter please", "callback_data": f"fb:{analysis_id}:shorter"},
                        {"text": "More detail", "callback_data": f"fb:{analysis_id}:longer"},
                    ]]}
                self.api.call("sendMessage", **params)
            self.store.add_message("out", text, ref_analysis_id=analysis_id)
            self.store.set_device("telegram", "connected", "Last message sent OK")
            return True
        except Exception as exc:
            log.warning("Telegram send failed: %s", exc)
            self.store.set_device("telegram", "error", str(exc)[:200])
            return False

    # ---------------------------------------------------------------- polling
    def run(self, stop: threading.Event) -> None:
        offset = int(self.store.get_setting("telegram_offset") or 0)
        try:
            me = self.api.call("getMe")
            self.store.set_device("telegram", "connected" if self.chat_id else "pairing",
                                  f"@{me.get('username')}" + ("" if self.chat_id else f" — send: /start {self.pair_code}"))
        except Exception as exc:
            self.store.set_device("telegram", "error", str(exc)[:200])
            log.error("Telegram getMe failed: %s", exc)
        backoff = 2
        while not stop.is_set():
            try:
                updates = self.api.call("getUpdates", offset=offset, timeout=50,
                                        allowed_updates=["message", "callback_query"])
                backoff = 2
                for u in updates:
                    offset = u["update_id"] + 1
                    self.store.set_setting("telegram_offset", offset)
                    try:
                        self.handle_update(u)
                    except Exception:
                        log.exception("Error handling Telegram update")
            except Exception as exc:
                log.warning("Telegram polling error: %s", exc)
                stop.wait(backoff)
                backoff = min(backoff * 2, 120)

    # --------------------------------------------------------------- handling
    def handle_update(self, u: dict) -> None:
        if "callback_query" in u:
            return self._handle_callback(u["callback_query"])
        msg = u.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not chat:
            return
        if not self.chat_id:
            if text.startswith("/start") and self.pair_code and text.split()[-1] == self.pair_code:
                self.store.set_setting("telegram_chat_id", chat)
                self.store.set_setting("telegram_pair_code", "")
                self.store.set_device("telegram", "connected", "Paired")
                self.store.log("telegram", "Paired with chat")
                self.send("Paired! I'm Nexus. I'll message you here when something in your conversations is worth "
                          "knowing — and you can ask me anything about what you've recorded.\n\n" + HELP, chat_id=chat)
            return  # ignore everyone else while unpaired
        if chat != self.chat_id:
            log.warning("Ignored message from unauthorized chat %s", chat)
            return
        if text:
            self.store.add_message("in", text)
            reply = self._handle_text(text)
        else:
            reply = self._handle_media(msg)
        if reply:
            self.send(reply)

    def _handle_callback(self, cq: dict) -> None:
        chat = str(((cq.get("message") or {}).get("chat") or {}).get("id", ""))
        if not self.chat_id or chat != self.chat_id:
            return
        data = cq.get("data", "")
        m = re.match(r"fb:(\d+):(up|down|shorter|longer)$", data)
        answer = "Thanks!"
        if m:
            aid, rating = int(m.group(1)), m.group(2)
            self.store.add_feedback(aid, rating)
            answer = self._learn_from_feedback(rating)
        try:
            self.api.call("answerCallbackQuery", callback_query_id=cq["id"], text=answer)
        except Exception:
            pass

    def _learn_from_feedback(self, rating: str) -> str:
        levels = ["short", "normal", "detailed"]
        cur = self.store.get_setting("verbosity") or "normal"
        i = levels.index(cur) if cur in levels else 1
        if rating == "shorter" and i > 0:
            self.store.set_setting("verbosity", levels[i - 1])
            return f"Got it — I'll keep it {levels[i - 1]}."
        if rating == "longer" and i < 2:
            self.store.set_setting("verbosity", levels[i + 1])
            return f"Got it — more detail from now on ({levels[i + 1]})."
        if rating == "down":
            counts = self.store.feedback_counts(10)
            if counts.get("down", 0) >= 3:
                cur_min = int(self.store.get_setting("min_importance") or 3)
                if cur_min < 5:
                    self.store.set_setting("min_importance", cur_min + 1)
                    return "Noted. I'll only message you about more important things now."
            return "Noted — tell me what was off any time, e.g. /pref less praise, more specifics."
        return "Glad it helped!"

    def _handle_text(self, text: str) -> str:
        if not text.startswith("/"):
            try:
                return self.assistant.reply(text)
            except LLMError as exc:
                return f"My local AI isn't reachable right now ({exc}). Is Ollama running on your PC?"
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()
        s = self.store
        if cmd in ("/start", "/help"):
            return HELP
        if cmd == "/privacy":
            return PRIVACY
        if cmd == "/status":
            return self.status_fn() if self.status_fn else "Running."
        if cmd == "/today":
            if self.today_fn:
                return self.today_fn() or "Nothing recorded or pending today yet."
            return "Daily summary unavailable."
        if cmd == "/recent":
            convs = s.list_conversations(limit=6)
            if not convs:
                return "No conversations yet."
            return "Recent conversations:\n" + "\n".join(
                f"#{c['id']} {(c.get('started_at') or c['created_at'])[:16].replace('T', ' ')} [{c['source']}] "
                f"{c.get('title') or '(processing)'}" for c in convs)
        if cmd in ("/instructions", "/tasks"):
            kinds = "instruction" if cmd == "/instructions" else "task,commitment,appointment,instruction"
            items = s.list_memories(kind=kinds, limit=25)
            if not items:
                return "Nothing open. Nice."
            return ("Open items:\n" if cmd == "/tasks" else "Open instructions:\n") + "\n".join(
                f"#{m['id']} {m['content']}" + (f" (from {m['who']})" if m.get("who") else "") +
                (f" — due {m['due_at'][:10]}" if m.get("due_at") else "") for m in items) + "\n\nMark done: /done <id>"
        if cmd == "/search":
            if not arg:
                return "Usage: /search <words>"
            res = s.search(arg, limit=8)
            lines = [f"mem #{m['id']} [{m['kind']}] {m['content']}" for m in res["memories"]]
            lines += [f"conv #{c['id']} {c.get('title') or ''}" for c in res["conversations"]]
            return ("Found:\n" + "\n".join(lines)) if lines else "Nothing found."
        if cmd in ("/remember", "/pref"):
            if not arg:
                return f"Usage: {cmd} <text>"
            kind = "preference" if cmd == "/pref" else "note"
            m = re.match(r"^(\w+)\s*:\s*(.+)$", arg)
            if cmd == "/remember" and m and m.group(1).lower() in MEMORY_KINDS:
                kind, arg = m.group(1).lower(), m.group(2)
            mid = s.add_memory(kind, arg, pinned=True)
            return f"Saved as {kind} #{mid}."
        if cmd in ("/done", "/forget"):
            if not arg.lstrip("#").isdigit():
                return f"Usage: {cmd} <id>"
            mid = int(arg.lstrip("#"))
            if cmd == "/done":
                return f"Marked #{mid} done ✅" if s.update_memory(mid, status="done") else f"No item #{mid}."
            return f"Deleted #{mid} permanently." if s.delete_memory(mid) else f"No item #{mid}."
        if cmd == "/quiet":
            on = s.get_setting("notifications_enabled") == "1"
            s.set_setting("notifications_enabled", "0" if on else "1")
            return "Notifications paused. /quiet again to resume." if on else "Notifications back on."
        if cmd == "/brief":
            brief = s.get_setting("detail_level") == "brief"
            s.set_setting("detail_level", "full" if brief else "brief")
            return ("Full mode: I'll include details in messages." if brief else
                    "Brief mode: I'll only tell you that new notes exist; details stay on your PC dashboard.")
        if cmd == "/pause":
            s.set_setting("processing_paused", "1")
            return "Paused. New recordings will queue up until /resume."
        if cmd == "/resume":
            s.set_setting("processing_paused", "0")
            return "Resumed processing."
        return "I don't know that command. /help lists them."

    def _handle_media(self, msg: dict) -> str | None:
        f = msg.get("voice") or msg.get("audio") or msg.get("document")
        if not f:
            return None
        if self.store.get_setting("accept_telegram_uploads") != "1":
            return "File uploads are turned off in settings."
        if not (self.on_upload and self.upload_dir):
            return "Uploads aren't set up."
        if (f.get("file_size") or 0) > 20 * 1024 * 1024:
            return ("That file is over Telegram's 20 MB bot download limit. Export it as a transcript (TXT/DOCX) "
                    "or put the audio in your PC's inbox folder instead.")
        name = f.get("file_name") or (f"voice-{msg.get('message_id')}.ogg" if "voice" in msg else f"file-{msg.get('message_id')}")
        name = re.sub(r"[^\w.\- ]", "_", name)[:120]
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        dest = self.upload_dir / f"{msg.get('message_id')}-{name}"
        try:
            self.api.download(f["file_id"], dest)
            cid = self.on_upload(dest, "telegram")
        except Exception as exc:
            log.exception("Upload handling failed")
            return f"Couldn't import that file: {exc}"
        return (f"Got it — queued as conversation #{cid}. I'll message you when it's analysed."
                if cid else "That file was already imported.")
