"""Ask CIP V2's plan: what a question asks, as a typed plan that the figures code runs once and never re-reads in English.

Who calls it: api/ask_v2.py (the V2 controller) for each question or follow-up. It reads the question's words, the
question index (api/ask_index.py Index: the survey questions, their analyst names, the search model's ranking) and each
concept's own answers and waves (api/ask_v2_run.py concept). The rules analysts may change sit in config/ask_v2.yml.

Why not the old reader (1 Dec 2026 audit): the search already lists every survey question a sample question needs in its
top ten (12 of 12); answers went wrong after it, when one trained pick chose a different question, period words were read
against today's date, and a group was read as the subject. Here the choice is made from what each candidate can answer:
its answers hold the retailer or group named, its shape fits the question (a ranking needs a list, "pressure" a scale),
it measures the same thing (what people did, think or expect), it was asked in the period named, and it is current.
Every default the plan takes is recorded with where it came from (the person, the previous turn, or the rules).
"""
from __future__ import annotations

import calendar
import difflib
import functools
import math
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from api import ask_v2_run as run
from api.ask_index import stems

RULES = run.RULES
INTENT = {name: re.compile(pattern, re.I) for name, pattern in RULES["intents"].items()}
MEASURES = {name: re.compile(pattern, re.I) for name, pattern in RULES["measures"].items()}
MONTH = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS = "|".join(sorted(MONTH, key=len, reverse=True))
NUMBER = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12, "eighteen": 18, "twenty-four": 24}
# how a survey words what a question covers, not a period to analyse: "bought … in the past two weeks"
# ("in the past three months" too; "over the last 3 months" is a period to analyse)
RECALL = re.compile(r"\b(?:in|over|during|within) the (?:past|last) (?:two|2|seven|7|thirty|30) (?:weeks?|days)\b|"
                    r"\bin the past (?:three|3|six|6) months\b", re.I)
COMPARE_CUE = r"(?:compared (?:with|to)|vs\.?|versus|than|since|from|against|on|over|relative to)"
# words an answer list shares with many questions: "Retailers", "Online marketplaces", "Apparel accessories" name no one thing
GENERIC_ANSWER = ("retail", "online", "store", "marketplace", "apparel", "clothing", "categor", "product", "food", "beauty", "grocer",
                  "service", "brand", "platform", "website", "shopping", "purchase", "accessor", "other", "general")
SHORTHAND = {k.lower(): v for k, v in RULES["shorthand"].items()}
FOLLOW_WORDS = set(stems("compare comparison split break down please show also again instead same those them they their one ones figure figures number numbers"))
GENERIC = set(stems("which what share percent many consumers people adults americans most more less survey gone went been done "
                    "latest current currently this month year week how are is do does did the their they them those"))


class Metric(BaseModel):
    """One thing counted: a concept (Index key), its answers, and how it is read."""
    key: str
    measure: Literal["distribution", "share", "net", "rank", "grid_net", "reach"]
    answers: list[str] = []          # the answers named; empty: every answer
    label: str = ""                  # its name in the answer ("Personal finances")
    base: Literal["asked", "all"] = "asked"
    among: list[dict] = []           # people of another concept's answer, same wave (a follow-up asked only of them)
    role: Literal["main", "second", "detail"] = "main"


class Period(BaseModel):
    """The weeks a figure covers, resolved to dates against the data's newest wave."""
    kind: Literal["latest", "wave", "month", "year", "range", "all"] = "latest"
    first: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    last: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    label: str = Field("", max_length=80)
    origin: Literal["user", "context", "default"] = "default"

    @model_validator(mode="after")
    def dated(self):
        """A month, year or range has both dates (a month with none raised a TypeError: review, 1 Dec 2026)."""
        if self.kind in ("month", "year", "range") and not (self.first and self.last):
            raise ValueError("this period needs its first and last dates")
        return self


class Plan(BaseModel):
    version: Literal[1] = 1
    status: Literal["answer", "clarify", "not_covered", "unsupported"] = "answer"
    intent: Literal["level", "rank", "compare_time", "compare_metrics", "by_group", "grid_rank", "trend", "movers",
                    "forecast", "not_covered", "unclear"] = "level"
    metrics: list[Metric] = []
    period: Period = Field(default_factory=Period)
    compare: Literal["none", "prior_wave", "year_ago", "prior_month", "prior_period", "period"] = "none"
    compare_period: Period | None = None   # compare "period": the earlier weeks named ("from 28 Sep to 16 Nov")
    trend: Literal["none", "weekly", "monthly"] = "none"
    trend_months: int = Field(0, ge=0, le=120)
    group_by: str | None = None
    population: list[dict] = []      # [{cut, members, name}]
    weighted: bool = False
    options: list[dict] = []         # clarify / not covered: the choices offered, each a plan patch
    notes: list[str] = []
    origins: dict[str, str] = {}


CUTS = Literal["gender", "age_band", "generation", "income_band", "census_region", "urbanicity"]


class Patch(BaseModel):
    """A follow-up as a change to the last plan (a chip, or words read as one). Sent by the browser, so every field is
    typed and bounded here (a year of 10^15 months hung a compute slot: review, 1 Dec 2026) and checked against the
    catalog before use (api/ask_v2.py answer)."""
    group_by: CUTS | Literal[""] | None = None
    population: list[dict] | None = Field(None, max_length=4)
    period: Period | None = None
    compare: Literal["none", "prior_wave", "year_ago", "prior_month", "prior_period", "period"] | None = None
    compare_period: Period | None = None
    trend: Literal["none", "weekly", "monthly"] | None = None
    trend_months: int | None = Field(None, ge=1, le=120)
    answers: list[str] | None = Field(None, max_length=20)
    metrics: list[Metric] | None = Field(None, max_length=4)
    intent: Literal["level", "rank", "compare_time", "compare_metrics", "by_group", "grid_rank", "trend", "movers"] | None = None
    weighted: bool | None = None

    @field_validator("population")
    @classmethod
    def known_groups(cls, groups):
        """A population is a cut's members or another question's answers, each list short."""
        for g in groups or []:
            if not (isinstance(g.get("cut"), str) and isinstance(g.get("members"), list) or isinstance(g.get("key"), str) and isinstance(g.get("answers"), list)) \
                    or len(g.get("members") or g.get("answers") or []) > 12:
                raise ValueError("a population is {cut, members} or {key, answers}")
        return groups


# ---------------------------------------------------------------- words: periods, people, what is asked
def respell(text: str, index) -> str:
    """A misspelt survey word put right by its closest whole word in the surveys ("consuemr se4ntiment" → "consumer
    sentiment"); an unknown real word ("submarine") stays as it is (difflib cutoff 0.85, as api/ask_index.py known)."""
    if not getattr(index, "vocabulary", None):
        return text
    def fix(m: re.Match) -> str:
        word = m[0]
        low = word.lower()
        if len(low) < 5 or low in index.english or low[:5] in index.postings:
            return word
        close = difflib.get_close_matches(re.sub(r"\d", "", low), index.vocabulary, n=1, cutoff=0.85)
        return close[0] if close else word
    return re.sub(r"[A-Za-z][A-Za-z0-9]{4,}", fix, text)


def anchor_of(index, family: str | None = None) -> str:
    """The data's as-of: the newest wave of the family (else of everything)."""
    dates = [w["wave_date"] for w in index.waves.values() if family is None or w.get("survey_family") == family]
    return max(dates, default=index.newest)


def month_bounds(year: int, month: int) -> tuple[str, str]:
    return f"{year}-{month:02d}-01", f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def read_period(text: str, anchor: str) -> dict:
    """The period, comparison and trend the words name, as plan fields with origin "user"; {} when none is named.
    Respondent recall wording ("in the past two weeks") is never a period (RECALL)."""
    t = RECALL.sub(" ", text.lower())
    newest = date.fromisoformat(anchor)
    out: dict = {}
    if m := re.search(rf"\bsince (?:the |that )?({MONTHS})\b(?:\s+(20\d\d))?", t):   # "since the August survey": then against now
        month = MONTH[m[1]]
        year = int(m[2]) if m[2] else newest.year if month <= newest.month else newest.year - 1
        first, last = month_bounds(year, month)
        out["compare"], out["compare_period"] = "period", Period(kind="month", first=first, last=last, label=f"{calendar.month_name[month]} {year}", origin="user")
        t = t[:m.start()] + " " + t[m.end():]
    if "compare" in out:
        pass
    elif re.search(rf"\b{COMPARE_CUE}\s+(?:a |the )?(?:last|previous|prior) year\b|\b(?:a|one) year (?:ago|earlier|before)\b|"
                   r"\b(?:this|same) time last year\b|\blast year'?s\b|"
                 r"\byear[- ]on[- ]year\b|\byoy\b|\bsame (?:time|week|period) last year\b|\b(?:gaining|losing).*\blast year\b", t):
        out["compare"] = "year_ago"
    elif re.search(rf"\b{COMPARE_CUE}\s+(?:the )?(?:last|previous|prior) week\b|\bweek[- ]on[- ]week\b|\bwow\b", t):
        out["compare"] = "prior_wave"
    elif re.search(rf"\b{COMPARE_CUE}\s+(?:the )?(?:last|previous|prior) month\b|\bmonth[- ]on[- ]month\b", t):
        out["compare"] = "prior_month"
    days = [(int(d), MONTH[mo], int(y) if y else None) for d, mo, y in re.findall(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({MONTHS})\b(?:,? (20\d\d))?", t)]
    if days:   # surveys named by their day ("the 16 Nov survey", "from 28 Sep to 16 Nov")
        dated = []
        for d, mo, y in days:
            y = y or (newest.year if (mo, d) <= (newest.month, newest.day) else newest.year - 1)
            day = date(y, mo, min(d, calendar.monthrange(y, mo)[1]))
            dated.append(Period(kind="range", first=str(day - timedelta(days=3)), last=str(day + timedelta(days=3)),
                                label=f"the survey of {day.day} {calendar.month_abbr[mo]} {y}", origin="user"))
        dated.sort(key=lambda p: p.first)
        if len(dated) >= 2 and re.search(r"\b(each|every|across|week by week|all)\b|\bin each survey\b", t):
            out["period"] = Period(kind="range", first=dated[0].first, last=dated[-1].last, origin="user",
                                   label=f"{dated[0].label[15:]} to {dated[-1].label[15:]}")
            out["trend"] = "weekly"
        elif len(dated) >= 2:
            out["period"], out["compare"], out["compare_period"] = dated[-1], "period", dated[0]
        else:
            out["period"] = dated[0]
    elif (m := re.search(rf"\b(?:in |during |for )?({MONTHS})\b(?:\s+(20\d\d))?", t)) and not (
            m[1] in ("may", "march") and not m[2] and not re.search(rf"\b(?:in|during|for|since|from|of|by|last|this) {m[1]}\b", t)):   # "may people shop…"
        month = MONTH[m[1]]
        year = int(m[2]) if m[2] else newest.year if month <= newest.month else newest.year - 1
        first, last = month_bounds(year, month)
        out["period"] = Period(kind="month", first=first, last=last, label=f"{calendar.month_name[month]} {year}", origin="user")
    elif re.search(r"\bthis month\b|\bthe current month\b", t):
        first, last = month_bounds(newest.year, newest.month)
        out["period"] = Period(kind="month", first=first, last=last, label=f"{calendar.month_name[newest.month]} {newest.year}", origin="user")
    elif re.search(r"\b(?:in |during )?(?:the )?(?:last|previous|past) month\b", t) and "compare" not in out:
        y, mo = (newest.year, newest.month - 1) if newest.month > 1 else (newest.year - 1, 12)
        first, last = month_bounds(y, mo)
        out["period"] = Period(kind="month", first=first, last=last, label=f"{calendar.month_name[mo]} {y}", origin="user")
    elif re.search(r"\bthis year\b|\bso far this year\b|\byear[- ]to[- ]date\b|\bytd\b", t):
        out["period"] = Period(kind="year", first=f"{newest.year}-01-01", last=anchor, label=f"{newest.year} so far", origin="user")
        out["trend"] = "monthly"
    elif (m := re.search(r"\b(?:in|during|for|of) (20\d\d)\b", t)) and len(set(re.findall(r"\b20\d\d\b", t))) == 1:
        out["period"] = Period(kind="year", first=f"{m[1]}-01-01", last=f"{m[1]}-12-31", label=m[1], origin="user")
    elif re.search(r"\b(?:in|during) (?:the )?(?:last|previous) year\b", t) and "compare" not in out:
        y = newest.year - 1
        out["period"] = Period(kind="year", first=f"{y}-01-01", last=f"{y}-12-31", label=str(y), origin="user")
    elif m := re.search(r"\b(?:last|past|previous) (\d+|two|three|four|five|six|nine|twelve|eighteen|twenty-four) (weeks?|months?|years?)\b", t):
        n = int(m[1]) if m[1].isdigit() else NUMBER[m[1]]
        days = {"week": 7, "month": 30.44, "year": 365.25}[m[2].rstrip("s")] * n
        first = str(newest - timedelta(days=round(days) - 1))
        out["period"] = Period(kind="range", first=first, last=anchor, label=f"the last {n} {m[2]}", origin="user")
        out["trend"] = "weekly" if days <= 7 * RULES["weekly_points_up_to"] else "monthly"
    elif re.search(r"\b(?:over|in|during) the (?:past|last) year\b|\bpast 12 months\b|\blast 12 months\b", t):
        out["period"] = Period(kind="range", first=str(newest - timedelta(days=364)), last=anchor, label="the last 12 months", origin="user")
        out["trend"] = "monthly"
    elif len(years := sorted(set(re.findall(r"\b(20\d\d)\b", t)))) == 2:   # "2025 vs 2026": the later year against the earlier
        out["period"] = Period(kind="year", first=f"{years[1]}-01-01", last=f"{years[1]}-12-31", label=years[1], origin="user")
        out["compare"], out["compare_period"] = "period", Period(kind="year", first=f"{years[0]}-01-01", last=f"{years[0]}-12-31", label=years[0], origin="user")
        out["trend"] = "monthly"
    elif re.search(r"\bsince (?:the )?(?:start|beginning)\b|\bsince (?:the survey|it|tracking) (?:began|started)\b|\ball[- ]time\b|\bever since\b|"
                   r"\ball (?:the )?(?:surveys|waves|weeks)\b|\bevery (?:survey|wave)\b", t):
        out["period"] = Period(kind="all", label="every survey", origin="user")
        out["trend"] = "monthly"
    elif re.search(r"\b(?:this|last|latest|previous|prior) week\b|\blatest (?:survey|wave)\b|\bright now\b|\bcurrently\b", t) and "compare" not in out:
        if re.search(r"\b(?:last|previous|prior) week\b", t):
            out["period"] = Period(kind="wave", label="the previous week", origin="user")
        else:
            out["period"] = Period(kind="latest", label="the latest survey", origin="user")
    return out


def read_people(text: str) -> tuple[str | None, list[dict], str]:
    """(split, population, the words left once the group words are taken out): "which generation" splits by
    generation; "lower-income households" is a population, never the subject (it answered from the income question)."""
    t = text
    split = next((cut for cut, pattern in RULES["splits"].items() if re.search(pattern, t, re.I)), None)
    named = [g["cut"] for g in RULES["groups"] if re.search(g["words"], t, re.I)]
    if not split and any(named.count(c) >= 2 for c in named):   # "Gen Z vs Boomers": a split by generation
        split = next(c for c in named if named.count(c) >= 2)
    population = []
    for group in RULES["groups"]:
        if split == group["cut"]:
            continue
        if m := re.search(group["words"], t, re.I):
            if not any(p["cut"] == group["cut"] for p in population):
                population.append({"cut": group["cut"], "members": group["members"], "name": group["name"]})
            t = t[:m.start()] + " " + t[m.end():]
    if split:
        t = re.sub(RULES["splits"][split], " ", t, flags=re.I)
    t = re.sub(r"\b(households?|earners?|families)\b", " ", t, flags=re.I) if population else t
    return split, population, " ".join(t.split())


def searchable(text: str) -> str:
    """The words to search with: the question without its period and comparison words, and without the analysis it
    asks for ("gaining or losing", "changed", "most"): no survey question is about "gaining" (client document, #3)."""
    t = RECALL.sub(" ", text)
    t = re.sub(rf"\b{COMPARE_CUE}\s+(?:a |the )?(?:last|previous|prior|same) (?:year|week|month)\b|\b(?:a|one) year (?:ago|earlier)\b", " ", t, flags=re.I)
    t = re.sub(rf"\b(?:in |during |for )?(?:{MONTHS})\b(?:\s+20\d\d)?|\b(?:this|last|previous|past) (?:month|year|week)\b|\bso far\b|\b20\d\d\b", " ", t, flags=re.I)
    t = INTENT["change"].sub(" ", t)
    t = re.sub(r"\b(most|least|top|biggest|gaining or losing|or losing)\b", " ", t, flags=re.I)
    return " ".join(t.split()) or text


AMONG = re.compile(r"\b(?:among|of) (?:the )?(?:people|those|consumers|respondents|shoppers|adults|households)?\s*(?:who|whose|that)\s+(.+?)"
                   r"(?=,|\?|\.|;| what\b| how\b| which\b| where\b| do\b| does\b| did\b| are\b| is\b|$)"
                   r"|\bamong (?:people|those|consumers|respondents|shoppers|adults) (?!who\b|that\b)(.+?)"
                   r"(?=,|\?|\.|;| what\b| how\b| which\b| where\b| do\b| does\b| did\b| are\b| is\b|$)"
                   r"|\bamong ([\w\s'’-]+?(?:users|buyers|shoppers|owners|members|purchasers|subscribers|customers))\b", re.I)


def among_of(text: str) -> tuple[str | None, str]:
    """The group a question is about when it is made of another survey answer ("among people who used ChatGPT",
    "among GLP-1 users"), and the question without it."""
    m = AMONG.search(text)
    if not m:
        return None, text
    return (m[1] or m[2] or m[3]).strip(), " ".join((text[:m.start()] + " " + text[m.end():]).split())


def condition(phrase: str, index, published: Path, visible: set[int], wants: dict, anchor: str) -> dict | None:
    """A population from another survey question: the answer the phrase names, Yes of a yes/no, else anyone choosing a
    rankable answer of a list ("people who bought shoes"). None when nothing answers it closely."""
    found = candidates(searchable(phrase), index, published, visible, {**wants, "rank": False, "pressure": False, "entity": False}, anchor, 10)
    if not found or found[0]["near"] < RULES["not_covered_below"]:
        return None
    best = found[0]
    info = best["info"]
    answers = [a for a in best["named"] if a in info["answers"]] or headline_answers(phrase, info) or \
        ([a for a in info["answers"] if run.ranked(a)] if info["shape"] == "multi" else [])
    return {"key": best["key"], "answers": answers, "name": f"people who {phrase}"} if answers else None


def measure_type(text: str) -> set[str]:
    return {name for name, words in MEASURES.items() if words.search(text)}


# ---------------------------------------------------------------- answers a question names
def content(text: str) -> set[str]:
    return set(stems(text)) - GENERIC


def alike(a: str, b: str) -> bool:
    """Two word stems that are one word ("use"/"used", "shop"/"shopp")."""
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


def named_answers(question: str, info: dict, rare: set[str], english: frozenset[str]) -> list[str]:
    """The answers a question names. In a list (retailers, tools, categories): an answer whose own words, beyond the
    survey question's wording, all appear ("Walmart", "Sam's Club"), or a name's first word ("Costco" for "Costco
    Wholesale") when that word is a brand or not plain English ("Food Lion" is not named by "food", 1 Dec 2026). In a
    one-answer question: the answers mostly made of the question's words; of several ("Have used GenAI to shop", "Plan to
    use GenAI…"), the one that reports doing it, unless the question asks about plans or refusals."""
    said = content(question)
    frame = content(info["text"])
    lowered = question.lower()
    specific = lambda w: w not in english or w[:5] in rare and not any(w.startswith(e) for e in GENERIC_ANSWER)   # noqa: E731
    found = []
    for answer in info["answers"] + info["rows"]:
        core = " ".join(re.sub(r"\(.*?\)", " ", answer).split())
        if len(core) >= 6 and " " in core and re.search(rf"(?<![\w+]){re.escape(core.lower())}(?![\w+])", lowered) and run.ranked(answer):
            found.append(answer)   # said word for word ("very concerned" in "extremely or very concerned")
            continue
        own = content(core) - frame
        first = re.match(r"[A-Z][\w'&.-]{3,}", core)
        word = first[0].lower().rstrip("'s") if first else ""
        # "Walmart" is not named by "Walmart+", nor "Amazon" by "Amazon Prime": a name followed by more of a name
        whole = re.search(rf"(?<![\w+]){re.escape(core.lower())}(?![\w+])(?!\s+[A-Z])", question.replace(core, core.lower())) if core else None
        if own and len(own) <= 3 and all(any(alike(w, s) for s in said) for w in own) and \
                (whole or any(specific(w) for w in re.findall(r"[a-z]+", core.lower()) if w[:5] in own)):
            found.append(answer)
        elif word and word not in english and word[:5] not in frame and run.ranked(answer) and \
                re.search(rf"(?<![\w+]){re.escape(word)}(?![\w+])", lowered) and \
                not re.search(rf"(?i:{re.escape(word)})\s+[A-Z]", question):
            found.append(answer)
    if not found and info["shape"] == "single":
        words = {a: content(re.sub(r"\(.*?\)", " ", a)) for a in info["answers"]}
        found = [a for a, w in words.items() if w and sum(any(alike(x, s) for s in said) for x in w) >= 0.75 * len(w) and run.ranked(a)]
    if re.search(r"\bnone\b", lowered):   # "what share say none of them apply": the list's own "None of these"
        found += [a for a in info["answers"] if re.match(r"none\b", a, re.I) and a not in found]
    if not found and info["rows"]:   # a grid row named in part ("gas prices" for "Higher gasoline prices")
        found = [r for r in info["rows"] if (w := content(r) - frame) and sum(any(alike(x, y) for y in said) for x in w) >= max(2, 0.6 * len(w))]
    if len(found) > 1:
        done = [a for a in found if not run.NOT_DONE.match(a)]
        if done and not re.search(r"\b(plan|would like|intend|won'?t|will not|never)\b", lowered):
            found = done
    return found


def headline_answers(question: str, info: dict) -> list[str]:
    """The answers a single-choice question is read by when none is named: Yes of a yes/no; else none (all shown)."""
    yes = [a for a in info["answers"] if a.lower() == "yes"]
    return yes if yes and len(info["answers"]) <= 4 else []


# ---------------------------------------------------------------- which survey question
def by_name(index, published: Path, name: str, visible: set[int]) -> str | None:
    """The current concept an analyst name in config names: of those so named and visible, the most recently asked."""
    keys = [k for k, d in index.docs.items() if (d.get("name") or "").lower() == name.lower() and not visible.isdisjoint(d["surveys"])]
    return max(keys, key=lambda k: (index.docs[k]["last"], index.docs[k]["waves"]), default=None)


def score(question: str, doc: dict, info: dict, wants: dict, anchor: str) -> tuple[float, list[str]]:
    """How well one candidate answers the question: the search's closeness, then what the candidate can answer.
    Returns (score, the answers it holds that the question names)."""
    near = doc.get("near", wants["floor"])
    named = named_answers(wants["words"], info, wants["rare"], wants["english"])
    listed = wants.get("list_noun", set())   # "which department stores…": the kind of list asked for, not one of its answers
    named = [a for a in named if not content(a) <= listed]
    # a name, not a category: a word that is no plain English ("Costco"), or one the question capitalises mid-sentence ("Target")
    proper = [a for a in named if any(w.lower() not in wants["english"] or w in wants["capitalised"] for w in re.findall(r"[A-Za-z]{4,}", a))]
    value = near + (0.12 if proper else 0.03 if named else 0.0)   # a retailer or brand named weighs more than a category word
    if wants.get("how_many") and info["shape"] == "single" and {a.lower() for a in info["answers"]} & {"yes", "no"}:
        value += 0.03   # "what share have changed…": a yes/no question gives that share
    asked = measure_type(question)
    theirs = measure_type(info["text"])
    if asked and theirs:
        value += 0.05 if asked & theirs else -0.08
    if wants["rank"] and info["shape"] == "single" and not info["scale"]:
        value -= 0.04
    if wants["pressure"] and not info["scale"]:
        value -= 0.10
    if wants["entity"] and not named:
        value -= 0.10
    study = content(info["family"].replace("_", " ")) - content("survey shopping consumer us 2021 2022 2023 2024 2025 2026")
    if wants.get("study_named") and study and study <= wants["said"] and info["study"] != "tracker":
        value += 0.10   # "per the online grocery study", "according to the 2026 holiday study": that study's own question
    if wants.get("study_named") and info["study"] == "tracker" and wants.get("named_study_exists"):
        value -= 0.05
    if wants.get("direction") and info["scale"]:   # "spend more than last year?": a more/less scale, not its reasons
        value += 0.04
    if info["country"] != wants.get("country", "US"):   # China's survey only when the question names China
        value -= 0.15
    period = wants.get("period")
    if period and period.first and not any(period.first <= d <= period.last for d, _, _ in info["waves"]):
        value -= 0.30
    age = (date.fromisoformat(anchor) - date.fromisoformat(info["waves"][-1][0])).days
    value += 0.05 * math.exp(-max(age, 0) / 365)   # the current study before an older one asking the same (2026's holiday study, not 2021's)
    return value, named


@functools.lru_cache(maxsize=2)
def rare_words(index) -> frozenset[str]:
    """Word stems few survey questions use (the index's idf over 3: "lipst", "genai"), so an answer made of them names a thing."""
    return frozenset(w for w, idf in index.idf.items() if idf >= 3.0)


def candidates(question: str, index, published: Path, visible: set[int], wants: dict, anchor: str, limit: int = 20) -> list[dict]:
    """The search's candidates, each scored by what it can answer, best first."""
    country = {sid for sid in visible if index.country.get(sid, "US") == wants.get("country", "US")} if hasattr(index, "country") else visible
    visible = country or visible   # US questions search the US surveys; a question naming China searches China's
    found = index.retrieve(question, None, limit, visible)
    named_key, sure = index.named(question, visible) if hasattr(index, "named") else (None, False)
    nears = [d["near"] for d in found if "near" in d]
    noun = re.search(r"\b(?:which|what)\s+(?:kinds? of |types? of )?((?:[\w'-]+\s?){1,3}?)\s+(?:do|did|does|are|is|have|has|were|was)\b", question, re.I)
    wants = {**wants, "floor": (min(nears) - 0.02) if nears else 0.5, "words": question,
             "rare": rare_words(index),
             "english": index.english, "list_noun": content(noun[1]) if noun else set(),
             "capitalised": set(re.findall(r"(?<=\s)([A-Z][a-z]{3,})", question)),
             "how_many": bool(INTENT["how_many"].search(question)), "said": content(question),
             "study_named": bool(re.search(r"\b(study|studies|report|according to|per the|executives?)\b", question, re.I))}
    out = []
    if wants["study_named"]:   # is any candidate from a study the question names?
        wants["named_study_exists"] = any((st := content(d["family"].replace("_", " ")) - content("survey shopping consumer us 2021 2022 2023 2024 2025 2026"))
                                          and st <= wants["said"] and d["study_type"] != "tracker" for d in found)
    for doc in found:
        info = run.concept(index, published, doc["key"])
        if not info:
            continue
        value, named = score(question, doc, info, wants, anchor)
        if doc["key"] == named_key:   # the analysts' own name or alias for it (config/ask_semantic.json): +11 of 566 on the dev sets
            value += 0.06 if sure else 0.03
        out.append({"key": doc["key"], "score": value, "named": named, "info": info, "near": doc.get("near", wants["floor"])})
    lowered = question.lower()
    reach = lambda c: max((len(a) for a in c["named"] if a.lower() in lowered), default=0)   # noqa: E731
    longest = max((reach(c) for c in out), default=0)
    for c in out:
        if 0 < reach(c) < longest:
            c["score"] -= 0.09   # another candidate holds the whole name the question uses
    return sorted(out, key=lambda c: -c["score"])


def two_sides(text: str) -> tuple[str, str, str, str] | None:
    """The two things an "X or Y" / "X vs Y" question sets side by side: each side's question and its own word
    ("Are more people shopping online or in-store" gives "…shopping online…", "…shopping in-store…")."""
    m = re.search(r"\b([\w-]+)\s+(?:or|vs\.?|versus)\s+([\w-]+)\b", text, re.I)
    if not m or re.fullmatch(r"gaining|losing|better|worse|more|less|up|down|rising|falling|increas\w*|decreas\w*", m[1], re.I):
        return None
    return text[:m.start()] + m[1] + text[m.end():], text[:m.start()] + m[2] + text[m.end():], m[1], m[2]


def parallel(a: list[dict], b: list[dict], depth: int = 3) -> tuple[str, str] | None:
    """Two survey questions asked side by side (the same list of answers, as categories bought in store and online),
    one per side of an "X or Y" question: the best-scoring such pair among each side's top few, else None."""
    pairs = [(x["score"] + y["score"], x["key"], y["key"]) for x in a[:depth] for y in b[:depth]
             if x["key"] != y["key"] and x["info"]["shape"] == y["info"]["shape"] != "single"
             and len(set(x["info"]["answers"]) & set(y["info"]["answers"])) >= 0.5 * max(len(x["info"]["answers"]), 1)]
    return max(pairs)[1:] if pairs else None


# ---------------------------------------------------------------- the plan
def build(question: str, index, published: Path, visible: set[int], weighted: bool = False, country: str | None = None) -> Plan:
    """A question's plan, from its words alone (a follow-up is read by follow_up). country: the conversation's survey
    country, kept when the question points back at the same people ("and what do they expect…?") and names none."""
    text = " ".join(SHORTHAND.get(w.lower(), w) for w in question.split())
    text = index.correct_spelling(text) if hasattr(index, "correct_spelling") else text   # "walmrt" → "walmart", as Ask's old path
    text = respell(text, index)
    lowered = text.lower()
    family_anchor = anchor_of(index, "CSI-US")
    said = read_period(text, family_anchor)
    group_phrase, text_left = among_of(text)
    split, population, rest = read_people(text_left)
    subject = searchable(rest)
    origins = {"period": said["period"].origin if "period" in said else "default", "population": "user" if population else "default"}
    plan = Plan(weighted=weighted, population=population, group_by=split, origins=origins,
                period=said.get("period") or Period(label="the latest survey"), compare=said.get("compare", "none"),
                compare_period=said.get("compare_period"), trend=said.get("trend", "none"))
    if INTENT["forecast"].search(lowered) and not re.search(r"\bexpect", lowered):
        return forecast(plan, text, index, published, visible, family_anchor)
    if INTENT["movers"].search(lowered):
        plan.intent = "movers"
        if plan.period.kind in ("latest", "wave"):
            y, m = int(family_anchor[:4]), int(family_anchor[5:7])
            first, last = month_bounds(y, m)
            plan.period = Period(kind="month", first=first, last=last, label=f"{calendar.month_name[m]} {y}", origin="default")
        plan.compare = "prior_month" if plan.period.kind == "month" else "prior_period"
        return plan
    wants = {"rank": bool(INTENT["rank"].search(lowered)), "pressure": bool(INTENT["pressure"].search(lowered)),
             "entity": False, "period": plan.period if plan.period.first else None,
             "direction": bool(re.search(r"\b(more|less|better|worse|increase|decrease|higher|lower)\b", lowered)),
             "country": "CN" if re.search(r"\b(china|chinese)\b", lowered) else "US" if re.search(r"\b(us|u\.s\.|america|american)\b", lowered)
                        else country or "US"}
    for composite in RULES["composites"]:
        if re.search(composite["words"], lowered):
            keys = [by_name(index, published, name, visible) for name in composite["names"]]
            if all(keys):
                plan.metrics = [Metric(key=k, measure="net", label=label, role="main" if i == 0 else "second")
                                for i, (k, label) in enumerate(zip(keys, composite["labels"]))]
                plan.intent = "compare_metrics"
                return finish(plan, text, index, published)
    if INTENT["sales"].search(lowered):
        return not_covered(plan, text, index, published, visible, family_anchor)
    sides = two_sides(rest) if INTENT["versus"].search(" " + rest + " ") else None
    if sides and any(f"{sides[2]} or {sides[3]}".lower() in a.lower() for c in candidates(subject, index, published, visible, wants, family_anchor)[:5]
                     for a in c["info"]["answers"] + c["info"]["rows"]):
        sides = None   # "cosmetics, skincare or fragrance" is one answer's name, not two things to compare
    if sides and (pair := parallel(candidates(searchable(sides[0]), index, published, visible, wants, family_anchor),
                                   candidates(searchable(sides[1]), index, published, visible, wants, family_anchor))):
        plan.metrics = [Metric(key=pair[0], measure="reach", label=sides[2]),
                        Metric(key=pair[1], measure="reach", label=sides[3], role="second")]
        plan.intent = "compare_metrics"
        return finish(plan, text, index, published)
    if group_phrase:
        made = condition(group_phrase, index, published, visible, wants, family_anchor)
        if made is None:
            plan.notes.append(f"unread group: {group_phrase}")
        else:
            plan.population.append(made)
            plan.origins["population"] = "user"
    found = candidates(subject, index, published, visible, wants, family_anchor)
    if found and found[0]["near"] < RULES["not_covered_below"] - (0.08 if found[0]["named"] else 0):
        return not_covered(plan, text, index, published, visible, family_anchor)   # nothing close: say so, offer the nearest
    if found and found[0]["named"] and not wants["entity"]:
        wants["entity"] = True
        found = candidates(subject, index, published, visible, wants, family_anchor)
    if not found:
        return not_covered(plan, text, index, published, visible, family_anchor)
    best = found[0]
    info = best["info"]
    if plan.period.label == "the last 12 months" and re.search(r"\b(12|twelve) months\b|\bpast year\b", info["text"], re.I):
        plan.period, plan.trend = Period(label="the latest survey"), "none"   # the survey's own wording, not a period to analyse
        plan.origins["period"] = "default"
    plan.notes += [f"also: {c['key']}" for c in found[1:3] if c["score"] >= best["score"] - 0.03]
    plan.origins["concept"] = "search"
    if info["shape"] == "grid":   # answers: the rows named (else every row) and the options named (else the scale's net)
        named = [a for a in best["named"] if a in info["rows"] or a in info["answers"]]
        plan.metrics = [Metric(key=best["key"], measure="grid_net", answers=named)]
        plan.intent = "grid_rank"
    elif info["shape"] == "multi":
        named = [a for a in best["named"] if a in info["answers"]]
        reach = not named and re.search(r"\bany (?:of (?:these|the|them) )?\w+", lowered) and not wants["rank"]
        plan.metrics = [Metric(key=best["key"], measure="share" if named else "reach" if reach else "rank", answers=named,
                               label="any of the answers" if reach else "")]   # "used any AI tool": anyone choosing one
        plan.intent = "rank" if not named and not reach else "level"
    else:
        named = [a for a in best["named"] if a in info["answers"]] or headline_answers(text, info)
        plan.metrics = [Metric(key=best["key"], measure="net" if info["scale"] and not named else ("share" if named else "distribution"),
                               answers=named)]
        plan.intent = "level"
    main = plan.metrics[0]
    if main.measure == "share" and info["shape"] == "single" and len(info["waves"]) and re.search(r"\b(consumers|adults|people|americans|shoppers)\b", lowered):
        main.base = "all"   # "how many consumers…": a share of everyone; who was asked is said beside it (render)
    for child, answer in run.followers(index, published, best["key"]):
        if (not main.answers or answer in main.answers) and plan.group_by is None:
            child_info = run.concept(index, published, child)
            if child_info and child_info["shape"] == "multi":
                plan.metrics.append(Metric(key=child, measure="rank", role="detail", among=[{"key": best["key"], "answers": [answer]}],
                                           label=answer))
                break
    if split:
        plan.intent = "by_group"
    elif INTENT["change"].search(lowered) or plan.compare != "none":
        plan.intent = "compare_time"
    return finish(plan, text, index, published)


def finish(plan: Plan, text: str, index, published: Path) -> Plan:
    """The plan's defaults, each recorded: a change question compares with the period before and draws a line; a
    small group in the latest wave is read over the latest month (config small_group_base)."""
    lowered = text.lower()
    info = run.concept(index, published, plan.metrics[0].key) if plan.metrics else None
    if info:
        anchor = anchor_of(index, info["family"])
        if plan.period.kind == "latest" and plan.population and plan.origins.get("period") == "default":
            plan.origins["period_widen"] = "rule: small group base"
        if plan.intent == "compare_time":
            if plan.compare == "none":
                plan.compare = {"month": "prior_month", "year": "prior_month", "range": "prior_period",
                                "all": "prior_period"}.get(plan.period.kind, "prior_wave")
                plan.origins["compare"] = "default"
            if plan.trend == "none":
                plan.trend, plan.trend_months = "monthly", RULES["trend_months"]
                plan.origins["trend"] = "default"
        main = plan.metrics[0]
        if plan.intent == "level" and main.measure == "share" and plan.period.kind == "latest" and len(info["waves"]) >= 4:
            if plan.compare == "none":   # a level on a tracker: now, the change since the wave before, and its line
                plan.compare, plan.origins["compare"] = "prior_wave", "default"
            if plan.trend == "none":
                plan.trend, plan.trend_months, plan.origins["trend"] = "monthly", RULES["trend_months"], "default"
        if plan.intent == "rank" and plan.compare == "none" and plan.period.kind == "latest":
            plan.compare = "prior_wave"   # the client's "change for #1": against the wave before, its test said
            plan.origins["compare"] = "default"
        if plan.intent == "compare_metrics" and plan.trend == "none" and re.search(r"\bmonth|\bover time|\btrend", lowered):
            plan.trend, plan.trend_months = "monthly", RULES["trend_months"]
        if plan.trend != "none" and not plan.trend_months:
            plan.trend_months = RULES["trend_months"]
        plan.origins["anchor"] = anchor
    return plan


def forecast(plan: Plan, text: str, index, published: Path, visible: set[int], anchor: str) -> Plan:
    """A forecast is out of scope (client document): say the surveys measure expectations, and offer the occasions
    whose spending expectations they asked, newest first, each a plan to run when chosen."""
    plan.status, plan.intent = "clarify", "forecast"
    found = index.retrieve("expect to spend more or less than last year", None, 30, visible)
    seen = set()
    for doc in sorted(found, key=lambda d: d["last"], reverse=True):
        info = run.concept(index, published, doc["key"])
        if not info or not info["scale"] or not re.search(r"spend", info["text"] + " ".join(info["answers"]), re.I) \
                or "expectation" not in measure_type(info["text"]):
            continue
        name = info["name"] or info["text"][:60]
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        plan.options.append({"label": name, "patch": {"metrics": [{"key": doc["key"], "measure": "net"}], "intent": "level"}})
        if len(plan.options) == 4:
            break
    return plan


def not_covered(plan: Plan, text: str, index, published: Path, visible: set[int], anchor: str) -> Plan:
    """No survey measures it (sales, best sellers): the closest questions, an answer that names the thing first."""
    plan.status, plan.intent = "not_covered", "not_covered"
    words = content(re.sub(INTENT["sales"].pattern, " ", text, flags=re.I)) - set(stems("brand brands product products"))
    holding = [k for k, d in index.docs.items() if not visible.isdisjoint(d["surveys"]) and words &
               set(stems(" ".join(d["labels"])))]
    holding.sort(key=lambda k: (index.docs[k]["study_type"] == "tracker", index.docs[k]["last"]), reverse=True)
    for key in holding[:2]:
        info = run.concept(index, published, key)
        named = [a for a in (info or {}).get("answers", []) if content(a) & words]
        if info and named:
            plan.options.append({"label": info["name"] or info["text"][:60], "patch": {"metrics": [{"key": key, "measure": "share", "answers": named[:1]}], "intent": "level"}})
    for doc in index.retrieve(text, None, 6, visible):
        if doc["key"] not in {o["patch"]["metrics"][0]["key"] for o in plan.options} and len(plan.options) < 4:
            plan.options.append({"label": doc.get("name") or doc["text"][:60], "patch": {"metrics": [{"key": doc["key"], "measure": "rank"}], "intent": "level"}})
    return plan


def follow_up(text: str, previous: Plan, index, published: Path, visible: set[int]) -> Patch | None:
    """Words read as a change to the last plan ("by income", "what about Target?", "vs last year", "among women"), or
    None when they ask something new. Only answers, groups and periods the catalog holds become a patch."""
    lowered = " ".join(text.lower().split())
    info = run.concept(index, published, previous.metrics[0].key) if previous.metrics else None
    anchor = anchor_of(index, info["family"] if info else "CSI-US")   # the same "this month" as a new question's
    said = read_period(text, anchor)
    split, population, rest = read_people(text)
    patch = Patch()
    if said.get("period"):
        patch.period = said["period"]
    if said.get("compare"):
        patch.compare = said["compare"]
        patch.compare_period = said.get("compare_period")
    if said.get("trend"):
        patch.trend = said["trend"]
    if split:
        patch.group_by = split
    if population:
        patch.population = population
    named = named_answers(rest, info, rare_words(index), index.english) if info else []
    if named:
        patch.answers = named
    # words left once the period, group, named answers and follow-up words are taken out: a new subject ("How do Gen Z feel
    # about their finances?" after a retailer question) is a new question, never a change to the last one (review, 1 Dec 2026)
    left = content(searchable(rest)) - content(" ".join(named)) - FOLLOW_WORDS
    cue = re.match(r"^(and|what about|how about|same|now|only|instead|vs|versus|compared|by|among|for|in|over|split|show)\b", lowered) or \
        re.search(r"\b(that|this|it|those|them|these|same)\b", lowered)
    if left and not cue:
        return None
    short = len(lowered.split()) <= 7 or re.match(r"^(and|what about|how about|same|now|only|instead|vs|versus|compared|by|among|for|in|over|split)\b", lowered) \
        or len(lowered.split()) <= 12 and re.search(r"\b(that|this|it|those|them|they|their|these|same)\b", lowered)   # "how does that compare with a year ago?"
    changed = patch.model_dump(exclude_none=True)
    return patch if changed and short else None


def apply(patch: Patch, previous: Plan) -> Plan:
    """The last plan with the patch's changes: a group, a period, the answers named, or a choice offered."""
    plan = previous.model_copy(deep=True)
    plan.status, plan.options = "answer", []
    if patch.metrics is not None:
        plan.metrics = patch.metrics
    if patch.intent is not None:
        plan.intent = patch.intent
    if patch.group_by is not None:
        plan.group_by, plan.intent = patch.group_by or None, "by_group" if patch.group_by else plan.intent
    if patch.population is not None:
        plan.population = patch.population
    if patch.period is not None:
        plan.period = patch.period.model_copy(update={"origin": "user"})
    if patch.compare_period is not None:
        plan.compare_period = patch.compare_period
    if patch.compare is not None:
        plan.compare = patch.compare
        if plan.compare != "none" and plan.intent not in ("by_group", "compare_metrics"):
            plan.intent = "compare_time"
    if patch.trend is not None:
        plan.trend = patch.trend
        plan.trend_months = patch.trend_months or plan.trend_months or RULES["trend_months"]
    if patch.answers is not None and plan.metrics:
        main = plan.metrics[0]
        plan.metrics[0] = main.model_copy(update={"answers": patch.answers, "measure": "share" if main.measure in ("rank", "distribution", "net") else main.measure})
    if patch.weighted is not None:
        plan.weighted = patch.weighted
    plan.origins = {**plan.origins, "follow_up": "patch"}
    return plan
