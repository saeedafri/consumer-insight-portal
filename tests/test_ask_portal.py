"""Ask CIP's guide to the portal (api/ask_portal.py) and the tracker explainers (api/assistant.py topic_of, topic_verdict).

Checks: portal questions are answered and survey questions are not (both ways, many wordings); someone without a menu
gets a description and never its figures or link; each of the 11 retail events answers from a small expected-vs-actual
fixture, exact figures only; a databank answer; tracker explainers and the new aliases; a list-only dashboard's summary;
questions in other words found by meaning (nearest, with the local search model and a few survey questions' vectors),
never a survey question, and with the same menu rules; an exact answer never waits on or fails with the index; the
catalog's vectors, missing while the search model loads, are made again at the next question.
"""
from __future__ import annotations

import gzip
import json
from types import SimpleNamespace

import pytest
import yaml
from fastapi import HTTPException

from api import ask_model, ask_portal, assistant
from shared.core import access

ADMIN = {"email": "admin@coresight.com", "role": "super_admin", "features": access.rules()["features"], "client": None, "sid": "s"}
ANALYST = {"email": "analyst@coresight.com", "role": "analyst", "features": ["ask", "methodology", "whats_new", "library"], "client": None, "sid": "s"}
EVENTS = [e["name"] for e in yaml.safe_load(open(ask_portal.REPO / "config" / "expectations.yml"))["events"]]
SURVEYS = ["Valentine's Day spending expectations. How much do you expect to spend on Valentine's Day this year?",
           "Halloween spending expectations. How much do you expect to spend on Halloween this year?",
           "Following the Middle East conflict. How much attention are you paying to the conflict in the Middle East?",
           "Recent clothing purchases. Have you bought clothing or accessories in the past three months?",
           "Retailers shopped. Which of these retailers have you bought from in the past two weeks? | answers: Amazon; Walmart",
           "Impact of tariffs. How have tariffs changed the way you shop?",
           # the published index's closest survey questions to "Top beauty retailers" and the grocery questions below
           "Beauty product retailers. Which, if any, of the following retailers have you purchased beauty products from?",
           "Monthly grocery spending changes with GLP-1. Since starting GLP-1 therapy, how has your total monthly grocery spending changed?",
           "Changes in grocery shopping habits. How (if at all) have you changed your grocery shopping in response to prices?"]


def write(folder, name, data):
    (folder / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))


@pytest.fixture
def published(tmp_path, monkeypatch):
    """A published folder: one comparison per event, two sectors and the weekly retailers (four weeks)."""
    events = [{"name": name, "comparisons": [{
        "expected": {"survey_id": 1, "date": "2026-09-14"}, "actual": {"survey_id": 2, "date": "2026-11-02"}, "same_season": n != 10,
        "spend": {"expected": {"median": 100.0, "answers": 245, "spenders": 54.5, "market_billions": 14.7},
                  "actual": {"median": 80.0, "answers": 242, "spenders": 40.2, "market_billions": 8.7}} if n % 2 else None,
        "questions": [{"expected_code": "Q1", "actual_code": "Q1", "expected_text": "Will you?", "actual_text": f"Did you shop on {name}?",
                       "expected_base": 402, "actual_base": 403, "net": {"expected": -1.7, "actual": -6.7},
                       "rows": [{"label": "Yes", "actual_label": "Yes", "expected": 64.6, "actual": 46.8, "difference": 17.8, "significant": True},
                                {"label": "No", "actual_label": "No", "expected": 35.4, "actual": 53.2, "difference": -17.8, "significant": True}]}]}]}
              for n, name in enumerate(EVENTS)]
    write(tmp_path, "expectations", {"us_adults_millions": 270, "events": events, "outlooks": []})
    write(tmp_path, "sectors", {"sectors": [
        {"name": "Clothing", "waves": [{"survey_id": 1, "date": "2026-08-10", "respondents": 400}, {"survey_id": 2, "date": "2026-11-02", "respondents": 403}],
         "purchase": {"label": "Bought clothing or accessories in the past three months", "values": [70.0, 74.7]},
         "cards": [{"title": "Leading retailer", "value": "Walmart", "note": "48.5% of clothing buyers, past three months"}]},
        {"name": "Drugstore / pharmacy", "waves": [{"survey_id": 3, "date": "2026-11-23", "respondents": 404}], "purchase": None, "cards": []}]})
    write(tmp_path, "retailers", {"pool": 4, "weeks": [{"date": f"2026-11-{d:02d}"} for d in (2, 9, 16, 23, 30)], "markets": [
        {"name": "Weekly retailers", "sector": False, "base": "all respondents", "weeks": [0, 1, 2, 3, 4], "asked": [999, 400, 400, 400, 400],
         "retailers": [{"name": "Walmart", "weeks": {"0": [999], "1": [300], "2": [290], "3": [290], "4": [300]}},
                       {"name": "Kroger/City Market", "weeks": {"4": [100]}}]}]})
    monkeypatch.setattr(ask_portal, "PUBLISHED", tmp_path)
    return tmp_path


@pytest.mark.parametrize("question, key", [
    ("what is the sector databank", "/sectors"), ("Where is methodology?", "/methodology"), ("what's new", "/whats-new"),
    ("How do I upload a survey?", "/ingest"), ("retailer databank", "/retailers"), ("where are the logs", "/logs"),
    ("what is the expected vs actual page", "/expectations"), ("how do I use the API", "/api-guide"), ("cross-tab setup", "/forsta/crosstab"),
    ("what does fieldwork show", "/fieldwork"), ("archive & deletion", "/forsta/deletion"), ("what trackers are there", "/trackers"),
    ("how do I make a board", "/boards"), ("Spending pressure", "/spending"), ("what is in store vs online", "/channels"),
    ("where is the survey library", "/library"), ("esp dataset", "/api/v1/datasets/consumer-health")])
def test_portal_questions_answer_with_their_page(published, question, key):
    found = ask_portal.answer(question, ADMIN)
    assert found["understood"] == "portal" and found["link"]["to"] == key and found["mode"] == "none" and found["sources"] == []


@pytest.mark.parametrize("question", [
    "What share bought from Amazon?", "How much do people expect to spend on Halloween?", "Did people expect to spend more on Halloween?",
    "show me a crosstab of holiday shopping by generation", "Top beauty retailers", "How worried are people about tariffs?",
    "tell me about the tariffs tracker", "holiday outlook", "how is GLP-1 performing?", "What's new with consumer spending?",
    "Which retailers do Gen Z prefer?", "Holiday shopping progress by generation", "Walmart shoppers by income", "geopolitics",
    "What share expected to shop Black Friday vs Cyber Monday?", "Black Friday spending expectations compared with last year",
    "What share planned to shop on Black Friday?"])   # surveys, not events
def test_survey_and_tracker_questions_are_left_to_the_search(published, question):
    assert ask_portal.answer(question, ADMIN) is None


def test_live_lines_come_from_config_and_docs(published):
    assert "Newest: " in ask_portal.answer("what's new", ADMIN)["answer"]
    assert "unweighted by default" in ask_portal.answer("methodology", ADMIN)["answer"]
    assert "standard (" in ask_portal.answer("what is a cross-tab", ADMIN)["answer"]   # config/crosstab_banners.yml


def test_someone_without_a_menu_gets_a_description_and_no_data(published):
    logs = ask_portal.answer("where are the logs", ANALYST)
    assert "available to admins" in logs["answer"] and logs["link"] is None
    event = ask_portal.answer("expected vs actual Halloween", ANALYST)
    assert "not on your plan" in event["answer"] and "%" not in event["answer"] and event["mode"] == "none" and event["link"] is None
    for question in ("clothing in the sector databank", "Walmart in the retailer databank", "what is the sector databank"):
        found = ask_portal.answer(question, ANALYST)
        assert "not on your plan" in found["answer"] and "%" not in found["answer"] and "Clothing, " not in found["answer"]
    assert "available to admins" in ask_portal.answer("esp dataset", ANALYST)["answer"]
    assert ask_portal.answer("what's new", ANALYST)["link"]["to"] == "/whats-new"   # a menu they have
    key_holder = {**ADMIN, "role": "analyst", "features": ["ask"], "sid": "api-key"}   # a key never acts as an admin
    assert "available to admins" in ask_portal.answer("where are the logs", key_holder)["answer"]
    summary = {"understood": "topic", "mode": "figures", "answer": "GLP-1 use is up", "sources": [{"link": "/trackers/glp1"}]}
    hidden = ask_portal.hide_tracker(summary, {**ANALYST, "products": []})   # a tracker summary only for who may open it
    assert hidden["mode"] == "none" and "not on your plan" in hidden["answer"] and "up" not in hidden["answer"]
    assert ask_portal.hide_tracker(summary, {**ADMIN, "products": ["*"]}) is summary


@pytest.mark.parametrize("name", EVENTS)
def test_each_event_answers_from_the_payload(published, name):
    words = ask_portal.HELP["events"][name][0]
    found = ask_portal.answer(f"expected vs actual {words}", ADMIN)
    assert found["mode"] == "figures" and found["link"]["to"] == f"/expectations?event={name}" and found["headline"].startswith(name)
    assert found["table"]["rows"] == [["Yes", 64.6, 46.8], ["No", 35.4, 53.2]]
    assert "net more -1.7 expected, -6.7 actual" in found["overview"][0]["text"]
    if EVENTS.index(name) % 2:
        assert "54.5% expected to spend, 40.2% said they did; median spend $100 expected against $80 actual; a market of $14.7 billion" in found["headline"]
    else:
        assert "“Yes” 64.6% expected against 46.8% actual" in found["headline"]
    assert ask_portal.answer(f"did people spend what they expected on {words}?", ADMIN)["headline"] == found["headline"]
    assert ask_portal.answer(f"How did {words} turn out compared to what people planned?", ADMIN)["headline"] == found["headline"]


def test_prime_big_deal_days_is_not_prime_day(published):
    assert ask_portal.answer("big deal days expected vs actual", ADMIN)["headline"].startswith("Prime Big Deal Days")
    assert "year before" in " ".join(ask_portal.answer("expected vs actual Black Friday", ADMIN)["notes"])


def test_databank_answers(published):
    clothing = ask_portal.answer("Clothing in the sector databank", ADMIN)
    assert clothing["headline"].startswith("Clothing in the Sector databank, 2 Nov 2026 (403 respondents): 74.7% bought clothing")
    assert "leading retailer Walmart (48.5% of clothing buyers" in clothing["headline"]
    assert ask_portal.answer("pharmacy in the sector databank", ADMIN)["headline"].startswith("Drugstore / pharmacy")
    walmart = ask_portal.answer("Walmart in the retailer data bank", ADMIN)
    # the last 4 weeks pooled, never the oldest: (300 + 290 + 290 + 300) / 1,600
    assert walmart["tiles"][0]["value"] == "73.8%" and "1,180 of 1,600" in walmart["headline"] and "9 Nov 2026 – 30 Nov 2026" in walmart["headline"]
    assert ask_portal.answer("kroger databank", ADMIN)["tiles"][0]["value"] == "6.2%"


def test_tracker_explainers_and_aliases():
    for question, code in [("tell me about the tariffs tracker", "tariffs_inflation"), ("holiday outlook", "holiday_outlook"),
                           ("social commerce tracker", "social_commerce"), ("financial health", "financial_health"),
                           ("gas prices", "mideast_gas"), ("how is gemini ai shopping doing", "genai"), ("how is glp-1 performing", "glp1"),
                           ("how are warehouse clubs doing", "mass_warehouse"), ("tell me about geopolitics", "mideast_gas")]:
        assert assistant.topic_of(question)[0] == code, question
    assert assistant.topic_of("geopolitics", lambda word: None)[0] == "mideast_gas"   # a word no survey uses
    assert assistant.topic_of("tariffs", lambda word: "tarif") is None                # a survey word alone stays a search
    assert assistant.topic_of("how are tariffs affecting people") is None
    words = [w for board in assistant.DASHBOARDS.values() for w in board["ask"]]
    assert len(words) == len(set(words))   # no tracker takes another's words


def test_list_only_dashboard_summary(tmp_path):
    folder = tmp_path / "dashboards" / "mass_warehouse"
    folder.mkdir(parents=True)
    for survey_id, day, pct in ((476, "2026-03-02", 70.0), (533, "2026-11-09", 72.8)):
        top = [{"label": "Walmart", "pct": pct, "n": 294, "base": 404, "vs_prior": -0.1}, {"label": "Target", "pct": 33.4, "n": 135, "base": 404}]
        (folder / f"{survey_id}.json.gz").write_bytes(gzip.compress(json.dumps(
            {"wave": {"survey_id": survey_id, "week_of": day}, "tiles": {}, "lists": {"top": top, "categories": []}}).encode()))
    index = SimpleNamespace(root=tmp_path / "questions", docs={"CSI-US/tracker/M1": {
        "qcode": "M1", "family": "CSI-US", "surveys": [533], "last": "2026-11-09", "text": "Where did you shop?", "name": "Mass merchants"}})
    found = assistant.topic_verdict("mass_warehouse", {}, index, {476, 533})
    assert found["headline"].startswith("72.8% of all adults chose Walmart (294 of 404, 9 Nov 2026)")
    assert found["chart"]["series"][0]["data"] == [70.0, 72.8] and found["sources"][0]["link"] == "/trackers/mass_warehouse"


@pytest.fixture
def read_index():
    """What nearest() compares a question with, read as api/main.py passes it: a few survey questions' vectors from the
    local search model."""
    if ask_model.encoder() is None:
        pytest.skip("search model not downloaded (deploy/ask-model-download.py)")
    index = SimpleNamespace(vectors=ask_model.embed(SURVEYS), ask_vectors=None)
    return lambda: index


@pytest.mark.parametrize("question, reached", [
    ("How did Valentine's Day turn out compared to what people planned?", "/expectations?event=Valentine's Day"),
    ("How do we verify CIP numbers against Forsta?", "/forsta/check"), ("When do archived surveys get deleted?", "/forsta/deletion"),
    ("How does weighting work in CIP?", "/methodology"), ("How is significance calculated here?", "/methodology"),
    ("What changed recently on the platform?", "/whats-new"), ("Can you tell me what was the clothing sector?", "/sectors")])
def test_questions_in_other_words_reach_their_portal_item(published, read_index, question, reached):
    assert ask_portal.answer(question, ADMIN, read_index)["link"]["to"] == reached


def test_a_match_by_meaning_answers_from_its_own_part(published, read_index):
    assert "Benjamini-Hochberg" in ask_portal.answer("How is significance calculated here?", ADMIN, read_index)["answer"]
    assert "trimmed to between 0.2 and 5" in ask_portal.answer("How does weighting work in CIP?", ADMIN, read_index)["answer"]
    assert ask_portal.answer("Can you tell me what was the clothing sector?", ADMIN, read_index)["headline"].startswith("Clothing in the Sector databank")
    rules = yaml.safe_load(open(ask_portal.REPO / "config" / "methodology.yml"))
    assert all(isinstance(rules.get(part), str) for part in ask_portal.HELP["topics"]["methodology"]["parts"])   # renamed there: no entry


@pytest.mark.parametrize("question", [
    "How much do people expect to spend on Halloween?", "What share bought from Amazon?", "How have tariffs changed how people shop?",
    "Holiday shopping progress by generation", "Clothing purchases in the 9 Nov survey", "NDll",
    # once taken by a tracker's single word or by the newest-changes topic (review, 30 Nov 2026); trackers are
    # api/assistant.py topic_of's ("What's happening with geopolitics?")
    "Top beauty retailers", "tariffs", "How is GLP-1 affecting grocery spending?", "what changed in grocery spending recently",
    "what's new with Amazon shoppers", "how does Walmart compare", "how are people feeling about tariffs", "What's happening with geopolitics?"])
def test_a_survey_question_is_never_taken_by_meaning(published, read_index, question):
    assert ask_portal.answer(question, ADMIN, read_index) is None


def test_a_match_by_meaning_keeps_the_menu_rules(published, read_index):
    sector = ask_portal.answer("Can you tell me what was the clothing sector?", ANALYST, read_index)
    assert "not on your plan" in sector["answer"] and "%" not in sector["answer"] and sector["link"] is None
    deletion = ask_portal.answer("When do archived surveys get deleted?", ANALYST, read_index)
    assert "available to admins" in deletion["answer"] and deletion["link"] is None
    weighting = ask_portal.answer("How does weighting work in CIP?", {**ANALYST, "features": ["ask"]}, read_index)
    assert "not on your plan" in weighting["answer"] and "trimmed" not in weighting["answer"]
    assert ask_portal.answer("How does weighting work in CIP?", ADMIN, lambda: SimpleNamespace(vectors=None)) is None   # vectors still being built


def test_exact_words_never_wait_on_or_fail_with_the_index(published):
    asked = []

    def read_index():   # api/main.py read_ask_index while a publish has no waves
        asked.append(1)
        raise HTTPException(503, "Survey data is being published. Please retry.")
    assert ask_portal.answer("where are the logs", ADMIN, read_index)["link"]["to"] == "/logs" and asked == []
    assert ask_portal.answer("How does weighting work in CIP?", ADMIN, read_index) is None and asked == [1]


def test_catalog_vectors_missing_are_made_again_at_the_next_question(monkeypatch):
    monkeypatch.setattr(ask_portal, "CATALOG", {"texts": None, "vectors": None})
    made = [None, "vectors"]   # the search model still loading at the first question, ready at the second
    monkeypatch.setattr(ask_model, "embed", lambda texts: made.pop(0))
    assert ask_portal.catalog_vectors(("a topic",)) is None
    assert ask_portal.catalog_vectors(("a topic",)) == "vectors" == ask_portal.catalog_vectors(("a topic",))   # then kept: no third embed
