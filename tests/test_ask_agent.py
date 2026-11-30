"""Ask CIP's agent mode (api/ask_agent.py) with a fake model (no network): the tool loop (a tool call answered, the person's
access kept, the round limit), the number guard (figures only by reference and put in by code; a typed figure, an unknown
reference, an invented survey_id or code, or a wrong direction rewritten once, then refused), the memory a follow-up sees,
the answer shape scripts/ask_score.py reads, a trend in api/mcp.py's new shape, and api/ask_model.py's route for a bakeoff model."""
import asyncio
import json

import pytest

from api import ask_agent, ask_model, main, mcp

ANALYST = {"email": "ana@coresight.com", "features": ["search", "explorer", "trends", "crosstab"]}
RESULTS = {"survey_id": 7, "title": "Shopping and Spending", "wave_date": "2026-11-23", "qcode": "q4",
           "question": "Which retailers have you bought food from?", "groups": [{"group": "", "base_n": 400, "bases": {"Total": 400},
           "rows": [{"answer": "Walmart", "Total": 60.0, "prior_week": 59.0, "last_year": 58.0, "significant_vs_prior": False}]}]}
ASK = [{"role": "user", "content": "Top food retailer?"}]
TREND = {"qcode": "q4", "codes": ["q4"], "family": "CSI-US", "question": "Which retailers have you bought food from?", "by": None,
         "range": {"from": "2025-01-06", "to": "2026-11-23", "waves": 60},
         "summary": {"Walmart": {"Total": {"first": ["2025-01-06", 10.0, 400], "latest": ["2026-11-23", 74.0, 410],
                                           "highest": ["2026-11-23", 74.0, 410], "lowest": ["2025-01-06", 10.0, 400],
                                           "change": 64.0, "waves": 60}}},
         "waves": ["2026-11-16", "2026-11-23"], "survey_ids": [70, 71], "bases": {"Total": [405, 410]},
         "series": {"Walmart": {"Total": [None, 74.0]}}, "older_end": "2026-11-09", "left_out": ["Aldi"]}   # api/mcp.py fit_trend's shape


class FakeIndex:
    docs = {"CSI-US/tracker/q4": {"surveys": [6, 7], "codes": ["Q4", "q4"], "family": "CSI-US", "study_type": "tracker", "qcode": "q4",
                                  "last": "2026-11-23", "parts": ["p1"]}}
    parts = {"p1": {"qcode": "q4", "keep": (6, 7)}}   # api/mcp.py question_key reads these, as on the real index
    waves = {sid: {"survey_id": sid, "survey_family": "CSI-US", "study_type": "tracker"} for sid in (6, 7)}
    country = {6: "US", 7: "US"}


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
    monkeypatch.setattr(ask_model, "ready", lambda name=None: True)
    monkeypatch.setattr(mcp, "list_waves", newest)
    monkeypatch.setattr(main, "ask_index", index)
    return asked, replies


@pytest.fixture()
def q4(monkeypatch):
    """question_results answers with RESULTS: Total base [F1], Walmart [F2], its prior week [F3] and last year [F4]."""
    async def results(who, survey_id, qcode, weighted=False):
        return RESULTS
    monkeypatch.setitem(mcp.CALLS, "question_results", results)


def tool_call(name, **arguments):
    return {"content": None, "tool_calls": [{"id": f"call_{name}", "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def test_a_tool_call_is_answered_and_its_references_are_put_in(model, q4):
    asked, replies = model
    replies += [tool_call("question_results", survey_id=7, qcode="q4"),
                {"content": "Walmart led at [F2], up [F2-F3] on the week (code q4, survey_id 7, base [F1])."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert found["answer"] == "Walmart led at 60.0%, up +1.0 pts on the week (code q4, survey_id 7, base n=400)."
    assert found["tools"] == [{"name": "question_results", "arguments": '{"survey_id": 7, "qcode": "q4"}', "error": False}]
    assert len(asked) == 2 and found["usd"] > 0
    tool_reply = asked[1]["messages"][-1]
    assert tool_reply["role"] == "tool"
    assert "Everyone: base n=400 [F1]\n- Walmart: 60.0% [F2] (prior week 59.0% [F3], last year 58.0% [F4])" in tool_reply["content"]


def test_a_figures_answer_has_every_field_the_scorer_reads(model, q4):
    asked, replies = model
    replies += [tool_call("question_results", survey_id=7, qcode="q4", cuts=True), {"content": "Walmart led at [F2]."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert (found["mode"], found["understood"], found["unsure"], found["headline"]) == ("figures", "agent", False, "Walmart led at 60.0%.")
    assert found["sources"] == [{"id": "S1", "key": "CSI-US/tracker/q4", "qcode": "q4", "question": "Which retailers have you bought food from?",
                                 "name": "", "family": "CSI-US", "survey_id": 7, "wave_date": "2026-11-23", "waves": 1,
                                 "link": "/w/7/questions/q4"}]
    assert found["scope"] == {"country": "US", "period": "23 Nov 2026", "waves": 1, "base": 400}
    assert found["table"] == {"head": ["Answer", "Total", "prior week", "last year"], "rows": [["Walmart", 60.0, 59.0, 58.0]],
                              "bases": [400, 0, 0], "cell_bases": [[400, None, None]]}
    assert found["plan"] == {"cuts": ["gender", "generation"], "groups": []} and found["chart"] is None


@pytest.mark.parametrize("wrong, problem", [
    ("Walmart led with 61.0%.", 'typed figure "61.0%"'),   # no figure read is 61.0% (60.0% would become [F2])
    ("Walmart led at [F9].", "no figure [F9]"),
    ("Walmart led at [F2] (survey_id 99).", "survey_id 99 is in no tool result"),
    ("Walmart led at [F2] (code Q99).", "code Q99 is in no tool result"),
    ("Walmart fell from [F3] to [F2].", '"fell" does not fit from [F3] to [F2]'),
])
def test_a_wrong_answer_is_rewritten_once_told_why(model, q4, wrong, problem):
    asked, replies = model
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": wrong}, {"content": "Walmart led at [F2]."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert len(asked) == 3 and asked[2]["tool_choice"] == "auto"   # the rewrite may fetch a figure it lacks
    assert asked[2]["messages"][-2] == {"role": "assistant", "content": wrong}
    assert asked[2]["messages"][-1]["role"] == "user" and problem in asked[2]["messages"][-1]["content"]
    assert found["mode"] == "figures" and found["answer"] == "Walmart led at 60.0%."


def test_a_rewrite_may_fetch_the_figures_its_answer_cited(model, q4):
    asked, replies = model   # "no i meant online" cited figures this turn never read (30 Nov 2026)
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led at [F9]."},
                tool_call("question_results", survey_id=6, qcode="q4"), {"content": "Walmart led at [F6]."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert "no figure [F9]" in asked[2]["messages"][-1]["content"] and asked[2]["tool_choice"] == "auto"
    assert found["mode"] == "figures" and found["answer"] == "Walmart led at 60.0%."


def test_the_first_round_must_call_a_tool(model, q4):
    asked, replies = model   # "I don't have access to the survey data…" with no tool called (30 Nov 2026)
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led at [F2]."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert asked[0]["tool_choice"] == "required" and asked[1]["tool_choice"] == "auto"
    assert found["mode"] == "figures" and found["answer"] == "Walmart led at 60.0%."


def test_a_second_wrong_answer_is_a_refusal_not_an_unchecked_answer(model, q4):
    asked, replies = model
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led with 61.0%."},
                {"content": "Walmart led with 61.0%, as said."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert len(asked) == 3 and found["mode"] == "none" and "could not answer this reliably" in found["answer"]
    assert found["sources"] == [] and found["table"] is None and found["rejected"]


def test_a_follow_up_sees_the_earlier_turns_codes_and_survey_ids(model, q4):
    asked, replies = model
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led at [F2] (code q4, survey_id 7)."}]
    first = asyncio.run(ask_agent.answer(ASK, ANALYST))
    said, facts = first["memory"].split(ask_agent.MEMORY)
    assert said == first["answer"] and json.loads(facts) == [{
        "tool": "question_results", "arguments": {"survey_id": 7, "qcode": "q4", "weighted": False}, "survey_ids": [7], "codes": ["q4"],
        "waves": ["2026-11-23"], "question": "Which retailers have you bought food from?"}]
    assert "60.0" not in facts   # ids only, never a figure
    asked.clear()
    replies += [tool_call("question_results", survey_id=7, qcode="q4", cuts=True), {"content": "For code q4 (survey_id 7) among women: which wave?"}]
    found = asyncio.run(ask_agent.answer([*ASK, {"role": "assistant", "content": first["memory"]},
                                          {"role": "user", "content": "and among women"}], ANALYST))
    assert asked[0]["messages"][2] == {"role": "assistant", "content": first["memory"]}
    assert found["mode"] == "choose" and found["answer"].startswith("For code q4 (survey_id 7)")   # the earlier ids pass the guard


def test_a_portal_answer_comes_back_as_the_ask_page_shows_it(model, monkeypatch):
    asked, replies = model

    async def portal(who, question):
        return {"answer": "Figures are weighted by gender, age and region.", "link": {"to": "/methodology", "label": "Methodology"}}
    monkeypatch.setitem(mcp.CALLS, "portal_help", portal)
    replies += [tool_call("portal_help", question="How does weighting work?"), {"content": "See the page, 100% sure."}]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "How does weighting work?"}], ANALYST))
    assert asked[1]["messages"][-1]["content"] == "Figures are weighted by gender, age and region.\nPage: Methodology (/methodology)"
    assert len(asked) == 2   # the model's own line is neither shown nor rewritten: the portal's checked words are
    assert (found["mode"], found["understood"], found["answer"]) == ("none", "portal", "Figures are weighted by gender, age and region.")
    assert found["link"] == {"to": "/methodology", "label": "Methodology"}


def test_a_plans_figures_are_cited_like_any_other(model, monkeypatch):
    asked, replies = model

    async def plan(who, plan, family="CSI-US"):
        return {"family": "CSI-US", "weighting": "unweighted", "left_out": 0, "rows": [
            {"when": "2026-11-23", "label": "Uses GLP-1", "group": "Gen Z", "pct": 12.5, "n": 10, "base": 80},
            {"label": "change", "points": -2.0, "p": 0.04}]}
    monkeypatch.setitem(mcp.CALLS, "run_plan", plan)
    replies += [tool_call("run_plan", plan={"waves": ["2026-11-23"], "ask": {"q": "G1", "is": ["Yes"]}}),
                {"content": "Among Gen Z, [F1] use GLP-1 (base [F2]), down [F3]."}]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "Gen Z on GLP-1?"}], ANALYST))
    assert "- 2026-11-23 Gen Z · Uses GLP-1: 12.5% [F1], base n=80 [F2]\n- change: -2.0 pts [F3] (p 0.04)" in asked[1]["messages"][-1]["content"]
    assert found["answer"] == "Among Gen Z, 12.5% use GLP-1 (base n=80), down -2.0 pts."
    assert found["scope"]["period"] == "23 Nov 2026" and found["scope"]["base"] == 80


def test_the_tools_keep_the_persons_access(model):
    asked, replies = model
    replies.append(tool_call("question_results", survey_id=7, qcode="q4"))   # the real connector function, no Explorer
    found = asyncio.run(ask_agent.answer(ASK, {**ANALYST, "features": ["search"]}))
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
    assert len(asked) == 3 and [a["tool_choice"] for a in asked] == ["required", "auto", "none"]
    assert found["answer"] == "No survey asks this." and found["mode"] == "none" and len(found["tools"]) == 2
    assert searched == ["election"] and asked[2]["messages"][-2]["content"] == "Same call as before: its result is above."
    assert asked[2]["messages"][-1] == {"role": "system", "content": ask_agent.LAST_ROUND}   # told to answer, not to say "no access"


def test_a_trend_shows_its_whole_range_then_its_newest_waves():
    assert ask_agent.show_trend(TREND) == (
        "q4 (CSI-US, unweighted): Which retailers have you bought food from?\n60 waves 2025-01-06 to 2026-11-23\n"
        "- Walmart: first 2025-01-06 10.0%, latest 2026-11-23 74.0%, highest 2026-11-23 74.0%, lowest 2025-01-06 10.0%; "
        "change +64.0 pts over 60 waves\nby wave: 2026-11-16, 2026-11-23\n- Walmart: -, 74.0%\n"
        "left out (read them with answers): Aldi\nolder waves: end=2026-11-09")


def test_a_trend_answer_cites_its_change_and_its_scope_spans_every_wave(model, monkeypatch):
    asked, replies = model

    async def trend(who, survey_id, qcode, **options):
        return TREND
    monkeypatch.setitem(mcp.CALLS, "question_trend", trend)
    replies += [tool_call("question_trend", survey_id=7, qcode="q4"), {"content": "Walmart fell [F5] since the start."},
                {"content": "Walmart rose [F5] since the start, to [F2] (survey_id 7)."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert '"fell" does not fit [F5]' in asked[2]["messages"][-1]["content"]
    assert found["answer"] == "Walmart rose +64.0 pts since the start, to 74.0% (survey_id 7)."
    assert found["scope"] == {"country": "US", "period": "6 Jan 2025 – 23 Nov 2026", "waves": 60, "base": 410}
    assert found["table"]["head"] == ["Answer", "first", "latest", "highest", "lowest", "2026-11-23"]
    assert found["table"]["rows"] == [["Walmart", 10.0, 74.0, 74.0, 10.0, 74.0]]   # the change's two ends on one row


def test_an_answer_asks_the_model_it_is_given(model):
    asked, replies = model
    asyncio.run(ask_agent.answer(ASK, ANALYST, model="gemini-2.5-flash-lite"))
    assert asked[0]["model"] == "gemini-2.5-flash-lite" and asked[0]["max_tokens"] == 500


def test_a_bakeoff_model_goes_to_its_own_endpoint_under_the_shared_cap(monkeypatch):
    monkeypatch.setattr(ask_model, "gemini", lambda: False)
    assert not ask_model.ready("gemini-2.5-flash-lite")   # no GEMINI_API_KEY (tests/conftest.py blanks it)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-for-test")
    assert ask_model.route("gemini-2.5-flash-lite") == (ask_model.GEMINI_URL, "fake-for-test")
    assert ask_model.route("gpt-4o-mini")[0] == ask_model.route()[0] == "https://api.openai.com/v1"
    assert ask_model.ready("gemini-2.5-flash-lite")
    monkeypatch.setenv("CIP_ASK_BUDGET_USD", "0")
    assert not ask_model.ready("gemini-2.5-flash-lite")   # priced, so the month's cap holds it
    assert ask_model.reply_settings("gpt-5-mini", 500) == {"max_completion_tokens": 2500, "reasoning_effort": "minimal"}
    monkeypatch.setenv("NVIDIA_API", "fake-nvidia")   # the name the user's .env uses
    assert ask_model.route("z-ai/glm-5.2") == (ask_model.NVIDIA_URL, "fake-nvidia")
    assert ask_model.ready("z-ai/glm-5.2") and ask_model.charge("z-ai/glm-5.2", 1000, 100) == 0.0   # free, never capped


def test_a_one_cut_crosstab_names_each_group():
    shown = ask_agent.show_crosstab({"qcode": "q4", "by": ["gender"], "columns": ["v1", "item_label", "option_label", "base_n", "n", "pct"],
                                     "rows": [["Female", None, "Walmart", 200, 120, 60.0], ["Male", None, "Walmart", 200, 100, 50.0]]})
    assert shown == "q4 by gender; bases: Female n=200, Male n=200\n- Walmart: Female 60.0%, Male 50.0%"


def test_every_reply_of_any_mode_has_every_field_the_page_reads(model, q4, monkeypatch):
    asked, replies = model   # ChatGPT's review, 30 Nov 2026: a clarification without suggestions crashed Ask.tsx Reply
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Do you mean food or nonfood retailers?"}]
    choose = asyncio.run(ask_agent.answer(ASK, ANALYST))
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led at [F2]."}]
    figures = asyncio.run(ask_agent.answer(ASK, ANALYST))
    monkeypatch.setattr(ask_model, "ready", lambda name=None: False)
    off = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert (choose["mode"], figures["mode"], off["mode"], off["answer"]) == ("choose", "figures", "none", "")
    page = {"answer": str, "headline": str, "no_source": bool, "mode": str, "sources": list, "suggestions": list}   # api.ts Answer
    for found in (choose, figures, off):
        assert all(isinstance(found[k], t) for k, t in page.items()) and "chart" in found and "table" in found
    assert set(figures["sources"][0]) >= {"id", "key", "survey_id", "wave_date", "qcode", "question", "family", "waves", "link"}


def figure(value, row, group="", day="2026-11-23", kind="share", column=None):
    return {"value": value, "kind": kind, "row": row, "column": column or group or "Total", "dates": (day,) if day else (),
            "waves": 1, "base": 200, "read": {}, "qcode": "q4", "group": group}


def test_a_figure_under_another_figures_group_answer_or_date_is_refused():
    figures = [figure(58.0, "Walmart", "Male"), figure(62.0, "Walmart", "Female"), figure(40.0, "Amazon"),
               figure(60.0, "Walmart"), figure(59.0, "Walmart", day="2026-11-16")]

    def problems(text):
        return ask_agent.mislabelled(text, figures)
    assert problems("Among women, the share was [F1].") == ["[F1] is Walmart · Male · 23 Nov 2026, not Female"]
    assert problems("Among women, the share was [F2]; men [F1].") == problems("Women [F2] were ahead of men [F1].") == []
    assert problems("Among women, Walmart was at [F1].")   # the right answer under the wrong group
    assert problems("Among women, Walmart was at [F4].")   # everyone's figure is no group's
    assert problems("Amazon led at [F4].") and problems("Walmart led at [F4], ahead of Amazon at [F3].") == []
    assert problems("On 16 Nov 2026, Walmart was at [F4].") and problems("On 16 Nov 2026, Walmart was at [F5].") == []
    assert ask_agent.problems_in("Among women, the share was [F1].", figures, {"survey_ids": set(), "codes": set()})
    # the variants the check of ChatGPT's claim found still open (30 Nov 2026): a list carries its group, a group the turn
    # never read is still a group, and the prior week is not this year's
    assert ask_agent.render("Among women, Walmart led at [F2], followed by Amazon at [F1].", figures) == \
        "Among women, Walmart led at 62.0%, followed by Amazon at 58.0% (Male)."   # a later figure shows its own group
    assert ask_agent.mislabelled("Among women, the share was [F1].", [figure(60.0, "Walmart")])   # only everyone's read
    prior = [figure(59.0, "Walmart", day=None, column="prior week")]
    assert ask_agent.mislabelled("Last year Walmart was at [F1].", prior) and not ask_agent.mislabelled("The week before, Walmart was at [F1].", prior)
    unknown = [{**figure(-2.0, "change", kind="change"), "group": None}]   # a plan's change: no group given, not judged
    assert not ask_agent.mislabelled("Among Gen Z, down [F1].", unknown)


def test_a_share_no_words_name_shows_its_own_answer_and_group():
    figures = [figure(58.0, "Walmart", "Male"), figure(200, "base", "Male", kind="base")]
    assert ask_agent.render("The share was [F1] (base [F2]).", figures) == "The share was 58.0% (Walmart · Male) (base n=200)."
    assert ask_agent.render("Among men, Walmart was at [F1].", figures) == "Among men, Walmart was at 58.0%."
    assert ask_agent.render("Walmart was at [F1].", figures) == "Walmart was at 58.0% (Male)."   # a group's figure shows its group
    clothing = [figure(30.0, "Men's clothing")]   # a group word inside an answer's name is no group (review, 30 Nov 2026)
    assert not ask_agent.mislabelled("Men's clothing led at [F1].", clothing)
    assert ask_agent.plain("**Walmart** leads:\n- Amazon second\n### Note") == "Walmart leads:\nAmazon second\nNote"


def test_weighted_is_forced_on_every_tool_that_weighs_and_crosstab_is_refused(monkeypatch):
    called = []

    async def record(who, **args):
        called.append(args)
        return {"family": "CSI-US", "weighting": "weighted", "rows": []} if "plan" in args else RESULTS
    monkeypatch.setitem(mcp.CALLS, "question_results", record)
    monkeypatch.setitem(mcp.CALLS, "run_plan", record)
    asyncio.run(ask_agent.run_tool("question_results", json.dumps({"survey_id": 7, "qcode": "q4"}), ANALYST, [], True))
    asyncio.run(ask_agent.run_tool("run_plan", json.dumps({"plan": {"ask": {"q": "D28"}}}), ANALYST, [], True))
    assert called[0]["weighted"] is True and called[1]["plan"] == {"ask": {"q": "D28"}, "weighted": True}
    text, read = asyncio.run(ask_agent.run_tool("crosstab", json.dumps({"survey_id": 7, "qcode": "q4", "by": ["gender"]}), ANALYST, [], True))
    assert read is None and "no Census-weighted figures" in text
    asyncio.run(ask_agent.run_tool("question_results", json.dumps({"survey_id": 7, "qcode": "q4"}), ANALYST, [], False))
    assert called[2]["weighted"] is False   # unweighted unless the page's switch is on, whatever the model asked for


def test_the_market_and_weighting_reach_the_agents_instructions(model):
    asked, replies = model
    asyncio.run(ask_agent.answer(ASK, ANALYST, weighted=True, market="CN"))
    system = asked[0]["messages"][0]["content"]
    assert ask_agent.MARKETS["CN"] in system and ask_agent.WEIGHTED in system
    asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert ask_agent.MARKETS[None] in asked[-1]["messages"][0]["content"] and ask_agent.WEIGHTED not in asked[-1]["messages"][0]["content"]


def test_a_question_asking_for_weighted_figures_is_weighted_as_the_pipeline_reads_it(model):
    asked, replies = model
    asyncio.run(ask_agent.answer([{"role": "user", "content": "Census-weighted share buying online?"}], {**ANALYST, "features": [*ANALYST["features"], "weighted"]}))
    assert ask_agent.WEIGHTED in asked[0]["messages"][0]["content"]
    asyncio.run(ask_agent.answer([{"role": "user", "content": "Census-weighted share buying online?"}], ANALYST))   # no weighted feature
    assert ask_agent.WEIGHTED not in asked[-1]["messages"][0]["content"]
    asyncio.run(ask_agent.answer([{"role": "user", "content": "unweighted share buying online?"}], ANALYST))
    assert ask_agent.WEIGHTED not in asked[-1]["messages"][0]["content"]


def test_the_prior_week_and_last_year_carry_their_own_waves(model, monkeypatch):
    asked, replies = model   # "vs last week" from one result spans two dated waves (api/mcp.py prior_wave_date)
    async def results(who, survey_id, qcode, weighted=False):
        return {**RESULTS, "prior_wave_date": "2026-11-16", "last_year_wave_date": "2025-11-24"}
    monkeypatch.setitem(mcp.CALLS, "question_results", results)
    replies += [tool_call("question_results", survey_id=7, qcode="q4"), {"content": "Walmart led at [F2], against [F3] the week before."}]
    found = asyncio.run(ask_agent.answer(ASK, ANALYST))
    assert found["scope"]["waves"] == 2 and found["scope"]["period"] == "16 Nov 2026 – 23 Nov 2026"


def test_a_total_of_two_answers_is_added_by_code_and_an_unknown_reference_is_refused():
    worse = [figure(15.6, "Much worse"), figure(22.8, "Somewhat worse"), figure(200, "base", kind="base")]   # manager's sample, 30 Nov 2026
    assert ask_agent.render("[F1+F2] said worse.", worse) == "38.4% (Much worse + Somewhat worse) said worse."
    assert ask_agent.render("Much worse + Somewhat worse: [F1+F2].", worse) == "Much worse + Somewhat worse: 38.4%."
    assert not ask_agent.problems_in("Much and somewhat worse together: [F1+F2].", worse, {"survey_ids": set(), "codes": set()})
    assert ask_agent.problems_in("Total [F1+F3].", worse, {"survey_ids": set(), "codes": set()}) == ["[F1+F3] is not a total of two shares"]
    assert ask_agent.problems_in("Net [F11+F1+F2].", worse, {"survey_ids": set(), "codes": set()})[0].startswith('"[F11+F1+F2]" is not a reference')


def test_a_typed_figure_that_is_exactly_one_read_figure_becomes_its_reference():
    figures = [figure(15.8, "Walmart"), figure(81.9, "Target"), {**figure(0.5, "Walmart", kind="change"), "column": "change"},
               figure(15.8, "Amazon", "Female")]
    assert ask_agent.adopt("Target was 81.9%, up 0.5 pts.", figures) == "Target was [F2], up [F3]."   # gpt-5-mini typed them (30 Nov 2026)
    assert ask_agent.adopt("Walmart was 15.8%.", figures) == "Walmart was [F1]."   # two figures are 15.8%: the one the sentence names
    assert ask_agent.adopt("It was 15.8%.", figures) == "It was 15.8%."   # still two, none named: left typed, so refused
    assert ask_agent.adopt("It was 42.0%.", figures) == "It was 42.0%."   # no such figure: refused, never guessed
    assert ask_agent.adopt("Target 81.9% [F2] led.", figures) == "Target [F2] led."   # typed beside its reference: one figure


def test_correct_sentences_pass_and_the_true_subject_is_shown(model):
    # the review of 30 Nov 2026: labels after their figure, or named for an earlier one, refused correct sentences
    men, women, walmart, target = figure(58.0, "Walmart", "Male"), figure(62.0, "Walmart", "Female"), figure(60.0, "Walmart"), figure(40.0, "Target")
    prior, year = figure(59.0, "Walmart", day="2026-11-16", column="prior week"), figure(52.0, "Walmart", day="2025-11-24", column="last year")
    first = figure(10.0, "Walmart", day="2025-01-06")
    figures = [men, women, walmart, target, prior, year, first]
    for sentence in ("[F1] of men and [F2] of women chose Walmart.", "[F3] chose Walmart and [F4] chose Target.",
                     "Walmart was at [F3], up from [F5] the week before and [F6] a year ago.",
                     "Among women, Walmart led at [F2], against [F3] overall.", "Walmart rose from [F7] on 6 Jan 2025 to [F3] on 23 Nov 2026."):
        assert ask_agent.mislabelled(sentence, figures) == [], sentence
    assert ask_agent.render("Among women:\n- Walmart: [F2]\n- Walmart overall: [F3]", figures).endswith("Walmart overall: 60.0%")
    assert ask_agent.render("Among women:\n- Walmart: [F2]\n- Target: [F4]", figures).endswith("Target: 40.0% (all adults)")
    assert ask_agent.render("Walmart led this week at [F6].", figures) == "Walmart led this week at 52.0% (last year)."
    assert ask_agent.mislabelled("Among women, the share was [F1].", figures)   # ChatGPT's own case is still refused


def test_a_typed_sign_back_to_back_references_and_a_repeat_render_cleanly():
    # the manager's 13 rerun (30 Nov 2026): "has fallen --11.1 pts … -11.1 pts" and "n=404n=404n=404"
    figures = [figure(30.7, "About the same"), figure(41.8, "About the same", day="2023-10-02"),
               figure(404, "Everyone", kind="base"), figure(403, "Everyone", kind="base"), figure(-11.1, "About the same", kind="change")]
    assert ask_agent.render("About the same has fallen -[F1-F2] since 2023-10-02.", figures) == "About the same has fallen -11.1 pts since 2023-10-02."
    assert ask_agent.render("About the same has fallen +[F5] since 2023-10-02 -[F5].", figures) == "About the same has fallen -11.1 pts since 2023-10-02."
    assert ask_agent.render("Bases [F3][F4].", figures) == "Bases n=404, n=403."
    assert ask_agent.render("About the same – [F1].", figures) == "About the same – 30.7%."   # a dash before a share stays


def test_a_period_named_must_be_a_figure_cited():
    # the manager's 13 at minimal reasoning (30 Nov 2026): "gaining vs last year: 66.1% vs 40.5%", the 40.5% from Dec 2020
    now, first = figure(66.1, "Walmart"), figure(40.5, "Walmart", day="2020-12-28")
    year, trend_year = figure(63.8, "Walmart", day="2025-11-24", column="last year"), figure(63.8, "Walmart", day="2025-11-24")
    plans, KNOWN = figure(37.9, "Spend more than last year"), {"survey_ids": set(), "codes": set()}
    assert any("last year" in p for p in ask_agent.problems_in("Walmart is gaining vs last year: [F1] vs [F2].", [now, first], KNOWN))
    for figures in ([now, year], [now, trend_year]):   # its comparison column, or a trend's wave a year before
        assert ask_agent.problems_in("Walmart is gaining vs last year: [F1] vs [F2].", figures + [None], KNOWN) == []   # an empty slot too
    assert ask_agent.problems_in("Spend more than last year: [F1].", [plans], KNOWN) == []   # the answer's own words


def test_a_picked_survey_question_is_answered_by_asks_own_code(model, monkeypatch):
    # 30 Nov 2026: the agent read "GLP-1 use since the beginning" and cited only the latest week; now it picks the
    # question and writes it out in full, and Ask's own path writes the answer, its period and chart (draw)
    asked, replies = model
    drawn = []

    def ask(question, index, shown, scope, quick, key, previous, previous_key, weighted, market, weights_allowed):
        drawn.append({"question": question, "quick": quick, "key": key})
        mode = "none" if "nothing" in question else "figures"
        return {"answer": "15.8% use a GLP-1 drug (12 Jan 2026 to 16 Nov 2026).", "mode": mode, "understood": "reader",
                "sources": [{"key": key}], "check": True}
    monkeypatch.setattr(ask_agent.assistant, "ask", ask)
    monkeypatch.setattr(ask_agent.access, "scope", lambda who: "*")
    replies += [tool_call("show_answer", survey_id=7, qcode="Q4", question="GLP-1 use since the survey began")]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "glp1 since the start"}], ANALYST))
    assert drawn == [{"question": "GLP-1 use since the survey began", "quick": True, "key": "CSI-US/tracker/q4"}]
    assert (found["understood"], found["asked_as"], found["check"]) == ("agent pick", "GLP-1 use since the survey began", False)
    assert len(asked) == 1 and main.agent_kept(found)   # the pick ends the turn: no further model reply
    assert '"tool": "show_answer"' in found["memory"]   # a follow-up can reuse its survey_id and code
    # no figures there, or a survey this person cannot see: the agent is told and writes the answer itself
    replies += [tool_call("show_answer", survey_id=7, qcode="Q4", question="nothing here"), {"content": "No survey asks this."}]
    found = asyncio.run(ask_agent.answer([{"role": "user", "content": "glp1 and nothing else"}], ANALYST))
    assert found["understood"] == "agent" and "found no figures" in asked[-1]["messages"][-1]["content"]
    assert asyncio.run(ask_agent.draw('{"survey_id": 99, "qcode": "Q4", "question": "x"}', ANALYST)) is None
    assert asyncio.run(ask_agent.draw('["not", "an", "object"]', ANALYST)) is None
