"""Expected vs actual (etl/expectations.py) against the 7 Oct 2026 seasonal report it reproduces ("Seasonal Shopping,
4Q26"), and the rules that pair surveys and answers.

Real data (tests/fixtures/expectations_halloween_black_friday.json): the Halloween and Black Friday question files cut
to the surveys before and after each event and to the total, and the open Halloween spend answers (HW4) of the 3 Nov
2025 and 14 Sep 2026 surveys. The report's Expectations 2026 are one respondent fewer than CIP's 14 Sep 2026 survey
(401 against 402: one was removed after CIP loaded it), so those figures may differ by 0.1-0.3."""
import json
from datetime import date
from pathlib import Path

from etl import expectations
from etl.weekly_report import Question

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "expectations_halloween_black_friday.json").read_text())


def built() -> dict:
    """The events built from the fixture, by name."""
    questions = {code: Question(file) for code, file in FIXTURE["files"].items()}
    numbers = {(int(survey_id), "HW4"): values for survey_id, values in FIXTURE["spend"].items()}
    return {e["name"]: e for e in expectations.build(questions, numbers)["events"]}


def comparison(event: dict, expected: int, actual: int) -> dict:
    return next(c for c in event["comparisons"] if c["expected"]["survey_id"] == expected and c["actual"]["survey_id"] == actual)


def rows(compared: dict, code: str) -> dict:
    question = next(q for q in compared["questions"] if q["expected_code"] == code)
    return {row["label"]: (row["expected"], row["actual"]) for row in question["rows"]}


def test_halloween_expectations_2026_against_actual_2025_match_the_report():
    halloween = comparison(built()["Halloween"], 264, 443)
    spent = rows(halloween, "HW1")
    assert spent["I will spend on Halloween this year"] == (54.5, 49.6)                         # printed 54.4% and 49.6%
    assert spent["I will celebrate but will not spend on Halloween this year"] == (20.6, 29.4)  # 20.7% and 29.4%: 8.7 PPTs
    assert spent["I don't celebrate or spend on Halloween"] == (24.9, 21.0)                     # 24.9% and 21.0%
    spend = halloween["spend"]
    assert (spend["expected"]["median"], spend["actual"]["median"]) == (100, 65)               # "$100" and "$65"
    assert spend["expected"]["market_billions"] == 14.7                                         # "around $14.7 billion"
    net = next(q for q in halloween["questions"] if q["expected_code"] == "HW2")["net"]
    assert net["expected"] < 0 and round(abs(net["expected"] + 2.0), 1) <= 0.3                          # "net 2.0% expect to spend less"


def test_black_friday_expectations_2026_against_actual_2025_match_the_report():
    friday = comparison(built()["Black Friday"], 258, 452)
    assert rows(friday, "BF1") == {"Yes": (64.6, 46.8), "No": (35.4, 53.2)}                    # Figure 2, left
    assert sorted(rows(friday, "BF2").values()) == [(15.8, 19.6), (38.2, 50.3), (45.9, 30.2)]  # Figure 2, right: in store, online, both
    retailers = rows(friday, "BF5")
    assert retailers["Amazon"][0] == 73.4 and retailers["Walmart"][0] == 56.0                  # "a lead of 17.4 PPTs"
    question = next(q for q in friday["questions"] if q["expected_code"] == "BF2")
    assert (question["expected_base"], question["actual_base"]) == (259, 189)                  # the report's bases


def test_each_expectation_survey_is_compared_with_the_same_season_and_the_year_before():
    pairs = [(c["expected"]["survey_id"], c["actual"]["survey_id"], c["same_season"]) for c in built()["Halloween"]["comparisons"]]
    assert pairs == [(264, 443, False), (433, 443, True)]   # Sep 2026 against Nov 2025; Sep 2025 against Nov 2025


def test_a_reworded_multi_choice_list_pairs_by_meaning():
    celebrate = rows(comparison(built()["Halloween"], 433, 443), "HW5")
    assert "Pass out candy" in celebrate and "Passed out candy" not in celebrate   # shown once, under the expected wording
    question = next(q for q in comparison(built()["Halloween"], 433, 443)["questions"] if q["expected_code"] == "HW5")
    assert next(r["actual_label"] for r in question["rows"] if r["label"] == "Pass out candy") == "Passed out candy"
    same = expectations.meaning
    assert same("Go go a restaurant") == same("Went to a restaurant")                        # July 4th 2026's typo
    assert same("Shop (online or in-store)") == same("Went shopping (online or in-store)") == same("Shopped (online or in-store)")
    assert same("Give or received gifts") == same("Gave or received gifts") != same("Give or receive flowers")
    assert same("No plans to celebrate") == same("Did not celebrate")                        # config same_answers


def test_halloween_2024_expectations_pair_with_2023_by_meaning_not_by_the_files_order():
    """28 Nov 2026 check, Expected 29 Jul 2024 vs actual 6 Nov 2023: HW5 holds both lists in one order, where the
    2023 list sits elsewhere, so pairing by place set Trick-or-treating (35.2%) against "Passed out candy" (44.6%):
    −9.4 and significant. The real counts (base 321 and 258), as the raw answers give them."""
    order = ["Costume party", "Trick-or-treating", "Passed out candy", "Pass out candy", "Visited friends or family",
             "Visit friends or family", "Went Trick-or-treating", "Costume contest", "Went to a restaurant / bar",
             "Go to a restaurant / bar", "Decorated the house / apartment", "Decorate the house / apartment",
             "Go shopping (online or in-store)", "Gave or received gifts other than candy",
             "Give or receive gifts other than candy", "Other (please specify)", "Went shopping (online or in-store)",
             "Did not celebrate", "No plans to celebrate"]
    actual = {"Costume party": 70, "Passed out candy": 115, "Visited friends or family": 89, "Went Trick-or-treating": 87,
              "Costume contest": 40, "Went to a restaurant / bar": 33, "Decorated the house / apartment": 126,
              "Gave or received gifts other than candy": 36, "Other (please specify)": 9,
              "Went shopping (online or in-store)": 63, "Did not celebrate": 3}
    expected = {"Costume party": 75, "Trick-or-treating": 113, "Pass out candy": 214, "Visit friends or family": 114,
                "Costume contest": 33, "Go to a restaurant / bar": 51, "Decorate the house / apartment": 170,
                "Go shopping (online or in-store)": 74, "Give or receive gifts other than candy": 42,
                "Other (please specify)": 9, "No plans to celebrate": 10}
    file = {"qcode": "HW5", "waves": [[131, "2023-11-06", 2], [171, "2024-07-29", 1]], "cuts": [["total", "Total"]],
            "versions": ["How, if at all, did you celebrate Halloween this year?", "How, if at all, will you celebrate Halloween this year?"],
            "answers": [[label, None, label] for label in order], "w": [], "c": [], "a": [], "n": [], "b": []}
    for wave, (counts, base) in enumerate([(actual, 258), (expected, 321)]):
        for label, n in counts.items():
            for key, value in zip(("w", "c", "a", "n", "b"), (wave, 0, order.index(label), n, base)):
                file[key].append(value)
    question = Question(file)
    found = {r["label"]: (r["actual_label"], r["difference"], r["significant"]) for r in expectations.compare(question, 1, question, 0)["rows"]}
    assert found["Trick-or-treating"] == ("Went Trick-or-treating", 1.5, False)    # shown −9.4, significant
    assert found["Pass out candy"][:2] == ("Passed out candy", 22.1)               # shown +32.2
    assert found["Go shopping (online or in-store)"] == ("Went shopping (online or in-store)", -1.4, False)   # +9.1 sig
    assert found["Give or receive gifts other than candy"][1:] == (-0.9, False)     # +9.6 sig
    assert found["Other (please specify)"] == ("Other (please specify)", -0.7, False)   # −21.6 sig
    assert found["No plans to celebrate"][0] == "Did not celebrate" and len(found) == 11


def test_another_scale_afterwards_is_left_out_and_codes_never_pair_alone():
    """Big Deal Days 13 Oct 2025 asked yes / no / cannot remember where its expectation asked "Expect to purchase…"
    (the 28 Nov check: "Expect to browse" set against "No"); Singles' Day 2025 numbered the same answers backwards."""
    from tests.test_weekly_report import tiny_file
    expect = ("Expect to purchase", "Expect to browse, but don’t know whether I will purchase",
              "Do not expect to browse or purchase", "Don't know")
    before = Question(tiny_file([[(80, 404), (166, 404), (93, 404), (65, 404)]], labels=expect))
    yes_no = Question(tiny_file([[(148, 404), (220, 404), (36, 404)]], labels=("Yes", "No", "Cannot remember")))
    assert expectations.pair_answers(before, 0, yes_no, 0) == []
    backwards = Question(tiny_file([[(40, 400), (200, 400), (80, 400), (80, 400)]], labels=(
        "Don't know", "Did not browse or purchase during a Single's Day promotion", "Browsed, but did not purchase",
        "Purchased during a Single's Day promotion")))
    assert expectations.pair_answers(before, 0, backwards, 0) == [(0, 3), (1, 2), (2, 1), (3, 0)]


def test_an_older_survey_asked_under_a_weekly_code_is_compared():
    """Mother's Day 2023 asked MD2 as Q16 (6 Mar) and MDR2 as Q23 (15 May): config asked_as joins them (raw counts)."""
    from tests.test_weekly_report import tiny_file
    plans = ("Spend a lot less than last year", "Spend slightly less than last year", "Spend about the same as last year",
             "Spend slightly more than last year", "Spend a lot more than last year", "Don't know")
    before = tiny_file([[(n, 215) for n in (18, 34, 96, 48, 14, 5)]], labels=plans)
    after = tiny_file([[(n, 177) for n in (20, 20, 60, 36, 37, 4)]], labels=tuple(p.replace("Spend", "Spent") for p in plans))
    for file, code, survey, day, wording in ((before, "Q16", 91, "2023-03-06", "How do you expect your Mother's Day 2023 spending to compare to last year?"),
                                             (after, "Q23", 102, "2023-05-15", "How did your Mother's Day 2023 spending to compare to last year?")):
        file.update(qcode=code, waves=[[survey, day, 1]], versions=[wording])
    events = expectations.build({"Q16": Question(before), "Q23": Question(after)}, {})["events"]
    mothers = next(e for e in events if e["name"] == "Mother's Day")
    (compared,) = mothers["comparisons"]
    (question,) = compared["questions"]
    assert (compared["expected"]["survey_id"], compared["actual"]["survey_id"], question["expected_code"]) == (91, 102, "Q16")
    assert question["rows"][0]["difference"] == round(100 * (18 / 215 - 20 / 177), 1) and question["net"] is not None
    assert compared["spend"] is None   # their dollar amounts were never loaded: no spend cards rather than two empty ones


def test_each_survey_keeps_its_own_answer_wording():
    """A question file words an answer as its newest survey does: 6 Nov 2023's code 3 is "I did not celebrate or spend
    on Halloween this year" in its own book, not 2026's "I don't celebrate…". A book code naming another answer of the
    file (a borrowed survey carries the question's codes) is no rewording and is not taken."""
    from tests.test_weekly_report import tiny_file
    file = tiny_file([[(10, 100), (20, 100), (70, 100)]], labels=("I celebrated but did not spend on Halloween this year",
                                                                  "I spent on Halloween this year", "I don't celebrate or spend on Halloween"))
    file["versions"] = ["Did you spend on or celebrate Halloween this year?"]
    book = {"questions": [{"id": "Q8", "text": "Did you spend on or celebrate Halloween this year?", "groups": [{"rows": [
        {"label": "I celebrated but did not spend on Halloween this year", "code": 0},
        {"label": "I spent on Halloween this year", "code": 1},
        {"label": "I did not celebrate or spend on Halloween this year", "code": 2}]}]}]}
    assert expectations.own_wording(Question(file), 0, book)[1][2] == "I did not celebrate or spend on Halloween this year"
    swapped = {"questions": [{**book["questions"][0], "groups": [{"rows": [
        {"label": "I spent on Halloween this year", "code": 0}, {"label": "I celebrated but did not spend on Halloween this year", "code": 1},
        {"label": "I don't celebrate or spend on Halloween", "code": 2}]}]}]}
    assert expectations.own_wording(Question(file), 0, swapped)[1] == Question(file).labels


def test_net_scores_only_for_the_questions_listed():
    halloween = comparison(built()["Halloween"], 264, 443)
    assert [q["expected_code"] for q in halloween["questions"] if q["net"]] == ["HW2"]


def test_a_wave_far_from_the_event_belongs_to_neither_side():
    fielded = [date(2026, 1, 12), date(2026, 9, 14), date(2026, 11, 2)]   # a January follow-up, before, after
    assert [expectations.around(day, "10-31", before=True) for day in fielded] == [False, True, False]
    assert [expectations.around(day, "10-31", before=False) for day in fielded] == [False, False, True]


def test_a_reordered_multi_choice_list_pairs_by_label():
    from tests.test_weekly_report import tiny_file
    before = tiny_file([[(10, 100), (20, 100)]], labels=("Candy", "Costumes"))
    after = tiny_file([[(30, 100), (40, 100)]], labels=("Costumes", "Candy"))
    for file in (before, after):
        file["answers"] = [[label, None, label] for _, _, label in file["answers"]]   # multi-choice: no codes
    pairs = expectations.pair_answers(Question(before), 0, Question(after), 0)
    assert pairs == [(0, 1), (1, 0)]


def test_a_code_reused_for_another_question_is_left_out():
    """M1 asked about mass merchants in Dec 2025 and about Memorial Day plans in Mar 2026: only the second is an
    expectation of Memorial Day (config/expectations.yml mentions: memorial day)."""
    from tests.test_weekly_report import tiny_file
    before = tiny_file([[(40, 100), (60, 100)]] * 2)
    before["waves"] = [[1, "2025-12-08", 1], [2, "2026-03-09", 2]]
    before["versions"] = ["Have you purchased from any of these mass merchandisers?", "Do you expect to spend money on Memorial Day 2026?"]
    before["qcode"] = "M1"
    after = tiny_file([[(30, 100), (70, 100)]])
    after["waves"] = [[3, "2026-06-01", 1]]
    after["versions"] = ["Did you spend money on Memorial Day 2026?"]
    after["qcode"] = "C4"
    numbers = {}
    memorial = next(e for e in expectations.build({"M1": Question(before), "C4": Question(after)}, numbers)["events"]
                    if e["name"] == "Memorial Day")
    assert [(c["expected"]["survey_id"], c["actual"]["survey_id"]) for c in memorial["comparisons"]] == [(2, 3)]


def test_an_outlook_question_gives_each_surveys_answers_and_net_more():
    """HX2 on 28 Sep 2026 as the report prints it: 12.5 + 19.0 ... "Net More: 4.6%" (made-up counts, same shares)."""
    from tests.test_weekly_report import tiny_file
    labels = ("Spend a lot less", "Spend slightly less", "Spend around the same", "Spend slightly more", "Spend a lot more", "Don't know")
    file = tiny_file([[(125, 1000), (125, 1000), (382, 1000), (190, 1000), (106, 1000), (72, 1000)]], labels)
    file["answers"] = [[label, code + 1, label] for code, (_, _, label) in enumerate(file["answers"])]
    found = expectations.outlook(Question(file), "Holiday spending")
    assert found["net"] == [4.6] and found["rows"][2]["values"] == [38.2] and found["bases"] == [1000]
