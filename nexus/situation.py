"""Where the user is and what they're doing, so live pings and debriefs don't misread the scene.

Two sources, both local:
- what the user tells Nexus ("/here at IKEA buying a couch with my girl", or just texting "I'm at the gym");
- what the live check works out from the conversation itself (the "scene"), kept per conversation.

Stored encrypted in the settings table; the last 20 entries are kept. Nothing here leaves the PC.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

KEY = "situation_log"
KEEP = 20
VALID_HOURS = 4          # a "where I am" message counts for 4 hours unless replaced

# "I'm at the barber", "im in a meeting with my boss", "at work rn", "heading to the dentist"
STATED = re.compile(
    r"^\s*(?:yo|ok|okay|so|btw)?[ ,]*(?:i'?m|im|i am|currently|rn i'?m|just got|heading|on my way|omw)\s+"
    r"(?:at|in|to|on|inside|out at|over at|with|doing|having|shopping|working|driving|walking|eating|"
    r"getting|picking up|meeting)\b[^?]{2,140}$", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(store) -> list[dict]:
    raw = store.get_setting(KEY)
    if not raw:
        return []
    try:
        return json.loads(store.cipher.decrypt(raw)) or []
    except Exception:
        return []


def _save(store, items: list[dict]) -> None:
    store.set_setting(KEY, store.cipher.encrypt(json.dumps(items[-KEEP:])))


def set_situation(store, text: str, source: str = "you told me") -> None:
    text = re.sub(r"\s+", " ", text).strip()[:200]
    if not text:
        return
    items = _load(store)
    items.append({"at": _now().isoformat(timespec="seconds"), "text": text, "source": source})
    _save(store, items)


def clear_situation(store) -> None:
    items = _load(store)
    items.append({"at": _now().isoformat(timespec="seconds"), "text": "", "source": "cleared"})
    _save(store, items)


def situation_at(store, when: datetime | None = None, hours: float = VALID_HOURS) -> str:
    """What the user said they were doing at `when` (default now): the latest entry in the hours before it."""
    when = when or _now()
    if when.tzinfo is None:
        when = when.astimezone()
    best = None
    for it in _load(store):
        try:
            at = datetime.fromisoformat(it["at"])
        except (KeyError, ValueError):
            continue
        if when - timedelta(hours=hours) <= at <= when + timedelta(minutes=10):
            best = it
    return (best or {}).get("text", "")


def looks_like_situation(text: str) -> bool:
    return bool(STATED.match(text or ""))


def context_line(text: str) -> str:
    if not text:
        return ""
    return (f"WHERE THE USER IS / WHAT THEY'RE DOING (the user told you this; trust it over guesses): {text}")


class BeeLocator:
    """The phone's latest location from Bee (`/v1/locations/current`), cached so live checks stay fast.

    Only used when the setting bee_location is "1"; stays on the PC (Bee -> bee proxy -> Nexus -> local AI)."""
    TTL = 120.0

    def __init__(self, client, store):
        self.client, self.store = client, store
        self._at, self._value = None, ""

    def now(self) -> str:
        if self.store.get_setting("bee_location", "1") != "1":
            return ""
        if self._at is not None and time.monotonic() - self._at < self.TTL:
            return self._value
        self._at = time.monotonic()
        try:
            data = self.client.current_location() or {}
            loc = data.get("location") or {}
            addr = re.sub(r"\s+", " ", str(loc.get("address") or "")).strip()[:160]
            if not addr or data.get("is_recent") is False:
                self._value = ""
            else:
                mins = int((data.get("age_ms") or 0) / 60000)
                self._value = addr + (f" ({mins} min ago)" if mins >= 2 else "")
        except Exception as exc:   # proxy down, logged out, ...: just go without it
            log.info("Bee location unavailable: %s", exc)
            self._value = ""
        return self._value
