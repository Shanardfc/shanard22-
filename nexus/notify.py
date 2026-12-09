"""Notification policy: decides what reaches your phone, and when.

Avoids noise with: an importance threshold, an hourly cap, quiet hours
(messages are held and delivered afterwards) and a 'brief' mode that keeps
conversation content off Telegram's servers.
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Callable

from .db import Store

log = logging.getLogger(__name__)


def _parse_hm(s: str, default: time) -> time:
    try:
        h, m = s.strip().split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return default


def in_quiet_hours(settings: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    start = _parse_hm(settings.get("quiet_start", ""), time(22, 0))
    end = _parse_hm(settings.get("quiet_end", ""), time(7, 30))
    t = now.time()
    if start == end:
        return False
    return (start <= t or t < end) if start > end else (start <= t < end)


class Notifier:
    def __init__(self, store: Store, send: Callable[[str, int | None], bool],
                 channel_ready: Callable[[], bool] = lambda: True):
        """send(text, analysis_id) -> bool delivered. analysis_id lets the bot attach feedback buttons."""
        self.store = store
        self._send = send
        self.channel_ready = channel_ready

    def _rate_ok(self, settings: dict) -> bool:
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        try:
            cap = int(settings.get("max_per_hour", "4"))
        except ValueError:
            cap = 4
        return self.store.sent_count_since(since) < cap

    def render_analysis(self, analysis: dict, settings: dict) -> str:
        r = analysis["result"]
        if settings.get("detail_level") == "brief":
            n_ins = len(r.get("instructions") or [])
            extra = f" ({n_ins} instruction{'s' if n_ins != 1 else ''})" if n_ins else ""
            return (f"New notes ready: \"{r.get('title')}\"{extra}. "
                    "Details are on your dashboard (brief mode keeps content off Telegram).")
        return analysis["message"]

    def handle_analysis(self, aid: int) -> str:
        a = self.store.get_analysis(aid)
        settings = self.store.get_settings()
        r = a["result"]
        if settings.get("notifications_enabled") != "1":
            status = "disabled"
        elif not self.channel_ready():
            status = "no_channel"   # Telegram not set up/paired yet: shown on dashboard only
        elif not r.get("should_notify") or int(r.get("importance", 1)) < int(settings.get("min_importance", "3")):
            status = "suppressed"   # still appears in the daily summary
        else:
            text = self.render_analysis(a, settings)
            if in_quiet_hours(settings) or not self._rate_ok(settings):
                self.store.queue_outbox("analysis", text, int(r.get("importance", 3)), aid)
                status = "held"
            else:
                status = "sent" if self._send(text, aid) else "held"
                if status == "held":
                    self.store.queue_outbox("analysis", text, int(r.get("importance", 3)), aid)
        self.store.set_notify_status(aid, status)
        return status

    def flush_outbox(self) -> int:
        settings = self.store.get_settings()
        if settings.get("notifications_enabled") != "1" or in_quiet_hours(settings) or not self.channel_ready():
            return 0
        pending = self.store.pending_outbox()
        if not pending:
            return 0
        if len(pending) == 1:
            p = pending[0]
            if self._send(p["text"], p["ref_id"] if p["kind"] == "analysis" else None):
                self.store.mark_outbox(p["id"], "sent")
                if p["kind"] == "analysis" and p["ref_id"]:
                    self.store.set_notify_status(p["ref_id"], "sent")
                return 1
            return 0
        pending.sort(key=lambda p: -(p["importance"] or 0))
        parts = [f"While you were away, {len(pending)} things came up. Most important first:"]
        for p in pending[:6]:
            parts.append("\n— " + p["text"])
        if len(pending) > 6:
            parts.append(f"\n(+{len(pending) - 6} more on the dashboard)")
        if self._send("\n".join(parts), None):
            for p in pending:
                self.store.mark_outbox(p["id"], "sent")
                if p["kind"] == "analysis" and p["ref_id"]:
                    self.store.set_notify_status(p["ref_id"], "sent")
            return len(pending)
        return 0

    def remind(self, text: str, importance: int = 4) -> None:
        settings = self.store.get_settings()
        if settings.get("reminders_enabled") != "1" or settings.get("notifications_enabled") != "1":
            return
        if in_quiet_hours(settings) or not self._send(text, None):
            self.store.queue_outbox("reminder", text, importance)
