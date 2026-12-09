"""Where the user is and what they're doing, so live pings and debriefs don't misread the scene.

Two sources, both local:
- what the user tells Nexus ("/here at IKEA buying a couch with my girl", or just texting "I'm at the gym");
- what the live check works out from the conversation itself (the "scene"), kept per conversation.

Stored encrypted in the settings table; the last 20 entries are kept. Nothing here leaves the PC.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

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
