"""Ask CIP's agent mode (api/ask_agent.py): the AI's tool loop over the MCP connector's tools, with a fake model (no
network): a tool call is answered and the loop ends with the model's answer, a person's access is the connector's, the
loop stops at its round limit, and the trend summary's averages are right."""
import asyncio
import json

import pytest

from api import ask_agent, ask_model, main, mcp

ANALYST = {"email": "ana@coresight.com", "features": ["search", "explorer", "trends", "crosstab"]}
RESULTS = {"survey_id": 7, "title": "Shopping and Spending", "wave_date": "2026-11-23", "qcode": "q4",
           "question": "Which retailers have you bought food from?", "groups": [{"group": "", "base_n": 400, "bases": {"Total": 400},
           "rows": [{"answer": "Walmart", "Total": 60.0, "prior_week": 59.0, "last_year": 58.0, "significant_vs_prior": False}]}]}


class FakeIndex:
    docs = {"CSI-US/tracker/q4": {"surveys": [6, 7], "codes": ["Q4", "q4"], "family": "CSI-US"}}


@pytest.fixture()
def model(monkeypatch):
    """A fake gpt-4o-mini: each reply is the next from `replies` (a tool call or an answer); `asked` keeps each request."""
    asked, replies = [], []

    def call(path, body, seconds):
        asked.append(json.loads(json.dumps(body)))
        message = replies.pop(0) if replies else {"content": "Done."}
        return {"choices": [{"message": message}], "usage": {"prompt_tokens": 1000, "completion_tokens": 50}}

    async def newest(who, family="", limit=20):
        return [{"wave_date": "2026-11-23"}]

    async def index(who):
        return FakeIndex(), {6, 7}
    monkeypatch.setattr(ask_model, "call", call)
    monkeypatch.setattr(ask_model, "ready", lambda: True)
    monkeypatch.setattr(mcp, "list_waves", newest)
    monkeypatch.setattr(main, "ask_index", index)
    return asked, replies


def tool_call(name, **arguments):
    return {"content": None, "tool_calls": [{"id": f"call_{name}", "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def test_a_tool_call_is_answered_and_the_loop_ends_with_the_models_answer(model, monkeypatch):
    asked, replies = model

    async def results(who, survey_id, qcode, weighted=False):
        return RESULTS
    monkeypatch.setitem(mcp.CALLS, "question_results", results)
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led with 60.0% (q4, 23 Nov 2026, n=400)."}]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "Top food retailer?"}], ANALYST))
    assert found["answer"].startswith("Walmart led")
    assert found["sources"] == [{"key": "CSI-US/tracker/q4", "qcode": "q4", "family": "CSI-US"}]
    assert found["tools"] == [{"name": "question_results", "arguments": '{"survey_id": 7, "qcode": "q4"}', "error": False}]
    assert len(asked) == 2 and found["usd"] > 0
    tool_reply = asked[1]["messages"][-1]
    assert tool_reply["role"] == "tool" and "- Walmart: 60.0% (prior week 59.0%" in tool_reply["content"]


def test_the_tools_keep_the_persons_access(model):
    asked, replies = model
    replies.append(tool_call("question_results", survey_id=7, qcode="q4"))   # the real connector function, no Explorer
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "Top food retailer?"}], {**ANALYST, "features": ["search"]}))
    assert asked[1]["messages"][-1]["content"] == "Not included in your subscription"
    assert found["tools"][0]["error"] and found["sources"] == []


def test_the_loop_stops_at_its_round_limit_and_never_runs_a_call_twice(model, monkeypatch):
    asked, replies = model
    searched = []

    async def search(who, query, limit=10):
        searched.append(query)
        return {"total": 0, "results": []}
    monkeypatch.setitem(mcp.CALLS, "search_questions", search)
    monkeypatch.setattr(ask_agent, "ROUNDS", 2)
    replies += [tool_call("search_questions", query="election")] * 2 + [{"content": "No survey asks this."}]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "Who will win the election?"}], ANALYST))
    assert len(asked) == 3 and [a["tool_choice"] for a in asked] == ["auto", "auto", "none"]
    assert found["answer"] == "No survey asks this." and len(found["tools"]) == 2
    assert searched == ["election"] and asked[2]["messages"][-1]["content"] == "Same call as before: its result is above."


def test_a_long_trend_is_summarised_by_average_first_latest_and_year():
    months = [("2025-01-06", 10.0), ("2025-06-02", 20.0)] + [(f"2026-{m:02d}-01", 30.0 + 4 * m) for m in range(1, 12)]
    points = [{"wave_date": d, "pct": p, "base_n": 400} for d, p in months]   # 13 waves: more than SERIES
    shown = ask_agent.show_trend({"qcode": "q4", "family": "CSI-US", "question": "Food retailers?", "answers": {"Walmart": points}})
    assert "13 waves 2025-01-06 to 2026-11-01" in shown
    assert "- Walmart: 48.0% average of 13 waves (by year 2025 15.0, 2026 54.0; first 2025-01-06 10.0; latest 2026-11-01 74.0)" in shown
    short = ask_agent.show_trend({"qcode": "q4", "family": "CSI-US", "question": "Food retailers?", "answers": {
        "Walmart": points[:2], "Aldi": [{"wave_date": "2025-06-02", "pct": 5.0, "base_n": 400}]}})
    assert short.endswith("waves: 2025-01-06, 2025-06-02\n- Walmart: 15.0% average; by wave 10.0, 20.0\n- Aldi: 5.0% average; by wave -, 5.0")
