"""Checks Ask CIP V2 (api/ask_v2*.py) on a small publication in the real file shapes (people.json bitsets, cuts, weights,
logic.json skip rules, waves with prior and last-year links): the figures, the period and group words, the answers a
question names, the plan, the five-part answer, the follow-up memory and its access checks. No AI, no network."""
import gzip
import json
from pathlib import Path

import pytest

from api import ask_engine, ask_v2, ask_v2_plan as plans, ask_v2_render as render, ask_v2_run as run


def bits(*seats: int) -> str:
    """A people.json bitset: respondent i is bit i, in hex."""
    return format(sum(1 << s for s in seats), "x")


SIX = range(6)
WAVES = {1: "2025-11-24", 2: "2026-10-26", 3: "2026-11-16", 4: "2026-11-23"}


def people(retail: dict, mood: dict, gen_z: list[int], changed: list[int]) -> dict:
    """Six people: a choose-any retailer list, a better/worse scale, a grid, a yes/no with a follow-up asked of yes."""
    return {"weights": [1.0, 1.0, 1.0, 1.0, 2.0, 2.0],
            "cuts": {"generation": {"GenZ": bits(*gen_z), "Boomer": bits(*[s for s in SIX if s not in gen_z])},
                     "income_band": {"under $25,000": bits(0, 1), "$100,000 - $149,999": bits(2, 3, 4, 5)}},
            "questions": {
                "q4": {"text": "which retailers have you bought food from", "rows": [[11, 0, "Walmart", None, None], [12, 0, "Food Lion/Giant", None, None],
                                                                                    [13, 0, "None of these", None, None]],
                       "bits": {"0,0": bits(*SIX), **{f"{k},0": bits(*v) for k, v in retail.items()}}},
                "CS1": {"text": "will your finances be better or worse", "rows": [[0, 1, "", 1, "Much worse"], [0, 2, "", 2, "About the same"], [0, 3, "", 3, "Somewhat better"]],
                        "bits": {f"0,{k}": bits(*v) for k, v in mood.items()}},
                "q6": {"text": "how have your expenses changed", "rows": [[21, 1, "Utilities", 1, "Notable decrease"], [21, 2, "Utilities", 2, "Notable increase"],
                                                                          [22, 1, "Rent", 1, "Notable decrease"], [22, 2, "Rent", 2, "Notable increase"]],
                       "bits": {"21,1": bits(0), "21,2": bits(1, 2, 3), "22,1": bits(0, 1), "22,2": bits(2)}},
                "TF5": {"text": "have you changed your shopping", "rows": [[0, 5, "", 1, "Yes"], [0, 6, "", 2, "No"]],
                        "bits": {"0,5": bits(*changed), "0,6": bits(*[s for s in SIX if s not in changed])}},
                "TF6": {"text": "how have you changed", "rows": [[31, 0, "Spent less on non-essentials", None, None], [32, 0, "Bought early", None, None]],
                        "bits": {"0,0": bits(*changed), "31,0": bits(*changed[:2]), "32,0": bits(changed[0])}}}}


@pytest.fixture()
def published(tmp_path):
    root = tmp_path / "api" / "v1"
    plan = {1: ({11: [0, 1, 2, 3]}, {1: [0], 2: [1, 2], 3: [3, 4, 5]}, [0], [0, 1]),
            2: ({11: [0, 1]}, {1: [0, 1], 2: [2], 3: [3, 4, 5]}, [0], [0]),
            3: ({11: [0, 1, 2], 12: [3]}, {1: [0, 1, 2], 2: [3], 3: [4, 5]}, [0, 1], [0, 1]),
            4: ({11: [0, 1, 2, 3, 4], 12: [5], 13: []}, {1: [0, 1, 2], 2: [3, 4], 3: [5]}, [0, 1], [0, 1, 2])}
    for sid, args in plan.items():
        folder = root / "waves" / str(sid)
        folder.mkdir(parents=True)
        (folder / "people.json.gz").write_bytes(gzip.compress(json.dumps(people(*args)).encode()))
        (folder / "logic.json.gz").write_bytes(gzip.compress(json.dumps({"questions": {"TF6": "(TF5.r1)"}}).encode()))
    ask_engine.people_of.cache_clear()
    run.concept.cache_clear()
    yield root
    ask_engine.people_of.cache_clear()
    run.concept.cache_clear()


class Catalog:
    """The question index's parts V2 reads (api/ask_index.py Index), with a search that ranks by shared words."""

    def __init__(self, root: Path):
        self.root = root / "questions"
        self.waves = {sid: {"survey_id": sid, "wave_date": d, "survey_family": "CSI-US", "prior_survey_id": sid - 1 if sid > 1 else None,
                            "ly_survey_id": 1 if sid == 4 else None} for sid, d in WAVES.items()}
        texts = {"q4": ("Which retailers have you bought food from", "Recent food purchases from retailers"),
                 "CS1": ("Will your household finances be better or worse", "Discretionary income outlook"),
                 "q6": ("How have your expenses changed in each category", "Changes in expenses by category"),
                 "TF5": ("Have you changed your shopping behavior because of tariffs", "Change in shopping behavior for tariffs"),
                 "TF6": ("How have you changed your shopping", "Methods to avoid tariff impact")}
        self.docs, self.parts = {}, {}
        for code, (text, name) in texts.items():
            key = f"CSI-US/tracker/{code}"
            surveys = list(WAVES)
            self.parts[key] = {"qcode": code, "surveys": surveys, "keep": set(surveys)}
            self.docs[key] = {"key": key, "text": text, "name": name, "family": "CSI-US", "study_type": "tracker", "area": "",
                              "parts": [key], "surveys": surveys, "last": WAVES[4], "waves": 4, "labels": []}
        self.brand_words, self.english, self.newest = ["walmart"], frozenset({"food", "about", "the"}), WAVES[4]
        self.idf = {}

    def retrieve(self, question, plan, limit, visible):
        said = set(plans.content(question))
        ranked = sorted(self.docs.values(), key=lambda d: -len(said & plans.content(d["text"] + " " + d["name"])))
        return [{**d, "near": 0.8 - 0.01 * i} for i, d in enumerate(ranked[:limit])]


def test_the_figures_are_counted_from_the_bitsets(published):
    index = Catalog(published.parents[1])
    q4 = "CSI-US/tracker/q4"
    latest = run.measure(index, published, q4, [4])
    assert round(latest["values"]["Walmart"], 2) == 83.33 and latest["n"] == 6                 # 5 of the 6 asked
    assert round(latest["any"], 2) == 100.0                                                    # anyone naming a retailer, never "None"
    assert round(run.measure(index, published, q4, [4], weighted=True)["values"]["Walmart"], 2) == 75.0   # 6 of 8 weights
    gen_z = run.measure(index, published, q4, [4], [{"cut": "generation", "members": ["GenZ"]}])
    assert (gen_z["values"]["Walmart"], gen_z["n"]) == (100.0, 2)
    two = run.measure(index, published, q4, [3, 4])                                            # mean of the waves' shares
    assert two["method"] == "mean of waves" and round(two["values"]["Walmart"], 2) == round((50.0 + 83.333) / 2, 2)
    info = run.concept(index, published, "CSI-US/tracker/CS1")
    up, down, net = run.net(run.measure(index, published, "CSI-US/tracker/CS1", [4])["values"], info["sides"])
    assert (round(up, 2), round(down, 2), round(net, 2)) == (16.67, 50.0, -33.33)
    grid = run.concept(index, published, "CSI-US/tracker/q6")
    assert grid["shape"] == "grid" and grid["rows"] == ["Utilities", "Rent"]
    cell = run.measure(index, published, "CSI-US/tracker/q6", [4], row="Utilities")
    assert [round(x, 2) for x in run.net(cell["values"], grid["sides"])] == [75.0, 25.0, 50.0]   # its own row's people only
    assert run.followers(index, published, "CSI-US/tracker/TF5") == [("CSI-US/tracker/TF6", "Yes")]
    among = run.measure(index, published, "CSI-US/tracker/TF6", [4], [{"key": "CSI-US/tracker/TF5", "answers": ["Yes"]}])
    assert among["n"] == 3 and round(among["values"]["Spent less on non-essentials"], 2) == 66.67
    assert run.year_ago(index, q4, 4) == 1 and run.prior_wave(index, q4, 4) == 3


def test_period_words_count_from_the_data_not_today():
    newest = "2026-11-23"
    month = plans.read_period("Are more people shopping online this month?", newest)["period"]
    assert (month.first, month.last, month.label) == ("2026-11-01", "2026-11-30", "November 2026")   # not December
    assert plans.read_period("Which retailers did people buy food from in the past two weeks?", newest) == {}   # recall wording
    assert plans.read_period("Is Walmart gaining compared with last year?", newest)["compare"] == "year_ago"
    year = plans.read_period("How has use changed this year?", newest)
    assert year["period"].first == "2026-01-01" and year["trend"] == "monthly"
    assert plans.read_period("over the last 3 months", newest)["period"].kind == "range"
    assert plans.read_period("since the survey began", newest)["period"].kind == "all"
    assert plans.read_period("in 2025", newest)["period"].label == "2025"
    assert plans.read_period("in October", newest)["period"].first == "2026-10-01"


def test_a_group_is_a_population_never_the_subject():
    split, population, rest = plans.read_people("How do lower-income households feel about their finances?")
    assert split is None and population[0]["members"] == ["under $25,000", "$25,000 - $49,999"] and "income" not in rest
    assert plans.read_people("Which generation is most likely to shop at Costco?")[0] == "generation"
    assert plans.two_sides("Are more people shopping online or in-store this month?")[2:] == ("online", "in-store")
    assert plans.two_sides("Is Walmart gaining or losing food shoppers?") is None


def test_the_answers_a_question_names(published):
    index = Catalog(published.parents[1])
    retail = run.concept(index, published, "CSI-US/tracker/q4")
    named = lambda q, info: plans.named_answers(q, info, set(), index.english)   # noqa: E731
    assert named("Is Walmart gaining food shoppers?", retail) == ["Walmart"]
    assert named("Which retailers sell the most food?", retail) == []                           # "food" is not Food Lion
    status = {"text": "your use of genai for shopping", "answers": ["Have used GenAI to shop", "Plan to use GenAI to shop"], "rows": [], "shape": "single"}
    assert named("How many consumers use GenAI when shopping?", status) == ["Have used GenAI to shop"]
    scale = {"text": "finances better or worse", "answers": ["About the same", "Much worse"], "rows": [], "shape": "single"}
    assert named("How do people feel about their finances?", scale) == []


def test_plans_and_answers_end_to_end(published):
    index, visible, who = Catalog(published.parents[1]), set(WAVES), {"email": "a@example.com"}
    rank = plans.build("Which retailers did people buy food from most?", index, published, visible)
    assert rank.intent == "rank" and rank.metrics[0].measure == "rank" and rank.compare == "prior_wave"
    found = ask_v2.answer("Which retailers did people buy food from most?", index, published, visible, who)
    assert found["status"] == "answered" and not found["problems"]
    assert found["answer"].startswith("Walmart was the top answer, at 83.3%")
    layout = found["layout"]
    assert layout["chart"]["kind"] == "bars" and "None of these" not in layout["chart"]["categories"]
    assert layout["cards"][0]["value"] == "83.3%" and 3 <= len(found["next"]) <= 5 and all("patch" in n for n in found["next"])
    assert found["sources"][0]["base"] == 6 and found["sources"][0]["link"] == "/w/4/questions/q4"
    tariffs = ask_v2.answer("Are consumers cutting back because of tariffs?", index, published, visible, who)
    assert tariffs["answer"].startswith("50.0% of US adults answered yes") and "Among them" not in tariffs["answer"]   # 3 asked: too few
    pressure = ask_v2.answer("Which expenses are under the most pressure?", index, published, visible, who)
    assert pressure["answer"].startswith("Utilities face the most pressure: 75.0% said spending increased")
    later = ask_v2.answer("by generation", index, published, visible, who, state=found["state"])   # a follow-up keeps the subject
    assert later["plan"]["group_by"] == "generation" and later["plan"]["metrics"][0]["key"] == "CSI-US/tracker/q4"


def test_scope_answers_never_guess_a_figure(published):
    index, visible, who = Catalog(published.parents[1]), set(WAVES), {"email": "a@example.com"}
    forecast = ask_v2.answer("Will consumers spend more next year?", index, published, visible, who)
    assert forecast["status"] == "needs_clarification" and "not a forecast" in forecast["answer"] and not forecast["facts"]
    sales = plans.build("What is the best-selling Walmart product?", index, published, visible)
    assert sales.status == "not_covered"


def test_memory_and_patches_are_checked_on_the_server(published):
    index, visible = Catalog(published.parents[1]), set(WAVES)
    mine = ask_v2.answer("Which retailers did people buy food from most?", index, published, visible, {"email": "a@example.com"})
    other = ask_v2.answer("by generation", index, published, visible, {"email": "b@example.com"}, state=mine["state"])
    assert other["state"] != mine["state"] and "follow_up" not in other["plan"]["origins"]   # a new question: nothing of a's plan carried over
    assert ask_v2.recall("b@example.com", mine["state"]) == (None, None)                        # another person's memory finds nothing
    hidden = ask_v2.answer("x", index, published, visible, {"email": "a@example.com"}, state=mine["state"],
                           patch={"metrics": [{"key": "CSI-US/tracker/not-there", "measure": "rank"}]})
    assert hidden["status"] == "needs_clarification" and not hidden["facts"]
    chip = next(n for n in mine["next"] if n["label"] == "By generation")
    grouped = ask_v2.answer(chip["label"], index, published, visible, {"email": "a@example.com"}, state=mine["state"], patch=chip["patch"])
    assert grouped["plan"]["group_by"] == "generation" and grouped["status"] in ("answered", "partial")


def test_a_number_that_is_not_a_fact_is_a_problem():
    facts = ask_v2.Facts()
    facts.add(66.1, "%", "Walmart")
    result = {"plan": plans.Plan(), "facts": facts, "metrics": []}
    out = {"status": "answered", "answer": "Walmart was the top answer, at 66.1%, ahead of Amazon at 26.2% (GLP-1 users).",
           "layout": {"cards": []}}
    assert render.problems(out, result) == ["number not from a fact: 26.2"]


def test_the_switch_is_off_unless_turned_on(monkeypatch):
    monkeypatch.delenv("CIP_ASK_V2", raising=False)
    assert ask_v2.mode() == "off"
    monkeypatch.setenv("CIP_ASK_V2", "on")
    assert ask_v2.mode() == "on"


def test_the_review_findings_stay_fixed(published):
    """The independent review of 1 Dec 2026: each defect it confirmed, as it was found."""
    index, visible, who = Catalog(published.parents[1]), set(WAVES), {"email": "a@example.com"}
    first = ask_v2.answer("Which retailers did people buy food from most?", index, published, visible, who)
    # a browser patch cannot ask for 10^15 months (it hung a compute slot) nor an unknown intent (it broke the conversation)
    for bad in ({"trend": "monthly", "trend_months": 10**15}, {"intent": "bogus"}, {"period": {"kind": "month"}},
                {"population": [{"members": ["x"]}]}):
        refused = ask_v2.answer("x", index, published, visible, who, state=first["state"], patch=bad)
        assert refused["status"] == "needs_clarification" and not refused["facts"]
    assert ask_v2.answer("by generation", index, published, visible, who, state=first["state"])["plan"]["group_by"] == "generation"
    # a short new question with its own subject is a new question, not a change to the last one
    fresh = ask_v2.answer("How do Gen Z feel about their finances?", index, published, visible, who, state=first["state"])
    assert fresh["plan"]["metrics"][0]["key"] == "CSI-US/tracker/CS1"
    # "may" is a month only as a date
    assert plans.read_period("Which retailers may people shop at for food?", "2026-11-23") == {}
    # a share of two answers of a one-answer question is tested on their counts, not on a list's reach (it compared 0 with 0)
    now, was = run.measure(index, published, "CSI-US/tracker/CS1", [4]), run.measure(index, published, "CSI-US/tracker/CS1", [3])
    assert run.significant(now, was, ["Much worse", "Somewhat better"]) is not None
    assert (sum(now["counts"][a] for a in ("Much worse", "Somewhat better")), sum(was["counts"][a] for a in ("Much worse", "Somewhat better"))) == (4.0, 5.0)
    # a month is compared with the month before it, never with a week inside it
    plan = plans.Plan(metrics=[plans.Metric(key="CSI-US/tracker/q4", measure="share", answers=["Walmart"])], compare="prior_wave",
                      period=plans.Period(kind="month", first="2026-11-01", last="2026-11-30", label="November 2026"))
    before, label = ask_v2.compare_waves(index, "CSI-US/tracker/q4", plan, [3, 4], visible)
    assert (before, label) == ([2], "October 2026")
    # a named list answer is the answer, not the list's top one
    named = ask_v2.answer("What share bought food from Food Lion/Giant?", index, published, visible, who)
    assert "Food Lion/Giant" in named["answer"] and not named["answer"].startswith("Walmart")
    # groups all under the caution base are shown, never ranked
    small = ask_v2.answer("Walmart food shoppers by generation", index, published, visible, who)
    assert "most likely" not in small["answer"]
    # "what changed most since the survey began" has no dates: the latest month, no crash
    movers = plans.Plan(intent="movers", period=plans.Period(kind="all", label="every survey"), compare="prior_period")
    assert ask_v2.execute(movers, index, published, visible)["plan"].period.kind == "month"
