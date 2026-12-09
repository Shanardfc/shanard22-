"""Nexus should never be confused about where the user is or what they're doing."""
import json
from datetime import datetime, timedelta, timezone

from nexus import situation as sit
from nexus.live import LiveCoach

from conftest import FakeLLM

UTTS = [("Bryston", "Do you have this couch in grey?"),
        ("Unknown", "Attention shoppers, sign up for our family program today and save."),
        ("Unknown", "Let me check the back for you, it should be in aisle 12 or arriving Friday.")]


def _msg(text, uid=[1000]):  # noqa: B006
    uid[0] += 1
    return {"update_id": uid[0], "message": {"message_id": uid[0], "chat": {"id": 42}, "text": text}}


class SceneLLM:
    model = "fake"

    def __init__(self, scene):
        self.scene, self.calls = scene, []

    def chat(self, messages, **kw):
        self.calls.append(messages)
        return json.dumps({"scene": self.scene, "alerts": []})


def _coach(engine, scene):
    engine.store.set_setting("live_mode", "1")
    engine.store.set_setting("user_name", "Bryston")
    coach = LiveCoach(engine.store, SceneLLM(scene), lambda t: True)
    coach.on_event("new-conversation", {"conversation": {"id": 55, "uuid": "u-1", "state": "capturing",
                                                         "title": "Shopping for a couch"}})
    for spk, text in UTTS:
        coach.on_event("new-utterance", {"utterance": {"speaker": spk, "text": text}, "conversation_uuid": "u-1"})
    return coach


def test_here_command_sets_shows_and_clears(engine):
    bot, api = engine.bot, engine.bot.api
    bot.handle_update(_msg("/here at IKEA buying a couch with my girl"))
    assert "Got it" in api.sent[-1]["text"]
    assert sit.situation_at(engine.store) == "at IKEA buying a couch with my girl"
    bot.handle_update(_msg("/here"))
    assert "IKEA" in api.sent[-1]["text"]
    bot.handle_update(_msg("/here clear"))
    assert sit.situation_at(engine.store) == ""
    # stored encrypted-at-rest when encryption is on, never as a plain dashboard setting the AI could edit
    assert "situation_log" in engine.store.get_settings()


def test_plain_text_location_is_picked_up_and_reaches_chat_prompt(engine):
    bot, api = engine.bot, engine.bot.api
    bot.handle_update(_msg("I'm at the barbershop waiting on my cut"))
    assert sit.situation_at(engine.store).startswith("I'm at the barbershop")
    assert "Got where you're at" in api.sent[-1]["text"]
    bot.handle_update(_msg("what should I say to the barber"))
    prompt = "\n".join(m["content"] for m in engine.llm.calls[-1]["messages"])
    assert "WHERE THE USER IS" in prompt and "barbershop" in prompt
    assert not sit.looks_like_situation("Is it worth going to the gym today?")


def test_situation_expires(engine):
    sit.set_situation(engine.store, "at work")
    assert sit.situation_at(engine.store) == "at work"
    assert sit.situation_at(engine.store, datetime.now(timezone.utc) + timedelta(hours=5)) == ""


def test_live_check_gets_situation_scene_and_bee_summary_at_the_end(engine):
    sit.set_situation(engine.store, "at IKEA buying a couch with my girl")
    coach = _coach(engine, "furniture store, asking an employee about a grey couch")
    coach.on_event("update-conversation-summary", {"conversation_id": 55, "short_summary": "Couch shopping"})
    coach.tick(force=True)
    msgs = coach.llm.calls[-1]
    assert "The user told you" not in msgs[0]["content"]      # fixed prefix stays cacheable
    last = msgs[-1]["content"]
    assert "The user told you: at IKEA buying a couch" in last and "Couch shopping" in last
    assert coach.convs["u-1"].scene.startswith("furniture store")
    # the next check is told the scene it worked out
    coach.on_event("new-utterance", {"utterance": {"speaker": "Bryston", "text": "Cool, can you hold one for me "
                                                   "until Saturday please?"}, "conversation_uuid": "u-1"})
    coach.tick(force=True)
    assert "Scene so far: furniture store" in coach.llm.calls[-1][-1]["content"]


def test_vague_scene_is_ignored_and_debrief_gets_situation(engine):
    coach = _coach(engine, "unknown")
    coach.tick(force=True)
    assert coach.convs["u-1"].scene == ""
    coach.llm.scene = "furniture store with partner, talking to staff"
    coach.on_event("new-utterance", {"utterance": {"speaker": "Bryston", "text": "Alright we'll come back "
                                                   "Friday then, thanks man."}, "conversation_uuid": "u-1"})
    coach.tick(force=True)
    sit.set_situation(engine.store, "at IKEA buying a couch with my girl")
    final = "\n".join(f"{s}: {t}" for s, t in UTTS)
    engine.store.add_conversation("bee", final, external_id="55",
                                  started_at=datetime.now(timezone.utc).isoformat(),
                                  ended_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    engine.llm = FakeLLM()
    engine.analyzer.llm = engine.llm
    engine.process_one()
    prompt = engine.llm.calls[-1]["messages"][-1]["content"]
    assert "WHERE THE USER IS" in prompt and "at IKEA buying a couch" in prompt
    assert "SCENE worked out during the conversation" in prompt and "talking to staff" in prompt
    assert "Ignore background audio" in prompt


class FakeBee:
    def __init__(self, data=None, fail=False):
        self.data, self.fail, self.calls = data, fail, 0

    def current_location(self):
        self.calls += 1
        if self.fail:
            raise OSError("proxy down")
        return self.data


REAL_SHAPE = {"age_ms": 200932, "is_recent": True, "recent_threshold_ms": 900000, "timezone": "America/New_York",
              "location": {"address": "IKEA, 1 Ikea Way, Somewhere", "created_at": 1, "id": 9, "latitude": 1.0,
                           "longitude": 2.0, "source_device_id": "x", "updated_at": 1}}


def test_bee_locator_reads_real_shape_caches_and_respects_off(engine):
    bee = FakeBee(REAL_SHAPE)
    loc = sit.BeeLocator(bee, engine.store)
    assert loc.now() == "IKEA, 1 Ikea Way, Somewhere (3 min ago)"
    loc.now()
    assert bee.calls == 1                                   # cached
    assert sit.BeeLocator(FakeBee({**REAL_SHAPE, "is_recent": False}), engine.store).now() == ""
    assert sit.BeeLocator(FakeBee(fail=True), engine.store).now() == ""
    engine.store.set_setting("bee_location", "0")
    assert sit.BeeLocator(FakeBee(REAL_SHAPE), engine.store).now() == ""


def test_live_and_chat_get_bee_gps(engine):
    loc = sit.BeeLocator(FakeBee(REAL_SHAPE), engine.store)
    coach = _coach(engine, "")
    coach.locate = loc.now
    coach.tick(force=True)
    assert "GPS from the user's phone (Bee): IKEA, 1 Ikea Way" in coach.llm.calls[-1][-1]["content"]
    engine.assistant.locate = loc.now
    engine.bot.handle_update(_msg("what should I get for dinner"))
    prompt = "\n".join(m["content"] for m in engine.llm.calls[-1]["messages"])
    assert "IKEA, 1 Ikea Way" in prompt
    engine.bot.handle_update(_msg("/here"))
    assert "Bee says you're at: IKEA" in engine.bot.api.sent[-1]["text"]
    engine.bot.handle_update(_msg("/here gps off"))
    assert engine.store.get_setting("bee_location") == "0"


def test_bee_import_keeps_where_it_happened_for_the_debrief(engine):
    from nexus.integrations.bee import BeeSync

    class Client:
        def list_conversations(self, limit=20, cursor=None):
            return {"conversations": [{"id": 5, "state": "COMPLETED", "start_time": 1700000000000,
                                       "end_time": 1700000600000, "primary_location": {"address": "Planet Fitness, Main St"}}]}

        def get_conversation(self, cid):
            return {"id": 5, "summary": "Talked about a membership.", "short_summary": "Gym chat",
                    "primary_location": {"address": "Planet Fitness, Main St"},
                    "transcriptions": [{"utterances": [{"speaker": "Bryston", "text": "How much is it a month?",
                                                        "spoken_at": 1}]}]}

    BeeSync(engine.store, Client()).sync()
    engine.llm = FakeLLM()
    engine.analyzer.llm = engine.llm
    engine.process_one()
    prompt = engine.llm.calls[-1]["messages"][-1]["content"]
    assert "WHERE IT HAPPENED (GPS from the user's phone via Bee): Planet Fitness, Main St" in prompt
