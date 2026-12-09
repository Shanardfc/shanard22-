"""Proactive check-ins: Nexus texts first, like a friend would.

- Morning check-in (default 09:00): today's deadlines/open items, a goal nudge, and a question.
- During the day, if you've gone quiet for a while: one message that follows up on something real (a thing you
  mentioned, a recorded conversation that just happened, a goal or habit) or asks a good question.
- Never in quiet hours, at most `checkins_per_day` (default 3), never two in a row without you replying
  (it waits for you), and the timing logic is plain Python. The model only writes the text.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .companion import build_system_prompt
from .llm import LLMError
from .notify import in_quiet_hours
from .safety import wrap_untrusted

log = logging.getLogger(__name__)


def _fmt(m: dict) -> str:
    due = f" (due {m['due_at'][:16].replace('T', ' ')})" if m.get("due_at") else ""
    return f"- [{m['kind']}] {m['content']}{due}"


class CheckIns:
    def __init__(self, store, llm, send, now=datetime.now):
        """send(text) -> bool. `now` returns local time (injectable for tests)."""
        self.store = store
        self.llm = llm
        self.send = send
        self.now = now

    # ----------------------------------------------------------- state
    def _get(self, key: str, default: str = "") -> str:
        return self.store.get_setting(key) or default

    def _sent_today(self, today: str) -> int:
        if self._get("checkin_date") != today:
            return 0
        try:
            return int(self._get("checkin_count", "0"))
        except ValueError:
            return 0

    def _last_message(self) -> tuple[str | None, datetime | None]:
        msgs = self.store.recent_messages(limit=1)
        if not msgs:
            return None, None
        m = msgs[-1]
        try:
            ts = datetime.fromisoformat(m["created_at"]).astimezone().replace(tzinfo=None)
        except (TypeError, ValueError):
            ts = None
        return m["direction"], ts

    # ------------------------------------------------------------ main
    def due(self) -> str | None:
        """Which check-in (if any) should go out now: 'morning', 'followup' or None."""
        s = self.store.get_settings()
        if s.get("checkins_enabled", "1") != "1" or s.get("notifications_enabled") != "1":
            return None
        now = self.now()
        if in_quiet_hours(s, now):
            return None
        today = now.strftime("%Y-%m-%d")
        try:
            per_day = int(s.get("checkins_per_day", "3"))
            gap = float(s.get("checkin_gap_hours", "4"))
        except ValueError:
            per_day, gap = 3, 4.0
        sent = self._sent_today(today)
        if sent >= per_day:
            return None
        morning = s.get("checkin_morning", "09:00")
        if self._get("checkin_morning_date") != today and now.strftime("%H:%M") >= morning:
            if now.hour < 12:
                return "morning"
            self.store.set_setting("checkin_morning_date", today)   # missed the morning slot: skip, no 4 pm "good morning"
        if now.strftime("%H:%M") < morning:
            return None
        last_id = self._get("checkin_last_msg_id")
        if last_id and not self.store.q("SELECT 1 FROM messages WHERE direction='in' AND id > ? LIMIT 1",
                                        (int(last_id),)):
            return None   # our last check-in is still unanswered: don't double-text
        _, last = self._last_message()
        if last is not None and now - last < timedelta(hours=gap):
            return None   # you've been talking recently
        # leave the last hour before quiet hours alone (the evening summary goes out around then)
        try:
            qs = datetime.strptime(s.get("quiet_start", "22:00"), "%H:%M").time()
            if (now + timedelta(hours=1)).time() >= qs > now.time():
                return None
        except ValueError:
            pass
        return "followup"

    def tick(self) -> str | None:
        kind = self.due()
        if not kind:
            return None
        text = self.compose(kind)
        if not text:
            return None
        now = self.now()
        today = now.strftime("%Y-%m-%d")
        if not self.send(text):
            return None
        self.store.set_setting("checkin_count", self._sent_today(today) + 1)
        self.store.set_setting("checkin_date", today)
        self.store.set_setting("checkin_last_at", now.isoformat(timespec="seconds"))
        self.store.set_setting("checkin_last_msg_id", self.store.q("SELECT COALESCE(MAX(id), 0) n FROM messages")[0]["n"])
        if kind == "morning":
            self.store.set_setting("checkin_morning_date", today)
        self.store.log("checkin", f"Sent {kind} check-in")
        return kind

    # --------------------------------------------------------- content
    def _context(self) -> str:
        s = self.store
        open_items = s.list_memories(kind="instruction,task,commitment,appointment", limit=12)
        goals = s.list_memories(kind="goal,habit", limit=10)
        events = s.list_memories(kind="event,progress", limit=6)
        convs = s.recent_analyses(limit=4)
        chats = [m for m in s.recent_messages(limit=14) if m["text"]]
        parts = []
        if open_items:
            parts.append("Open items:\n" + "\n".join(_fmt(m) for m in open_items))
        if goals:
            parts.append("Goals and habits:\n" + "\n".join(_fmt(m) for m in goals))
        if events:
            parts.append("Recent events/progress:\n" + "\n".join(_fmt(m) for m in events))
        if convs:
            parts.append("Recently recorded conversations:\n" + "\n".join(
                f"- conv #{a['conversation_id']} ({(a.get('started_at') or a.get('created_at') or '')[:16]}): "
                f"{a.get('title')}" for a in convs))
        if chats:
            parts.append("Last chat messages (oldest first):\n" + "\n".join(
                f"{'User' if m['direction'] == 'in' else 'Nexus'}: {m['text'][:300]}" for m in chats))
        return "\n\n".join(parts) or "(nothing known yet)"

    def compose(self, kind: str) -> str | None:
        settings = self.store.get_settings()
        now = self.now()
        if kind == "morning":
            task = ("It's morning. Text the user first, like a friend checking in: mention anything due today or "
                    "soon from the open items (only if there is something), optionally nudge one goal or habit, and "
                    "end with one real question about their day. 2-4 short sentences. No generic motivation.")
        else:
            task = ("The user has gone quiet for a while. Text them first, like a friend would. Pick ONE thing: "
                    "follow up on something specific from the last chat messages or a recently recorded "
                    "conversation (e.g. how something went), check on a goal or habit, or ask an interesting "
                    "question that fits your current mode. 1-3 short sentences, end with a question. Don't mention "
                    "that they went quiet, don't say 'just checking in', and don't repeat your last message.")
        msgs = [{"role": "system", "content": build_system_prompt(settings)},
                {"role": "user", "content": f"{task}\nLocal time: {now.strftime('%A %H:%M')}.\n\n" +
                 wrap_untrusted("WHAT YOU KNOW", self._context(), 6000)}]
        try:
            text = self.llm.chat(msgs, temperature=0.8).strip().strip('"')
        except LLMError as exc:
            log.warning("Check-in skipped, AI unavailable: %s", exc)
            return None
        return text or None
