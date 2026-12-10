"""Bee (Amazon) wearable integration — via the official Bee developer API.

What the official docs / official CLI (github.com/bee-computer/bee-cli) confirm:
  * Enable Developer Mode in the Bee iPhone app (Settings -> tap the version 5x).
  * `npm i -g @beeai/cli`, then `bee login` (pairs your account).
  * `bee proxy` serves the API on http://127.0.0.1:8787 and adds auth for you.
    This is the recommended route: the production API uses a private
    certificate authority that normal HTTPS clients reject.
  * GET /v1/conversations?limit=&cursor=  -> {conversations: [{id, start_time, end_time,
      created_at, summary, state}], next_cursor}       (times are epoch ms)
  * GET /v1/conversations/{id} -> adds transcriptions[].utterances[] {speaker, text, start, spoken_at}
  * GET /v1/todos, /v1/facts, GET /v1/stream (Server-Sent Events)
  * Raw audio is NOT available (Bee discards audio after processing).

This module polls (default every 15 min). Polling is used because it works with
nothing more than the proxy; the SSE stream is used only to trigger an early poll
when `BEE_USE_STREAM=1` (marked experimental until tested on your account).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

import httpx

log = logging.getLogger(__name__)

DEFAULT_BASE = "http://127.0.0.1:8787"
IN_PROGRESS_STATES = {"CAPTURING", "PREPARING", "ANALYZING"}  # seen in bee-cli source


def ms_to_iso(v) -> str | None:
    if v in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(v) / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return str(v)


def format_utterances(utts: list[dict]) -> str:
    """'Speaker: text' lines in spoken order, merging consecutive lines from one speaker.

    Shared by the finished-conversation import and the live stream, so live mode sees the transcript
    in exactly the same form as the full analysis."""
    utts = [u for u in utts if (u or {}).get("text")]
    utts.sort(key=lambda u: (u.get("spoken_at") or u.get("start") or 0))
    lines, last = [], None
    for u in utts:
        spk = u.get("speaker") or "?"
        txt = u["text"].strip()
        if spk == last and lines:
            lines[-1] += " " + txt
        else:
            lines.append(f"{spk}: {txt}")
        last = spk
    return "\n".join(lines)


def format_transcript(detail: dict) -> str:
    """Flatten transcriptions[].utterances[] into 'Speaker: text' lines in spoken order."""
    utts = []
    for t in detail.get("transcriptions") or []:
        utts.extend((t or {}).get("utterances") or [])
    return format_utterances(utts)


class BeeClient:
    def __init__(self, base_url: str = "", api_key: str = "", timeout: float = 30.0, transport=None):
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        headers = {"Accept": "application/json"}
        if api_key:  # only needed when calling the API directly instead of through `bee proxy`
            headers["Authorization"] = f"Bearer {api_key}"
        self.http = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout,
                                 transport=transport)

    def _get(self, path: str, **params) -> dict:
        r = self.http.get(path, params={k: v for k, v in params.items() if v is not None})
        if r.status_code in (401, 403):
            raise PermissionError("Bee rejected the request (run `bee login` again?)")
        r.raise_for_status()
        return r.json()

    def me(self) -> dict:
        return self._get("/v1/me")

    def list_conversations(self, limit: int = 20, cursor: str | None = None) -> dict:
        return self._get("/v1/conversations", limit=limit, cursor=cursor)

    def get_conversation(self, cid) -> dict:
        data = self._get(f"/v1/conversations/{cid}")
        return data.get("conversation", data) if isinstance(data, dict) else data

    def live_utterances(self, bee_id=None) -> list[dict]:
        """Lines of the conversation Bee is recording right now, WITH speaker names.

        The live stream's new-utterance events carry no usable speaker, but the in-progress conversation's realtime
        transcription does (checked against the real API, Dec 2026: 'Bryston' / 'Unknown')."""
        if bee_id is None:
            convs = self.list_conversations(limit=3).get("conversations") or []
            live = [c for c in convs if str(c.get("state") or "").upper() == "CAPTURING"]
            if not live:
                return []
            bee_id = live[0]["id"]
        detail = self.get_conversation(bee_id)
        return [u for t in (detail.get("transcriptions") or []) for u in (t.get("utterances") or [])
                if (u or {}).get("text")]

    def current_location(self) -> dict:
        """GET /v1/locations/current -> {location: {address, latitude, longitude, created_at, ...}, is_recent,
        age_ms, recent_threshold_ms, timezone} (shape checked against the real API, Dec 2026)."""
        return self._get("/v1/locations/current")

    def list_todos(self, limit: int = 50) -> dict:
        return self._get("/v1/todos", limit=limit)

    def stream_events(self, stop: threading.Event):
        """Yield (event, data) from GET /v1/stream (SSE). Experimental."""
        with self.http.stream("GET", "/v1/stream", timeout=None, headers={"Accept": "text/event-stream"}) as r:
            r.raise_for_status()
            event, data = "message", []
            for line in r.iter_lines():
                if stop.is_set():
                    return
                if line == "":
                    if data:
                        yield event, "\n".join(data)
                    event, data = "message", []
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())


class BeeSync:
    """Imports finished Bee conversations into the Nexus store."""

    def __init__(self, store, client: BeeClient, backfill: int = 10):
        self.store = store
        self.client = client
        self.backfill = backfill  # how many past conversations to import on first run

    def test_connection(self) -> dict:
        try:
            me = self.client.me()
            self.store.set_device("bee", "connected", "Bee API reachable via " + self.client.base_url)
            return {"ok": True, "me": {k: me.get(k) for k in ("id", "first_name", "timezone") if isinstance(me, dict)}}
        except Exception as exc:
            msg = str(exc)
            if isinstance(exc, httpx.ConnectError):
                msg = f"Cannot reach {self.client.base_url} — is `bee proxy` running?"
            self.store.set_device("bee", "error", msg)
            return {"ok": False, "error": msg}

    def sync(self, max_pages: int = 5) -> list[int]:
        first_run = self.store.get_setting("bee_initialized") != "1"
        new_ids: list[int] = []
        cursor, pages = None, 0
        while pages < max_pages:
            pages += 1
            data = self.client.list_conversations(limit=self.backfill if first_run else 20, cursor=cursor)
            convs = data.get("conversations") or []
            stop = False
            for c in convs:
                ext = str(c.get("id"))
                if self.store.q("SELECT 1 FROM conversations WHERE source='bee' AND external_id=?", (ext,)):
                    stop = True  # list is newest-first; everything older is already imported
                    continue
                if str(c.get("state") or "").upper() in IN_PROGRESS_STATES:
                    continue  # still capturing/analysing; pick it up next poll
                detail = self.client.get_conversation(c["id"])
                transcript = format_transcript(detail)
                summary = detail.get("summary") or c.get("summary")
                place = ((detail.get("primary_location") or c.get("primary_location") or {}).get("address") or "")
                if place and self.store.get_setting("bee_location", "1") == "1":
                    summary = f"Recorded at: {place.strip()}" + (f"\n\n{summary}" if summary else "")
                cid = self.store.add_conversation(
                    "bee", transcript or None, external_id=ext,
                    title=(detail.get("short_summary") or "")[:120] or None,
                    started_at=ms_to_iso(c.get("start_time")), ended_at=ms_to_iso(c.get("end_time")),
                    source_summary=summary)
                if cid:
                    new_ids.append(cid)
            cursor = data.get("next_cursor")
            if stop or not cursor or first_run:
                break
        self.store.set_setting("bee_initialized", "1")
        self.store.set_device("bee", "connected", f"Last sync {datetime.now().strftime('%H:%M')} — {len(new_ids)} new")
        return new_ids

    def sync_todos(self) -> int:
        """Mirror open Bee todos into memory as tasks (read-only; Nexus never edits Bee)."""
        data = self.client.list_todos()
        n = 0
        for t in data.get("todos") or []:
            if t.get("completed"):
                continue
            text = (t.get("text") or "").strip()
            if not text or self.store.q("SELECT 1 FROM memories WHERE kind='task' AND details=?",
                                        (f"bee-todo:{t.get('id')}",)):
                continue
            due = t.get("alarm_at")
            due_iso = ms_to_iso(due) if isinstance(due, (int, float)) else due
            self.store.add_memory("task", text, details=f"bee-todo:{t.get('id')}", due_at=due_iso)
            n += 1
        return n


def stream_enabled() -> bool:
    return os.environ.get("BEE_USE_STREAM", "0") == "1"


def stream_loop(client: BeeClient, on_change, stop: threading.Event, on_event=None) -> None:
    """Call on_change() when Bee reports a new/updated conversation, and on_event(event, payload) for every
    event (used by live mode for new-utterance). Reconnects with backoff."""
    backoff = 5
    while not stop.is_set():
        try:
            for event, data in client.stream_events(stop):
                backoff = 5
                try:
                    payload = json.loads(data) if data else {}
                except ValueError:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                if on_event:
                    try:
                        on_event(event, payload)
                    except Exception:
                        log.exception("Live handler failed for %s", event)
                if event in {"new-conversation", "update-conversation", "update-conversation-summary"}:
                    conv = payload.get("conversation") or {}
                    log.info("Bee stream: %s %s", event, conv.get("id") or payload.get("conversation_id") or "")
                    on_change()
        except Exception as exc:
            log.warning("Bee stream disconnected: %s", exc)
        stop.wait(backoff)
        backoff = min(backoff * 2, 300)
