"""Bee export → Plaud import files, reports, analysis and CLI. All SIMULATED inputs."""

import json
import wave
from pathlib import Path

import pytest

from beeplaud import analysis, bee_export, cli, plaud_feed, report


def conv_payload(cid=1, state="COMPLETED", start=1765540800000):
    # Shape copied from bee-cli's ConversationDetail type (sources/resources/conversations).
    return {"conversation": {
        "id": cid, "start_time": start, "end_time": start + 60000, "device_type": "bee",
        "summary": "Talked about the launch.", "short_summary": "Launch", "state": state,
        "created_at": start, "updated_at": start,
        "transcriptions": [{"id": 9, "realtime": False, "utterances": [
            {"id": 2, "realtime": False, "start": None, "end": None, "spoken_at": start + 2000,
             "text": "Sounds good.", "speaker": "Speaker 2", "created_at": start},
            {"id": 1, "realtime": False, "start": None, "end": None, "spoken_at": start + 1000,
             "text": "Ship it Friday?", "speaker": "Speaker 1", "created_at": start},
            {"id": 3, "realtime": False, "start": None, "end": None, "spoken_at": start + 3000,
             "text": "  ", "speaker": "Speaker 1", "created_at": start},
        ]}],
        "suggested_links": [], "primary_location": None}}


class FakeBee:
    def __init__(self, n=25):
        self.calls = []
        self.n = n

    def __call__(self, args):
        self.calls.append(args)
        if args[:2] == ["conversations", "list"]:
            limit = int(args[args.index("--limit") + 1])
            start = int(args[args.index("--cursor") + 1]) if "--cursor" in args else 0
            ids = list(range(start, min(start + limit, self.n)))
            nxt = str(start + limit) if start + limit < self.n else None
            return json.dumps({"conversations": [{"id": i} for i in ids], "next_cursor": nxt})
        if args[:2] == ["conversations", "get"]:
            return json.dumps(conv_payload(int(args[2])))
        raise AssertionError(args)


def test_parse_orders_and_drops_empty():
    c = bee_export.parse_conversation(conv_payload())
    assert [u.text for u in c.utterances] == ["Ship it Friday?", "Sounds good."]
    assert c.finished and c.started.year == 2025


def test_seconds_timestamps_tolerated():
    c = bee_export.parse_conversation(conv_payload(start=1765540800))
    assert c.start_ms == 1765540800000


def test_list_paginates_and_caps_page_at_20():
    fake = FakeBee(25)
    ids = bee_export.BeeClient(fake).list_ids(25)
    assert ids == list(range(25))
    assert all(int(c[c.index("--limit") + 1]) <= 20 for c in fake.calls)


def test_non_json_output_is_an_error():
    with pytest.raises(bee_export.BeeCliError):
        bee_export.BeeClient(lambda a: "Please run bee login").list_ids(1)


def test_feed_text_and_dedup(tmp_path):
    convs = [bee_export.parse_conversation(conv_payload(1)),
             bee_export.parse_conversation(conv_payload(2, state="ANALYZING"))]
    state = plaud_feed.FeedState(tmp_path / "state.json")
    res = plaud_feed.feed(convs, tmp_path, state=state)
    assert res[0]["status"] == "exported" and "processing" in res[1]["status"]
    txt = Path(res[0]["files"][0]).read_text(encoding="utf-8")
    assert txt.index("Speaker 1:") < txt.index("Speaker 2:")
    again = plaud_feed.feed(convs[:1], tmp_path, state=plaud_feed.FeedState(tmp_path / "state.json"))
    assert again[0]["status"].startswith("skipped")


class FakeVoice:
    """Writes a short real WAV per call, like SAPI would. SIMULATED speech."""

    def __init__(self, rate=16000):
        self.used, self.rate = [], rate

    def say_to_file(self, text, voice_index, path):
        self.used.append((voice_index, text))
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.rate)
            w.writeframes(b"\x01\x00" * 1600)


def test_tts_one_voice_per_speaker(tmp_path):
    voice = FakeVoice()
    c = bee_export.parse_conversation(conv_payload())
    res = plaud_feed.feed([c], tmp_path, tts=True, speaker_factory=lambda: voice)
    wav = Path(res[0]["files"][-1])
    assert wav.name.endswith("_SYNTHESIZED.wav")
    assert [v for v, _ in voice.used] == [0, 1]
    with wave.open(str(wav)) as w:
        assert w.getnframes() == 2 * 1600 + 2 * int(16000 * 0.4)


def test_tts_format_mismatch_reported_not_crashing(tmp_path):
    class Mixed(FakeVoice):
        def say_to_file(self, text, i, path):
            self.rate = 16000 if i == 0 else 22050
            super().say_to_file(text, i, path)
    res = plaud_feed.feed([bee_export.parse_conversation(conv_payload())], tmp_path, tts=True,
                          speaker_factory=Mixed)
    assert "speech failed" in res[0]["status"] and len(res[0]["files"]) == 2


def test_analysis_verdict_and_evidence():
    v = analysis.verdict()
    assert v["direct_plaud_pairing_feasible"] is False and v["advertising_change_sufficient"] is False
    assert {"serial", "crypto", "binding"} <= set(v["gates_not_fixable_by_advertising"])
    assert all(r.evidence and r.level in {"documented", "inferred"} for r in analysis.REQUIREMENTS)
    md = analysis.to_markdown({"simulated": True, "devices": []})
    assert "SIMULATED" in md


def test_redact_masks_identifiers():
    data = {"devices": [{"advert": {"address": "AA:BB:CC:DD:EE:FF", "manufacturer_data": {48879: "00" * 11}},
                         "classification": {"bee_device_id": "0011AABBCCDDEEFF"}}],
            "services": [{"characteristics": [{"uuid": "00002a25-0000-1000-8000-00805f9b34fb",
                                               "value_hex": "3132", "value_text": "12"}]}],
            "note": "seen AA:BB:CC:DD:EE:FF"}
    r = report.redact(data)
    s = json.dumps(r)
    assert "DD:EE:FF" not in s and "CCDDEEFF" not in s and "3132" not in s
    assert r["devices"][0]["advert"]["manufacturer_data"][48879] == "<11 bytes>"


def test_cli_scan_mock_writes_simulated_files(tmp_path, capsys):
    assert cli.main(["scan", "--mock", "--out", str(tmp_path)]) == 0
    files = sorted(p.name for p in tmp_path.iterdir())
    assert len(files) == 2 and all("SIMULATED" in f for f in files)
    data = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert data["simulated"] is True and data["meta"]["backend"] == "mock"


def test_cli_inspect_real_requires_confirmation(tmp_path, capsys):
    assert cli.main(["inspect", "AA:BB:CC:DD:EE:FF", "--out", str(tmp_path)]) == 2
    assert "--yes-connect" in capsys.readouterr().out
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


def test_cli_analyze_with_report(tmp_path):
    cli.main(["scan", "--mock", "--out", str(tmp_path)])
    rep = next(tmp_path.glob("scan-*.json"))
    assert cli.main(["analyze", str(rep), "--out", str(tmp_path)]) == 0
    md = (tmp_path / "compatibility.md").read_text(encoding="utf-8")
    assert "SIMULATED (mock backend)" in md and "Bee candidates found: 2" in md


def test_cli_feed_from_json(tmp_path):
    src = tmp_path / "bee"; src.mkdir()
    (src / "1.json").write_text(json.dumps(conv_payload(7)))
    out = tmp_path / "out"
    assert cli.main(["feed", "--from-json", str(src), "--out", str(out)]) == 0
    assert any(p.name.endswith("_bee-7.txt") for p in out.iterdir())
