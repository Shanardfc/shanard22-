"""Two-way conversation with Nexus (used by Telegram and the dashboard chat box)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .db import Store
from .llm import LLM, LLMError
from .companion import build_system_prompt, cue_note, detect_cues
from .situation import context_line, situation_at
from .persona import system_prompt
from .safety import wrap_untrusted

log = logging.getLogger(__name__)


def _fmt_mem(m: dict) -> str:
    due = f" (due {m['due_at'][:16].replace('T', ' ')} UTC)" if m.get("due_at") else ""
    who = f" [from {m['who']}]" if m.get("who") else ""
    return f"#{m['id']} {m['kind']}: {m['content']}{who}{due}"


def local_midnight_utc_iso() -> str:
    local_mid = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return local_mid.astimezone(timezone.utc).isoformat(timespec="seconds")


class Assistant:
    def __init__(self, store: Store, llm: LLM):
        self.store = store
        self.llm = llm
        self.locate = None   # set by the engine when Bee location is available

    def _context(self, question: str) -> str:
        found = self.store.search(question, limit=5)
        open_items = self.store.list_memories(kind="instruction,task,commitment,appointment", limit=10)
        today = self.store.recent_analyses(limit=8, since=local_midnight_utc_iso())
        recent = self.store.list_conversations(limit=6)
        prefs = self.store.list_memories(kind="preference,goal,habit,progress,event", limit=25)
        facts = [m for m in self.store.list_memories(kind="fact", limit=40) if m.get("pinned")][:10]
        parts = []
        if open_items:
            parts.append("Open instructions/tasks/appointments:\n" + "\n".join(_fmt_mem(m) for m in open_items))
        if found["memories"]:
            parts.append("Memories matching the question:\n" + "\n".join(_fmt_mem(m) for m in found["memories"]))
        if found["conversations"]:
            parts.append("Matching conversations:\n" + "\n".join(
                f"conv #{c['id']} ({c.get('started_at') or c.get('created_at')}, {c['source']}): "
                f"{c.get('title')} — {c.get('summary') or ''}" for c in found["conversations"]))
        if found["snippets"]:
            parts.append("Transcript excerpts:\n" + "\n".join(
                f"[conv #{s['conversation_id']} {s['when']}] …{s['snippet']}…" for s in found["snippets"][:2]))
        if today:
            parts.append("Today's analysed conversations:\n" + "\n".join(
                f"conv #{a['conversation_id']}: {a.get('title')}" for a in today))
        elif recent:
            parts.append("Most recent conversations:\n" + "\n".join(
                f"conv #{c['id']} ({c.get('started_at') or c['created_at']}): {c.get('title') or 'untitled'} — "
                f"{(c.get('summary') or '')[:200]}" for c in recent))
        if prefs:
            parts.append("What you know about the user (goals, habits, progress, events, preferences):\n" +
                         "\n".join(_fmt_mem(m) for m in prefs))
        if facts:
            parts.append("Facts the user told you about themselves:\n" + "\n".join(_fmt_mem(m) for m in facts))
        return "\n\n".join(parts) or "(memory is empty so far)"

    def _history(self, limit: int = 16) -> list[dict]:
        history = []
        for m in self.store.recent_messages(limit=limit):
            if m["text"]:
                history.append({"role": "user" if m["direction"] == "in" else "assistant", "content": m["text"][:600]})
        return history

    def reply(self, text: str, on_token=None) -> str:
        """Chat reply. The message list is ordered for speed: a stable system prompt and the chat history come
        first so the local model can reuse its cache between turns; per-message context goes last."""
        settings = self.store.get_settings()
        prefs = [m["content"] for m in self.store.list_memories(kind="preference", limit=15)]
        sys = build_system_prompt(settings, prefs) + (
            "\n\nYou're chatting with the user on their phone (Telegram). Before their latest message you get a "
            "MEMORY CONTEXT: their goals, habits, past chats and recorded conversations. Use it naturally; cite "
            "conversation numbers like (conv #12) only when you rely on a recorded conversation. Never make up "
            "memories. You can't take actions yourself; if they want something saved or changed, mention the command "
            "(/remember, /goals, /memory, /forget <id>, /personality).")
        history = self._history(12)
        if history and history[-1]["role"] == "user" and history[-1]["content"] == text[:600]:
            history = history[:-1]
        now = datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M %Z")
        here = context_line(situation_at(self.store))
        place = self.locate() if self.locate else ""
        if place:
            here = (here + "\n" if here else "") + f"GPS from the user's phone (Bee), use it only if relevant: {place}"
        turn = f"Current local time: {now}\n" + (here + "\n" if here else "") + wrap_untrusted("MEMORY CONTEXT", self._context(text), 5000)
        note = cue_note(detect_cues(text))
        if note:
            turn += "\n" + note
        msgs = ([{"role": "system", "content": sys}] + history +
                [{"role": "system", "content": turn}, {"role": "user", "content": text}])
        if on_token is not None:
            return self.llm.chat(msgs, temperature=0.75, on_token=on_token, max_tokens=400).strip()
        return self.llm.chat(msgs, temperature=0.75).strip()

    def reflect(self) -> str:
        """Honest look at the user's recent habits and conversational patterns."""
        settings = self.store.get_settings()
        themes = self.store.theme_counts(days=30)
        lessons = self.store.q("SELECT content, theme FROM memories WHERE kind='lesson' ORDER BY id DESC LIMIT 15")
        convs = self.store.recent_analyses(limit=10)
        goals = self.store.list_memories(kind="goal,habit", limit=15)
        progress = self.store.list_memories(kind="progress", status=None, limit=15)
        chats = [m["text"][:300] for m in self.store.recent_messages(limit=40) if m["direction"] == "in" and m["text"]
                 and not m["text"].startswith("/")][-20:]
        data = ("Coaching themes from recorded conversations (last 30 days): " +
                (", ".join(f"{t['theme']} x{t['n']}" for t in themes) or "none") +
                "\n\nRecent coaching points:\n" + ("\n".join(f"- {l['content']}" for l in lessons) or "none") +
                "\n\nRecent analysed conversations:\n" + ("\n".join(f"- conv #{a['conversation_id']}: {a.get('title')}"
                                                                     for a in convs) or "none") +
                "\n\nGoals and habits:\n" + ("\n".join(_fmt_mem(m) for m in goals) or "none set") +
                "\n\nLogged progress:\n" + ("\n".join(_fmt_mem(m) for m in progress) or "none") +
                "\n\nThings the user said to you recently:\n" + ("\n".join(f"- {c}" for c in chats) or "none"))
        msgs = [{"role": "system", "content": build_system_prompt(settings)},
                {"role": "user", "content": "Reflect with me on my recent habits and conversational patterns. Name 2-3 "
                 "patterns you actually see in the data (say which data), one thing I'm doing well, one thing that keeps "
                 "holding me back, and one concrete thing to try this week. Label interpretations as interpretations. "
                 "If there's too little data, say so and ask me a good question instead. Under 220 words.\n\n" +
                 wrap_untrusted("MY DATA", data, 12000)}]
        return self.llm.chat(msgs, temperature=0.6).strip()

    # ------------------------------------------------------------ digests
    def daily_summary(self) -> str | None:
        since = local_midnight_utc_iso()
        analyses = self.store.recent_analyses(limit=30, since=since)
        open_items = self.store.list_memories(kind="instruction,task,commitment,appointment", limit=20)
        if not analyses and not open_items:
            return None
        lessons = self.store.q("SELECT content, theme FROM memories WHERE kind='lesson' AND created_at >= ?", (since,))
        themes = [t for t in self.store.theme_counts(days=30) if t["n"] >= 3]
        facts = []
        for a in analyses:
            full = self.store.get_analysis(a["id"])
            r = full["result"] if full else {}
            facts.append(f"- conv #{a['conversation_id']} '{a.get('title')}': {r.get('summary', '')}")
        data = "Conversations today:\n" + ("\n".join(facts) or "none") + "\n\nOpen items:\n" + (
            "\n".join(_fmt_mem(m) for m in open_items) or "none") + "\n\nCoaching points today:\n" + (
            "\n".join(f"- {l['content']} ({l['theme']})" for l in lessons) or "none")
        if themes:
            data += "\n\nRecurring coaching themes (last 30 days): " + ", ".join(f"{t['theme']} x{t['n']}" for t in themes)
        settings = self.store.get_settings()
        try:
            return self.llm.chat([
                {"role": "system", "content": system_prompt(settings)},
                {"role": "user", "content": "Write the user's end-of-day summary for their phone: what happened, what "
                 "they must remember for tomorrow (instructions, commitments, deadlines), and one coaching takeaway. "
                 "If a recurring theme is listed, mention it factually as a pattern (no psychology). Under 180 words. "
                 "Plain text, '-' bullets.\n\n" + wrap_untrusted("DAY DATA", data, 12000)}], temperature=0.4).strip()
        except LLMError as exc:
            log.warning("LLM unavailable for daily summary: %s", exc)
            return "Daily summary (AI offline, raw list):\n" + data[:3500]
