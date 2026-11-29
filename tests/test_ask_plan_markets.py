"""Checks Ask's combined-question plans beyond the US weekly tracker (api/ask_plan.py answer and studies, api/ask_engine.py
question_in) on small published waves: a China weekly wave, whose gender is S1, not D1; an annual study, whose ages are
bands ("18 - 29") and whose one wave is the newest. Also which questions may pay for the AI's plan (ask_plan.MAY_JOIN): a
comparison of two periods is one survey question, never a join. 30 Nov 2026."""
import gzip
import json

from api import ask_plan
from tests.test_ask_engine import bits   # the five-person wave's bitsets, one helper for both files


def publish(folder, survey_id: int, questions: dict) -> None:
    """Five respondents weighing 100 each: asked weighted, the groups are big enough for the answer card."""
    path = folder / "waves" / str(survey_id)
    path.mkdir(parents=True)
    (path / "people.json.gz").write_bytes(gzip.compress(json.dumps({"weights": [100.0] * 5, "cuts": {}, "questions": questions}).encode()))


def stub(folder, waves: dict, docs: dict, best: list | None = None):
    """Just what ask_plan.answer reads of the index; `best` is the question's best-matching survey question (studies)."""
    class Stub:
        root = folder / "questions"
        newest = "2026-11-23"

        def retrieve(self, *_):
            return best or []
    found = Stub()
    found.waves, found.docs = waves, docs
    return found


def test_period_comparisons_never_pay_for_the_ai_plan_but_joins_do():
    periods = ["What share bought groceries online in September vs October 2026?", "Amazon in 2025 vs 2026",
               "Use of GenAI for shopping in the first and latest wave", "Online shopping this week vs last week",
               "did more people buy online in October 2026 than September 2026", "Holiday gifts at Walmart on 26 Oct versus 16 Nov?",
               "Is Walmart gaining food shoppers compared with last year?"]
    joins = ["Walmart vs Target nonfood shoppers by generation", "Did more 18-34s than 55-and-overs buy online?",
             "Who bought at Walmart but did NOT also buy at Target?", "Who shopped at Costco AND left a store without buying?",
             "Top 3 retailers among Gen Z", "For people who use AI, what are the top 5 retailers?"]
    assert not any(ask_plan.MAY_JOIN.search(q) for q in periods)
    assert all(ask_plan.MAY_JOIN.search(q) for q in joins)
    assert not ask_plan.MAY_JOIN.search("Top 3 nonfood retailers")
    assert not ask_plan.MAY_JOIN.search("How are tariffs and inflation trending?")   # "AND" in capitals only: re.I made every "and" a join


def test_a_china_question_is_planned_on_chinas_weekly_waves(tmp_path, monkeypatch):
    publish(tmp_path, 9, {
        "S1": {"rows": [[0, 1, "", 1, "Male"], [0, 2, "", 2, "Female"]], "bits": {"0,1": bits(0, 1), "0,2": bits(2, 3, 4)}},
        "Q6": {"rows": [[11, 0, "Apparel, footwear and other fashion products", None, None], [12, 0, "Jewelry or watches", None, None]],
               "bits": {"0,0": bits(0, 1, 2, 3, 4), "11,0": bits(0, 2), "12,0": bits(1)}}})
    index = stub(tmp_path, {7: {"wave_date": "2026-11-23", "country": "US", "study_type": "tracker", "survey_family": "CSI-US"},
                            9: {"wave_date": "2026-11-09", "country": "CN", "study_type": "tracker", "survey_family": "CSI-CN", "qualified_n": 5}},
                 {"cn6": {"qcode": "Q6", "name": "Online purchases", "text": "Which categories have you purchased online?", "family": "CSI-CN"}})
    asked = []
    plan = {"waves": ["2026-11-09"], "op": "share", "ask": {"not": {"q": {9: "Q6"}, "key": "cn6", "is": ["Apparel"]}},
            "by": {"groups": {"men": {"q": "D1", "is": ["Male"]}, "women": {"q": "D1", "is": ["Female"]}}},   # D1 is China's S1
            "say": {"among": "", "ask": "did not buy apparel online"}}
    monkeypatch.setattr(ask_plan, "fill", lambda q, i, v, ids: asked.append(ids) or json.loads(json.dumps(plan)))
    found = ask_plan.answer("Men vs women: share who did NOT buy apparel online", index, {7, 9}, weighted=True, market="CN")
    assert asked == [{"2026-11-09": 9}]                                     # China's weeks only, never the US tracker's
    assert found["table"]["rows"] == [["men", 50.0], ["women", 66.7]]      # 1 of 2 men, 2 of 3 women
    assert found["scope"]["country"] == "CN" and found["layout"]["survey"] == "Coresight China Consumer Survey"


def test_an_annual_study_is_planned_when_the_weekly_tracker_gives_no_plan(tmp_path, monkeypatch):
    publish(tmp_path, 20, {
        "D2": {"rows": [[0, 1, "", 1, "under 18"], [0, 2, "", 2, "18 - 29"], [0, 3, "", 3, "30 - 44"], [0, 4, "", 4, "45 - 60"], [0, 5, "", 5, "over 60"]],
               "bits": {"0,2": bits(0), "0,3": bits(1), "0,4": bits(2, 3), "0,5": bits(4)}},
        "G1": {"rows": [[0, 6, "", 1, "Yes"], [0, 7, "", 2, "No"]], "bits": {"0,6": bits(0, 2), "0,7": bits(1, 3, 4)}}})
    grocery = {"country": "US", "study_type": "annual", "survey_family": "ONLINE_GROCERY", "title": "Online Grocery 2026", "qualified_n": 5}
    index = stub(tmp_path, {7: {"wave_date": "2026-11-23", "country": "US", "study_type": "tracker"},
                            20: {**grocery, "wave_date": "2026-05-25"}, 21: {**grocery, "wave_date": "2025-04-01"}},
                 {"og1": {"qcode": "G1", "name": "Instacart use", "text": "Have you used Instacart for groceries?", "family": "ONLINE_GROCERY"}},
                 best=[{"family": "ONLINE_GROCERY", "study_type": "annual"}])
    asked = []
    plan = {"waves": ["2026-05-25"], "op": "share", "ask": {"q": {20: "G1"}, "key": "og1", "is": ["Yes"]},
            "by": {"groups": {"18-44": {"q": "D2", "between": [18, 44]}, "45 and older": {"q": "D2", "between": [45, 120]}}},
            "say": {"among": "", "ask": "used Instacart for groceries"}}
    monkeypatch.setattr(ask_plan, "fill", lambda q, i, v, ids: asked.append(ids) or (json.loads(json.dumps(plan)) if 20 in ids.values() else None))
    found = ask_plan.answer("18-44s vs 45 and older: used Instacart for groceries?", index, {7, 20, 21}, weighted=True)
    assert asked == [{"2026-11-23": 7}, {"2026-05-25": 20, "2025-04-01": 21}]   # the tracker first (as before), then the study
    assert found["table"]["rows"] == [["18-44", 50.0], ["45 and older", 33.3]]   # the bands "18 - 29" and "30 - 44"; "45 - 60" and "over 60"
    assert found["layout"]["survey"] == "Coresight survey: Online Grocery 2026, US"
    assert ask_plan.plan_weeks("18-44s vs 45 and older: used Instacart?", {"2025-04-01": 21, "2026-05-25": 20}) == ["2026-05-25"]   # its newest wave


def test_chinas_gender_and_age_codes_stand_in_only_when_they_ask_gender_or_age():
    """api/ask_engine.py question_in: China asks gender and age as S1, S2; a US study's S1 can be a screener ("18 or
    older?"), which must never count as gender (security review, 30 Nov 2026)."""
    from api import ask_engine
    gender = {"rows": [[0, 1, "", 1, "Male"], [0, 2, "", 2, "Female"]]}
    screener = {"rows": [[0, 1, "", 1, "Yes, I am 18 or older"], [0, 2, "", 2, "No"]]}
    assert ask_engine.question_in({"questions": {"S1": gender}}, "D1") is gender
    assert ask_engine.question_in({"questions": {"S1": screener}}, "D1") is None
