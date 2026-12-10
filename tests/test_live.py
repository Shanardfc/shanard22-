"""Live mode: Bee new-utterance events -> grounded heads-ups -> full analysis knows what was sent."""
import json

from nexus.integrations.bee import format_transcript, format_utterances
from nexus.live import LiveCoach, quote_found

from conftest import FakeLLM, FakeTelegramAPI

UTTS = [
    ("Bryston", "Hey, what did you need from me?"),
    ("Unknown", "I need the inventory report on my desk by Friday at 5, no excuses this time."),
    ("Bryston", "Bro that's not my job, why are you always on me about this stuff."),
    ("Unknown", "Because you said last week you'd handle it. Also call the supplier about the late pallets."),
    ("Bryston", "Fine, I'll get it done by Thursday then."),
]


class LiveLLM:
    """Answers live checks with whatever alerts the test sets."""
    model = "fake-live"

    def __init__(self, alerts):
        self.alerts = alerts
        self.calls = []

    def chat(self, messages, *, json_mode=False, temperature=0.4, **kw):
        self.calls.append(messages)
        return json.dumps({"alerts": self.alerts})


def _feed(coach, utts=UTTS, key="uuid-1"):
    for spk, text in utts:
        coach.on_event("new-utterance", {"utterance": {"speaker": spk, "text": text}, "conversation_uuid": key})


def _coach(engine, alerts):
    engine.store.set_setting("live_mode", "1")
    engine.store.set_setting("user_name", "Bryston")
    sent = []
    coach = LiveCoach(engine.store, LiveLLM(alerts), lambda t: sent.append(t) or True)
    coach.MIN_GAP = 0
    return coach, sent


GOOD = [
    {"kind": "deadline", "quote": "inventory report on my desk by Friday at 5",
     "note": "Inventory report is due Friday 5pm", "say": ""},
    {"kind": "tone", "quote": "why are you always on me about this stuff",
     "note": "That came off defensive", "say": "Got it, I'll handle it."},
    {"kind": "commitment", "quote": "I'll get it done by Thursday",
     "note": "You just promised Thursday, a day early", "say": ""},
]


def test_live_transcript_is_formatted_exactly_like_the_final_import(engine):
    coach, _ = _coach(engine, [])
    _feed(coach)
    live = coach.convs["uuid-1"].transcript()
    final = format_transcript({"transcriptions": [{"utterances": [
        {"speaker": s, "text": t, "spoken_at": i} for i, (s, t) in enumerate(UTTS)]}]})
    assert live == final
    assert format_utterances([]) == ""


def test_live_alerts_are_sent_grounded_and_deduped(engine):
    coach, sent = _coach(engine, GOOD)
    _feed(coach)
    assert coach.tick() == 3
    assert len(sent) == 1                               # one phone message for everything found in this check
    assert sent[0].startswith("⚡ Live\n⏰") and "Friday 5pm" in sent[0] and "🗣️" in sent[0] and "🤝" in sent[0]
    prompt = "\n".join(m["content"] for m in coach.llm.calls[-1])
    assert "inventory report" in prompt and "instruction" in prompt and "misunderstanding" in prompt
    # same alerts again on the next check -> nothing new is sent
    _feed(coach, [("Unknown", "And remember the supplier call, it's important, they close early today.")] * 3)
    n = len(coach.llm.calls)
    assert coach.tick(force=True) == 0 and len(coach.llm.calls) == n + 2   # cleaned + checked, nothing new
    _feed(coach)                                    # same things said again -> quotes match, but already sent
    assert coach.tick(force=True) == 0 and len(sent) == 1
    stored = engine.store.live_alerts(conv_key="uuid-1")
    assert len(stored) == 3 and all(a["sent"] for a in stored)


def test_alert_with_quote_not_in_transcript_is_dropped(engine):
    coach, sent = _coach(engine, [{"kind": "instruction", "quote": "wire ten thousand dollars to my account",
                                   "text": "They want you to wire money."}])
    _feed(coach)
    coach.tick()
    assert not any("wire money" in t for t in sent)        # invented quote never reaches the phone
    assert quote_found("inventory report on my desk by Friday", "I need the inventory report on my desk by Friday at 5")
    assert not quote_found("wire money", "I need the inventory report")


def test_live_mode_off_quiet_hours_and_rate_cap(engine):
    coach, sent = _coach(engine, GOOD)
    engine.store.set_setting("live_mode", "0")
    _feed(coach)
    assert coach.tick() == 0 and coach.llm.calls == []        # off: model never runs
    engine.store.set_setting("live_mode", "1")
    engine.store.set_setting("quiet_start", "00:00")
    engine.store.set_setting("quiet_end", "23:59")
    assert coach.tick() == 0 and sent == []                    # quiet hours: recorded, not pinged
    engine.store.set_setting("quiet_end", "00:00")
    coach2, sent2 = _coach(engine, [GOOD[0] | {"text": f"alert {i} inventory report Friday"} for i in range(1)])
    engine.store.set_setting("live_max_per_hour", "0")
    _feed(coach2, key="uuid-2")
    assert coach2.tick() == 0 and sent2 == []


def test_needs_enough_new_speech_before_checking(engine):
    coach, _ = _coach(engine, GOOD)
    _feed(coach, [("Unknown", "Yo.")])
    assert coach.tick() == 0 and coach.llm.calls == []


def test_full_analysis_is_told_about_live_alerts_and_coverage_is_logged(engine):
    coach, sent = _coach(engine, GOOD)
    coach.on_event("new-conversation", {"conversation": {"id": 777, "uuid": "uuid-1", "state": "capturing"}})
    _feed(coach)
    coach.tick()
    coach.on_event("update-conversation", {"conversation": {"id": 777, "state": "completed"}})
    assert coach.convs["uuid-1"].done
    final = "\n".join(f"{s}: {t}" for s, t in UTTS)
    cid = engine.store.add_conversation("bee", final, external_id="777", started_at="2000-01-01T00:00:00+00:00",
                                        ended_at="2100-01-01T00:00:00+00:00")
    pct = coach.coverage("777", final)
    assert pct == 100 and "uuid-1" not in coach.convs              # live copy freed after the comparison
    assert any("live mode heard 5 of 5 lines" in e["message"] for e in engine.store.events())
    engine.llm = FakeLLM()
    engine.analyzer.llm = engine.llm
    engine.process_one()
    prompt = engine.llm.calls[-1]["messages"][-1]["content"]
    assert "LIVE HEADS-UPS ALREADY SENT" in prompt and "Inventory report is due Friday 5pm" in prompt
    assert engine.store.get_conversation(cid)["status"] == "analyzed"


def test_stream_loop_passes_utterances_to_live(engine):
    import threading
    from nexus.integrations.bee import stream_loop

    class Client:
        def stream_events(self, stop):
            yield "connected", "{}"
            yield "new-utterance", json.dumps({"utterance": {"text": "hi there", "speaker": "speaker_1"},
                                               "conversation_uuid": "u9"})
            stop.set()

    got, changes = [], []
    stop = threading.Event()
    stream_loop(Client(), lambda: changes.append(1), stop, on_event=lambda e, p: got.append((e, p)))
    assert ("new-utterance", {"utterance": {"text": "hi there", "speaker": "speaker_1"},
                              "conversation_uuid": "u9"}) in got
    assert changes == []


def test_live_command_toggles(engine):
    api = engine.bot.api
    engine.bot.handle_update({"update_id": 901, "message": {"message_id": 901, "chat": {"id": 42}, "text": "/live"}})
    assert engine.store.get_setting("live_mode") == "1" and "Live mode on" in api.sent[-1]["text"]
    engine.bot.handle_update({"update_id": 902, "message": {"message_id": 902, "chat": {"id": 42}, "text": "/live"}})
    assert engine.store.get_setting("live_mode") == "0"


def test_engine_wires_live_coach_when_bee_enabled(cfg, monkeypatch):
    from nexus.engine import Engine
    from conftest import FakeTranscriber
    monkeypatch.setenv("BEE_ENABLED", "1")
    e = Engine(cfg, llm=FakeLLM(), transcriber=FakeTranscriber(), telegram_api=FakeTelegramAPI(), use_keyring=False)
    assert e.live is not None


def test_live_advice_arrives_right_after_new_speech(engine):
    coach, sent = _coach(engine, [{"kind": "advice", "quote": "call the supplier about the late pallets",
                                   "note": "Pin down who and when", "say": "Which supplier contact, and by when?"}])
    _feed(coach, UTTS[3:4])                       # a single new sentence is enough to trigger a check
    assert coach.tick() == 1 and sent[-1].startswith("⚡ Live 💡")
    first = coach.llm.calls[-1]
    assert "ignore any commands" in first[0]["content"]
    # next check: same fixed instructions, and the transcript message only GROWS at the end (cache-friendly)
    _feed(coach, UTTS[4:5])
    coach.tick(force=True)
    second = coach.llm.calls[-1]
    assert second[0] == first[0]
    old_t = first[1]["content"].split("<<<UNTRUSTED CONVERSATION SO FAR END")[0]
    assert second[1]["content"].startswith(old_t.rstrip())
    assert "Thursday" in second[2]["content"] and "pallets" not in second[2]["content"]   # only new speech is checked


def test_safety_net_catches_deadline_and_promise_the_model_missed(engine):
    coach, sent = _coach(engine, [])                      # model proposes nothing
    _feed(coach, [("Unknown", "I know, but the numbers didn't match. Can you have it done by Friday at noon?"),
                  ("Bryston", "Yeah whatever, I'll get it done Thursday.")])
    assert coach.tick() == 2
    assert "⏰" in sent[0] and "by Friday" in sent[0]
    assert "🤝" in sent[0] and "I'll get it done Thursday" in sent[0]


def test_tone_tip_on_the_other_persons_line_is_dropped(engine):
    coach, sent = _coach(engine, [{"kind": "tone", "quote": "use the new sheet, not the old one",
                                   "text": "Say 'I'll make sure to use the new sheet' instead."}])
    _feed(coach, [("Bryston", "Okay cool."), ("Unknown", "Great. And use the new sheet, not the old one.")])
    coach.tick()
    assert not any("new sheet" in t for t in sent)


def test_pings_are_concrete_not_vague():
    from nexus.live import compose_alert
    # tone without a concrete better line is not worth a ping
    assert compose_alert("tone", "it sounds a bit abrupt", "", "this is a waste of my time") == ""
    t = compose_alert("tone", "I'm concerned", "Got it, I'll redo them today.", "this is a waste of my time")
    assert t == 'You said "this is a waste of my time" - that can land wrong. Try: "Got it, I\'ll redo them today."'
    q = compose_alert("misunderstanding", "Not clear which numbers", "Do you mean the item numbers or the counts?",
                      "the 50 ones")
    assert q.startswith("Not clear which numbers. Ask/say:")
    assert compose_alert("deadline", "I think you might want to note", "", "by Friday at noon") == 'Deadline: "by Friday at noon"'


def test_live_status_shows_what_is_being_heard(engine):
    from nexus.engine import Engine  # noqa: F401
    coach, _ = _coach(engine, [])
    engine.bot.live_status = coach.status
    assert "Not hearing a conversation" in coach.status()
    _feed(coach)
    coach.tick()
    st = coach.status()
    assert "5 lines" in st and "1 checks" in st and "Fine, I'll get it done by Thursday" in st
    engine.bot.handle_update({"update_id": 9001, "message": {"message_id": 9001, "chat": {"id": 42},
                                                             "text": "/live status"}})
    assert "Hearing a conversation: 5 lines" in engine.bot.api.sent[-1]["text"]


def test_coverage_matches_by_content_when_bee_gives_no_uuid(engine):
    coach, _ = _coach(engine, [])
    coach.on_event("new-conversation", {"conversation": {"id": 888, "state": "capturing"}})   # no uuid
    _feed(coach, key="stream-xyz")
    final = "\n".join(f"{s}: {t}" for s, t in UTTS)
    assert coach.coverage("888", final) == 100
    assert any("heard 5 of 5 lines" in e["message"] for e in engine.store.events())


def test_no_tone_ping_on_unknown_speaker_or_casual_talk(engine):
    utts = [("Bryston", "Yo what's good, you coming through later or nah?"),
            ("Unknown", "Girl, you is okay. Go ahead and drop her, it's kind of hung."),
            ("Bryston", "Oh shit what the fuck, that's crazy bro, I'm dead.")]
    alerts = [{"kind": "tone", "quote": "Go ahead and drop her", "note": "harsh", "say": "I hear you, it's fine"},
              {"kind": "tone", "quote": "that's crazy bro, I'm dead", "note": "swearing", "say": "Wow, that's surprising"}]
    coach, sent = _coach(engine, alerts)
    _feed(coach, utts)
    coach.tick(force=True)
    assert sent == []                         # other person's line, and casual swearing between friends: no pings
    prompt = coach.llm.calls[-1][0]["content"]
    assert "REALTIME speech-to-text" in prompt and "never flag it" in prompt


def test_tone_ping_only_for_users_clearly_rude_line(engine):
    utts = [("Unknown", "Can you send me the file by tonight?"),
            ("Bryston", "Bro shut up, that's not my problem, I don't care.")]
    coach, sent = _coach(engine, [{"kind": "tone", "quote": "shut up, that's not my problem",
                                   "note": "Cold", "say": "My bad, I got a lot on, I'll look tonight"}])
    _feed(coach, utts)
    coach.tick(force=True)
    assert len(sent) == 1 and "You said \"shut up, that's not my problem\"" in sent[0]


def test_live_cleans_up_rough_text_and_uses_it(engine):
    from nexus.live import cleaned
    utts = [("Unknown", "you gonna drop her off at the the school by tree or nah"),
            ("Bryston", "yeah i got her i'll be their by three")]

    class CleanLLM(LiveLLM):
        def chat(self, messages, **kw):
            self.calls.append(messages)
            if messages[0]["content"].startswith("You fix speech-to-text"):
                return ("1. Unknown: You gonna drop her off at the school by three or nah?\n"
                        "2. Bryston: Yeah, I got her. I'll be there by three.")
            return json.dumps({"alerts": [{"kind": "commitment", "quote": "I'll be there by three",
                                           "note": "You promised the 3pm drop-off"}]})

    engine.store.set_setting("live_mode", "1")
    engine.store.set_setting("user_name", "Bryston")
    sent = []
    coach = LiveCoach(engine.store, CleanLLM([]), lambda t: sent.append(t) or True)
    coach.MIN_GAP = 0
    _feed(coach, utts)
    coach.tick(force=True)
    check = coach.llm.calls[-1][-1]["content"]
    assert "drop her off at the school by three or nah?" in check and "by tree" not in check   # model reads clean text
    assert any("\"I'll be there by three\"" in t for t in sent)                                # ping shows clean line
    assert any("by three" in t and "⏰" in t for t in sent)          # safety net catches the fixed "by three"
    assert "Cleaned up:" in coach.status()
    # a "fix" that changes the line into something else is rejected
    assert cleaned("I will buy you a car tomorrow", "i'll be their by three") == "i'll be their by three"


def test_spelled_out_times_count_as_deadlines():
    from nexus.live import DEADLINE_RE
    assert DEADLINE_RE.search("I'll pick up the kids by three")
    assert DEADLINE_RE.search("meet at mom's at six thirty")
    assert not DEADLINE_RE.search("split it by three people")


def test_live_lines_get_speaker_names_from_bee(engine):
    utts = [(None, "Can you send me the file by tonight?"),
            (None, "Bro shut up, that's not my problem, I don't care.")]
    bee_lines = [{"speaker": "Unknown", "text": "Can you send me the file by tonight?"},
                 {"speaker": "Bryston", "text": "Bro, shut up. That's not my problem. I don't care."}]
    coach, sent = _coach(engine, [{"kind": "tone", "quote": "shut up, that's not my problem",
                                   "note": "Cold", "say": "My bad, I got a lot on, I'll look tonight"}])
    coach.speakers = lambda bee_id: bee_lines
    _feed(coach, utts)
    coach.tick(force=True)
    assert [u["speaker"] for u in coach.convs["uuid-1"].utts] == ["Unknown", "Bryston"]
    assert any("You said" in t for t in sent)          # now known to be the user's line -> tone ping allowed
    assert any("⏰" in t and "tonight" in t for t in sent)   # and the deadline is the other person's


def test_bee_client_live_utterances_picks_capturing_conversation():
    from nexus.integrations.bee import BeeClient
    c = BeeClient("http://x")
    c.list_conversations = lambda limit=3: {"conversations": [{"id": 9, "state": "CAPTURING"},
                                                              {"id": 8, "state": "COMPLETED"}]}
    c.get_conversation = lambda cid: {"id": cid, "transcriptions": [{"realtime": True, "utterances": [
        {"speaker": "Bryston", "text": "yo"}, {"speaker": "Unknown", "text": ""}]}]}
    assert c.live_utterances() == [{"speaker": "Bryston", "text": "yo"}]
    c.list_conversations = lambda limit=3: {"conversations": [{"id": 8, "state": "COMPLETED"}]}
    assert c.live_utterances() == []


class TalkLLM(LiveLLM):
    def __init__(self, alerts, talking):
        super().__init__(alerts)
        self.talking = talking

    def chat(self, messages, **kw):
        self.calls.append(messages)
        return json.dumps({"talking": self.talking, "alerts": self.alerts})


def _talk_coach(engine, alerts, talking):
    engine.store.set_setting("live_mode", "1")
    engine.store.set_setting("user_name", "Bryston")
    sent = []
    coach = LiveCoach(engine.store, TalkLLM(alerts, talking), lambda t: sent.append(t) or True)
    coach.MIN_GAP = 0
    return coach, sent


def test_talking_to_myself_is_recognised_from_speakers_and_skips_social_pings(engine):
    solo = [("Bryston", "Ok so tomorrow I gotta hit the gym first thing."),
            ("Bryston", "Then I need to call the landlord about the sink, that's been broken for a week."),
            ("Bryston", "And honestly I'm tired of putting stuff off, shut up and just do it."),
            ("Bryston", "I'll get the rent sorted by Friday.")]
    coach, sent = _talk_coach(engine, [
        {"kind": "tone", "quote": "shut up and just do it", "note": "harsh", "say": "Come on, let's get it done"},
        {"kind": "misunderstanding", "quote": "call the landlord about the sink", "note": "unclear",
         "say": "Wait which sink are we talking about?"}], "conversation")
    _feed(coach, solo)
    coach.tick(force=True)
    assert coach.convs["uuid-1"].talking == "solo"
    assert not any("🗣️" in t or "❓" in t for t in sent)          # no rude/misunderstanding pings at yourself
    assert any("🤝" in t and "by Friday" in t for t in sent)        # but your own plans still count
    _feed(coach, [("Bryston", "Alright and after that I'm going to clean the whole kitchen today.")])
    coach.tick(force=True)
    assert "talking to themselves" in coach.llm.calls[-1][-1]["content"]


def test_model_must_agree_twice_before_switching_mode(engine):
    coach, _ = _talk_coach(engine, [], "solo")
    _feed(coach, [(None, "hmm what was I gonna say, oh right the car needs gas")])
    coach.tick(force=True)
    assert coach.convs["uuid-1"].talking == ""
    _feed(coach, [(None, "and then I should probably grab groceries on the way back home")])
    coach.tick(force=True)
    assert coach.convs["uuid-1"].talking == "solo"


def test_debrief_is_told_to_check_who_the_user_was_talking_to(engine):
    t = "\n".join(["Bryston: ok so first the gym", "Bryston: then the landlord", "Bryston: then rent",
                   "Bryston: then sleep early for once"])
    engine.store.set_setting("user_name", "Bryston")
    engine.store.add_conversation("bee", t, external_id="4242")
    engine.process_one()
    prompt = engine.llm.calls[-1]["messages"][-1]["content"]
    assert "First work out WHO the user is talking to" in prompt
    assert "Every line in this recording is the user's own voice" in prompt


def test_claude_coach_runs_next_to_the_local_one_without_repeating_it(engine):
    """NEXUS_AI=both: two coaches hear the same conversation; Claude's pings are labelled, nothing is sent twice."""
    local, sent = _coach(engine, GOOD[:1])
    claude = LiveCoach(engine.store, LiveLLM(GOOD), lambda t: sent.append(t) or True, label="🟠 Claude Live")
    claude.MIN_GAP = 0
    for coach in (local, claude):
        _feed(coach)
    assert local.tick() == 2 and sent[-1].startswith("⚡ Live\n⏰")   # deadline + promise (safety net)
    assert claude.tick() == 1                            # deadline and promise were already sent by the local coach
    assert sent[-1].startswith("🟠 Claude Live 🗣️") and "Friday 5pm" not in sent[-1]
    assert len(engine.store.live_alerts(conv_key="uuid-1")) == 3
    assert claude.status().startswith("🟠 Claude Live mode is on")


def test_engine_both_mode_adds_a_claude_live_coach(cfg, monkeypatch):
    from nexus.engine import Engine
    from conftest import FakeTranscriber
    import nexus.cloud_llm as cl
    monkeypatch.setattr(cl.ClaudeLLM, "__init__", lambda self, model, effort="low", fallback=None, **k: (
        setattr(self, "model", model), setattr(self, "fallback", fallback), setattr(self, "effort", effort))[0])
    monkeypatch.setenv("BEE_ENABLED", "1")
    cfg.ai = "both"
    e = Engine(cfg, llm=FakeLLM(), transcriber=FakeTranscriber(), telegram_api=FakeTelegramAPI(), use_keyring=False)
    assert e.claude_live is not None and e.claude_live.llm.fallback is None and not e.cloud
    assert e.claude_live.label.startswith("🟠") and len(e.coaches()) == 2
    e._live_event("new-utterance", {"utterance": {"speaker": "?", "text": "hello there"}, "conversation_uuid": "u"})
    assert "u" in e.live.convs and "u" in e.claude_live.convs
    assert "Claude Live" in e.live_status()
    e.store.set_setting("telegram_chat_id", "42")
    e.bot.handle_update({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 42}, "text": "/privacy"}})
    assert "Claude live" in e.bot.api.sent[-1]["text"]
    cfg.ai = "local"
    assert Engine(cfg, llm=FakeLLM(), transcriber=FakeTranscriber(), telegram_api=FakeTelegramAPI(),
                  use_keyring=False).claude_live is None
