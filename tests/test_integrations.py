import io
import json
import zipfile
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from nexus.integrations.bee import BeeClient, BeeSync, format_transcript
from nexus.integrations.files import parse_subtitles, read_transcript_file
from nexus.telegram import TelegramBot, split_text
from nexus.web.app import create_app

from conftest import FakeTelegramAPI


# ------------------------------------------------------------------ telegram
def _msg(chat, text, uid=1):
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": chat}, "text": text}}


def test_telegram_pairing_and_authorization(engine):
    store = engine.store
    store.set_setting("telegram_chat_id", "")
    api = FakeTelegramAPI()
    bot = TelegramBot(store, api, engine.assistant)
    code = bot.pair_code
    assert len(code) == 6
    bot.handle_update(_msg(999, "/start 000000" if code != "000000" else "/start 111111"))
    assert not bot.chat_id and api.sent == []             # wrong code ignored
    bot.handle_update(_msg(555, f"/start {code}"))
    assert bot.chat_id == "555" and "Paired" in api.sent[0]["text"]
    bot.handle_update(_msg(999, "/tasks"))                 # stranger ignored
    assert len(api.sent) == 1


def test_telegram_commands(engine):
    bot = engine.bot
    api = bot.api
    engine.ingest_text("manual", "Dana: send the report", "x")
    engine.process_one()
    n0 = len(api.sent)
    bot.handle_update(_msg(42, "/instructions"))
    assert "Q3 vendor report" in api.sent[-1]["text"]
    mid = engine.store.list_memories(kind="instruction")[0]["id"]
    bot.handle_update(_msg(42, f"/done {mid}"))
    assert engine.store.get_memory(mid)["status"] == "done"
    bot.handle_update(_msg(42, "/remember goal: ask more clarifying questions"))
    assert engine.store.list_memories(kind="goal")[0]["content"] == "ask more clarifying questions"
    bot.handle_update(_msg(42, "/pref be blunt, skip the praise"))
    assert engine.store.list_memories(kind="preference")
    bot.handle_update(_msg(42, f"/forget {mid}"))
    assert engine.store.get_memory(mid) is None
    bot.handle_update(_msg(42, "what did Dana ask me?"))
    assert "Dana" in api.sent[-1]["text"]
    bot.handle_update(_msg(42, "/quiet"))
    assert engine.store.get_setting("notifications_enabled") == "0"
    bot.handle_update(_msg(42, "/today"))
    bot.handle_update(_msg(42, "/status"))
    assert "Nexus is running" in api.sent[-1]["text"]
    assert len(api.sent) > n0 + 8
    # preference reaches the system prompt
    engine.ingest_text("manual", "b", "y")
    engine.process_one()
    assert "be blunt" in engine.llm.calls[-1]["messages"][0]["content"]


def test_telegram_feedback_buttons_learn(engine):
    bot = engine.bot
    cq = lambda d, i: {"update_id": i, "callback_query": {"id": str(i), "data": d, "message": {"chat": {"id": 42}}}}  # noqa
    bot.handle_update(cq("fb:1:shorter", 1))
    assert engine.store.get_setting("verbosity") == "short"
    for i in range(3):
        bot.handle_update(cq("fb:1:down", 10 + i))
    assert engine.store.get_setting("min_importance") == "4"


def test_telegram_voice_upload_is_ingested(engine):
    bot = engine.bot
    bot.handle_update({"update_id": 5, "message": {"message_id": 5, "chat": {"id": 42},
                                                   "document": {"file_id": "F", "file_name": "notes.txt", "file_size": 50}}})
    assert "queued as conversation" in bot.api.sent[-1]["text"]
    assert engine.store.list_conversations()[0]["source"] == "telegram"


def test_split_text():
    parts = split_text("line\n" * 2000, 4000)
    assert all(len(p) <= 4000 for p in parts) and len(parts) == 3


# ----------------------------------------------------------------------- bee
BEE_LIST = {"conversations": [
    {"id": 3, "start_time": 1765300000000, "end_time": None, "created_at": 1765300000000, "summary": None, "state": "CAPTURING"},
    {"id": 2, "start_time": 1765200000000, "end_time": 1765200600000, "created_at": 1765200000000, "summary": "Talked to Dana about report", "state": "COMPLETED"},
    {"id": 1, "start_time": 1765100000000, "end_time": 1765100600000, "created_at": 1765100000000, "summary": "Lunch", "state": "COMPLETED"},
], "next_cursor": None}


def bee_handler(request: httpx.Request):
    p = request.url.path
    if p == "/v1/me":
        return httpx.Response(200, json={"id": 7, "first_name": "Test", "timezone": "America/New_York"})
    if p == "/v1/conversations":
        return httpx.Response(200, json=BEE_LIST)
    if p.startswith("/v1/conversations/"):
        cid = int(p.rsplit("/", 1)[1])
        return httpx.Response(200, json={"id": cid, "summary": f"Summary {cid}", "short_summary": f"Short {cid}",
                                         "state": "COMPLETED", "transcriptions": [{"id": 1, "realtime": False, "utterances": [
            {"id": 2, "speaker": "B", "text": "Sure, by Thursday.", "spoken_at": 2000},
            {"id": 1, "speaker": "A", "text": "Send the report.", "spoken_at": 1000},
            {"id": 3, "speaker": "B", "text": "Anything else?", "spoken_at": 3000}]}]})
    if p == "/v1/todos":
        return httpx.Response(200, json={"todos": [{"id": 9, "text": "Buy milk", "alarm_at": 1765400000000, "completed": False},
                                                   {"id": 10, "text": "Done thing", "alarm_at": None, "completed": True}]})
    return httpx.Response(404)


def test_bee_format_transcript_orders_and_merges():
    d = {"transcriptions": [{"utterances": [{"speaker": "B", "text": "two", "spoken_at": 2},
                                            {"speaker": "A", "text": "one", "spoken_at": 1},
                                            {"speaker": "B", "text": "three", "spoken_at": 3}]}]}
    assert format_transcript(d) == "A: one\nB: two three"


def test_bee_sync_imports_finished_only_and_dedupes(engine):
    sync = BeeSync(engine.store, BeeClient("http://bee.test", transport=httpx.MockTransport(bee_handler)))
    assert sync.test_connection()["ok"]
    ids = sync.sync()
    assert len(ids) == 2                       # CAPTURING one skipped
    c = engine.store.get_conversation(ids[0])
    assert c["source"] == "bee" and c["transcript"].startswith("A: Send the report.")
    assert c["source_summary"] == "Summary 2" and c["started_at"].startswith("2025-12-08")
    assert sync.sync() == []                   # dedupe
    assert sync.sync_todos() == 1 and sync.sync_todos() == 0
    engine.process_one()
    assert "DEVICE SUMMARY" in engine.llm.calls[-1]["messages"][1]["content"]


def test_bee_connection_error_reported(engine):
    def down(req):
        raise httpx.ConnectError("refused")
    sync = BeeSync(engine.store, BeeClient("http://127.0.0.1:1", transport=httpx.MockTransport(down)))
    r = sync.test_connection()
    assert not r["ok"] and "bee proxy" in r["error"]


def test_bee_sse_parsing():
    import threading
    body = b"event: connected\ndata: {}\n\nevent: new-conversation\ndata: {\"id\": 5}\n\n"
    client = BeeClient("http://bee.test", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})))
    events = list(client.stream_events(threading.Event()))
    assert events == [("connected", "{}"), ("new-conversation", '{"id": 5}')]


# --------------------------------------------------------------- file import
def test_parse_srt_and_vtt():
    srt = "1\n00:00:01,000 --> 00:00:03,000\nSpeaker 1: Hello\n\n2\n00:00:04,000 --> 00:00:05,000\nSpeaker 2: Hi\n"
    assert parse_subtitles(srt) == "[00:00:01] Speaker 1: Hello\n[00:00:04] Speaker 2: Hi"
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHey\n"
    assert parse_subtitles(vtt) == "[00:00:01] Hey"


def make_docx(path: Path, paras):
    xml = ('<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras) + "</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


def test_docx_and_json(tmp_path):
    d = tmp_path / "a.docx"
    make_docx(d, ["Speaker 1 00:00", "Hello there"])
    assert read_transcript_file(d) == "Speaker 1 00:00\nHello there"
    j = tmp_path / "a.json"
    j.write_text(json.dumps({"segments": [{"speaker": "A", "text": "hi"}, {"speaker": "B", "text": "yo"}]}))
    assert read_transcript_file(j) == "A: hi\nB: yo"


def test_inbox_watcher_waits_for_stable_files_and_pairs_audio(engine):
    plaud = engine.cfg.inbox_dir / "plaud"
    (plaud / "Meeting 1.txt").write_text("Dana: please send the report")
    (plaud / "Meeting 1.mp3").write_bytes(b"ID3fakeaudio")
    (plaud / "Voice memo.wav").write_bytes(b"RIFFfake")
    assert engine.inbox.scan_once() == []          # first scan: size not yet stable
    ids = engine.inbox.scan_once()
    assert len(ids) == 2
    assert len(engine.transcriber.files) == 1      # only the wav was transcribed; mp3 had a transcript
    srcs = {c["source"] for c in engine.store.list_conversations()}
    assert srcs == {"plaud"}
    assert not list(plaud.iterdir())
    archived = list((engine.cfg.archive_dir / "plaud").rglob("*"))
    assert len([p for p in archived if p.is_file()]) == 3
    assert engine.inbox.scan_once() == []


def test_inbox_failed_file_goes_to_failed(engine):
    bad = engine.cfg.inbox_dir / "plaud" / "broken.docx"
    bad.write_bytes(b"not a zip")
    engine.inbox.scan_once()
    engine.inbox.scan_once()
    assert engine.inbox.errors and (engine.cfg.archive_dir / "failed").exists()


# ----------------------------------------------------------------------- web
def test_dashboard_api(engine):
    app = create_app(engine, start_engine=False)
    c = TestClient(app)
    H = {"X-Nexus": "1"}
    assert c.get("/").status_code == 200
    assert "Nexus" in c.get("/").text
    st = c.get("/api/status").json()
    assert "stats" in st and any(d["device"] == "plaud" for d in st["devices"])
    # CSRF guard
    assert c.post("/api/import/text", json={"text": "x"}).status_code == 403
    r = c.post("/api/import/text", json={"text": "Dana: do X", "title": "t"}, headers=H)
    cid = r.json()["id"]
    engine.process_one()
    d = c.get(f"/api/conversations/{cid}").json()
    assert d["analysis"]["result"]["title"] and d["transcript"] == "Dana: do X"
    assert c.get("/api/search", params={"q": "Priya"}).json()["memories"]
    mid = c.post("/api/memories", json={"kind": "goal", "content": "be concise"}, headers=H).json()["id"]
    assert c.patch(f"/api/memories/{mid}", json={"kind": "goal", "content": "be very concise"}, headers=H).status_code == 200
    assert engine.store.get_memory(mid)["content"] == "be very concise"
    assert c.delete(f"/api/memories/{mid}", headers=H).status_code == 200
    assert c.post("/api/chat", json={"message": "hi"}, headers=H).json()["reply"]
    c.post("/api/settings", json={"quiet_start": "21:00", "evil_key": "x"}, headers=H)
    assert engine.store.get_setting("quiet_start") == "21:00" and engine.store.get_setting("evil_key") is None
    f = {"file": ("plaud note.txt", io.BytesIO(b"Speaker 1: call me tomorrow"), "text/plain")}
    assert c.post("/api/import/file", files=f, data={"source": "plaud"}, headers=H).json()["id"]
    assert c.post("/api/test/telegram", headers=H).json()["ok"]
    export = c.get("/api/privacy/export").json()
    assert len(export["conversations"]) == 2
    assert c.post(f"/api/conversations/{cid}/consent", data={"consent": "denied"}, headers=H).json()["deleted"]
    assert c.post("/api/privacy/wipe", data={"confirm": "nope"}, headers=H).status_code == 400
    assert c.post("/api/privacy/wipe", data={"confirm": "DELETE EVERYTHING"}, headers=H).status_code == 200
    assert engine.store.stats()["conversations"] == 0


def test_dashboard_rejects_foreign_host(engine):
    c = TestClient(create_app(engine, start_engine=False), base_url="http://evil.example")
    assert c.get("/api/status").status_code == 403


def test_dashboard_token(engine):
    engine.cfg.dashboard_token = "s3cret"
    c = TestClient(create_app(engine, start_engine=False))
    assert c.get("/api/status").status_code == 401
    assert c.get("/api/status", headers={"x-nexus-token": "s3cret"}).status_code == 200
