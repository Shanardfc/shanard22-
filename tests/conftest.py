import json
from pathlib import Path

import pytest

from nexus.config import load_config
from nexus.engine import Engine

ANALYSIS = {
    "title": "Weekly check-in with Dana",
    "summary": "Dana gave three tasks for the week.",
    "participants": ["manager (Dana)", "me"],
    "conversation_type": "work",
    "importance": 4,
    "instructions": [
        {"text": "Send the Q3 vendor report to finance", "from": "Dana", "due": "2026-12-10T12:00:00", "quote": "by Thursday at noon"},
        {"text": "Loop in Priya on the onboarding doc before publishing", "from": "Dana", "due": None, "quote": None},
        {"text": "Update the client deck with the new pricing", "from": "Dana", "due": "2026-12-11", "quote": None},
    ],
    "commitments": [{"text": "Finish the onboarding doc soon", "owner": "me", "who": "me", "due": None}],
    "appointments": [{"text": "Client call", "when": "2026-12-11T14:00:00", "where": None}],
    "remember": ["Priya owns the HR sections of the onboarding doc"],
    "possible_misunderstandings": [{"what_was_said": "Maybe keep a comparison slide",
                                    "possible_interpretations": ["Dana wants it", "Dana is undecided"],
                                    "suggested_clarification": "Want the comparison slide in or out?"}],
    "went_well": ["You confirmed the deadline out loud"],
    "improvements": [{"moment": "Said 'I'll get to it' without a date", "suggestion": "Give a concrete date",
                      "better_phrasing": "I'll have it to Priya by Wednesday", "theme": "confirming_next_steps"}],
    "facts": ["Report due Thursday noon"],
    "interpretations": ["Dana may consider the onboarding doc urgent"],
    "open_questions": [],
    "message": "Hey, Dana gave you three instructions. Here's what to remember:\n- Q3 report to finance by Thu noon",
    "should_notify": True,
}


class FakeLLM:
    model = "fake-llm"

    def __init__(self, analysis=None):
        self.analysis = analysis or ANALYSIS
        self.calls = []
        self.reply_text = "You have 3 open instructions from Dana (conv #1)."

    def health(self):
        return {"ok": True, "models": [self.model], "model_present": True}

    def chat(self, messages, *, json_mode=False, temperature=0.4):
        self.calls.append({"messages": messages, "json_mode": json_mode})
        if json_mode:
            return json.dumps(self.analysis)
        return self.reply_text


class FakeTelegramAPI:
    def __init__(self):
        self.sent = []
        self.calls = []

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "sendMessage":
            self.sent.append(params)
            return {"message_id": len(self.sent)}
        if method == "getMe":
            return {"username": "nexus_test_bot"}
        if method == "getUpdates":
            return []
        return True

    def download(self, file_id, dest):
        Path(dest).write_text("Me: hello\nThem: please call the dentist tomorrow")
        return dest


class FakeTranscriber:
    active_device = "fake"

    def __init__(self):
        self.files = []

    def transcribe(self, path):
        self.files.append(path)
        return "[00:00] Please remember to submit the timesheet by Friday."


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "BEE_ENABLED", "NEXUS_DASHBOARD_TOKEN", "NEXUS_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NEXUS_HOME", str(tmp_path / "data"))
    c = load_config(env_file=tmp_path / "none.env")
    c.ensure_dirs()
    return c


@pytest.fixture
def engine(cfg):
    e = Engine(cfg, llm=FakeLLM(), transcriber=FakeTranscriber(), telegram_api=FakeTelegramAPI(), use_keyring=False)
    e.store.set_setting("quiet_start", "00:00")  # disable quiet hours in tests
    e.store.set_setting("quiet_end", "00:00")
    e.store.set_setting("telegram_chat_id", "42")
    return e
