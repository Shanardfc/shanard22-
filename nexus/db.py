"""SQLite memory store with FTS5 search.

Sensitive bodies (raw transcripts, chat messages) are encrypted with Cipher.
Titles, summaries and memory items stay in plaintext so SQLite FTS5 can index
them; transcripts are searched by decrypting in Python (fine at personal scale).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import DEFAULT_SETTINGS
from .crypto import Cipher

MEMORY_KINDS = (
    "instruction", "task", "commitment", "appointment", "fact", "preference",
    "goal", "lesson", "recommendation", "note", "habit", "event", "progress",
)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,              -- bee | plaud | upload | telegram | manual
    external_id TEXT,
    title TEXT,
    summary TEXT,
    participants TEXT,
    started_at TEXT,
    ended_at TEXT,
    created_at TEXT NOT NULL,
    transcript TEXT,                   -- encrypted
    source_summary TEXT,               -- summary supplied by device vendor, if any
    status TEXT NOT NULL DEFAULT 'new',-- new | processing | analyzed | error | skipped
    error TEXT,
    consent TEXT NOT NULL DEFAULT 'unknown', -- unknown | confirmed | denied
    importance INTEGER,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    model TEXT,
    result_json TEXT NOT NULL,
    message TEXT,
    notified_at TEXT,
    notify_status TEXT                 -- sent | held | suppressed | disabled
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    details TEXT,
    who TEXT,
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',   -- open | done | dismissed
    pinned INTEGER NOT NULL DEFAULT 0,
    confidence REAL,
    theme TEXT,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reminded_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    direction TEXT NOT NULL,            -- in | out
    channel TEXT NOT NULL,
    text TEXT,                          -- encrypted
    created_at TEXT NOT NULL,
    ref_analysis_id INTEGER
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY,
    analysis_id INTEGER,
    rating TEXT NOT NULL,               -- up | down | shorter | longer
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS device_status (
    device TEXT PRIMARY KEY,
    status TEXT,
    detail TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    component TEXT,
    message TEXT
);

CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- analysis | reminder | digest
    text TEXT,                          -- encrypted
    importance INTEGER,
    ref_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending' -- pending | sent | dropped
);

CREATE TABLE IF NOT EXISTS live_alerts (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    conv_key TEXT NOT NULL,             -- Bee conversation uuid from the live stream
    bee_id TEXT,                        -- Bee numeric conversation id once known
    kind TEXT,
    text TEXT,                          -- encrypted
    sent INTEGER NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, details, who, content='memories', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
  INSERT INTO memories_fts(rowid, content, details, who) VALUES (new.id, new.content, new.details, new.who);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content, details, who) VALUES ('delete', old.id, old.content, old.details, old.who);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content, details, who) VALUES ('delete', old.id, old.content, old.details, old.who);
  INSERT INTO memories_fts(rowid, content, details, who) VALUES (new.id, new.content, new.details, new.who);
END;

CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
    title, summary, participants, content='conversations', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS conv_ai AFTER INSERT ON conversations BEGIN
  INSERT INTO conversations_fts(rowid, title, summary, participants) VALUES (new.id, new.title, new.summary, new.participants);
END;
CREATE TRIGGER IF NOT EXISTS conv_ad AFTER DELETE ON conversations BEGIN
  INSERT INTO conversations_fts(conversations_fts, rowid, title, summary, participants) VALUES ('delete', old.id, old.title, old.summary, old.participants);
END;
CREATE TRIGGER IF NOT EXISTS conv_au AFTER UPDATE OF title, summary, participants ON conversations BEGIN
  INSERT INTO conversations_fts(conversations_fts, rowid, title, summary, participants) VALUES ('delete', old.id, old.title, old.summary, old.participants);
  INSERT INTO conversations_fts(rowid, title, summary, participants) VALUES (new.id, new.title, new.summary, new.participants);
END;

CREATE INDEX IF NOT EXISTS idx_conv_status ON conversations(status);
CREATE INDEX IF NOT EXISTS idx_mem_kind ON memories(kind, status);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fts_query(q: str) -> str:
    """Turn free text into a safe FTS5 query (prefix match on each word)."""
    words = ["".join(ch for ch in w if ch.isalnum()) for w in q.split()]
    words = [w for w in words if w]
    return " OR ".join(f'"{w}"*' for w in words)


class Store:
    def __init__(self, path: Path, cipher: Cipher):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.cipher = cipher
        self._lock = threading.RLock()
        with self.conn() as c:
            c.executescript(SCHEMA)
            for k, v in DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))

    # ------------------------------------------------------------------ infra
    @contextmanager
    def conn(self):
        with self._lock:
            c = sqlite3.connect(self.path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            try:
                yield c
                c.commit()
            except Exception:
                c.rollback()
                raise
            finally:
                c.close()

    def q(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, tuple(params)).fetchall()]

    def x(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.conn() as c:
            cur = c.execute(sql, tuple(params))
            return cur.lastrowid

    # --------------------------------------------------------------- settings
    def get_settings(self) -> dict[str, str]:
        rows = self.q("SELECT key, value FROM settings")
        out = dict(DEFAULT_SETTINGS)
        out.update({r["key"]: r["value"] for r in rows})
        return out

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        rows = self.q("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else DEFAULT_SETTINGS.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        self.x("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, str(value)))

    # ----------------------------------------------------------------- events
    def log(self, component: str, message: str, level: str = "info") -> None:
        self.x("INSERT INTO events(ts, level, component, message) VALUES (?,?,?,?)",
               (now_iso(), level, component, message[:2000]))

    def events(self, limit: int = 50) -> list[dict]:
        return self.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))

    def set_device(self, device: str, status: str, detail: str = "") -> None:
        self.x("""INSERT INTO device_status(device, status, detail, updated_at) VALUES (?,?,?,?)
                  ON CONFLICT(device) DO UPDATE SET status=excluded.status, detail=excluded.detail,
                  updated_at=excluded.updated_at""", (device, status, detail, now_iso()))

    def devices(self) -> list[dict]:
        return self.q("SELECT * FROM device_status ORDER BY device")

    # ---------------------------------------------------------- conversations
    def add_conversation(self, source: str, transcript: str | None, *, external_id: str | None = None,
                         title: str | None = None, started_at: str | None = None,
                         ended_at: str | None = None, source_summary: str | None = None,
                         consent: str = "unknown", status: str = "new") -> int | None:
        """Insert a conversation. Returns new id, or None if (source, external_id) already exists."""
        with self.conn() as c:
            if external_id is not None:
                if c.execute("SELECT 1 FROM conversations WHERE source=? AND external_id=?",
                             (source, external_id)).fetchone():
                    return None
            cur = c.execute(
                """INSERT INTO conversations(source, external_id, title, started_at, ended_at, created_at,
                   transcript, source_summary, consent, status) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (source, external_id, title, started_at, ended_at, now_iso(),
                 self.cipher.encrypt(transcript), source_summary, consent, status))
            return cur.lastrowid

    def _conv_out(self, r: dict, with_transcript: bool) -> dict:
        if with_transcript:
            r["transcript"] = self.cipher.decrypt(r.get("transcript"))
        else:
            r.pop("transcript", None)
        return r

    def get_conversation(self, cid: int, with_transcript: bool = True) -> dict | None:
        rows = self.q("SELECT * FROM conversations WHERE id=?", (cid,))
        return self._conv_out(rows[0], with_transcript) if rows else None

    def list_conversations(self, limit: int = 50, status: str | None = None) -> list[dict]:
        if status:
            rows = self.q("SELECT * FROM conversations WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
        else:
            rows = self.q("SELECT * FROM conversations ORDER BY COALESCE(started_at, created_at) DESC, id DESC LIMIT ?",
                          (limit,))
        return [self._conv_out(r, False) for r in rows]

    def claim_next_conversation(self) -> dict | None:
        """Atomically mark the oldest 'new' conversation as processing and return it."""
        with self.conn() as c:
            row = c.execute("SELECT id FROM conversations WHERE status='new' ORDER BY id LIMIT 1").fetchone()
            if not row:
                return None
            c.execute("UPDATE conversations SET status='processing' WHERE id=?", (row["id"],))
        return self.get_conversation(row["id"])

    def update_conversation(self, cid: int, **fields) -> None:
        if not fields:
            return
        if "transcript" in fields:
            fields["transcript"] = self.cipher.encrypt(fields["transcript"])
        cols = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE conversations SET {cols} WHERE id=?", (*fields.values(), cid))

    def delete_conversation(self, cid: int, purge_memories: bool = True) -> None:
        """Permanently delete a conversation, its analyses and (optionally) memories derived from it."""
        with self.conn() as c:
            if purge_memories:
                c.execute("DELETE FROM memories WHERE conversation_id=? AND pinned=0", (cid,))
            c.execute("DELETE FROM outbox WHERE kind='analysis' AND ref_id IN (SELECT id FROM analyses WHERE conversation_id=?)", (cid,))
            c.execute("DELETE FROM conversations WHERE id=?", (cid,))
        self.vacuum()

    def purge_old_transcripts(self, days: int) -> int:
        if days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.conn() as c:
            cur = c.execute("UPDATE conversations SET transcript=NULL WHERE transcript IS NOT NULL AND created_at < ?",
                            (cutoff,))
            return cur.rowcount

    def vacuum(self) -> None:
        """Rebuild the file so deleted data is not left in free pages."""
        with self._lock:
            c = sqlite3.connect(self.path, isolation_level=None)  # autocommit; VACUUM can't run in a transaction
            try:
                c.execute("INSERT INTO memories_fts(memories_fts) VALUES('optimize')")
                c.execute("INSERT INTO conversations_fts(conversations_fts) VALUES('optimize')")
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                c.execute("VACUUM")
            finally:
                c.close()

    # --------------------------------------------------------------- analyses
    def add_analysis(self, cid: int, model: str, result: dict, message: str) -> int:
        return self.x("INSERT INTO analyses(conversation_id, created_at, model, result_json, message) VALUES (?,?,?,?,?)",
                      (cid, now_iso(), model, json.dumps(result), message))

    def get_analysis(self, aid: int) -> dict | None:
        rows = self.q("SELECT * FROM analyses WHERE id=?", (aid,))
        if not rows:
            return None
        r = rows[0]
        r["result"] = json.loads(r.pop("result_json"))
        return r

    def latest_analysis(self, cid: int) -> dict | None:
        rows = self.q("SELECT id FROM analyses WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (cid,))
        return self.get_analysis(rows[0]["id"]) if rows else None

    def recent_analyses(self, limit: int = 20, since: str | None = None) -> list[dict]:
        sql = """SELECT a.id, a.conversation_id, a.created_at, a.message, a.notify_status, c.title, c.source,
                        c.importance, c.started_at FROM analyses a JOIN conversations c ON c.id=a.conversation_id"""
        params: list = []
        if since:
            sql += " WHERE a.created_at >= ?"
            params.append(since)
        sql += " ORDER BY a.id DESC LIMIT ?"
        params.append(limit)
        return self.q(sql, params)

    def set_notify_status(self, aid: int, status: str) -> None:
        self.x("UPDATE analyses SET notify_status=?, notified_at=? WHERE id=?", (status, now_iso(), aid))

    # --------------------------------------------------------------- memories
    def add_memory(self, kind: str, content: str, *, details: str | None = None, who: str | None = None,
                   due_at: str | None = None, conversation_id: int | None = None,
                   confidence: float | None = None, theme: str | None = None, pinned: bool = False) -> int:
        if kind not in MEMORY_KINDS:
            kind = "note"
        ts = now_iso()
        return self.x("""INSERT INTO memories(kind, content, details, who, due_at, conversation_id, confidence,
                         theme, pinned, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                      (kind, content.strip(), details, who, due_at, conversation_id, confidence, theme,
                       int(pinned), ts, ts))

    def get_memory(self, mid: int) -> dict | None:
        rows = self.q("SELECT * FROM memories WHERE id=?", (mid,))
        return rows[0] if rows else None

    def update_memory(self, mid: int, **fields) -> bool:
        allowed = {"kind", "content", "details", "who", "due_at", "status", "pinned", "theme", "reminded_at"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return False
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            return c.execute(f"UPDATE memories SET {cols} WHERE id=?", (*fields.values(), mid)).rowcount > 0

    def delete_memory(self, mid: int) -> bool:
        with self.conn() as c:
            ok = c.execute("DELETE FROM memories WHERE id=?", (mid,)).rowcount > 0
        if ok:
            self.vacuum()
        return ok

    def list_memories(self, kind: str | None = None, status: str | None = "open", limit: int = 100) -> list[dict]:
        sql, params = "SELECT * FROM memories WHERE 1=1", []
        if kind:
            kinds = kind.split(",")
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            params += kinds
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY pinned DESC, COALESCE(due_at, '9999') ASC, id DESC LIMIT ?"
        params.append(limit)
        return self.q(sql, params)

    def due_reminders(self, within_hours: float = 24) -> list[dict]:
        horizon = (datetime.now(timezone.utc) + timedelta(hours=within_hours)).isoformat()
        return self.q("""SELECT * FROM memories WHERE status='open' AND due_at IS NOT NULL AND due_at <= ?
                         AND reminded_at IS NULL ORDER BY due_at""", (horizon,))

    def theme_counts(self, days: int = 30) -> list[dict]:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return self.q("""SELECT theme, COUNT(*) AS n FROM memories WHERE kind='lesson' AND theme IS NOT NULL
                         AND theme != '' AND created_at >= ? GROUP BY theme ORDER BY n DESC""", (since,))

    # ----------------------------------------------------------------- search
    def search(self, query: str, limit: int = 10, scan_transcripts: bool = True) -> dict:
        fq = _fts_query(query)
        mems, convs = [], []
        if fq:
            mems = self.q("""SELECT m.* FROM memories_fts f JOIN memories m ON m.id=f.rowid
                             WHERE memories_fts MATCH ? ORDER BY bm25(memories_fts) LIMIT ?""", (fq, limit))
            convs = self.q("""SELECT c.id, c.title, c.summary, c.source, c.started_at, c.created_at
                              FROM conversations_fts f JOIN conversations c ON c.id=f.rowid
                              WHERE conversations_fts MATCH ? ORDER BY bm25(conversations_fts) LIMIT ?""",
                           (fq, limit))
        snippets = []
        if scan_transcripts:
            words = [w.lower() for w in query.split() if len(w) > 2]
            seen = {c["id"] for c in convs}
            for r in self.q("SELECT id, title, source, started_at, created_at, transcript FROM conversations "
                            "WHERE transcript IS NOT NULL ORDER BY id DESC LIMIT 500"):
                text = self.cipher.decrypt(r["transcript"]) or ""
                low = text.lower()
                hits = [w for w in words if w in low]
                if words and hits:
                    i = low.find(hits[0])
                    snippets.append({"conversation_id": r["id"], "title": r["title"], "source": r["source"],
                                     "when": r["started_at"] or r["created_at"], "score": len(hits),
                                     "snippet": text[max(0, i - 160): i + 240]})
                    if r["id"] not in seen and len(convs) < limit:
                        convs.append({k: r[k] for k in ("id", "title", "source", "started_at", "created_at")})
            snippets.sort(key=lambda s: -s["score"])
        return {"memories": mems, "conversations": convs, "snippets": snippets[:limit]}

    # ---------------------------------------------------------------- messages
    def add_message(self, direction: str, text: str, channel: str = "telegram", ref_analysis_id: int | None = None) -> int:
        return self.x("INSERT INTO messages(direction, channel, text, created_at, ref_analysis_id) VALUES (?,?,?,?,?)",
                      (direction, channel, self.cipher.encrypt(text), now_iso(), ref_analysis_id))

    def recent_messages(self, limit: int = 12) -> list[dict]:
        rows = self.q("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["text"] = self.cipher.decrypt(r["text"])
        return list(reversed(rows))

    def add_feedback(self, analysis_id: int | None, rating: str) -> None:
        self.x("INSERT INTO feedback(analysis_id, rating, created_at) VALUES (?,?,?)", (analysis_id, rating, now_iso()))

    def feedback_counts(self, last_n: int = 20) -> dict[str, int]:
        rows = self.q("SELECT rating, COUNT(*) n FROM (SELECT rating FROM feedback ORDER BY id DESC LIMIT ?) GROUP BY rating",
                      (last_n,))
        return {r["rating"]: r["n"] for r in rows}

    # ------------------------------------------------------------------ outbox
    def queue_outbox(self, kind: str, text: str, importance: int, ref_id: int | None = None) -> int:
        return self.x("INSERT INTO outbox(created_at, kind, text, importance, ref_id) VALUES (?,?,?,?,?)",
                      (now_iso(), kind, self.cipher.encrypt(text), importance, ref_id))

    def pending_outbox(self) -> list[dict]:
        rows = self.q("SELECT * FROM outbox WHERE status='pending' ORDER BY id")
        for r in rows:
            r["text"] = self.cipher.decrypt(r["text"])
        return rows

    def mark_outbox(self, oid: int, status: str) -> None:
        self.x("UPDATE outbox SET status=? WHERE id=?", (status, oid))

    # ---------------------------------------------------------------- live
    def add_live_alert(self, conv_key: str, bee_id: str | None, kind: str, text: str, sent: bool) -> int:
        return self.x("INSERT INTO live_alerts(created_at, conv_key, bee_id, kind, text, sent) VALUES (?,?,?,?,?,?)",
                      (now_iso(), conv_key, bee_id, kind, self.cipher.encrypt(text), int(sent)))

    def link_live_alerts(self, conv_key: str, bee_id: str) -> None:
        self.x("UPDATE live_alerts SET bee_id=? WHERE conv_key=? AND bee_id IS NULL", (bee_id, conv_key))

    def live_alerts(self, *, conv_key: str | None = None, bee_id: str | None = None,
                    start: str | None = None, end: str | None = None) -> list[dict]:
        """Alerts for one conversation: by stream uuid, by Bee id, or (fallback) by time window."""
        if conv_key:
            rows = self.q("SELECT * FROM live_alerts WHERE conv_key=? ORDER BY id", (conv_key,))
        elif bee_id:
            rows = self.q("SELECT * FROM live_alerts WHERE bee_id=? ORDER BY id", (bee_id,))
            if not rows and start and end:
                rows = self.q("SELECT * FROM live_alerts WHERE bee_id IS NULL AND created_at BETWEEN ? AND ? "
                              "ORDER BY id", (start, end))
        else:
            return []
        for r in rows:
            r["text"] = self.cipher.decrypt(r["text"])
        return rows

    def live_sent_count_since(self, since_iso: str) -> int:
        return self.q("SELECT COUNT(*) n FROM live_alerts WHERE sent=1 AND created_at >= ?", (since_iso,))[0]["n"]

    def sent_count_since(self, since_iso: str) -> int:
        return self.q("SELECT COUNT(*) n FROM messages WHERE direction='out' AND channel='telegram' "
                      "AND created_at >= ? AND ref_analysis_id IS NOT NULL", (since_iso,))[0]["n"]

    # ------------------------------------------------------------------ privacy
    def wipe_all(self) -> None:
        with self.conn() as c:
            for t in ("analyses", "memories", "messages", "feedback", "outbox", "conversations", "events",
                      "live_alerts"):
                c.execute(f"DELETE FROM {t}")
        self.vacuum()

    def stats(self) -> dict:
        one = lambda sql: self.q(sql)[0]["n"]  # noqa: E731
        return {
            "conversations": one("SELECT COUNT(*) n FROM conversations"),
            "pending": one("SELECT COUNT(*) n FROM conversations WHERE status IN ('new','processing')"),
            "errors": one("SELECT COUNT(*) n FROM conversations WHERE status='error'"),
            "memories": one("SELECT COUNT(*) n FROM memories WHERE status='open'"),
            "open_tasks": one("SELECT COUNT(*) n FROM memories WHERE status='open' AND kind IN ('task','commitment','instruction','appointment')"),
        }
