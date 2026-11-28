"""The Databank's sector tables, computed by the ETL so the portal only has to show them.

Who calls it: etl/publish.py, after it has written every wave's book (api/v1/waves/<id>/book.json.gz) and the
per-question files. build() finds each sector question in the books and takes its exact counts from the question
files (no database); publish() writes one file for every sector, api/v1/sectors.json.gz, which the Sectors screen
(frontend/src/screens/Sectors.tsx) shows as it is. The API route /api/v1/sectors is the fallback when nginx is absent.

Each sector, as the Databank lays it out: one column per survey the sector ran (sectors rotate, so about every 12
weeks, back to 2022), a purchase-rate row (% of all respondents who bought in the category in the past three months),
then one table per tab (retailers, brands, categories), each row an answer's % of the respondents asked (the buyers),
and the median spend band per survey (the Sector databank's and Home's "Median spend" card, etl/glance.py) with the
average spend estimated from its bands (the Sector databank's "Spend by sector").

Finding a sector's surveys and questions:
  surveys    tagged with the sector's module since Jul 2025; before that, the survey title names it ("Shopping and
             Spending - inc Dept Stores + …", the rule in config/survey_calendar.yml); or named in config/sectors.yml
             also_ran, where a title misses a module the survey ran. A survey whose sector questions went unanswered
             (only the purchase question has answers) is left out
  questions  by code when the wording agrees; older surveys numbered their questions Q1, Q2…, so there by wording (a
             question asked in other words: config/sectors.yml older_wordings). The wording also tells reused codes
             apart: DS1-DS3 ask about drugstores in drugstore weeks and about dollar stores in off-price weeks, and M1-M2
             were reused for Memorial Day in Mar 2026.
Which sectors and questions: config/sectors.yml. Checked against the Databank page of 6 Nov 2026 (Department stores):
tests/test_sectors.py.
"""
from __future__ import annotations

import gzip
from datetime import date
import json
import re
from functools import lru_cache
from itertools import accumulate
from pathlib import Path

import yaml

from etl import survey_calendar, weekly_report
from etl.weekly_report import Question, band, first_sentence, margin_of_error, read_questions, read_waves, share

CONFIG = Path(__file__).resolve().parents[1] / "config"


@lru_cache(maxsize=1)
def settings() -> dict:
    """config/sectors.yml (each sector's module, purchase question and tables) plus each module's title rule
    (config/survey_calendar.yml sectors: title), as {module name: regex}."""
    rules = yaml.safe_load((CONFIG / "sectors.yml").read_text(encoding="utf-8"))
    return {**rules, "titles": {s["name"]: s["title"] for s in survey_calendar.load_config()["sectors"]}}


def ran(wave: dict, sector: dict) -> bool:
    """Whether a survey ran a sector: tagged with its module, named in config/sectors.yml also_ran (a title that misses a
    module the survey ran), or, before tags, titled with it. Also used by etl/retailers.py."""
    tagged = sector["module"] in (wave.get("modules") or []) or sector["name"] in settings()["also_ran"].get(wave["survey_id"], [])
    return tagged or bool(not wave.get("modules") and re.search(settings()["titles"][sector["module"]], wave.get("title") or "", re.I))


def sector_waves(waves: list[dict], sector: dict) -> list[dict]:
    """The surveys of one sector, oldest first (ran). One per date: a parallel panel fielded the same week (titles ending
    "- RIWI", Dec 2023) is left out."""
    skip = tuple(settings()["leave_out_titles"])
    found = {}
    for wave in waves:
        if ran(wave, sector) and not any(word in (wave.get("title") or "") for word in skip):
            found.setdefault(wave["wave_date"], wave)
    return list(found.values())


def find(book: dict, code: str, sentences: set[str]) -> dict | None:
    """One sector question in a survey's book: by its code when the wording is one of `sentences`, else by its wording.
    Open-ended answers coded into themes ("— Other (please specify)") repeat the wording and are skipped."""
    asked = [q for q in book["questions"] if "coded" not in q and first_sentence(q["text"]) in sentences]
    return next((q for q in asked if q["id"] == code), asked[0] if asked else None)


def locate(question_file, found: dict | None, survey_id: int) -> tuple[Question, int] | None:
    """The published question file and place of a question found in a survey's book: its exact counts (the book's
    % are rounded, so 40.65 would show as 40.6 where the Databank shows 40.7)."""
    question = question_file(found["id"]) if found else None
    at = question.position(survey_id) if question else None
    return None if at is None else (question, at)


def median_band(rows: list[dict]) -> str | None:
    """The spend band the middle buyer's answer falls in ("$201 - $300"), from one survey's book rows (label, Total %);
    answers without a dollar amount ("Cannot remember") are left out. The book, not the question file: a reused code's
    file carries its newest wording's labels (DS5 is drugstore spend in drugstore weeks, the reason for a dollar store
    visit in off-price weeks), and a % rounded to 0.1 moves a middle band only on an exact tie. None under three bands."""
    bands = sorted((amount[0], row["label"], row["Total"] or 0) for row in rows if (amount := band(row["label"])))
    shares = [share for *_, share in bands]
    if len(bands) < 3 or not sum(shares):
        return None
    return next(label for (_, label, _), running in zip(bands, accumulate(shares)) if running >= sum(shares) / 2)


def average_spend(rows: list[dict], question: Question, at: int) -> int | None:
    """The average spend in dollars estimated from band mid-points, an open top band ("More than $500") counted at its
    floor, as Ask estimates one (api/ask_figures.py middle). The bands: one survey's book rows (its own labels; a reused
    code's file has other surveys' labels under the same answer code), each counted exactly from wave `at` of its
    question file by answer code: the book's % rounded to 0.1 put 36 of 182 averages $1 off (Clothing $215 for $214, the
    E2E check of 28 Nov 2026). Answers without a dollar amount left out. The Sector databank's "Spend by sector" (the
    roadmap's Sector Spend Insights, 27 Nov 2026). None under three bands."""
    count = {question.codes[a]: question.counts(at, question.total, [a])[0] for a in question.offered(at)}
    bands = [(amount, count.get(row["code"], 0)) for row in rows if (amount := band(row["label"]))]
    total = sum(n for _, n in bands)
    if len(bands) < 3 or not total:
        return None
    return round(sum(n * ((low + high) / 2 if high is not None else low) for (low, high), n in bands) / total)


def changes(values: list[float | None], waves: list[dict]) -> list[dict]:
    """A row's newest figure against the same survey about a year earlier (±4 weeks) and the sector's survey before:
    the "vs LY" and "vs Aug 17" badges of its cards, as the at-a-glance tiles show theirs (components/Glance.tsx)."""
    now = date.fromisoformat(waves[-1]["date"])
    earlier = [(k, date.fromisoformat(w["date"])) for k, w in enumerate(waves[:-1]) if values[k] is not None]
    year_ago = [k for k, day in earlier if abs((now - day).days - 364) <= 28]
    found = [{"d": round(values[-1] - values[year_ago[-1]], 1), "label": "vs LY"}] if year_ago else []
    if earlier:
        k, day = earlier[-1]
        found.append({"d": round(values[-1] - values[k], 1), "label": f"vs {day:%b} {day.day}"})
    return found


def newest_cards(sector: dict) -> list[dict]:
    """The sector's newest survey in three cards, drawn as they are by the Sector databank and Home (etl/glance.py):
    its leading retailer (or brand, or platform), its top product or category (the first tab titled Products or
    Categories), and the median spend, else the purchase rate. Each: kind, title, value, note, change badges and the
    tab it opens. "Of all adults" where everyone was asked (M1 of mass merchants), else of the sector's buyers."""
    products = next((t for t in sector["tables"][1:] if t["title"].startswith(("Products", "Categories"))), None)
    cards = []
    for kind, word, table in [("leader", "Leading", sector["tables"][0]), ("product", "Top", products)]:
        row = table and next((r for r in table["rows"] if r["values"][-1] is not None), None)   # rows: biggest in the newest first
        if row:
            singular = table["title"].split()[0].lower()
            singular = singular[:-3] + "y" if singular.endswith("ies") else singular.removesuffix("s")   # "Categories" → "category"
            who = "all adults" if table["bases"][-1] == sector["waves"][-1]["respondents"] else sector["buyers"]
            cards.append({"kind": kind, "title": f"{word} {singular}", "value": row["label"],
                          "note": f"{row['values'][-1]:.1f}% of {who}, past three months",
                          "changes": changes(row["values"], sector["waves"]), "tab": table["title"]})
    median = (sector["spend"] or {}).get("median", [None])[-1]
    bought = (sector["purchase"] or {}).get("values", [None])[-1]
    if median:
        cards.append({"kind": "spend", "title": "Median spend", "value": median,
                      "note": f"half of {sector['buyers']} spent less, half more, past three months", "changes": [], "tab": None})
    elif bought is not None:
        cards.append({"kind": "purchase", "title": "Bought in the sector", "value": f"{bought:.1f}%", "note": sector["purchase"]["label"],
                      "changes": changes(sector["purchase"]["values"], sector["waves"]), "tab": None})
    return cards


def build(books: dict[int, dict], waves: list[dict], question_file) -> dict:
    """Every sector of config/sectors.yml from the tracker's waves (oldest first), their books (by survey_id) to find
    each question, and `question_file` (code -> Question or None) for its counts. A sector's columns: its surveys that
    asked any of its questions."""
    skip = tuple(weekly_report.settings()["leave_out_answers"])
    sectors = []
    for sector in settings()["sectors"]:
        purchase = sector.get("purchase")
        codes = [*([purchase["question"]] if purchase else []), *sector["tables"].values(), *([sector["spend"]] if "spend" in sector else [])]
        surveys = [w for w in sector_waves(waves, sector) if w["survey_id"] in books]
        tagged = [w for w in surveys if w.get("modules")]
        if not tagged:
            continue
        sentences = {}   # each question's wording, as the newest tagged survey asked it, and its older wordings
        for code in codes:
            asked = [q for w in tagged for q in books[w["survey_id"]]["questions"] if q["id"] == code]
            if asked:
                sentences[code] = {first_sentence(text) for text in [asked[-1]["text"], *sector.get("older_wordings", {}).get(code, [])]}
        found = [{code: find(books[w["survey_id"]], code, wording) for code, wording in sentences.items()} for w in surveys]
        # a survey that asked only the purchase question is left out: its follow-ups went unanswered (Footwear 1 Jun 2026),
        # and a column of dashes says nothing
        keep = [k for k, questions in enumerate(found) if any(q for code, q in questions.items() if code != (purchase or {}).get("question"))]
        surveys, found = [surveys[k] for k in keep], [found[k] for k in keep]
        if not surveys:   # none of its questions found (a code mistyped in the config): the other sectors still publish
            continue

        def table(code: str) -> dict:
            """One tab: each answer's % per survey, biggest in the newest first, and the respondents asked per survey.
            An answer spelled differently over the years ("Dillards", "Dillard's") is one row, under its newest label."""
            rows: dict[str, list[float | None]] = {}
            labels: dict[str, str] = {}
            bases = []
            for k, (wave, questions) in enumerate(zip(surveys, found)):
                hit = locate(question_file, questions.get(code), wave["survey_id"])
                if hit is None:
                    bases.append(None)
                    continue
                question, at = hit
                bases.append(question.counts(at, question.total, [])[1])
                for a in question.offered(at):
                    label, value = question.labels[a], share(question, at, question.total, [a])
                    if value is not None and not label.lower().startswith(skip):
                        key = re.sub(r"[^a-z0-9]", "", label.lower())
                        rows.setdefault(key, [None] * len(found))[k] = value   # rounded once the cards' changes are worked out
                        labels[key] = label
            latest_first = sorted(rows.items(), key=lambda row: [-(v if v is not None else -1) for v in reversed(row[1])])
            return {"rows": [{"label": labels[key], "values": values} for key, values in latest_first], "bases": bases}

        bought = None
        if purchase:
            bought = {"label": purchase["label"], "values": []}
            for wave, questions in zip(surveys, found):
                hit = locate(question_file, questions.get(purchase["question"]), wave["survey_id"])
                value = None
                if hit:
                    question, at = hit
                    value = share(question, at, question.total,
                                  [a for a in question.offered(at) if question.codes[a] in purchase["codes"]])
                bought["values"].append(value)
        spend = None
        if "spend" in sector:   # each survey's spend question, as its book asked it (found by wording)
            asked = [questions.get(sector["spend"]) for questions in found]
            average = []
            for q, wave in zip(asked, surveys):
                hit = locate(question_file, q, wave["survey_id"])
                average.append(hit and average_spend(q["groups"][0]["rows"], *hit))
            spend = {"question": sector["spend"], "median": [q and median_band(q["groups"][0]["rows"]) for q in asked], "average": average,
                     "changes": changes(average, [{"date": w["wave_date"]} for w in surveys]) if average and average[-1] is not None else []}
        sectors.append({
            "name": sector["name"],
            "buyers": sector.get("buyers", "buyers"),
            "waves": [{"survey_id": w["survey_id"], "date": w["wave_date"], "respondents": w["qualified_n"]} for w in surveys],
            "purchase": bought,
            "spend": spend,
            "tables": [{"title": title, "question": code, **table(code)} for title, code in sector["tables"].items()],
            "margin": margin_of_error(min((w["qualified_n"] for w in surveys if w["qualified_n"]), default=0)),   # the Databank's "±5 %, 95 % confidence"
        })
        sectors[-1]["cards"] = newest_cards(sectors[-1])
        # the cards' changes come from the exact shares (the E2E check of 28 Nov 2026: Home Depot vs 20 Jul showed -6.3,
        # the difference of two rounded figures, where the exact -6.237 is -6.2); every figure is then rounded once
        for row in [*(r for t in sectors[-1]["tables"] for r in t["rows"]), *([bought] if bought else [])]:
            row["values"] = [None if v is None else round(v, 1) for v in row["values"]]
    return {"sectors": sectors}


def publish(out: Path, write) -> int:
    """Called by etl/publish.py once the wave books and question files are written: api/v1/sectors.json.gz from them
    (no database). Returns the bytes written."""
    family, study = weekly_report.settings()["family"], weekly_report.settings()["study_type"]
    waves = read_waves(out, family, study)
    wanted = {w["survey_id"] for sector in settings()["sectors"] for w in sector_waves(waves, sector)}
    books = {}
    for survey_id in wanted:
        path = out / "api/v1/waves" / str(survey_id) / "book.json.gz"
        if path.exists():
            books[survey_id] = json.loads(gzip.decompress(path.read_bytes()))

    @lru_cache(maxsize=None)
    def question_file(code: str) -> Question | None:   # read once, only the codes the sectors use
        return read_questions(out / "api/v1/questions" / family / study, [code]).get(code)
    return write(out / "api/v1/sectors", build(books, waves, question_file))
