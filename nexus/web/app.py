"""Local dashboard + JSON API (FastAPI). Binds to 127.0.0.1 by default."""
from __future__ import annotations

import secrets
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..config import DEFAULT_SETTINGS
from ..db import MEMORY_KINDS
from ..engine import Engine
from ..llm import LLMError

STATIC = Path(__file__).parent / "static"


class MemoryIn(BaseModel):
    kind: str = "note"
    content: str
    details: str | None = None
    who: str | None = None
    due_at: str | None = None
    status: str | None = None
    pinned: bool | None = None


class TextImport(BaseModel):
    text: str
    title: str | None = None
    source: str = "manual"
    consent: str = "unknown"


class ChatIn(BaseModel):
    message: str


def create_app(engine: Engine, start_engine: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        if start_engine:
            engine.start()
        yield
        if start_engine:
            engine.stop()

    app = FastAPI(title="Nexus AI", lifespan=lifespan, docs_url=None, redoc_url=None)
    store = engine.store
    token = engine.cfg.dashboard_token

    def auth(request: Request):
        # Optional token (set NEXUS_DASHBOARD_TOKEN if you ever bind to a non-localhost address)
        if token:
            supplied = request.headers.get("x-nexus-token") or request.query_params.get("token") or \
                request.cookies.get("nexus_token")
            if not supplied or not secrets.compare_digest(supplied, token):
                raise HTTPException(401, "token required")

    local_hosts = {"127.0.0.1", "localhost", "[::1]"}

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # DNS-rebinding guard: without a token only localhost Host headers are accepted.
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if not token and host not in local_hosts and host != "testserver":
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        # CSRF guard: state-changing requests must carry a custom header (forces a CORS preflight,
        # which this server never approves), so other websites can't trigger actions.
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-nexus") != "1":
            return JSONResponse({"detail": "missing X-Nexus header"}, status_code=403)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'"
        return resp

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    api = Depends(auth)

    # ------------------------------------------------------------- overview
    @app.get("/api/status", dependencies=[api])
    def status():
        return {"stats": store.stats(), "devices": store.devices(), "events": store.events(25),
                "telegram_pair_code": None if store.get_setting("telegram_chat_id") else store.get_setting("telegram_pair_code"),
                "paused": store.get_setting("processing_paused") == "1",
                "model": getattr(engine.llm, "model", None)}

    # -------------------------------------------------------- conversations
    @app.get("/api/conversations", dependencies=[api])
    def conversations(limit: int = 50):
        return store.list_conversations(limit=limit)

    @app.get("/api/conversations/{cid}", dependencies=[api])
    def conversation(cid: int):
        c = store.get_conversation(cid)
        if not c:
            raise HTTPException(404)
        c["analysis"] = store.latest_analysis(cid)
        c["memories"] = store.q("SELECT * FROM memories WHERE conversation_id=? ORDER BY id", (cid,))
        return c

    @app.delete("/api/conversations/{cid}", dependencies=[api])
    def delete_conversation(cid: int, keep_memories: bool = False):
        store.delete_conversation(cid, purge_memories=not keep_memories)
        store.log("privacy", f"Conversation #{cid} permanently deleted")
        return {"ok": True}

    @app.post("/api/conversations/{cid}/consent", dependencies=[api])
    def set_consent(cid: int, consent: str = Form(...)):
        if consent not in ("unknown", "confirmed", "denied"):
            raise HTTPException(400)
        if consent == "denied":
            # No consent -> drop the recording content entirely
            store.delete_conversation(cid, purge_memories=True)
            store.log("privacy", f"Conversation #{cid} deleted (no consent)")
            return {"ok": True, "deleted": True}
        store.update_conversation(cid, consent=consent)
        return {"ok": True}

    @app.post("/api/conversations/{cid}/reanalyze", dependencies=[api])
    def reanalyze(cid: int):
        engine.retry(cid)
        return {"ok": True}

    @app.post("/api/import/text", dependencies=[api])
    def import_text(body: TextImport):
        try:
            cid = engine.ingest_text(body.source, body.text, body.title, consent=body.consent)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"id": cid}

    @app.post("/api/import/file", dependencies=[api])
    def import_file(file: UploadFile = File(...), source: str = Form("upload")):
        name = Path(file.filename or "upload.txt").name
        updir = engine.cfg.home / "uploads"
        updir.mkdir(parents=True, exist_ok=True)
        dest = updir / f"{secrets.token_hex(4)}-{name}"
        with open(dest, "wb") as fh:
            shutil.copyfileobj(file.file, fh)
        try:
            cid = engine.ingest_path(dest, source if source in ("plaud", "bee", "upload", "other") else "upload")
        except Exception as exc:
            raise HTTPException(400, f"Import failed: {exc}")
        return {"id": cid}

    # ------------------------------------------------------------- feedback
    @app.get("/api/analyses", dependencies=[api])
    def analyses(limit: int = 30):
        return store.recent_analyses(limit=limit)

    @app.get("/api/summary/today", dependencies=[api])
    def today():
        return {"text": engine.assistant.daily_summary()}

    # ------------------------------------------------------------- memories
    @app.get("/api/memories", dependencies=[api])
    def memories(kind: str | None = None, status: str | None = "open", limit: int = 200):
        return store.list_memories(kind=kind or None, status=status or None, limit=limit)

    @app.post("/api/memories", dependencies=[api])
    def add_memory(m: MemoryIn):
        if m.kind not in MEMORY_KINDS:
            raise HTTPException(400, "unknown kind")
        return {"id": store.add_memory(m.kind, m.content, details=m.details, who=m.who, due_at=m.due_at,
                                       pinned=bool(m.pinned))}

    @app.patch("/api/memories/{mid}", dependencies=[api])
    def edit_memory(mid: int, m: MemoryIn):
        fields = {k: v for k, v in m.model_dump().items() if v is not None}
        if "pinned" in fields:
            fields["pinned"] = int(fields["pinned"])
        if not store.update_memory(mid, **fields):
            raise HTTPException(404)
        return {"ok": True}

    @app.delete("/api/memories/{mid}", dependencies=[api])
    def delete_memory(mid: int):
        if not store.delete_memory(mid):
            raise HTTPException(404)
        return {"ok": True}

    @app.get("/api/search", dependencies=[api])
    def search(q: str):
        return store.search(q, limit=20)

    @app.post("/api/chat", dependencies=[api])
    def chat(body: ChatIn):
        try:
            store.add_message("in", body.message, channel="dashboard")
            reply = engine.assistant.reply(body.message)
            store.add_message("out", reply, channel="dashboard")
            return {"reply": reply}
        except LLMError as exc:
            raise HTTPException(503, str(exc))

    # ------------------------------------------------------------- settings
    @app.get("/api/settings", dependencies=[api])
    def get_settings():
        s = store.get_settings()
        return {k: s.get(k) for k in DEFAULT_SETTINGS} | {"bee_sync_todos": s.get("bee_sync_todos", "0")}

    @app.post("/api/settings", dependencies=[api])
    def set_settings(values: dict[str, str]):
        allowed = set(DEFAULT_SETTINGS) | {"bee_sync_todos"}
        for k, v in values.items():
            if k in allowed:
                store.set_setting(k, v)
        return {"ok": True}

    @app.post("/api/test/telegram", dependencies=[api])
    def test_telegram():
        if not engine.bot:
            raise HTTPException(400, "Telegram not configured (TELEGRAM_BOT_TOKEN)")
        if not engine.bot.chat_id:
            raise HTTPException(400, f"Not paired yet: send /start {engine.bot.pair_code} to your bot")
        ok = engine.bot.send("Test from Nexus 👋 If you can read this on your iPhone, notifications work.")
        return {"ok": ok}

    @app.post("/api/test/bee", dependencies=[api])
    def test_bee():
        if not engine.bee:
            raise HTTPException(400, "Bee not enabled (BEE_ENABLED=1)")
        res = engine.bee.test_connection()
        if res["ok"]:
            res["imported"] = len(engine.bee.sync())
        return res

    @app.post("/api/test/ollama", dependencies=[api])
    def test_ollama():
        return engine.check_ollama()

    @app.post("/api/pause", dependencies=[api])
    def pause(paused: bool = Form(...)):
        store.set_setting("processing_paused", "1" if paused else "0")
        return {"ok": True}

    # -------------------------------------------------------------- privacy
    @app.post("/api/privacy/wipe", dependencies=[api])
    def wipe(confirm: str = Form(...)):
        if confirm != "DELETE EVERYTHING":
            raise HTTPException(400, "Type DELETE EVERYTHING to confirm")
        store.wipe_all()
        for d in (engine.cfg.archive_dir, engine.cfg.home / "uploads"):
            shutil.rmtree(d, ignore_errors=True)
        engine.cfg.ensure_dirs()
        return {"ok": True}

    @app.get("/api/privacy/export", dependencies=[api])
    def export():
        convs = [store.get_conversation(c["id"]) for c in store.list_conversations(limit=100000)]
        return {"conversations": convs, "memories": store.list_memories(status=None, limit=100000),
                "analyses": [store.get_analysis(a["id"]) for a in store.recent_analyses(limit=100000)]}

    return app
