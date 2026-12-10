"""Checks scripts/ask_score.py, Ask CIP's final-answer scorer, on made-up answers. It must catch a figure that the answer's
own data does not hold, a wrong survey question, wrong weeks and a missing group. It must pass a right answer, and every
case in scripts/ask_natural.yml must be well formed. Run with the rest of the suite (pytest from the repo root)."""
import gzip
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ask_score  # noqa: E402

INDEX = SimpleNamespace(docs={"CSI-US/tracker/Q4#1": {"waves": 268, "last": "2026-11-23"}})


def answer(**changes) -> dict:
    """A right two-wave answer: Walmart then Amazon, the latest on 23 Nov 2026, by generation."""
    found = {"mode": "figures", "understood": "reader", "unsure": False,
             "headline": "Walmart leads on 23 Nov 2026 at 66.1%, up 1.2 pts from 64.9%, ahead of Amazon (26.2%).",
             "answer": "From “Which retailers in the past 12 months?” 66.1% said Walmart (267 of 404 respondents).",
             "points": ["$25,000 - $49,999 37.9%"], "layout": {"cards": [{"value": "39.9 pts"}]},
             "table": {"head": ["Answer", "16 Nov 2026", "23 Nov 2026"],
                       "rows": [["Walmart", 64.9, 66.1], ["Amazon", 25.0, 26.2], ["$25,000 - $49,999", 30.0, 37.9]],
                       "bases": [400, 404], "cell_bases": [[400, 404], [400, 404], [400, 404]]},
             "scope": {"period": "16 Nov 2026 – 23 Nov 2026", "waves": 2, "base": 404},
             "sources": [{"key": "CSI-US/tracker/Q4#1"}], "plan": {"cuts": {"generation": "all"}}}
    return {**found, **changes}


def test_every_stated_figure_is_traced_to_the_answers_own_data():
    assert ask_score.untraced(answer()) == []   # labels with numbers, quoted wording and dates are not figures
    invented = answer(headline="Walmart leads at 71.0%, up 3.3 pts.", answer="66.1% said Walmart (300 of 404 respondents).")
    assert ask_score.untraced(invented) == ["71.0%", "3.3 pts", "300 of 404"]
    assert ask_score.untraced({"mode": "none", "answer": "No survey asks 12%."}) == []
    portal = {"mode": "figures", "headline": "Walmart: 72.9% (1,174 of 1,611).", "tiles": [{"value": "72.9%", "note": "1,174 of 1,611 respondents"}]}
    assert ask_score.untraced(portal) == []


def test_the_question_weeks_and_group_are_each_checked():
    turn = {"q": "Top food retailers this week vs last by generation", "expect": ["CSI-US/tracker/Q4#"], "period": "two", "cut": "generation"}
    assert ask_score.check_natural(turn, answer(), INDEX) == []
    assert ask_score.key_ok("CSI-US/tracker/Q4", ["CSI-US/tracker/Q4#"]) and not ask_score.key_ok("CSI-US/tracker/Q41", ["CSI-US/tracker/Q4#"])
    assert ask_score.check_natural({**turn, "expect": ["CSI-US/tracker/Q5#"]}, answer(), INDEX)[0].startswith("question:")
    assert ask_score.check_natural({**turn, "period": "all"}, answer(), INDEX) == ["weeks: 2 of 268 waves for 'all'"]
    assert ask_score.check_natural({**turn, "period": "recent"}, answer(scope={"period": "23 Nov 2026", "waves": 1}), INDEX)[0].startswith("weeks:")
    assert ask_score.check_natural(turn, answer(plan={"cuts": {}}), INDEX) == ["group: not by generation"]
    assert ask_score.check_natural({**turn, "period": "latest"}, answer(), INDEX)[0].startswith("weeks:")   # two waves, not one
    since_2020 = answer(scope={"period": "28 Dec 2020 – 23 Nov 2026", "waves": 268})
    assert ask_score.check_natural({**turn, "period": "year"}, since_2020, INDEX)[0].startswith("weeks:")
    assert ask_score.check_natural({"expect": ["none"]}, {"mode": "none"}, INDEX) == []
    assert ask_score.check_natural({"expect": ["page:/sectors"]}, {"mode": "figures", "link": {"to": "/sectors"}}, INDEX) == []
    assert ask_score.verdict(["question: x"], answer()) == "wrong" and ask_score.verdict(["no answer"], {"mode": "choose"}) == "asked back"


def test_a_named_group_must_be_the_answers_not_only_its_kind():
    women = {"q": "and among women", "expect": ["CSI-US/tracker/Q4#"], "cut": "gender", "group": ["women"]}   # ChatGPT's review
    men = answer(plan={"cuts": {"gender": ["Male"]}}, headline="Among men, Walmart led at 66.1%.", answer="66.1% of men said Walmart.")
    assert ask_score.check_natural(women, men, INDEX) == ["group: not about women"]
    assert ask_score.check_natural(women, {**men, "plan": {"cuts": {"gender": ["Female"]}}, "headline": "Among women, Walmart led."}, INDEX) == []
    by_gender = answer(plan={"cuts": {"gender": "all"}}, table={"head": ["Answer", "Male", "Female"], "rows": [["Walmart", 61.0, 66.1]]})
    assert ask_score.check_natural({**women, "group": ["men", "women"]}, by_gender, INDEX) == []
    agent = {**by_gender, "plan": {"cuts": ["gender"]}, "understood": "agent"}   # the agent lists the cuts it read
    assert ask_score.check_natural({**women, "group": ["men", "women"]}, agent, INDEX) == []
    assert ask_score.check_natural(women, {**men, "plan": {"cuts": ["gender"]}}, INDEX) == ["group: not about women"]


def test_an_answer_with_a_table_and_no_chart_is_read_from_its_table():
    trend = {"mode": "figures", "chart": None, "table": {"head": ["Answer", "first", "latest", "2026-11-16", "2026-11-23"], "rows": [["Walmart", 1, 2, 3, 4]]}}
    groups = {"mode": "figures", "chart": None, "table": {"head": ["Answer", "Male", "Female"], "rows": [["A", 1, 2], ["B", 1, 2], ["C", 1, 2]]}}
    assert ask_score.chart_of(trend)["chart"]["type"] == "line" and ask_score.chart_of(groups)["chart"]["type"] == "bar"
    assert len(ask_score.chart_of(groups)["chart"]["series"]) == 2 and len(ask_score.chart_of(groups)["chart"]["categories"]) == 3
    assert ask_score.chart_of({"mode": "none", "chart": None, "table": None})["chart"] is None   # nothing to read


def test_wrong_rates_count_only_the_replies_that_gave_figures(capsys):
    row = {"set": "natural", "group": "g", "id": "a", "turn": 1, "q": "q", "problems": [], "untraced": [],
           "understood": "reader", "unsure": False, "route": "pipeline_direct"}
    ask_score.report([{**row, "verdict": "right", "mode": "figures"}, {**row, "verdict": "wrong", "mode": "figures", "problems": ["question: x"]},
                      {**row, "verdict": "right", "mode": "none"}])   # a right refusal is no figure reply
    shown = capsys.readouterr().out
    assert "1 of 2 (50.0%)" in shown and "1 of 2 figure replies given as sure" in shown


@pytest.mark.parametrize("agent", [False, True])
def test_saved_rows_and_report_distinguish_answer_routes(agent, monkeypatch, tmp_path, capsys):
    from api import main

    cases = [{"id": name, "turns": [{"q": name, "expect": [expect]}]} for name, expect in [
        ("guide", "page:/sectors"), ("answer", "CSI-US/tracker/Q4#"), ("fallback", "CSI-US/tracker/Q5#")]]
    portal = {"mode": "none", "understood": "portal", "link": {"to": "/sectors"}}
    monkeypatch.setattr(ask_score, "load", lambda _: cases)
    monkeypatch.setattr(ask_score.ask_portal, "answer", lambda question, *_: portal if question == "guide" else None)
    monkeypatch.setattr(ask_score, "agent_turn", lambda _, question, *args: answer(understood="agent") if question == "answer" else None)
    monkeypatch.setattr(ask_score.assistant, "ask", lambda *args: answer())
    monkeypatch.setattr(ask_score.ask_index, "Index", lambda *args: INDEX)
    monkeypatch.setattr(ask_score.ask_golden, "add_isolated_vectors", lambda _: None)
    monkeypatch.setattr(main, "read_ask_index", lambda: (INDEX, []))
    monkeypatch.setenv("CIP_ASK_BUDGET_USD", "0")
    for module, names in [(ask_score.ask_index, ("LEARNED",)), (ask_score.assistant, ("LEARNED",)),
                          (ask_score.ask_model, ("SPEND", "READINGS", "call"))]:
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name))
    (tmp_path / "waves.json.gz").write_bytes(gzip.compress(b"[]"))
    output = tmp_path / "score.json"
    arguments = ["ask_score.py", "--published", str(tmp_path), "--sets", "natural", "--out", str(output)]
    monkeypatch.setattr(sys, "argv", arguments + (["--agent", "mock"] if agent else []))

    monkeypatch.setattr(ask_score.logging, "disable", lambda level: None)   # main() mutes logging for the whole test run
    assert ask_score.main() == 0
    rows = json.loads(output.read_text())
    routes = ["portal_bypass", "agent_served", "pipeline_fallback"] if agent else ["portal_bypass", "pipeline_direct", "pipeline_direct"]
    assert [r["route"] for r in rows] == routes
    assert [r["fallback"] for r in rows] == [False, False, agent]
    assert [r["verdict"] for r in rows] == ["right", "right", "wrong"]
    assert [json.loads(line) for line in output.with_suffix(".rows.jsonl").read_text().splitlines()] == rows
    lines = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["all", "3", "2", "1", "0", "0", "1", "of", "2", "(50.0%)"] in lines
    assert ["portal", "bypass", "1", "1", "0", "0", "0", "0", "of", "0", "(0.0%)"] in lines
    if agent:
        assert ["agent", "served", "1", "1", "0", "0", "0", "0", "of", "1", "(0.0%)"] in lines
        assert ["pipeline", "fallback", "1", "0", "1", "0", "0", "1", "of", "1", "(100.0%)"] in lines
    else:
        assert ["pipeline", "direct", "2", "1", "1", "0", "0", "1", "of", "2", "(50.0%)"] in lines


def test_the_label_sets_are_well_formed():
    for name in ("ask_natural.yml", "ask_conversations.yml"):
        cases = yaml.safe_load((Path(ask_score.ROOT) / "scripts" / name).read_text())
        assert len({c["id"] for c in cases}) == len(cases)
        for turn in (t for c in cases for t in c["turns"]):
            assert turn["q"].strip() and turn["expect"] and turn.get("period", "any") in ("any", "latest", "recent", "all", "year", "two")
            assert all(e == "none" or e.startswith("page:/") or ("/" in e and ":" not in e) for e in turn["expect"]), turn
            assert all(isinstance(g, str) and g.strip() for g in turn.get("group", [])), turn


def test_the_bakeoff_keeps_an_agent_answer_only_when_the_page_would_show_it(monkeypatch):
    from api import ask_agent, main   # review of 30 Nov 2026: refusals and slow answers were credited to the agent
    import asyncio
    kept = {"answer": "Walmart led at 60.0%.", "mode": "figures", "understood": "agent"}

    def agent(reply, seconds=0.0):
        async def answer(messages, who, **options):
            await asyncio.sleep(seconds)
            return reply
        monkeypatch.setattr(ask_agent, "answer", answer)
    agent(kept)
    assert ask_score.agent_turn([], "Top food retailers?", {}, "gpt-5-mini", False, "US") == kept
    agent({**kept, "answer": ask_agent.REFUSAL})
    assert ask_score.agent_turn([], "Top food retailers?", {}, "gpt-5-mini", False, "US") is None   # the page answers with its own path
    agent({**kept, "understood": "portal"})
    assert ask_score.agent_turn([], "How is the data weighted?", {}, "gpt-5-mini", False, "US") is None
    monkeypatch.setattr(main, "AGENT_SECONDS", 0.01)
    agent(kept, seconds=0.2)
    assert ask_score.agent_turn([], "Top food retailers?", {}, "gpt-5-mini", False, "US") is None   # too slow for the page
