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
import time
from pathlib import Path
from typing import Callable

import httpx

from datetime import date

from . import companion as comp
from . import situation as sit
from .db import MEMORY_KINDS, Store
from .llm import LLMError

log = logging.getLogger(__name__)
MAX_LEN = 4000

HELP = """Yo, it's Nexus. Just text me like a friend: life, plans, people, vibes, whatever.

Modes (switch any time, add text to jump straight in, e.g. /deep is free will real?):
/default – balanced me
/bro – relaxed, funny, real talk
/mentor – discipline, confidence, growth
/spiritual – spirituality and self-reflection
/deep – philosophy
/personality – see or tune my dials (e.g. /personality humor 8)
Or just tell me: "be more funny", "stop agreeing with everything", "be more direct".

You and your growth:
/reflect – honest look at your recent habits and patterns
/goals – your goals and habits (/goals add ..., /goals done <id>, /goals progress <id> ...)
/memory – what I remember (/fix <id> <text> to correct, /forget <id> to delete)
/remember <text> – save something (e.g. /remember habit: no phone after midnight)
/birth <YYYY-MM-DD> [time, place] – for astrology talk
/pref <text> – how you like me to talk

Your recorded conversations:
/today, /recent, /instructions, /tasks, /search <words>, /done <id>
/live – heads-ups while you're still talking (Bee). /live status – what I'm hearing right now
/here <where + what> – tell me what's going on (e.g. /here at IKEA buying a couch with my girl). /here clear, /here gps off
/checkins – how often I text you first (/checkins off, /checkins 5, /checkins morning 8:30)
/quiet, /brief, /pause, /resume, /status, /privacy
Send a voice note, audio or transcript file to analyse it."""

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


class Typing:
    """Shows "typing…" in Telegram until the block finishes (Telegram clears it after ~5 s, so refresh it)."""

    def __init__(self, bot: "TelegramBot"):
        self.bot = bot
        self._stop = threading.Event()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.bot.api.call("sendChatAction", chat_id=self.bot.chat_id, action="typing")
            except Exception:
                pass
            self._stop.wait(4.5)

    def __enter__(self):
        threading.Thread(target=self._loop, daemon=True, name="tg-typing").start()
        return self

    def __exit__(self, *exc):
        self._stop.set()


class LiveReply:
    """Streams a chat reply into Telegram: "typing…" right away, then the text appears and grows as it's generated."""

    FIRST_CHARS = 40      # send the first bubble once there's a phrase to read
    EDIT_EVERY = 1.5      # seconds between edits (Telegram rate limits edits)

    def __init__(self, bot: "TelegramBot"):
        self.bot = bot
        self.text = ""
        self.message_id: int | None = None
        self.last_edit = 0.0
        self.shown = ""
        self.typing = Typing(bot).__enter__()

    def feed(self, piece: str) -> None:
        self.text += piece
        now = time.monotonic()
        try:
            if self.message_id is None:
                if len(self.text.strip()) >= self.FIRST_CHARS and len(self.text) < MAX_LEN:
                    res = self.bot.api.call("sendMessage", chat_id=self.bot.chat_id, text=self.text.strip() + " …",
                                            disable_web_page_preview=True)
                    self.message_id = res.get("message_id") if isinstance(res, dict) else None
                    self.shown, self.last_edit = self.text, now
                    self.typing.__exit__()
            elif now - self.last_edit >= self.EDIT_EVERY and self.text != self.shown and len(self.text) < MAX_LEN:
                self._edit(self.text.strip() + " …")
                self.shown, self.last_edit = self.text, now
        except Exception as exc:   # streaming is a nicety; the final send below still delivers the reply
            log.debug("Live update failed: %s", exc)

    def _edit(self, text: str) -> None:
        self.bot.api.call("editMessageText", chat_id=self.bot.chat_id, message_id=self.message_id, text=text,
                          disable_web_page_preview=True)

    def finish(self, final: str) -> None:
        self.typing.__exit__()
        final = final.strip() or "…"
        if self.message_id is None:
            self.bot.send(final)
            return
        parts = split_text(final)
        try:
            self._edit(parts[0])
            for part in parts[1:]:
                self.bot.api.call("sendMessage", chat_id=self.bot.chat_id, text=part, disable_web_page_preview=True)
            self.bot.store.add_message("out", final)
            self.bot.store.set_device("telegram", "connected", "Last message sent OK")
        except Exception as exc:
            log.warning("Final edit failed (%s); sending as a new message", exc)
            self.bot.send(final)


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
        self.live_status: Callable[[], str] | None = None   # set by the engine when Bee live mode exists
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

    # ------------------------------------------------------------ companion
    def _chat(self, text: str) -> str | None:
        changes = comp.parse_feedback(text)
        if changes:
            return self._apply_style_feedback(changes)
        saved = []
        located = sit.looks_like_situation(text)
        if located:
            sit.set_situation(self.store, text)
        for kind, content in comp.capture_memories(text):
            mid = self.store.add_memory(kind, content, details="auto-saved from chat")
            saved.append(f"{kind} #{mid}")
        live = LiveReply(self)
        try:
            reply = self.assistant.reply(text, on_token=live.feed)
        except LLMError as exc:
            reply = f"My local AI isn't reachable right now ({exc}). Is Ollama running on your PC?"
        if saved:
            reply += f"\n\n📝 Noted ({', '.join(saved)}). /memory to see it, /forget <id> to undo."
        if located:
            reply += "\n\n📍 Got where you're at; live tips will use it. (/here to check, /here clear to reset)"
        live.finish(reply)
        return None   # already delivered

    def _apply_style_feedback(self, changes: list) -> str:
        s, said = self.store, []
        dials = comp.get_dials(s.get_settings())
        for target, value in changes:
            if target == "pref":
                s.add_memory("preference", str(value), pinned=True, details="from style feedback")
                said.append(f"saved preference: {value}")
            else:
                new = max(0, min(10, dials[target] + int(value)))
                dials[target] = new
                s.set_setting(f"dial_{target}", new)
                said.append(f"{comp.DIALS[target][0].lower()} {'up' if value > 0 else 'down'} to {new}/10")
        return "Bet. " + "; ".join(said) + ". Applies from your next message.\n\n" + comp.personality_card(s.get_settings())

    def _set_mode(self, mode: str, arg: str) -> str:
        self.store.set_setting("companion_mode", mode)
        label = comp.MODES[mode][0]
        if arg:
            return self._chat(arg)
        intro = {
            "default": "Back to balanced me. What's on your mind?",
            "bro": "Bro mode on 😎 What's good?",
            "mentor": "Mentor mode. Let's talk standards. What are you working on, and what's actually in the way?",
            "spiritual": "Spiritual mode 🔮 Where's your head and your energy at lately?",
            "deep": "Deep mode. Pick a question that's been sitting with you, or I'll pick one.",
        }[mode]
        return f"[{label}] {intro}"

    def _personality(self, arg: str) -> str:
        s = self.store
        parts = arg.lower().split()
        if parts and parts[0] == "reset":
            for k in comp.DIALS:
                s.x("DELETE FROM settings WHERE key=?", (f"dial_{k}",))
            s.set_setting("companion_mode", "default")
            return "Reset to my default personality.\n\n" + comp.personality_card(s.get_settings())
        aliases = {"funny": "humor", "humour": "humor", "spirit": "spiritual", "spirituality": "spiritual",
                   "direct": "directness", "deep": "depth", "challenge": "pushback"}
        if len(parts) == 2 and parts[1].isdigit():
            key = aliases.get(parts[0], parts[0])
            if key in comp.DIALS:
                v = max(0, min(10, int(parts[1])))
                s.set_setting(f"dial_{key}", v)
                return f"{comp.DIALS[key][0]} set to {v}/10.\n\n" + comp.personality_card(s.get_settings())
        return (comp.personality_card(s.get_settings()) +
                "\n\nTune: /personality <humor|spiritual|directness|depth|pushback> <0-10>\n"
                "Modes: /default /bro /mentor /spiritual /deep · /personality reset")

    def _memory(self, arg: str) -> str:
        s = self.store
        if arg.lower().startswith("fix "):
            return self._fix(arg[4:])
        kinds = None if arg.lower() == "all" else "goal,habit,progress,event,preference,fact,note"
        items = s.list_memories(kind=kinds, status=None if kinds else "open", limit=40)
        if not items:
            return "I don't remember anything about you yet. Tell me about your goals, or /remember something."
        order = ["goal", "habit", "progress", "event", "preference", "fact", "note"]
        items.sort(key=lambda m: (order.index(m["kind"]) if m["kind"] in order else 99, -m["id"]))
        lines = [f"#{m['id']} {m['kind']}: {m['content'][:150]}" + (" ✅" if m.get("status") == "done" else "")
                 for m in items]
        return ("What I remember about you:\n" + "\n".join(lines) +
                "\n\nCorrect: /fix <id> <new text> · Delete: /forget <id> · Everything incl. work items: /memory all")

    def _fix(self, arg: str) -> str:
        mid, _, new = arg.strip().partition(" ")
        if not mid.lstrip("#").isdigit() or not new.strip():
            return "Usage: /fix <id> <corrected text>"
        ok = self.store.update_memory(int(mid.lstrip("#")), content=new.strip(), pinned=1)
        return f"Updated #{mid.lstrip('#')} ✍️" if ok else f"No memory #{mid}."

    def _goals(self, arg: str) -> str:
        s = self.store
        sub, _, rest = arg.partition(" ")
        sub = sub.lower()
        if sub == "add" and rest.strip():
            return f"Goal #{s.add_memory('goal', rest.strip(), pinned=True)} locked in. I'll hold you to it."
        if sub == "habit" and rest.strip():
            return f"Habit #{s.add_memory('habit', rest.strip(), pinned=True)} saved. Small reps every day."
        if sub == "done" and rest.strip().lstrip("#").isdigit():
            return ("Goal done ✅ Respect. What's next?" if s.update_memory(int(rest.strip().lstrip("#")), status="done")
                    else "No goal with that id.")
        if sub == "progress":
            gid, _, note = rest.strip().partition(" ")
            if gid.lstrip("#").isdigit() and note.strip():
                g = s.get_memory(int(gid.lstrip("#")))
                if not g:
                    return "No goal with that id."
                pid = s.add_memory("progress", f"{note.strip()} (for #{g['id']}: {g['content'][:60]})", pinned=True)
                return f"Logged progress #{pid}. That's how it's done."
            return "Usage: /goals progress <goal id> <what you did>"
        goals = s.list_memories(kind="goal,habit", status=None, limit=30)
        if not goals:
            return ("No goals yet. What do you actually want? Add one: /goals add <goal> or /goals habit <habit>. "
                    "You can also just tell me \"my goal is ...\".")
        progress = s.list_memories(kind="progress", status=None, limit=100)
        lines = []
        for g in goals:
            n = sum(1 for p in progress if f"(for #{g['id']}:" in p["content"])
            lines.append(f"#{g['id']} {'✅' if g['status'] == 'done' else '•'} [{g['kind']}] {g['content'][:120]}"
                         + (f"  ({n} progress log{'s' if n != 1 else ''})" if n else ""))
        return ("Your goals and habits:\n" + "\n".join(lines) +
                "\n\n/goals add <goal> · /goals habit <habit> · /goals progress <id> <what you did> · /goals done <id>")

    def _birth(self, arg: str) -> str:
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})\b(.*)$", arg.strip())
        if not m:
            return "Usage: /birth YYYY-MM-DD [time, place], e.g. /birth 2003-05-14 7:30am Atlanta"
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return "That date doesn't exist. Format: YYYY-MM-DD"
        sign = comp.sun_sign(d)
        extra = m.group(4).strip(" ,")
        for old in self.store.list_memories(kind="fact", status=None, limit=200):
            if old["content"].startswith("Birth data:"):
                self.store.delete_memory(old["id"])
        mid = self.store.add_memory("fact", f"Birth data: {d.isoformat()}" + (f", {extra}" if extra else "") +
                                    f". Sun sign: {sign}.", pinned=True)
        return (f"Saved (#{mid}). Sun sign: {sign} ☀️\nI can't calculate your moon or rising sign here. If you get them "
                "from a birth chart site, tell me (e.g. /remember fact: moon in Leo, Scorpio rising). Astrology is a "
                "lens for reflection, not science, but it can be a fun one.")

    def _handle_text(self, text: str) -> str:
        if not text.startswith("/"):
            return self._chat(text)
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()
        s = self.store
        if cmd[1:] in comp.MODES:
            return self._set_mode(cmd[1:], arg)
        if cmd == "/personality":
            return self._personality(arg)
        if cmd == "/memory":
            return self._memory(arg)
        if cmd == "/fix":
            return self._fix(arg)
        if cmd == "/goals":
            return self._goals(arg)
        if cmd == "/birth":
            return self._birth(arg)
        if cmd == "/reflect":
            try:
                with Typing(self):
                    return self.assistant.reflect()
            except LLMError as exc:
                return f"My local AI isn't reachable right now ({exc})."
        if cmd in ("/start", "/help"):
            return HELP
        if cmd == "/privacy":
            if getattr(self, "cloud_ai", False):
                return PRIVACY.replace("- AI runs locally (Ollama); transcription runs locally (faster-whisper).",
                                       "- AI: Claude (Anthropic, cloud). Your conversation transcripts, chats and "
                                       "memory snippets are sent to Anthropic to be analysed (you approved this). "
                                       "If Claude is unreachable, the local AI takes over. Audio transcription "
                                       "still runs on your PC.")
            if getattr(self, "claude_live", False):
                return PRIVACY + ("\n- Claude live: while live mode is on, the lines Bee hears in a conversation "
                                  "(plus your /here note and Bee's GPS place) are also sent to Claude (Anthropic, "
                                  "cloud) so it can coach you live next to the local AI. Its pings start with "
                                  "🟠 Claude Live. Everything else stays on your PC.")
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
        if cmd == "/checkins":
            a = arg.lower()
            if a in ("off", "stop", "0"):
                s.set_setting("checkins_enabled", "0")
                return "Check-ins off. I'll only text when something in your conversations matters. /checkins on to undo."
            if a.isdigit() and 1 <= int(a) <= 10:
                s.set_setting("checkins_per_day", a)
                s.set_setting("checkins_enabled", "1")
                return f"Got it, up to {a} check-ins a day."
            m = re.match(r"^morning (\d{1,2}):(\d{2})$", a)
            if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
                s.set_setting("checkin_morning", f"{int(m.group(1)):02d}:{m.group(2)}")
                return f"Morning check-in moved to {int(m.group(1)):02d}:{m.group(2)}."
            if a in ("on", "start", "1"):
                s.set_setting("checkins_enabled", "1")
            st = s.get_settings()
            state = "on" if st.get("checkins_enabled", "1") == "1" else "off"
            return (f"Check-ins are {state}: morning at {st.get('checkin_morning', '09:00')}, then I text you when "
                    f"you've been quiet {st.get('checkin_gap_hours', '4')}h+, max {st.get('checkins_per_day', '3')}/day, "
                    "never in quiet hours, never double-texting.\n"
                    "/checkins off · /checkins on · /checkins 5 (per day) · /checkins morning 8:30")
        if cmd == "/here":
            if arg.strip().lower() in {"gps off", "location off"}:
                s.set_setting("bee_location", "0")
                return "📍 Bee location off. I'll only go by what you tell me and the conversation."
            if arg.strip().lower() in {"gps on", "location on"}:
                s.set_setting("bee_location", "1")
                return "📍 Bee location on. I'll use where your phone is (stays on your PC)."
            if arg.strip().lower() in {"clear", "off", "reset", "none"}:
                sit.clear_situation(s)
                return "📍 Cleared. I'll go off the conversation itself."
            if arg.strip():
                sit.set_situation(s, arg)
                return (f"📍 Got it: {arg.strip()}. Live tips and the debrief will use that for the next "
                        f"{sit.VALID_HOURS}h (or until you send a new /here).")
            cur = sit.situation_at(s)
            gps = self.assistant.locate() if getattr(self.assistant, "locate", None) else ""
            return ((f"📍 You told me: {cur}" if cur else "📍 You haven't told me what you're up to.") +
                    (f"\n🛰️ Bee says you're at: {gps}" if gps else "") +
                    "\nTell me with /here <where + what>, e.g. /here at the barbershop, catching up with Mike.")
        if cmd == "/live" and arg.lower() == "status":
            return self.live_status() if self.live_status else "Live mode needs the Bee connection (BEE_ENABLED=1)."
        if cmd == "/live":
            on = s.get_setting("live_mode") == "1"
            s.set_setting("live_mode", "0" if on else "1")
            if on:
                return "Live mode off. You'll only get the debrief after each conversation."
            return ("⚡ Live mode on. While you're talking (with your Bee), I'll ping you only for things that matter "
                    "right now: an instruction, a deadline, a promise you made, a possible misunderstanding, or a line "
                    "that landed badly. Max " + (s.get_setting("live_max_per_hour") or "6") + " an hour, none in quiet "
                    "hours. The full debrief still comes after. /live again to turn it off.")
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
