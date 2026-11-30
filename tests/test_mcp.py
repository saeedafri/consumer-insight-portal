"""The MCP connector (api/mcp.py) and API keys (shared/core/api_keys.py): JSON-RPC, keys kept as hashes, and each tool on
small made-up data: question_trend over every code a question was asked under (summary, pages, one cut, size cap),
search by question code, a crosstab by one cut, portal_help, and run_plan's checks and access."""
import asyncio
import gzip
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import ask_engine, main, mcp
from api.ask_index import Index
from api.signin import user
from shared.core import access, api_keys
from tests.test_assistant import question_file

ANALYST = {"email": "ana@coresight.com", "features": ["search", "explorer", "trends", "crosstab"]}


def client(monkeypatch):
    async def echo(who, query, limit=10):
        return {"who": who["email"], "query": query, "limit": limit}
    monkeypatch.setitem(mcp.CALLS, "search_questions", echo)
    app = FastAPI()
    app.include_router(mcp.router)
    app.dependency_overrides[user] = lambda: {"email": "ana@coresight.com"}
    return TestClient(app)


def test_the_connector_speaks_json_rpc(monkeypatch):
    c = client(monkeypatch)
    ask = lambda body: c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, **body}).json()
    assert ask({"method": "initialize", "params": {"protocolVersion": "2025-06-18"}})["result"]["capabilities"] == {"tools": {}}
    assert {t["name"] for t in ask({"method": "tools/list"})["result"]["tools"]} == set(mcp.CALLS)
    called = ask({"method": "tools/call", "params": {"name": "search_questions", "arguments": {"query": "tariffs"}}})
    assert '"who": "ana@coresight.com"' in called["result"]["content"][0]["text"]
    assert ask({"method": "tools/call", "params": {"name": "search_questions", "arguments": {"nope": 1}}})["result"]["isError"]
    assert ask({"method": "nope"})["error"]["code"] == -32601
    assert c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202


def test_an_api_key_is_kept_only_as_a_hash_and_can_be_revoked(tmp_path, monkeypatch):
    monkeypatch.setattr(api_keys, "FILE", tmp_path / "keys.yml")
    token = api_keys.new("Ana@Coresight.com", "Ana's Claude")
    assert api_keys.owner(token) == "ana@coresight.com" and token not in (tmp_path / "keys.yml").read_text()
    assert api_keys.owner("cip_wrong") is None and api_keys.owner("not-a-key") is None
    api_keys.save({})
    assert api_keys.owner(token) is None


QUESTION = "Which of these stores have you bought food from?"
DATES = ["2026-09-07", "2026-09-14", "2026-09-21", "2026-09-28", "2026-10-05"]
WALMART = [100, 120, 140, 160, 180]   # of 400 each wave: 25% rising to 45%; Aldi 10% throughout; GenZ half of Walmart's share


@pytest.fixture()
def index(tmp_path):
    """One question asked as OLD4 in the first two waves and as Q4 since: Ask's index joins them (api/ask_index.py)."""
    root = tmp_path / "questions" / "CSI-US" / "tracker"
    root.mkdir(parents=True)
    for code, waves in (("OLD4", [0, 1]), ("Q4", [2, 3, 4])):
        cells = [cell for k, i in enumerate(waves) for cell in ((k, 0, 0, WALMART[i], 400), (k, 0, 1, 40, 400),
                                                                 (k, 1, 0, WALMART[i] // 8, 100), (k, 2, 0, 30, 100))]
        (root / f"{code}.json.gz").write_bytes(gzip.compress(json.dumps(question_file(
            [[100 + i, DATES[i], 1] for i in waves], [QUESTION], [["", 1, "Walmart"], ["", 2, "Aldi"]],
            [["total", "Total"], ["generation", "GenZ"], ["generation", "Boomer"]], cells)).encode()))
    return Index(tmp_path / "questions", [{"survey_id": 100 + i, "wave_date": d} for i, d in enumerate(DATES)])


@pytest.fixture()
def portal(index, monkeypatch):
    """main's access helpers over the fixture: wave 104 visible, every wave shown unless a test narrows `shown`."""
    shown = {100 + i for i in range(5)}

    async def visible(who, survey_id):
        return {"survey_id": survey_id, "survey_family": "CSI-US", "study_type": "tracker"}

    async def ask_index(who):
        return index, shown
    monkeypatch.setattr(main, "visible", visible)
    monkeypatch.setattr(main, "ask_index", ask_index)
    return shown


def trend(**args):
    return asyncio.run(mcp.question_trend(ANALYST, 104, "Q4", **args))


def test_question_trend_reads_every_wave_under_any_code_with_a_summary_and_pages(portal, monkeypatch):
    found = trend()
    assert found["codes"] == ["OLD4", "Q4"] and found["range"] == {"from": DATES[0], "to": DATES[-1], "waves": 5}
    assert found["summary"]["Walmart"]["Total"] == {"first": [DATES[0], 25.0, 400], "latest": [DATES[-1], 45.0, 400],
                                                    "highest": [DATES[-1], 45.0, 400], "lowest": [DATES[0], 25.0, 400],
                                                    "change": 20.0, "waves": 5}
    assert list(found["series"]) == ["Walmart", "Aldi"] and found["series"]["Aldi"]["Total"] == [10.0] * 5
    assert found["bases"] == {"Total": [400] * 5} and found["survey_ids"] == [100, 101, 102, 103, 104] and found["older_end"] is None
    page = trend(last=2)
    assert page["waves"] == DATES[3:] and page["older_end"] == DATES[2] and page["range"]["waves"] == 5
    older = trend(last=2, end=page["older_end"])   # the page before: its summary covers the range up to end
    assert older["waves"] == DATES[1:3] and older["older_end"] == DATES[0] and older["summary"]["Walmart"]["Total"]["change"] == 10.0
    assert list(trend(answers=["ald"])["series"]) == ["Aldi"]
    by = trend(by="generation")
    assert list(by["bases"]) == ["GenZ", "Boomer"] and by["summary"]["Walmart"]["GenZ"]["latest"] == [DATES[-1], 22.0, 100]
    with pytest.raises(LookupError):
        trend(by="income_band")   # no income figures: never Total under that name
    portal.discard(100)   # a wave this person may not see is in no summary and no page
    assert trend()["range"] == {"from": DATES[1], "to": DATES[-1], "waves": 4}
    with pytest.raises(HTTPException):
        asyncio.run(mcp.question_trend({**ANALYST, "features": ["search"]}, 104, "Q4"))


def test_question_trend_weighted_is_asks_weighting_for_who_has_it_and_drops_waves_without_weights(portal, monkeypatch):
    from api import assistant
    import numpy as np

    def weigh(fig, counts, index):   # a wave with no respondent file is all NaN, as api/assistant.py weigh leaves it
        shares = np.full(fig["pct"].shape, 50.0)
        shares[0] = np.nan
        return shares
    monkeypatch.setattr(assistant, "weigh", weigh)
    assert trend()["weighting"] == "unweighted" and trend(weighted=True)["weighting"] == "unweighted"   # no weighted feature
    weighted = asyncio.run(mcp.question_trend({**ANALYST, "features": [*ANALYST["features"], "weighted"]}, 104, "Q4", weighted=True))
    assert weighted["weighting"] == "weighted" and weighted["range"] == {"from": DATES[1], "to": DATES[-1], "waves": 4}
    assert weighted["summary"]["Walmart"]["Total"]["latest"] == [DATES[-1], 50.0, 400]


def test_question_trend_stays_under_its_size_cap_leaving_the_least_chosen_answers_out(portal, monkeypatch):
    monkeypatch.setattr(mcp, "RESULT_CHARACTERS", len(json.dumps(trend())) - 1)
    found = trend()
    assert found["left_out"] == ["Aldi"] and list(found["summary"]) == ["Walmart"] and len(found["waves"]) == 5
    monkeypatch.setattr(mcp, "RESULT_CHARACTERS", 10)   # nothing fits: one answer, one wave, and the way back
    found = trend()
    assert list(found["series"]) == ["Walmart"] and found["waves"] == [DATES[-1]] and found["older_end"] == DATES[-2]


def test_question_key_prefers_the_code_asked_in_that_wave_then_its_current_code(index):
    family = {"survey_family": "CSI-US", "study_type": "tracker"}
    assert mcp.question_key(index, {**family, "survey_id": 100}, "old4") == "CSI-US/tracker/Q4"
    assert mcp.question_key(index, {**family, "survey_id": 999}, "Q4") == "CSI-US/tracker/Q4"   # a wave that never asked it
    with pytest.raises(LookupError):
        mcp.question_key(index, {**family, "survey_id": 104}, "XM9")


def test_a_question_code_finds_its_question_first_and_only_in_waves_one_may_see(portal):
    found = asyncio.run(mcp.search_questions(ANALYST, "old4"))   # the ranking reads words: a code alone found nothing
    assert found["total"] == 1 and found["results"][0]["qcode"] == "Q4" and found["results"][0]["codes"] == ["OLD4", "Q4"]
    portal.clear()
    assert asyncio.run(mcp.search_questions(ANALYST, "Q4"))["total"] == 0


@pytest.mark.parametrize("prior_state", ["visible", "restricted", "unlisted", "unlinked"])
def test_question_results_dates_follow_the_book_comparison_ids(monkeypatch, prior_state):
    """The publisher's links drive the dates, and linked waves outside the caller's view contribute no figures."""
    wave = {"survey_id": 725, "wave_date": "2026-11-23", "title": "Weekly survey"}
    prior = {"survey_id": 688, "wave_date": "2026-11-16", "restricted": prior_state == "restricted"}
    year_ago = {"survey_id": 450, "wave_date": "2025-11-24"}
    book_wave = {**wave, "ly_survey_id": 450}
    if prior_state != "unlinked":
        book_wave["prior_survey_id"] = 688
    row = {"label": "Walmart", "Total": 66.1, "prior": 64.9, "prior_base": 404, "ly": 63.8, "ly_base": 401, "flags": "sig_prior"}
    book = {"wave": book_wave, "columns": ["Total"], "questions": [{"id": "Q4", "text": QUESTION, "groups": [
        {"label": "", "base": 404, "bases": {"Total": 404}, "rows": [row]}]}]}
    waves = [wave, year_ago] if prior_state == "unlisted" else [wave, prior, year_ago]
    monkeypatch.setattr(main, "all_waves", lambda: waves)
    monkeypatch.setattr(main, "book_data", lambda survey_id: book)
    monkeypatch.setattr(access, "sees", lambda who, candidate: not candidate.get("restricted"))

    result = asyncio.run(mcp.question_results(ANALYST, 725, "Q4"))
    walmart = result["groups"][0]["rows"][0]
    assert result["wave_date"] == "2026-11-23" and walmart["Total"] == 66.1
    assert result["last_year_wave_date"] == "2025-11-24" and (walmart["last_year"], walmart["last_year_base"]) == (63.8, 401)
    assert result["prior_wave_date"] == ("2026-11-16" if prior_state == "visible" else None)
    expected_prior = (None, None, None) if prior_state in ("restricted", "unlisted") else (64.9, 404, True)
    assert (walmart["prior_week"], walmart["prior_base"], walmart["significant_vs_prior"]) == expected_prior


def test_a_crosstab_by_one_cut_pairs_it_with_itself_and_drops_the_repeat(monkeypatch):
    from shared.data import payloads
    answers = [{"item_id": 0, "option_id": o, "item_label": "", "option_code": o, "option_label": label, "sort_order": o,
                "flags": "", "concept_option_id": None} for o, label in ((1, "Yes"), (2, "No"))]
    # [item, option, gender, age band, generation, income, region, urbanicity, people]
    counts = [[0, 1, "Male", "", "GenZ", "", "", "", 30], [0, 2, "Female", "", "GenZ", "", "", "", 70], [0, 1, "Male", "", "Boomer", "", "", "", 50]]

    async def visible(who, survey_id):
        return {"survey_id": survey_id}

    async def cached(key, build, survey_id, qcode, cuts, weeks):
        found = payloads.crosstab_from(survey_id, qcode, cuts, [{"survey_id": 7, "wave_date": "2026-11-23", "prior_survey_id": None}],
                                       {7: {"counts": counts, "answers": answers}})
        return SimpleNamespace(body=json.dumps(found))
    monkeypatch.setattr(main, "visible", visible)
    monkeypatch.setattr(main, "cached_payload", cached)
    found = asyncio.run(mcp.crosstab(ANALYST, 7, "XQ1", ["generation"]))
    assert found["by"] == ["generation"] and "v2" not in found["columns"]
    at = {c: i for i, c in enumerate(found["columns"])}
    assert [(r[at["v1"]], r[at["option_label"]], r[at["n"]], r[at["base_n"]]) for r in found["rows"]] == \
        [("Boomer", "Yes", 50, 50), ("Boomer", "No", 0, 50), ("GenZ", "Yes", 30, 100), ("GenZ", "No", 70, 100)]
    assert "v2" in asyncio.run(mcp.crosstab(ANALYST, 7, "XQ1", ["generation", "gender"]))["columns"]
    with pytest.raises(ValueError):
        asyncio.run(mcp.crosstab(ANALYST, 7, "XQ1", ["generation", "generation"]))


def test_portal_help_answers_about_the_portal_as_the_ask_page_does(monkeypatch):
    def no_index():
        raise RuntimeError("index not built")
    monkeypatch.setattr(main, "read_ask_index", no_index)   # the meaning fallback finds nothing: a survey question
    who = {**access.profile("ana@coresight.com"), "features": ["ask", "whats_new"]}
    found = asyncio.run(mcp.portal_help(who, "What's new?"))
    assert found["link"] == {"to": "/whats-new", "label": "What's new"} and found["answer"].startswith("What's new lists")
    assert asyncio.run(mcp.portal_help({**who, "features": ["ask"]}, "What's new?"))["link"] is None   # not on the menu: no link
    assert asyncio.run(mcp.portal_help(who, "What share bought from Amazon?")) == {"answer": None, "link": None}
    with pytest.raises(HTTPException):
        asyncio.run(mcp.portal_help({**who, "features": ["whats_new"]}, "What's new?"))


@pytest.fixture()
def people(tmp_path, monkeypatch):
    """Two weekly waves of five respondents (tests/test_ask_engine.py wave); this person sees only the first."""
    from tests.test_ask_engine import wave
    wave(tmp_path, 1, [0, 1, 3])
    wave(tmp_path, 2, [0])
    ask_engine.people_of.cache_clear()
    held = SimpleNamespace(root=tmp_path / "questions", waves={sid: {"wave_date": day, "survey_family": "CSI-US", "country": "US"}
                                                                for sid, day in ((1, "2026-11-09"), (2, "2026-11-16"))})

    async def ask_index(who):
        return held, {1}
    monkeypatch.setattr(main, "ask_index", ask_index)


def test_run_plan_runs_a_checked_plan_on_the_waves_one_may_see(people, monkeypatch):
    who = {**ANALYST, "features": ["ask"]}
    plan = lambda **parts: asyncio.run(mcp.run_plan(who, {"waves": ["2026-11-09"], **parts}))   # noqa: E731
    found = plan(among={"q": "D28", "any": True}, ask={"q": "D31", "is": ["Have used"]}, weighted=True)
    assert [(r["n"], r["base"]) for r in found["rows"]] == [(2, 3)] and found["weighting"] == "unweighted"   # no weighted figures
    assert [(r["n"], r["base"]) for r in plan(op="chain", steps=[{"q": "D28", "any": True}, {"q": "D31", "is": ["Have used"]}])["rows"]] == [(3, 5), (2, 3)]
    with pytest.raises(LookupError):
        asyncio.run(mcp.run_plan(who, {"waves": ["2026-11-16"], "ask": {"q": "XM1", "is": ["Yes"]}}))   # not a wave one may see
    deep = {"q": "XM1", "is": ["Yes"]}
    for _ in range(6):
        deep = {"not": deep}
    for bad in ({"ask": deep}, {"ask": {"q": "XM1"}, "sql": "drop"}, {"ask": {"either": [{"q": "XM1"}]}}, {"op": "delete", "ask": {"q": "XM1"}},
                {"ask": {"q": "XM1", "is": "Yes"}}, {"op": "chain", "steps": [{"q": "XM1"}]}, {"ask": {"q": "XM1"}, "by": {"q": "D1", "x": 1}}):
        with pytest.raises(ValueError):
            plan(**bad)
    with pytest.raises(ValueError):
        asyncio.run(mcp.run_plan(who, {"waves": ["2026-11-09"] * (mcp.PLAN_WAVES + 1), "ask": {"q": "XM1"}}))
    monkeypatch.setattr(mcp, "PLAN_WORK", 14)   # 3 answers counted in 3 groups, each read once more: 1 x (3 x (1 + 3) + 3) = 15
    with pytest.raises(ValueError, match="15 answers"):
        plan(op="counts", ask={"q": "D28"}, by={"q": "D28"})
    monkeypatch.setattr(mcp, "RESULT_CHARACTERS", 250)
    cut = plan(op="counts", ask={"q": "D28"})
    assert cut["left_out"] and len(cut["rows"]) + cut["left_out"] == 3
    with pytest.raises(HTTPException):
        asyncio.run(mcp.run_plan(ANALYST, {"waves": ["2026-11-09"], "ask": {"q": "XM1"}}))   # Ask CIP not on the menu
