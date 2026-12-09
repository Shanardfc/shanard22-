"""Two-way conversation with Nexus (used by Telegram and the dashboard chat box)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .db import Store
from .llm import LLM, LLMError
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

    def _context(self, question: str) -> str:
        found = self.store.search(question, limit=6)
        open_items = self.store.list_memories(kind="instruction,task,commitment,appointment", limit=15)
        today = self.store.recent_analyses(limit=8, since=local_midnight_utc_iso())
        recent = self.store.list_conversations(limit=6)
        prefs = self.store.list_memories(kind="preference,goal", limit=10)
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
                f"[conv #{s['conversation_id']} {s['when']}] …{s['snippet']}…" for s in found["snippets"][:4]))
        if today:
            parts.append("Today's analysed conversations:\n" + "\n".join(
                f"conv #{a['conversation_id']}: {a.get('title')}" for a in today))
        elif recent:
            parts.append("Most recent conversations:\n" + "\n".join(
                f"conv #{c['id']} ({c.get('started_at') or c['created_at']}): {c.get('title') or 'untitled'} — "
                f"{(c.get('summary') or '')[:200]}" for c in recent))
        if prefs:
            parts.append("User goals/preferences:\n" + "\n".join(_fmt_mem(m) for m in prefs))
        return "\n\n".join(parts) or "(memory is empty so far)"

    def reply(self, text: str) -> str:
        settings = self.store.get_settings()
        prefs = [m["content"] for m in self.store.list_memories(kind="preference", limit=15)]
        sys = system_prompt(settings, prefs) + (
            "\nYou are chatting with the user on their phone. Answer from the MEMORY CONTEXT below; cite "
            "conversation numbers like (conv #12) when you use them. If the memory doesn't contain the answer, "
            "say so honestly instead of guessing. Keep replies short and natural. You cannot take actions; if the "
            "user wants something saved/changed, tell them the command (/remember, /done <id>, /forget <id>).")
        history = []
        for m in self.store.recent_messages(limit=10):
            if m["text"]:
                history.append({"role": "user" if m["direction"] == "in" else "assistant", "content": m["text"][:1500]})
        now = datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M %Z")
        ctx = wrap_untrusted("MEMORY CONTEXT", self._context(text), 12000)
        msgs = [{"role": "system", "content": f"{sys}\nCurrent local time: {now}\n\n{ctx}"}] + history + [
            {"role": "user", "content": text}]
        return self.llm.chat(msgs, temperature=0.5).strip()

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
