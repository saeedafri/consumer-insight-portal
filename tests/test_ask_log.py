"""Ask CIP's per-person log (api/ask_log.py), its suggestions, and the pytest safeguard in api/ask_model.py."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import sqlalchemy as sa

import api.main as api
from api import ask_log, ask_model
from shared.core import audit
from shared.core.config import REPO_ROOT as ROOT
from tests.test_access import call, portal, signed  # noqa: F401 — portal is a fixture

ANSWER = {"answer": "Amazon\n42% shopped at Amazon.", "headline": "42% shopped at Amazon.", "mode": "figures", "understood": "reader",
          "sources": [{"key": "CSI-US/tracker/Q1", "qcode": "Q1", "family": "CSI-US", "link": "/app/explorer?q=Q1", "name": "x"}],
          "suggestions": [{"key": "CSI-US/tracker/Q2", "alt": True}]}


def flushed_lines(path) -> list[dict]:
    ask_log.WRITER.submit(lambda: None).result()   # the writer thread's queue, done
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_under_pytest_without_conftest_ask_logs_are_temporary_and_no_ai_call_is_sent():
    """30 Nov 2026: a run without tests/conftest.py wrote the real logs/ask-learned.json and made two live OpenAI calls."""
    script = ("import pytest, json\nfrom api import ask_model, ask_index\n"
              "try:\n    ask_model.call('chat/completions', {})\n    refused = False\nexcept RuntimeError:\n    refused = True\n"
              "print(json.dumps([str(ask_model.LOGS), str(ask_index.LEARNED), refused]))")
    blank = {**os.environ, **{name: "" for name in ask_model.KEY_NAMES}}   # no key either: a broken safeguard still cannot pay
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120, env=blank)
    logs, learned, refused = json.loads(done.stdout.strip().splitlines()[-1])
    assert refused and not logs.startswith(str(ROOT)) and learned.startswith(logs)


def test_one_ask_writes_one_line_to_the_persons_own_file_and_a_name_never_becomes_a_path(tmp_path, monkeypatch):
    monkeypatch.setattr(ask_model, "LOGS", tmp_path)
    who = {"email": "../x@y.com", "role": "analyst"}
    ask_log.record(None, who, "Amazon shoppers?", ANSWER, 0.0, market="US", picked_key="CSI-US/tracker/Q1")
    path = tmp_path / "ask-users" / "_x@y.com.jsonl"
    [line] = flushed_lines(path)
    assert [p.name for p in (tmp_path / "ask-users").iterdir()] == [path.name]
    assert {k: line[k] for k in ("email", "role", "question", "market", "mode", "understood", "headline", "alt_offered",
                                 "picked_key", "was_correction")} == \
        {"email": "../x@y.com", "role": "analyst", "question": "Amazon shoppers?", "market": "US", "mode": "figures",
         "understood": "reader", "headline": "42% shopped at Amazon.", "alt_offered": True, "picked_key": "CSI-US/tracker/Q1",
         "was_correction": False}
    assert line["sources"] == [{"key": "CSI-US/tracker/Q1", "qcode": "Q1", "family": "CSI-US", "link": "/app/explorer?q=Q1"}]
    assert {"ts", "user_name", "asked_as", "answer_summary", "latency_ms"} <= set(line) and len(json.dumps(line)) < 1500


def test_the_pages_correction_flag_reaches_the_log_and_a_failed_log_never_fails_the_answer(portal, tmp_path, monkeypatch):
    monkeypatch.setattr(ask_model, "LOGS", tmp_path)

    async def answered(*args, **kwargs):
        return ANSWER
    monkeypatch.setattr(api, "ask_answer", answered)
    body = json.dumps({"question": "Amazon shoppers", "key": "CSI-US/tracker/Q1", "correction": True}).encode()
    assert call("/api/v1/ask", signed("boss@coresight.com"), "POST", body)[0] == 200
    [line] = flushed_lines(tmp_path / "ask-users" / "boss@coresight.com.jsonl")
    assert line["was_correction"] is True and line["via"] == "page"
    monkeypatch.setattr(audit, "record", lambda *a, **k: 1 / 0)
    assert call("/api/v1/ask", signed("boss@coresight.com"), "POST", body)[0] == 200


class FakeIndex:
    docs = {f"K{n}": {"name": f"Topic {n}", "text": f"Topic {n}?", "surveys": [1]} for n in range(1, 6)}

    def allowed(self, visible):
        return set(self.docs)

    def find(self, words, plan, limit, visible):
        return [{"key": k} for k in self.docs]


def test_suggestions_come_only_from_the_callers_own_asks(portal, monkeypatch):
    async def index(who):
        return FakeIndex(), {1}
    monkeypatch.setattr(api, "ask_index", index)
    with api.get_engine("app").begin() as conn:
        for email, key in [("boss@coresight.com", "K2"), ("boss@coresight.com", "K2"), ("pat@acme.com", "K5")]:
            conn.execute(sa.text("INSERT INTO cip_access_log (email, role, action, target, detail) VALUES (:e, 'x', 'ask', 'q', :d)"),
                         {"e": email, "d": json.dumps({"sources": [{"key": key}]})})
    status, _, body = call("/api/v1/ask/history", signed("boss@coresight.com"))
    found = json.loads(body)["suggestions"]
    assert status == 200 and found[0] == {"question": "Topic 2 in the latest wave", "key": "K2"}
    assert "Topic 5 in the latest wave" not in [s["question"] for s in found]   # pat asked K5: never a suggestion from it
    assert ask_log.suggest([], FakeIndex(), {1}) == []
    class Twins(FakeIndex):   # two studies asking the same question under one name: one chip, not two
        docs = {**FakeIndex.docs, "K3": {"name": "Topic 4", "text": "Topic 4?", "surveys": [1]}}
    names = [s["question"] for s in ask_log.suggest([{"sources": [{"key": "K2"}]}], Twins(), {1})]
    assert len(names) == len(set(names))
