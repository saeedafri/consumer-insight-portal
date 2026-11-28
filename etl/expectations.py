"""Expected vs actual for retail events (Halloween, Black Friday…), computed by the ETL so the portal only has to show it.

Who calls it: etl/publish.py write_views, after it has written every wave's book and the per-question files. build()
reads those files, each survey's own wording from its book, plus the spend answers (one database query: open numbers
are not in the question files), and publish() writes one file, api/v1/expectations.json.gz, which the Expected vs
actual screen (frontend/src/screens/Expectations.tsx) shows as it is. The API route /api/v1/expectations is the
fallback when nginx is absent.

For each event of config/expectations.yml, every survey fielded before the event (what people expect to do) is set
against the survey after it the same year (did they) and the one the year before (the seasonal report's
"Expectations 2026 vs Actual 2025"). Older surveys asked the same questions under the weekly Q-codes (Mother's Day
2023: Q15 for MD1): config asked_as names them. Per question: each answer's % on both sides, the difference and
whether it is significant, and for a more/less question the net score. Answers pair by meaning, never by place or code
alone (pair_answers). For an event with a spend question: the median spend and the market size (share who spend x US
adults x median). Also the outlook questions asked again and again (holiday spending and finances): each survey's
answers and net score. Checked against the 7 Oct 2026 seasonal report and the 28 Nov 2026 end-to-end check
(tests/test_expectations.py).
"""
from __future__ import annotations

import gzip
import json
import re
import statistics
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import bindparam, text

from etl import weekly_report
from etl.sectors import find
from etl.weekly_report import Question, read_questions, share, significant
from shared.core.database import get_engine

CONFIG = Path(__file__).resolve().parents[1] / "config" / "expectations.yml"
DAYS_BEFORE = 183   # expectations: asked up to half a year ahead (Black Friday plans in August)
DAYS_AFTER = 122    # what people did: asked within four months


@lru_cache(maxsize=1)
def settings() -> dict:
    """config/expectations.yml: each event's day, question pairs and spend questions, and the US adult population."""
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def around(fielded: date, day: str, before: bool) -> bool:
    """Whether a survey fielded on `fielded` asks ahead of the event's day (month-day) of its year, half a year at most,
    or after it, four months at most. A survey further away (a January follow-up) belongs to neither side."""
    month, dom = (int(part) for part in day.split("-"))
    gap = (date(fielded.year, month, dom) - fielded).days   # days until the event; negative once it has passed
    return 0 < gap <= DAYS_BEFORE if before else 0 < -gap <= DAYS_AFTER


def plain(label: str) -> tuple[str, ...]:
    """An answer in plain words, so one answer worded before and after the event reads the same: lower case, "don't"
    as "do not", each word without its ending ("Passed" and "Pass" are "pas", "Shopping" and "Shop" are "shop"), and the
    words of config answer_words swapped or dropped ("Gave" is "give"; "Went to a restaurant" is "restaurant")."""
    words = settings()["answer_words"]
    found = []
    for word in re.findall(r"[a-z0-9]+", label.lower().replace("’", "'").replace("n't", " not")):
        word = words.get(word, word)
        if word:
            found.append(re.sub(r"(.)\1$", r"\1", re.sub(r"(?:ing|ed|e)$", "", word)))
    return tuple(found)


@lru_cache(maxsize=None)
def meaning(label: str) -> tuple[str, ...]:
    """What an answer says, to pair it with the other side's: its plain words, or those of the expectation it answers
    when config same_answers names it as a rewording ("Did not celebrate" answers "No plans to celebrate")."""
    reworded = {plain(after): plain(before) for after, before in settings()["same_answers"].items()}
    return reworded.get(plain(label), plain(label))


def pair_answers(expected: Question, e_at: int, actual: Question, a_at: int) -> list[tuple[int, int]]:
    """Which expected answer is which actual one: the answers that say the same (meaning). Never by place or answer
    code alone (28 Nov 2026 check): Halloween 2023's list came in another order (Trick-or-treating was set against
    "Passed out candy"), Singles' Day's codes ran backwards in 2025, and Big Deal Days 2025 asked yes / no about 2024
    under the expectation's code. A single-choice question most of whose answers find no partner is another scale
    ("Expect to purchase" against "Yes"): no pair at all, so it is left out rather than half compared."""
    mine, theirs = expected.offered(e_at), actual.offered(a_at)
    by_meaning = {meaning(actual.labels[b]): b for b in theirs}
    pairs = [(a, by_meaning[meaning(expected.labels[a])]) for a in mine if meaning(expected.labels[a]) in by_meaning]
    single = all(expected.codes[a] is not None for a in mine)
    return [] if single and 2 * len(pairs) <= len(mine) else pairs


def own_wording(question: Question, at: int, book: dict | None) -> tuple[str, list[str]]:
    """The question and its answers as the survey at `at` worded them, from its book. A question file keeps one wording
    per answer, its newest survey's: Halloween 2023's "I did not celebrate or spend on Halloween this year" showed as
    2026's "I don't celebrate or spend on Halloween". An answer takes the book's label that says the same, else the
    book's label of its code when that label says nothing the file's answers say: a borrowed survey can carry the
    question's codes (Singles' Day 2023's "Expect to purchase" is code 1 in its book, 4 in the file)."""
    labels = list(question.labels)
    found = find(book, question.qcode, {question.sentences[at]}) if book else None
    if not found:
        return question.wordings[at], labels
    rows = [row for group in found["groups"] for row in group["rows"]]
    said = {plain(row["label"]): row["label"] for row in rows}   # its own glyphs too: "Don't" where the file has "Don’t"
    offered = question.offered(at)
    mine = {plain(labels[a]) for a in offered}
    spare = {row["code"]: row["label"] for row in rows if row["code"] is not None and plain(row["label"]) not in mine}
    for a in offered:
        labels[a] = said.get(plain(labels[a])) or spare.get(question.codes[a]) or labels[a]
    return found["text"], labels


def compare(expected: Question, e_at: int, actual: Question, a_at: int, with_net: bool = False, books=None) -> dict:
    """One question on both sides: per answer the expected and actual %, expected minus actual, and whether that gap is
    significant (two-proportion test, Benjamini-Hochberg over the question's answers); `with_net`: the net score of a
    more/less question (% more minus % less; config/expectations.yml lists them: a spend band "Less than $25" is not one).
    `books` (survey id -> its book, or None) gives each side its own wording."""
    e_text, e_labels = own_wording(expected, e_at, books(expected.ids[e_at]) if books else None)
    a_text, a_labels = own_wording(actual, a_at, books(actual.ids[a_at]) if books else None)
    e_total, a_total = expected.total, actual.total
    rows, tests, sides = [], [], {"up": [], "down": []}
    words = weekly_report.settings()["net_words"]
    for a, b in pair_answers(expected, e_at, actual, a_at):
        (n1, base1), (n2, base2) = expected.counts(e_at, e_total, [a]), actual.counts(a_at, a_total, [b])
        if not base1 or not base2:
            continue
        rows.append({"label": e_labels[a], "actual_label": a_labels[b], "expected": round(100 * n1 / base1, 1),
                     "actual": round(100 * n2 / base2, 1), "difference": round(100 * (n1 / base1 - n2 / base2), 1)})
        tests.append((n2, base2, n1, base1))
        label = expected.labels[a].lower()
        for side, key in (("up", "positive"), ("down", "negative")):
            if any(w in label for w in words[key]):
                sides[side].append((a, b))
    for row, real in zip(rows, significant(tests)):
        row["significant"] = real
    net = None
    if with_net and sides["up"] and sides["down"]:
        def score(question, at, cuts, pick):
            return share(question, at, cuts, [p[pick] for p in sides["up"]]) - share(question, at, cuts, [p[pick] for p in sides["down"]])
        net = {"expected": round(score(expected, e_at, e_total, 0), 1), "actual": round(score(actual, a_at, a_total, 1), 1)}
    return {"expected_code": expected.qcode, "actual_code": actual.qcode, "expected_text": e_text, "actual_text": a_text,
            "expected_base": expected.counts(e_at, e_total, [])[1], "actual_base": actual.counts(a_at, a_total, [])[1],
            "rows": rows, "net": net}


def spending(event: dict, spenders: tuple[Question, int] | None, survey_id: int, code: str, numbers: dict) -> dict | None:
    """One side's median spend (of `code`, this survey's open spend question) and the market size: the spenders' share
    (from `spenders`, this survey's spenders question and its place; None: no market size) x US adults x the median.
    None when that survey has no spend answers."""
    values = numbers.get((survey_id, code))
    if not values:
        return None
    spent = None
    if spenders:
        question, at = spenders
        spent = share(question, at, question.total, [a for a in question.offered(at) if question.codes[a] in event["spenders"]["codes"]])
    median = statistics.median(values)
    market = None if spent is None else round(spent / 100 * settings()["us_adults_millions"] * median / 1000, 1)
    return {"median": median, "answers": len(values), "spenders": None if spent is None else round(spent, 1),
            "market_billions": market}


def outlook(question: Question, title: str) -> dict:
    """One outlook question across every survey that asked it (the seasonal report's "2026 vs 2025" holiday spending
    and finances, Figures 11-12): per answer code its % in each survey, the base, and the net score (more minus less,
    or better minus worse). Labels as the newest survey words them."""
    words = weekly_report.settings()["net_words"]
    labels: dict[int, str] = {}
    for a in range(len(question.labels)):
        labels.setdefault(question.codes[a], question.labels[a])   # first seen; overwritten below by newer wording
    surveys = list(range(len(question.ids)))
    rows: dict[int, list[float | None]] = {}
    nets, bases = [], []
    for k, at in enumerate(surveys):
        base = question.counts(at, question.total, [])[1]
        bases.append(base)
        up = down = 0.0
        for a in question.offered(at):
            code, label = question.codes[a], question.labels[a].lower()
            labels[code] = question.labels[a]
            value = share(question, at, question.total, [a])
            rows.setdefault(code, [None] * len(surveys))[k] = None if value is None else round(value, 1)
            up += value if value is not None and any(w in label for w in words["positive"]) else 0
            down += value if value is not None and any(w in label for w in words["negative"]) else 0
        nets.append(round(up - down, 1) if base else None)
    return {"title": title, "question": question.qcode, "dates": question.dates, "bases": bases, "net": nets,
            "rows": [{"label": labels[code], "values": values} for code, values in sorted(rows.items())]}


def asked(event: dict, questions: dict[str, Question], code: str) -> dict[int, tuple[Question, int]]:
    """Every survey that asked the event's question `code`, by survey id, with its question file and place: the waves
    of the code's own file, and the older surveys that asked it under another code (config asked_as)."""
    found = {survey: (questions[code], at) for at, survey in enumerate(questions[code].ids)} if code in questions else {}
    for survey, codes in event.get("asked_as", {}).items():
        question = questions.get(codes.get(code))
        if question and question.position(survey) is not None:
            found[survey] = (question, question.position(survey))
    return found


def build(questions: dict[str, Question], numbers: dict[tuple[int, str], list[float]], books=None) -> dict:
    """Every event's comparisons from the tracker's indexed question files (by code), the open spend answers (by
    (survey_id, code)) and `books` (survey id -> its book, for each survey's own wording; None: the files' wording):
    each expectation survey against the actual survey of the same year and of the year before, newest first."""
    events = []
    for event in settings()["events"]:
        found = {code: asked(event, questions, code) for pair in event["questions"].items() for code in pair}
        older = event.get("asked_as", {})
        mention = event["mentions"].lower()   # a code reused for another question (M1: mass merchants) never mentions it

        def surveys(codes, before: bool) -> list[tuple[int, date]]:   # the event's surveys on one side, newest first
            days = {survey: question.days[at] for code in codes for survey, (question, at) in found[code].items()
                    if mention in question.wordings[at].lower() and around(question.days[at], event["day"], before)}
            return sorted(days.items(), key=lambda item: item[1], reverse=True)

        comparisons = []
        for e_id, e_day in surveys(event["questions"], before=True):
            for a_id, a_day in surveys(event["questions"].values(), before=False):
                if a_day.year not in (e_day.year, e_day.year - 1):
                    continue
                compared = [compare(*found[e][e_id], *found[a][a_id], e in event.get("net", []), books)
                            for e, a in event["questions"].items() if e_id in found[e] and a_id in found[a]]
                compared = [question for question in compared if question["rows"]]
                if not compared:
                    continue
                spend = None
                if "spend" in event:
                    (e_spend, a_spend), = event["spend"].items()
                    rule = event.get("spenders", {}).get("question")
                    spend = {"expected": spending(event, found.get(rule, {}).get(e_id), e_id,
                                                  older.get(e_id, {}).get(e_spend, e_spend), numbers),
                             "actual": spending(event, found.get(event["questions"].get(rule), {}).get(a_id), a_id,
                                                older.get(a_id, {}).get(a_spend, a_spend), numbers)}
                    spend = spend if any(spend.values()) else None   # 2023-2025 dollar amounts were never loaded
                comparisons.append({"expected": {"survey_id": e_id, "date": e_day.isoformat()},
                                    "actual": {"survey_id": a_id, "date": a_day.isoformat()},
                                    "same_season": a_day.year == e_day.year, "questions": compared, "spend": spend})
        if comparisons:
            events.append({"name": event["name"], "comparisons": comparisons})
    outlooks = [outlook(questions[o["question"]], o["title"]) for o in settings().get("outlooks", []) if o["question"] in questions]
    return {"us_adults_millions": settings()["us_adults_millions"], "events": events, "outlooks": outlooks}


_SPEND_ANSWERS = """
    SELECT a.survey_id, q.qcode, a.value_number
      FROM cip_question q
      JOIN cip_field f ON f.question_id = q.question_id
      STRAIGHT_JOIN cip_answer a ON a.survey_id = f.survey_id AND a.field_id = f.field_id   -- the field's answers only:
                                                                                         -- otherwise MySQL reads the whole wave (8 s, not 0.1)
      JOIN cip_respondent r ON r.respondent_id = a.respondent_id AND r.is_qualified = 1
     WHERE q.survey_id IN :ids AND q.qcode IN :codes AND a.value_number IS NOT NULL"""


def spend_answers(survey_ids: list[int], codes: list[str]) -> dict[tuple[int, str], list[float]]:
    """The open spend answers ("how much, in dollars…") of qualified respondents, per (survey_id, code): one query.
    A spend question is one number per respondent (one field); a grid of amounts would mix its rows here."""
    if not survey_ids or not codes:
        return {}
    query = text(_SPEND_ANSWERS).bindparams(bindparam("ids", expanding=True), bindparam("codes", expanding=True))
    found: dict[tuple[int, str], list[float]] = {}
    with get_engine("app").connect() as conn:
        for survey_id, code, value in conn.execute(query, {"ids": survey_ids, "codes": codes}):
            found.setdefault((survey_id, code), []).append(float(value))
    return found


def publish(out: Path, write) -> int:
    """Called by etl/publish.py once the books and question files are written: api/v1/expectations.json.gz from the
    files in `out` and the spend answers. Returns the bytes written."""
    family, study = weekly_report.settings()["family"], weekly_report.settings()["study_type"]
    events = settings()["events"]
    questions = read_questions(out / "api/v1/questions" / family / study,
                               {code for e in events for pair in e["questions"].items() for code in pair}
                               | {code for e in events for codes in e.get("asked_as", {}).values() for code in codes.values()}
                               | {o["question"] for o in settings().get("outlooks", [])})
    spends = [e for e in events if "spend" in e]
    surveys = {survey for e in spends for pair in e["questions"].items() for code in pair for survey in asked(e, questions, code)}
    codes = {code for e in spends for pair in e["spend"].items() for code in pair} \
        | {code for e in spends for mapped in e.get("asked_as", {}).values() for code in mapped.values()}   # only open numbers come back
    numbers = spend_answers(sorted(surveys), sorted(codes))

    @lru_cache(maxsize=None)
    def book(survey_id: int) -> dict | None:   # a survey's own wording, read once and only for the surveys compared
        path = out / "api/v1/waves" / str(survey_id) / "book.json.gz"
        return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else None
    return write(out / "api/v1/expectations", build(questions, numbers, book))
