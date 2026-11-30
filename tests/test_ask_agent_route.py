"""Ask CIP's AI agent behind its switch on POST /api/v1/ask (api/main.py agent_mode, run_agent, shadow_agent, read_history),
with a stub agent and a stub pipeline (no AI, no index): off answers from the pipeline; on from the agent, read with the
page's earlier turns and holding no Ask slot, and from the pipeline when the agent fails, times out, refuses or the AI is
off; shadow answers from the pipeline and writes one line comparing both; a malformed history is dropped, never refused;
previous and previous_key reach the pipeline as before."""
from __future__ import annotations

import asyncio
import json

import pytest
import yaml

import api.main as api
from api import ask_agent, ask_model
from shared.core import access
from shared.core.config import REPO_ROOT
from tests.test_access import RULES, call, portal, signed  # noqa: F401 — portal is a fixture

PIPELINE = {"answer": "Walmart led at 61.0%.", "headline": "Walmart led at 61.0%.", "mode": "figures", "understood": "reader",
            "sources": [{"key": "CSI-US/tracker/Q4", "qcode": "Q4", "family": "CSI-US"}], "suggestions": []}
AGENT = {"answer": "Amazon led at 58.0%.", "headline": "Amazon led at 58.0%.", "mode": "figures", "understood": "agent",
         "sources": [{"key": "CSI-US/tracker/q5", "qcode": "q5", "family": "CSI-US"}], "suggestions": [], "usd": 0.0007}
HISTORY = [{"question": "Top food retailers?", "key": "CSI-US/tracker/Q4", "headline": "Walmart led at 61.0%."},
           {"question": "What about Gen Z?", "asked_as": "Top food retailers among Gen Z?"}]
ASKED = {"question": "And online?", "previous": "Top food retailers among Gen Z?", "previous_key": "CSI-US/tracker/Q4", "history": HISTORY}


@pytest.fixture()
def ask(portal, tmp_path, monkeypatch):
    """The Ask route with a stub portal guide (no page answer), index and pipeline: ask(body, agent) posts as an analyst with
    `agent` as api/ask_agent.py answer; it returns (status, answer, the pipeline's calls, the chats the agent read)."""
    rules = {**RULES, "limits": {**RULES["limits"], "ask": 100}}
    monkeypatch.setattr(access, "rules", lambda: rules)
    monkeypatch.setattr(access, "TODAY", {})
    monkeypatch.setattr(api, "MAX_BODY", 64 * 1024)
    monkeypatch.setattr(ask_model, "LOGS", tmp_path)   # the Ask log and the shadow log, never the repository's logs/
    monkeypatch.setattr(ask_model, "ready", lambda *a, **k: True)
    monkeypatch.setattr(api.ask_portal, "answer", lambda *a, **k: None)
    piped, chats = [], []

    async def index(who):
        return object(), {415}

    def pipeline(question, index, shown, scope, quick, key, previous, previous_key, weighted, market, weights_allowed):
        piped.append({"question": question, "previous": previous, "previous_key": previous_key})
        weights.append((weighted, weights_allowed))
        return PIPELINE
    weights = []
    monkeypatch.setattr(api, "ask_index", index)
    monkeypatch.setattr(api.assistant, "ask", pipeline)

    def post(body: dict, agent=None):
        async def answer(messages, who, *, model=None, weighted=False, market=None):
            chats.append(messages)
            post.options.append({"weighted": weighted, "market": market, "model": model})
            return await agent() if agent else AGENT
        monkeypatch.setattr(ask_agent, "answer", answer)
        status, _, found = call("/api/v1/ask", signed("ana@coresight.com"), "POST", json.dumps(body).encode())
        return status, json.loads(found), piped, chats
    post.options = []   # the Weighted switch and market each agent call was given
    post.weights = weights   # and the pipeline's
    return post


def test_off_answers_from_the_pipeline_with_previous_and_previous_key_as_before(ask, monkeypatch):
    monkeypatch.setenv("CIP_ASK_AGENT", "off")
    status, found, piped, chats = ask(ASKED)
    assert status == 200 and found == PIPELINE and chats == []
    assert piped == [{"question": "And online?", "previous": "Top food retailers among Gen Z?", "previous_key": "CSI-US/tracker/Q4"}]


def test_on_the_agent_answers_from_the_chat_without_holding_an_ask_slot(ask, monkeypatch, tmp_path):
    monkeypatch.setenv("CIP_ASK_AGENT", "on")
    monkeypatch.setattr(api, "ASK_SLOTS", asyncio.Semaphore(1))
    held = []

    async def agent():
        held.append(api.ASK_SLOTS.locked())
        return AGENT
    status, found, piped, chats = ask(ASKED, agent)
    assert status == 200 and found == AGENT and piped == [] and held == [False]
    assert chats == [[{"role": "user", "content": "Top food retailers?"},
                      {"role": "assistant", "content": "Walmart led at 61.0%." + ask_agent.MEMORY + json.dumps(
                          [{"tool": "ask", "codes": ["Q4"], "families": ["CSI-US"]}])},
                      {"role": "user", "content": "What about Gen Z?\n(read as: Top food retailers among Gen Z?)"},
                      {"role": "user", "content": "And online?"}]]
    api.ask_log.WRITER.submit(lambda: None).result()   # the Ask log's writer thread, done
    [line] = [json.loads(x) for x in (tmp_path / "ask-users" / "ana@coresight.com.jsonl").read_text().splitlines()]
    assert line["understood"] == "agent"   # the Ask log says which path answered


async def fails():
    raise RuntimeError("OpenAI 500")


async def too_slow():
    await asyncio.sleep(5)


async def refuses():
    return {**AGENT, "mode": "none", "sources": [], "answer": ask_agent.REFUSAL, "headline": ask_agent.REFUSAL}


async def stops_mid_way():   # the AI stopped answering after the agent began: answer None
    return {**AGENT, "mode": "none", "sources": [], "answer": None, "headline": ""}


@pytest.mark.parametrize("agent", [fails, too_slow, refuses, stops_mid_way])
def test_on_the_pipeline_answers_when_the_agent_fails_times_out_or_refuses(ask, monkeypatch, agent):
    monkeypatch.setenv("CIP_ASK_AGENT", "on")
    monkeypatch.setattr(api, "AGENT_SECONDS", 0.05)
    status, found, piped, chats = ask(ASKED, agent)
    assert status == 200 and found == PIPELINE and len(chats) == 1
    assert piped[0]["previous"] == "Top food retailers among Gen Z?" and piped[0]["previous_key"] == "CSI-US/tracker/Q4"


def test_on_the_agent_is_never_asked_when_the_ai_cannot_run(ask, monkeypatch):
    monkeypatch.setenv("CIP_ASK_AGENT", "on")
    monkeypatch.setattr(ask_model, "ready", lambda *a, **k: False)   # no key, or the month's cap
    assert ask(ASKED)[1] == PIPELINE
    monkeypatch.setattr(ask_model, "ready", lambda *a, **k: True)
    monkeypatch.setitem(access.rules(), "daily_limits", {"ask_ai": 0})   # the person's AI calls for the day used up
    status, found, piped, chats = ask(ASKED)
    assert found == PIPELINE and chats == [] and len(piped) == 2


def test_shadow_answers_from_the_pipeline_and_writes_one_line_comparing_both(ask, monkeypatch, tmp_path):
    monkeypatch.setenv("CIP_ASK_AGENT", "shadow")
    status, found, piped, chats = ask(ASKED)
    assert status == 200 and found == PIPELINE and len(chats) == 1
    [line] = [json.loads(x) for x in (tmp_path / "ask-shadow.jsonl").read_text().splitlines()]
    assert {k: line[k] for k in ("question", "history", "pipeline", "agent", "usd")} == {
        "question": "And online?", "history": 2, "usd": 0.0007,
        "pipeline": {"key": "CSI-US/tracker/Q4", "mode": "figures", "headline": "Walmart led at 61.0%."},
        "agent": {"key": "CSI-US/tracker/q5", "mode": "figures", "headline": "Amazon led at 58.0%.", "understood": "agent", "error": None}}
    assert len(line["who"]) == 22 and "ana" not in line["who"] and line["seconds"] >= 0 and line["ts"]
    monkeypatch.setattr(ask_model, "ready", lambda *a, **k: False)   # the AI unavailable: skipped, nothing written
    assert ask(ASKED)[1] == PIPELINE and len((tmp_path / "ask-shadow.jsonl").read_text().splitlines()) == 1


def test_a_malformed_history_is_dropped_never_refused(ask, monkeypatch):
    junk = [1, "x", None, {"asked_as": "no question"}, {"question": 5}, {"question": "  "},
            {"question": " Walmart? ", "key": 7, "headline": "h" * 900, "extra": "dropped"}]
    assert api.read_history(junk) == [{"question": "Walmart?", "headline": "h" * 500}]
    assert api.read_history("not a list") == api.read_history({"question": "x"}) == []
    assert [t["question"] for t in api.read_history([{"question": str(n)} for n in range(12)])] == [str(n) for n in range(4, 12)]
    monkeypatch.setenv("CIP_ASK_AGENT", "on")
    status, found, piped, chats = ask({"question": "And online?", "history": junk})
    assert status == 200 and found == AGENT
    assert chats[0] == [{"role": "user", "content": "Walmart?"}, {"role": "assistant", "content": "h" * 500},
                        {"role": "user", "content": "And online?"}]
    assert ask({"question": "And online?", "history": "x"})[0] == 200


def test_the_switch_is_off_in_config_and_the_environment_overrides_it(monkeypatch):
    config = yaml.safe_load((REPO_ROOT / "config" / "access.yml").read_text())
    assert config["ask_agent"] == "off" and config["ask_agent_model"] == "gpt-5-mini"   # the bakeoff's winner, not Ask's default
    rules = {}
    monkeypatch.setattr(access, "rules", lambda: rules)
    monkeypatch.delenv("CIP_ASK_AGENT", raising=False)
    assert api.agent_mode() == "off"
    for written, mode in [("shadow", "shadow"), (True, "on"), (False, "off"), ("sometimes", "off")]:
        rules["ask_agent"] = written
        assert api.agent_mode() == mode
    monkeypatch.setenv("CIP_ASK_AGENT", " ON ")
    assert api.agent_mode() == "on"


def test_on_the_agent_reads_its_own_memory_back_and_answers_weighted_and_china_questions(ask, monkeypatch):
    monkeypatch.setenv("CIP_ASK_AGENT", "on")   # ChatGPT's review, 30 Nov 2026: the page's history lost the agent's memory
    monkeypatch.setitem(access.rules(), "ask_agent_model", "gpt-5-mini")
    memory = "Walmart led at 61.0%." + ask_agent.MEMORY + json.dumps([{"tool": "question_results", "survey_ids": [415], "codes": ["q4"]}])
    turns = [{"question": "Top food retailers?", "key": "CSI-US/tracker/Q4", "headline": "Walmart led at 61.0%.", "memory": memory}]
    status, found, piped, chats = ask({"question": "And among women?", "history": turns, "weighted": True, "market": "CN"})
    assert status == 200 and found == AGENT and piped == [] and chats[-1][1] == {"role": "assistant", "content": memory}
    assert ask_agent.facts_in(chats[-1]) == [{"tool": "question_results", "survey_ids": [415], "codes": ["q4"]}]
    assert ask.options[-1] == {"weighted": True, "market": "CN", "model": "gpt-5-mini"}   # no longer left to the pipeline
    monkeypatch.setenv("CIP_ASK_AGENT_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")   # the environment wins
    ask({"question": "And among women?", "history": turns})
    assert ask.options[-1]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert api.read_history([{"question": "q", "memory": "m" * 5000}]) == [{"question": "q", "memory": "m" * 4000}]


def test_weighted_figures_go_only_to_who_has_the_weighted_feature(ask, monkeypatch):
    monkeypatch.setenv("CIP_ASK_AGENT", "off")   # review of 30 Nov 2026: the page's switch alone gave anyone weighted figures
    allows = access.allows
    monkeypatch.setattr(access, "allows", lambda who, feature: False if feature == "weighted" else allows(who, feature))
    ask({"question": "Top food retailers?", "weighted": True})
    monkeypatch.setattr(access, "allows", lambda who, feature: True if feature == "weighted" else allows(who, feature))
    ask({"question": "Top food retailers?", "weighted": True})
    assert ask.weights == [(False, False), (True, True)]   # "Census-weighted" in the words is ignored too without the feature
