"""Ask CIP chat follow-ups (api/assistant.py ask, follow_on; api/ask_model.py rewrite_follow_up; api/ask_reader.py periods).

The user's chat of 30 Nov 2026: "Top food retailers, last 8 weeks", then "Not just 8 weeks i said all surveys from start"
was refused or sent to the AI plan writer. A correction of the period is now the last question with the new period, at no
cost; a follow-up the rules cannot read is written out by the AI (faked here: no network) on the page's request only.
The survey is test_assistant.py's: the retailers question XQ1 over eight weekly waves.
"""
import gzip
import json

import pytest

from api import ask_model, ask_reader, assistant
from api.ask_index import Index
from tests.test_assistant import EVERYONE, figure, index, question_file   # noqa: F401 — index is a fixture

KEY = "CSI-US/tracker/XQ1"
BEFORE = "What share bought from Amazon in the last 4 weeks?"


def test_the_reader_knows_every_wave_said_in_plain_words():
    for said in ("all past surveys", "since the beginning", "from start", "all surveys from the start", "over the whole history"):
        found = ask_reader.read(said)
        assert found["when"] == [{"all": True}] and found["about"] == "", said
    assert ask_reader.read("from the first survey")["when"] == [{"first": 1}]          # one wave, as before
    assert ask_reader.read("since the start of 2025")["when"] == [{"year": 2025}]      # the start of a year is not every wave


@pytest.mark.parametrize("said, period", [
    ("Not just 4 weeks i said all surveys from start", "all surveys from start"),
    ("not just 4 weeks, all surveys from the start", "all surveys from the start"),
    ("I meant since the beginning", "since the beginning"),
    ("no, every survey", "every survey"),
    ("all past surveys", "all past surveys"),
    ("over the whole history", "over the whole history"),
    ("only the last 2 weeks", "the last 2 weeks"),
    ("this year instead", "this year"),
])
def test_a_correction_of_the_period_is_the_last_question_with_the_new_one(index, said, period):
    assert assistant.follow_on(said, BEFORE, KEY, index) == (f"what share bought from amazon {period}", KEY)


def test_the_users_correction_answers_every_wave_without_the_ai(index, monkeypatch):
    monkeypatch.setattr(ask_model, "reply_json", lambda *a: pytest.fail("no AI for a correction the rules read"))
    found = assistant.ask("Not just 4 weeks, I said all surveys from the start", index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    assert found["asked_as"] == "what share bought from amazon all surveys from the start"
    assert found["sources"][0]["key"] == KEY and len(figure(found, "Amazon")) == 8   # every wave, not the last four


@pytest.fixture()
def dated_index(tmp_path):
    root = tmp_path / "questions" / "CSI-US" / "tracker"
    root.mkdir(parents=True)
    days = ["2026-09-07", "2026-09-14"]
    cells = []
    for wave, walmart in enumerate([2, 1]):
        cells.extend([(wave, 0, 0, 120, 400), (wave, 0, walmart, 140, 400), (wave, 0, 3, 60, 400),
                      (wave, 1, 0, 16, 100), (wave, 1, walmart, 22, 100), (wave, 1, 3, 12, 100),
                      (wave, 2, 0, 18, 120), (wave, 2, walmart, 30, 120), (wave, 2, 3, 24, 120)])
    data = question_file([[100 + i, day, 1] for i, day in enumerate(days)],
                         ["Which retailers did you buy food products from?"],
                         [["", 1, "Amazon"], ["", 2, "Walmart"], ["", 3, "Walmart+"], ["", 4, "Target"]],
                         [["total", "Total"], ["gender", "Female"], ["gender", "Male"]], cells)
    (root / "XQ1.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    return Index(tmp_path / "questions", [{"survey_id": 100 + i, "wave_date": day} for i, day in enumerate(days)])


def test_replacing_gender_then_retailer_keeps_the_named_wave_and_option(dated_index):
    previous = "What share bought food products from Amazon in the survey on 7 September 2026?"
    for question, gender, option, share, base in (
        ("What about female respondents?", "Female", "Amazon", 16.0, 100),
        ("Same thing, but only men?", "Male", "Amazon", 15.0, 120),
        ("Switch to Target instead.", "Male", "Target", 20.0, 120),
    ):
        found = assistant.ask(question, dated_index, {100, 101}, "all", quick=True, previous=previous, previous_key=KEY)
        assert found["sources"][0]["survey_id"] == 100
        assert found["plan"]["cuts"] == {"gender": [gender]}
        assert found["verify"]["focus"] == [option] and figure(found, option) == [share]
        row = next(i for i, values in enumerate(found["table"]["rows"]) if values[0] == option)
        assert found["table"]["cell_bases"][row] == [base]
        previous = found["asked_as"]


def test_replacing_retailer_checks_the_named_waves_catalogue(dated_index):
    previous = "What share bought food products from Amazon on 14 September 2026?"
    found = assistant.ask("Switch to Walmart instead.", dated_index, {100, 101}, "all", quick=True, previous=previous, previous_key=KEY)
    assert found["sources"][0]["survey_id"] == 101
    assert found["verify"]["focus"] == ["Walmart"] and figure(found, "Walmart") == [35.0]
    missing = assistant.ask("Switch to Walmart+ instead.", dated_index, {100, 101}, "all", quick=True, previous=previous, previous_key=KEY)
    assert missing["mode"] == "none" and missing["sources"] == []
    assert "“Walmart+” has no reportable figures" in missing["answer"]


def test_a_new_topic_and_an_inaccessible_wave_do_not_qualify_for_replacement(dated_index):
    previous = "What share bought food products from Amazon on 7 September 2026?"
    assert assistant.replace_wave_filter("Switch to Target instead.", previous, KEY, dated_index, {101}) is None
    unrelated = "What about Walmart's stock price?"
    assert assistant.replace_wave_filter(unrelated, previous, KEY, dated_index, {100, 101}) is None
    found = assistant.ask(unrelated, dated_index, {100, 101}, "all", quick=True, previous=previous, previous_key=KEY)
    assert found["mode"] == "none" and "asked_as" not in found


@pytest.fixture()
def fake_ai(monkeypatch, tmp_path):
    """The AI on, its follow-up rewrite faked and counted; every other call fails, so the rules answer as without AI."""
    calls, reply = [], {"question": "What share bought from Walmart in the latest wave?", "follow_up": True}
    monkeypatch.setattr(ask_model, "READINGS", tmp_path / "readings.json")
    monkeypatch.setattr(ask_model, "ready", lambda: True)
    monkeypatch.setattr(ask_model, "reply_json", lambda messages, name, schema, tokens: (calls.append(messages), (reply, 0.00004))[1]
                        if name == "follow_up" else None)
    return calls, reply


def test_the_ai_writes_out_a_follow_up_the_rules_cannot_read(index, fake_ai):
    calls, _ = fake_ai
    said = "That is not what I meant, show it for the other big store"
    found = assistant.ask(said, index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    assert found["asked_as"] == "What share bought from Walmart in the latest wave?" and figure(found, "Walmart") == [50.0]
    assert len(calls) == 1 and "Previous question: " + BEFORE in calls[0][1]["content"]
    assistant.clear_answers()
    assert "asked_as" not in assistant.ask(said, index, EVERYONE, "all", quick=True, previous=BEFORE, previous_key=KEY)   # quick: never
    assistant.ask("What about Gen Z?", index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)   # the rules read it
    assistant.ask("Which ways to save money do people use?", index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)   # its own subject
    assert len(calls) == 1


def test_a_new_question_the_ai_calls_new_is_answered_as_typed(index, fake_ai):
    calls, reply = fake_ai
    reply.update(follow_up=False, question="No, is Walmart popular?")   # a leading "no" asks the AI; it says new
    found = assistant.ask("No, is Walmart popular?", index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    assert len(calls) == 1 and "asked_as" not in found
    calls.clear()
    assistant.ask("Is that store popular?", index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    assert calls == []   # a bare "that" is no correction: no paid call (narrowed 30 Nov 2026)


def test_the_same_follow_up_is_never_paid_for_twice(fake_ai):
    calls, _ = fake_ai
    assert ask_model.rewrite_follow_up(BEFORE, "and that store?") == "What share bought from Walmart in the latest wave?"
    assert ask_model.rewrite_follow_up(BEFORE, "and that store?") == "What share bought from Walmart in the latest wave?"
    assert len(calls) == 1


def test_a_new_question_saying_same_store_or_instead_costs_no_rewrite(index, fake_ai):
    calls, _ = fake_ai
    new = ("Same-store sales of retailers", "Do people prefer buying online instead of in store?")
    assert not any(assistant.LEANS_ON.search(said.lower()) for said in new)
    assert all(assistant.LEANS_ON.search(said) for said in ("same for women", "no, i meant last year", "not just 8 weeks, every survey"))
    for said in new:
        assistant.ask(said, index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    assert calls == []


def test_a_follow_up_the_ai_could_not_write_out_is_written_out_once_it_can(index, fake_ai, monkeypatch):
    _, reply = fake_ai
    said = "That is not what I meant, show it for the other big store"
    assistant.clear_answers()
    monkeypatch.setattr(ask_model, "ready", lambda: False)   # the AI down: answered as typed, and that answer kept
    assert "asked_as" not in assistant.ask(said, index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)
    monkeypatch.setattr(ask_model, "ready", lambda: True)    # back: the rewrite runs before the kept answers are read
    assert assistant.ask(said, index, EVERYONE, "all", previous=BEFORE, previous_key=KEY)["asked_as"] == reply["question"]
