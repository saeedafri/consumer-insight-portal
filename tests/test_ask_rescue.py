"""Ask CIP's rescue (api/ask_rescue.py, called from api/assistant.py ask): a question the rules refused before any AI is
read by the AI once, and answered from its restated wording only when that answer has figures. A fake AI here (no
network), over the small survey tests/test_assistant.py builds. A refusal the AI could not read (a failed call) is not kept,
so the next person is rescued once the AI works again; with no key it is final and kept.
"""
import pytest

from api import ask_model, ask_rescue, assistant
from tests.test_assistant import EVERYONE, index  # noqa: F401 — index is the fixture building the question files

REFUSED = "where ppl shop lately"   # "None of our surveys asks this…": the fixture's retailer question in casual words
READ = {"question": "Which retailers have people bought from in the past two weeks?", "pick": 1, "reason": "same subject"}


@pytest.fixture()
def fake_ai(index, monkeypatch, tmp_path):
    """The AI on: the rescue's reply is replies[0], every rescue call is logged in calls; answer()'s own AI calls get no
    reply (the rules answer). Readings and kept answers start empty in each test."""
    if index.vectors is None:   # the candidates are found by meaning
        pytest.skip("search model not downloaded (deploy/ask-model-download.py)")
    calls, replies = [], [READ]
    monkeypatch.setattr(ask_model, "READINGS", tmp_path / "readings.json")
    monkeypatch.setattr(ask_model, "ready", lambda: True)
    monkeypatch.setattr(ask_model, "reply_json", lambda messages, name, *a: (calls.append(name) or ((replies[0], 0.0001) if replies[0] else None))
                        if name == "rescue" else None)   # replies[0] None: the call failed
    monkeypatch.setattr(assistant, "ANSWERS", type(assistant.ANSWERS)())
    return calls, replies


def test_a_refusal_is_answered_from_the_ais_restated_question(index, fake_ai):
    calls, _ = fake_ai
    assert assistant.answer(REFUSED, index, EVERYONE)["mode"] == "none"
    found = assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)
    assert found["mode"] == "figures" and found["sources"][0]["qcode"] == "XQ1" and calls == ["rescue"]
    assert found["asked_as"] == READ["question"] and f"Read by the AI as: “{READ['question']}”." in found["notes"]


def test_no_survey_question_named_keeps_the_refusal(index, fake_ai):
    calls, replies = fake_ai
    replies[0] = {"question": READ["question"], "pick": None, "reason": "not asked"}   # its wording, but no pick: not asked
    found = assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)
    assert found["mode"] == "none" and found["answer"].startswith("None of our surveys asks") and "asked_as" not in found
    assert calls == ["rescue"]


def test_the_quick_answer_never_calls_the_ai(index, fake_ai):
    calls, _ = fake_ai
    assert assistant.ask(REFUSED, index, EVERYONE, "all", quick=True)["mode"] == "none" and calls == []


def test_a_choice_a_portal_answer_or_a_deliberate_refusal_is_never_rescued(index, fake_ai):
    calls, _ = fake_ai
    for found in ({"mode": "choose", "answer": "This could be more than one survey question. Which did you mean?"},
                  {"mode": "none", "understood": "portal", "answer": "None of our surveys asks this."},
                  {"mode": "none", "answer": "Each week's survey asks different people, so no one can be followed from one week to another."},
                  {"mode": "none", "answer": "The US survey did not ask this in the period you named. “Which retailers…” was asked 2026."}):
        assert ask_rescue.rescue(REFUSED, found, index, EVERYONE, lambda text: pytest.fail("asked again")) is found
    assert calls == []


def test_a_repeat_is_read_from_the_kept_reading_not_paid_again(index, fake_ai):
    calls, _ = fake_ai
    assert assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)["mode"] == "figures"
    assert assistant.ask(REFUSED, index, EVERYONE, "someone else", quick=False)["mode"] == "figures"   # not the kept answer
    assert calls == ["rescue"]


def test_one_rescue_a_question_even_when_the_restated_question_is_refused_too(index, fake_ai):
    calls, replies = fake_ai
    replies[0] = {"question": "How many people own a submarine?", "pick": 1, "reason": "close"}
    found = assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)
    assert found["mode"] == "none" and "asked_as" not in found and calls == ["rescue"]


def test_a_refusal_the_ai_could_not_read_is_not_kept_for_everyone(index, fake_ai, monkeypatch):
    calls, replies = fake_ai
    monkeypatch.setattr(ask_model, "key_name", lambda: "OPENAI_API_KEY")   # a key, but the call failed (allowance spent, OpenAI down)
    replies[0] = None
    assert assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)["mode"] == "none" and not assistant.ANSWERS
    replies[0] = READ   # the AI works again: the next person is rescued, not shown the kept refusal
    assert assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)["mode"] == "figures" and calls == ["rescue", "rescue"]


def test_with_no_key_the_refusal_is_final_and_kept(index, fake_ai, monkeypatch):
    monkeypatch.setattr(ask_model, "ready", lambda: False)   # no key in tests (conftest): the AI is off
    assert assistant.ask(REFUSED, index, EVERYONE, "all", quick=False)["mode"] == "none" and len(assistant.ANSWERS) == 1
