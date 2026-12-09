"""Proactive check-ins: Nexus texts first, on its own schedule, without spamming."""
from datetime import datetime, timedelta

from nexus.checkins import CheckIns


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class TextLLM:
    def __init__(self):
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append(messages)
        return "Yo, how'd the talk with your manager go?"


def _setup(engine, at="2026-12-10 09:05"):
    s = engine.store
    s.set_setting("quiet_start", "22:00")
    s.set_setting("quiet_end", "07:30")
    clock = Clock(datetime.strptime(at, "%Y-%m-%d %H:%M"))
    sent = []
    ci = CheckIns(s, TextLLM(), lambda t: (sent.append(t), s.add_message("out", t))[0] is None, now=clock)
    return ci, clock, sent


def test_morning_checkin_once_with_open_items(engine):
    ci, clock, sent = _setup(engine)
    engine.store.add_memory("task", "send inventory report", due_at="2026-12-10T17:00:00")
    engine.store.add_memory("goal", "gym 4x a week", pinned=True)
    assert ci.tick() == "morning" and sent
    ctx = ci.llm.calls[-1][-1]["content"]
    assert "send inventory report" in ctx and "gym 4x a week" in ctx and "morning" in ctx
    clock.t += timedelta(minutes=30)
    assert ci.tick() is None                 # not again today, and its message is still unanswered


def test_no_checkins_in_quiet_hours_or_before_morning(engine):
    ci, clock, sent = _setup(engine, "2026-12-10 23:30")
    assert ci.tick() is None
    clock.t = datetime(2026, 12, 11, 8, 0)   # after quiet hours but before the 09:00 morning slot
    assert ci.tick() is None and sent == []


def test_followup_after_quiet_gap_and_never_double_texts(engine):
    ci, clock, sent = _setup(engine)
    assert ci.tick() == "morning"
    # user replies at 09:10, then goes quiet
    clock.t = datetime(2026, 12, 10, 9, 10)
    engine.store.add_message("in", "morning, about to head to work")
    engine.store.x("UPDATE messages SET created_at=? WHERE id=(SELECT MAX(id) FROM messages)",
                   (clock.t.astimezone().isoformat(),))
    clock.t = datetime(2026, 12, 10, 11, 0)
    assert ci.tick() is None                 # only ~2 h quiet
    clock.t = datetime(2026, 12, 10, 14, 0)
    assert ci.tick() == "followup"
    assert "about to head to work" in ci.llm.calls[-1][-1]["content"]   # follows up on what you said
    clock.t = datetime(2026, 12, 10, 19, 0)
    assert ci.tick() is None                 # last check-in unanswered -> wait for the user


def test_daily_cap_and_off_switch(engine):
    ci, clock, sent = _setup(engine)
    engine.store.set_setting("checkins_per_day", "1")
    assert ci.tick() == "morning"
    engine.store.add_message("in", "yo")
    clock.t = datetime(2026, 12, 10, 18, 0)
    engine.store.x("UPDATE messages SET created_at=? WHERE id=(SELECT MAX(id) FROM messages)",
                   ((clock.t - timedelta(hours=6)).astimezone().isoformat(),))
    assert ci.tick() is None                 # cap reached
    engine.store.set_setting("checkins_per_day", "3")
    engine.store.set_setting("checkins_enabled", "0")
    assert ci.tick() is None


def test_checkins_command(engine):
    api = engine.bot.api
    msg = lambda t, i: {"update_id": i, "message": {"message_id": i, "chat": {"id": 42}, "text": t}}  # noqa: E731
    engine.bot.handle_update(msg("/checkins", 1001))
    assert "Check-ins are on" in api.sent[-1]["text"]
    engine.bot.handle_update(msg("/checkins 5", 1002))
    assert engine.store.get_setting("checkins_per_day") == "5"
    engine.bot.handle_update(msg("/checkins morning 8:30", 1003))
    assert engine.store.get_setting("checkin_morning") == "08:30"
    engine.bot.handle_update(msg("/checkins off", 1004))
    assert engine.store.get_setting("checkins_enabled") == "0"


def test_engine_scheduler_sends_checkin_to_telegram(engine):
    engine.store.set_setting("checkin_morning", "00:00")
    engine.store.set_setting("daily_summary_enabled", "0")
    engine.checkins.now = lambda: datetime(2026, 12, 10, 9, 30)
    n = len(engine.bot.api.sent)
    engine._scheduler_tick()
    assert len(engine.bot.api.sent) == n + 1
    assert any("check-in" in e["message"] for e in engine.store.events())


def test_no_morning_message_in_the_afternoon(engine):
    ci, clock, sent = _setup(engine, "2026-12-10 16:00")
    assert ci.due() != "morning"
    assert engine.store.get_setting("checkin_morning_date") == "2026-12-10"
