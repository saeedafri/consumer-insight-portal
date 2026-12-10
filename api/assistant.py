"""Ask CIP: a question in plain words, answered from the portal's own published survey figures, with a chart.

Who calls it: api/main.py ask (POST /api/v1/ask). No database, and no AI needed: our own small models on this CPU (the
search's and the reader's, api/ask_model.py) answer in about 100 ms at no cost; the AI (optional, a key) is asked
only when the reader is unsure.

  1. read     api/ask_reader.py   the periods, grain, cuts and kind of question, by rules
  2. find     api/ask_index.py    the survey question it is about (its words, answers, topic and sector words), then
              api/ask_model.py    Ask's own reader picks among the closest (the AI only when the reader is unsure)
  3. compute  api/ask_figures.py  exact pooled figures from the published counts, for the waves this person may see
  4. write    here                sentences from the figures, the chart that fits, the figures at a glance (tiles and
                                  what they tell), follow-up questions, the sources, other matches

Every number in an answer is one of the computed figures; a question it cannot place is answered with the closest
questions, never with a guess. Answers are kept per published version, person's access, wording and follow-up key
(ANSWERS).
"""
from __future__ import annotations

import difflib
import functools
import gzip
import json
import logging
import math
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

from datetime import date, timedelta

import numpy as np
import yaml

from api import ask_engine, ask_figures, ask_model, ask_plan, ask_reader, ask_rescue, ask_v2_plan, ask_v2_run
from api.ask_engine import bit_mask, question_in
from api import ask_layout
from api.ask_index import FRAME_WORDS, LEARNED, STOP, Index, in_period, name_key, read_json, stems
from etl import weighting
from etl.serving import p_value
from shared.data import payloads

log = logging.getLogger("cip.assistant")
# the reader's lead (logits) from which its pick is final and the AI is not asked: at 2, half the golden set's questions
# that reach this step (52%), and 98.5% of those agree with Qwen3-32B; on 900 held-out practice questions 51% at 90%
# (scripts/ask_v6.py, 14 Nov 2026). The reader's own scale, so it is read from its calibration.json
READER_SURE = float(ask_model.read_calibration(ask_model.READER_DIR).get("sure", 2.0))
LEARNED_KEPT = 5000                  # questions the AI settled, kept to answer the same question again at once (learn)
# CIP_ASK_AI_EVERY=1: the AI reads every new question, not only those the reader is unsure of (the Ask CIP AI plan,
# docs/research/ask-cip-rebuild-2026-11-27/07-ai-roadmap-architecture.md; the reader caused 35 of the real set's 44 misses)
AI_EVERY = os.environ.get("CIP_ASK_AI_EVERY") == "1"
LEARN_LOCK = threading.Lock()
KEEP_ANSWERS = 500                   # answers kept in memory, newest used last out
TOP, SERIES = 5, 5                   # answers listed for "top", lines on a trend chart
CURRENT_DAYS = 365                   # "latest"/"last N weeks": only questions asked within this many days of the newest wave
CANDIDATES = 10                      # survey questions the model chooses between (api/ask_index.py retrieve)
TREND_FROM = 3                       # with no time named, a question asked in this many waves or more is shown as a trend
OWN_WORDING = 0.8                    # a question with this share of a survey question's words is that question: no model
# closeness in meaning (0-1) below which no survey question is near, unless every word is found ("walmrt shoppers"). It
# belongs to the search model: each model scores on its own scale, so it is read from the model's calibration.json
# (bge-small as shipped: 0.64, from the golden set's off-topic 0.55-0.63 vs real 0.652 and up, 12 Nov 2026)
NEAR_FLOOR = float(ask_model.calibration().get("near_floor", 0.64))
# a question found by meaning is answered only when its survey question beats the next *different* one by this margin;
# closer than that, Ask asks which was meant ("choose") instead of guessing. Also the model's own: etl/ask_quality.py
# records each answer's margin and the gate is the smallest at which 99% of the answers shown are right
# bge-small as shipped, 12 Nov 2026, at 0.04: bank 83% answered directly, 98.7% of them right; golden (people's own
# wording) 52% answered, 97.6% right, the rest asked to choose (86% right with no gate). The AI check settles a choice
# where it is on, so only unsure questions cost a call
GATE = float(ask_model.calibration().get("gate", 0.04))
EVERY_WORD = 1.0                     # keyword match share at which every word of the question was found
# ponytail: a rarity cut, measured on the golden, fresh and researched sets (21 Nov 2026): words missed by right picks
# were common (bought 2.1, used 2.9, why 3.2), by wrong ones specific (subscription 3.4, progress 3.5, inflation 4.7)
RARE_WORD = 3.3                      # api/ask_index.py idf: a word at least this specific is a subject, not a verb
# closeness an unsure reader's pick may give up for one using every specific word: 0.02 kept the three right swaps in the
# five single-question sets and stopped three wrong ones (0.027, 0.09, words only); never for a pick found by words alone (Phase 4, 28 Nov 2026)
NEAR_SWAP = 0.02
NEAR_EQUAL = 0.8                    # rules only: a match scoring this share of the best counts as near-equal
EVENT = re.compile(r"\b(prime day|big deal|deal days|black friday|cyber monday|holidays?|valentine'?s?|easter|halloween|thanksgiving|"
                   r"back.to.school|mother'?s day|father'?s day|labor day|memorial day|super bowl|presidents?'?s? day|fourth of july|"
                   r"4th of july|independence day|new year'?s?|singles?'?s? day|christmas)\b")   # a survey question about one answers only
# a question naming one ("personal finances quarterly" was the Labor Day question, staging, 14 Nov 2026)
# respondents of one week followed into another ("also answered the 16 Nov survey", "also took part on 2 Nov"): each
# week asks different people
FOLLOWED = re.compile(r"\balso (?:answered|responded(?: to)?|took(?: part)?|did)(?: in| on)? (?:the |a |an )?"
                      r"(?:\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|(?:[\w-]+ )?(?:survey|wave|week)\b)")
# an amount asked, next to what is counted: "mean" or "typical" alone is not one ("What does this mean for Amazon shoppers?")
ASKS_AMOUNT = re.compile(r"\b(?:median|average|mean|typical)\b(?:\W+\w+){0,3}?\W+(?:spend|spent|spending|budget|amount|price|cost|order|bill)s?\b"
                         r"|\bhow much\b.*\bspen[dt]", re.I)   # ask_figures.middle
GENERIC = re.compile(r"^(yes|no|none of (these|the above)|other.*|don['’]?t know.*|not sure|prefer not to say|n/?a)$", re.I)   # alike in any question
SAME_ANSWERS = 0.5                   # share of answers alike for two questions to be the same one asked under other codes
SCALE_ANSWERS = 5                    # an answer list this short (a rating scale) proves nothing alone: the wording must match too
JUNK_BELOW = 0.35                    # below this share of words matched, no survey asks it: free, no model
MIN_MATCH = 0.45                     # share of the question's words found below which it is "not in the surveys" (scripts/ask_bench.py)
NOTE_STARTS = ("Note", "Not asked", "Includes the same question", "Shown by")   # sentences that qualify the answer, shown apart
SMALL_BASE = 50                      # config/methodology.yml: a figure on fewer people is marked small base, read with caution
SPLIT_MAX = 6                        # a single choice of this many answers or fewer is one segmented bar (dataviz: ≤ 6 parts)
HEATMAP_MIN = 4                      # groups and answers from which a cut is a heatmap: fewer read better as grouped bars
# the cuts a follow-up offers per country: the cut, the words ask_reader reads, the chip's short text (01 4.4; China has no
# generations, its income is monthly and in RMB)
FOLLOW_CUTS = {"US": (("generation", "generation", "By generation"), ("income_band", "income", "By household income"), ("gender", "gender", "By gender")),
               "CN": (("age_band", "age group", "By age group"), ("urbanicity", "city tier", "By city tier"), ("income_band", "income", "By monthly income"))}
SHARES = [(1 / 10, "one in ten"), (1 / 8, "one in eight"), (1 / 7, "one in seven"), (1 / 6, "one in six"), (1 / 5, "one in five"), (1 / 4, "one in four"), (1 / 3, "one in three"), (2 / 5, "two in five"),
          (1 / 2, "half"), (3 / 5, "three in five"), (2 / 3, "two in three"), (3 / 4, "three in four"), (4 / 5, "four in five"),
          (9 / 10, "nine in ten")]   # the plain fractions a share is said as (say_share)
SKIP = re.compile(r"^(none of (these|the above)|other( - please specify)?|prefer not to say|don['’]?t know|not sure)$", re.I)
INDEX: dict = {"version": None, "index": None}
INDEX_LOCK = threading.Lock()
ANSWERS: OrderedDict = OrderedDict()
ANSWERS_LOCK = threading.Lock()
FAMILY = {"CSI-US": "Weekly US consumer tracker", "CSI-CN": "Weekly China consumer tracker"}
TWINS = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "countries.yml").read_text())["CN"].get("ask_twins", {})   # China code → US code
MARKET_NAMES = {"US": "US", "CN": "China"}
WHY = re.compile(r"(?i)\s*(why\b|what (made|makes|caused|causes|drove|drives|is driving|explains)\b)")   # a question asking for a reason


def index_for(root: Path, version: str, waves: list[dict]) -> Index:
    """The question index of this published version, built once (other threads wait for it, never build twice)."""
    with INDEX_LOCK:
        if INDEX["version"] != version or not INDEX["index"].docs:   # empty: built before a deploy restored the files
            INDEX.update(version=version, index=Index(root.resolve(), waves))
            INDEX["index"].settled = False   # until add_vectors ends, with or without vectors: ask() keeps no answer before
            threading.Thread(target=settle, args=(INDEX["index"],), daemon=True, name="ask-vectors").start()
            with ANSWERS_LOCK:
                clear_answers()
            # these keep their answers by Index or by a versioned file: emptied, the old Index and its files can be freed
            for cached in (ask_v2_run.concept, ask_v2_run.codes_of, ask_v2_run.key_of_code, ask_v2_plan.rare_words,
                           ask_engine.people_of, weights_of):
                cached.cache_clear()
        return INDEX["index"]


def clear_answers() -> None:
    """Replace the cache while holding ANSWERS_LOCK so in-flight answers cannot refill it."""
    global ANSWERS
    ANSWERS = OrderedDict()


SUGGEST = 6   # suggestions offered while someone types (api/main.py ask_suggest)


@functools.lru_cache(maxsize=20_000)   # the same few thousand names on every pause in typing: 1,128 reads for "in"
def names_a_period(text: str) -> bool:
    """Does this text name a period the rules read as dates ("2025 vs 2024", "last week"): a follow-up or a suggestion
    asked with it would be answered for that period only."""
    return any(w not in ({"latest": 1}, {"all": True}) for w in ask_reader.read(text)["when"])


def suggest(typed: str, index: Index, visible: set[int]) -> dict:
    """What the Ask box offers while someone types: the words put right (correct_spelling: "subcription" →
    "subscription") and up to SUGGEST survey questions whose analyst name or alias has a word starting with each word
    typed ("ama prim" finds "Amazon Prime membership"), longest-running first. Names only, no search and no model: a few milliseconds, no cost.
    Each carries its survey question's key, so choosing one answers from that question (15 Nov 2026)."""
    asked = " ".join(str(typed).split())[:200]
    fixed = index.correct_spelling(asked)
    words = [w for w in re.findall(r"[a-z0-9]+", fixed.lower()) if w not in STOP and len(w) >= 2]
    found: dict[str, dict] = {}
    if words:
        for key, doc in index.docs.items():
            if visible.isdisjoint(doc["surveys"]):
                continue
            for name in [doc["name"] or doc["text"], *doc.get("aliases", [])]:   # a question not named yet: its wording
                said = re.findall(r"[a-z0-9]+", name.lower())
                # a name with a period ("… 2025 vs 2024") would be read as dates when asked: another name of it, or none
                if all(any(s.startswith(w) for s in said) for w in words) and not names_a_period(name):
                    found.setdefault(key, {"text": name, "key": key, "qcode": doc["qcode"], "family": doc["family"],
                                           "waves": len(visible.intersection(doc["surveys"]))})   # the waves this person sees
                    break
    unique, names = [], set()   # one per name, the longest-running (a wording asked by several studies)
    for s in sorted(found.values(), key=lambda s: (-s["waves"], s["text"])):
        if s["text"].lower() not in names:
            names.add(s["text"].lower())
            unique.append(s)
    return {"corrected": fixed if fixed != asked else None, "suggestions": unique[:SUGGEST]}


def settle(index: Index) -> None:
    """The index's vectors, in the background (index_for); settled once done, even with none (no search model)."""
    try:
        index.add_vectors()
    finally:
        index.settled = True


def focus(question: str, labels: list[str], full_names: frozenset[str] = frozenset(), loose: bool = False) -> list[int]:
    """The answers the question names ("Amazon", "Walmart"), longest names first so "Amazon Fresh" beats "Amazon"; one
    said only inside a longer name the question says (full_names, lower case) is not named: "Amazon" in "Amazon Prime"."""
    text = " " + " ".join(re.findall(r"[a-z0-9$&']+", question.lower())) + " "
    longer = [f" {n} " for n in full_names if f" {n} " in text]
    found = []
    for i, label in sorted(enumerate(labels), key=lambda x: -len(x[1])):
        words = " ".join(re.findall(r"[a-z0-9$&']+", label.lower()))
        alone = text   # the question without the longer names holding this one: "…members also buy from Amazon" names it
        for n in longer:
            if f" {words} " in n and n != f" {words} ":
                alone = alone.replace(n, " ")
        if len(words) >= 3 and f" {words} " in alone and not any(words in " ".join(re.findall(r"[a-z0-9$&']+", labels[j].lower())) for j in found):
            found.append(i)
    if not found and loose:   # a long answer by its lead words or its "i.e." name ("clothing" is "Clothing, footwear or fashion accessories",
        # "groceries" is "Food or beverages (i.e., groceries)"), when only one answer fits: it led with groceries (22 Nov 2026)
        heads = {i: {" ".join(re.findall(r"[a-z0-9$&']+", part.lower())) for part in
                     [re.split(r"[,(]", label)[0], *re.findall(r"\bi\.e\.,?\s*([^)]+)\)", label)]} for i, label in enumerate(labels)}
        bare = text
        for n in longer:   # a full name the question says ("Amazon Prime") holds no shorter answer, as above
            bare = bare.replace(n, " ")
        fits = [i for i, names in heads.items() if any(len(n) >= 4 and f" {n} " in bare for n in names)]
        found = fits if len(fits) == 1 else []
    return found


FOLLOW_LEAD = re.compile(r"^(?:(?:and|also|now|ok(?:ay)?|so|then|but)\b,?\s*)?(?:(?:what|how) about|same (?:for|but|among|in|by)|"
                         r"(?:compare|compared) (?:with|to|against)|vs\.?|versus|just|only|among)?\b\s*")
FOLLOW_FILLER = {"same", "only", "just", "also", "then", "now", "ok", "okay", "so", "but", "among", "instead", "please", "there"}
# a correction of the last question: "Not just 8 weeks i said all surveys from start", "I meant since the beginning", "no,
# every survey" (the user's chat, 30 Nov 2026). The period said NOT goes, the rest is read as a follow-up; left in, the
# "not" sent it to the AI plan writer (ask_plan.MAY_JOIN), which answered "Did not meet up with friends"
CORRECTION = re.compile(r"^\s*(?:no|nope|sorry)\b[,.!]*|\bi (?:said|meant|mean)\b|\b(?:actually|rather)\b|\bnot (?:just |only )?"
                        r"(?:for |in )?(?:the )?(?:last |past |previous )?(?:\d+|one|two|three|four|five|six|eight|ten|twelve) (?:waves?|weeks?|months?|years?|surveys?)\b")
# words that make a message lean on the question before it, for the AI to write out in full when the rules cannot (ask)
# an explicit correction of the last question; bare "this/that/it" pointers are carry_subject's and follow_on's, for free.
# Not "instead", "rather" or "same-store"/"same-day": "Same-store sales of retailers" and "Do people prefer buying online
# instead of in store?" are new questions, and each paid for a rewrite (review of 30 Nov 2026)
LEANS_ON = re.compile(r"\b(?:not just|i said|i meant|actually)\b|^(?:no|nope|same)(?![\w-])")
REPLACE_FILTER = re.compile(r"(?:(?:what|how) about|for|same thing,? but only|switch to) (?P<target>.+?)(?: instead)?", re.I)


# a follow-up pointing back at the last answer's subject: "that particular sector", "spending on this" (an analyst's own
# chat, 30 Nov 2026). Narrow on purpose: "of those, how many…", "compare with that", "think that retailers…" and a
# time ("this year") are not pointers (review of 30 Nov 2026)
NOUN_ORDER = ["sector", "industry", "market", "tracker", "brand", "category", "retailer"]   # "on this": the sector, not its top category
TOPIC_NOUN = re.compile(rf"(?<![\w'])([a-z]{{3,}}) ({'|'.join(NOUN_ORDER)})(?:s|ies)?\b")
REFERENCE = re.compile(r"\b(?:(this|that)\s+(?:particular\s+|same\s+)?([a-z]+?)(?<!s)|(these|those)\s+(?:particular\s+|same\s+)?([a-z]+s))\b")
POINTER = re.compile(r"\b(?:spend|spending|spent|buy|buying|bought|shop|shopping|purchas\w*)\s+(?:on|in|for|at)\s+(this|that|it|them)\b(?!\s+[a-z])")
NOT_SUBJECT = {"top", "leading", "main", "best", "biggest", "other", "particular", "same", "each", "every"}
TIME_NOUNS = {"year", "years", "week", "weeks", "month", "months", "season", "holiday", "holidays", "survey", "surveys", "wave",
              "waves", "quarter", "time", "period"}


def carry_subject(question: str, previous: str) -> str | None:
    """The follow-up with its pointer replaced by the last question's subject ("that particular sector" after "the
    clothing sector" is the clothing sector; "spending on this" is spending on clothing), or None. ask(), before
    follow_on. By the noun named, not by how rare a word is: "leading" is rarer in the surveys than "clothing"."""
    said = question.lower()
    topics = [m for m in TOPIC_NOUN.finditer(previous.lower()) if m[1] not in NOT_SUBJECT and not ask_reader.FILLER.fullmatch(m[1])]
    one = lambda noun: re.sub(r"ies$", "y", noun).rstrip("s")   # noqa: E731 — "categories" names a category
    noun = next(((m[2] or m[4]) for m in REFERENCE.finditer(said) if (m[2] or m[4]) not in TIME_NOUNS), None)
    if noun and (topic := next((m for m in reversed(topics) if m[2] == one(noun)), None)):
        found = next(m for m in REFERENCE.finditer(said) if (m[2] or m[4]) == noun)
        return question[:found.start()] + f"the {topic[0]}" + question[found.end():]
    if (pointer := POINTER.search(said)) and topics:
        topic = min(topics, key=lambda m: NOUN_ORDER.index(m[2]))   # its subject word alone: "spending on clothing"
        return question[:pointer.start(1)] + topic[1] + question[pointer.end(1):]
    return None


def follow_on(question: str, previous: str, key: str | None, index: Index) -> tuple[str, str | None]:
    """A typed follow-up ("What about Gen Z?", "and by income?", "how about in 2025?", "what about Target?") read with the
    question before it, as a chat reads it: the earlier question with the new group, period or answer in place of its own,
    answered from the same survey question (key). A question with a subject of its own comes back as asked, no key.
    Called by ask() for the Ask page, which sends the question its latest answer was for (21 Nov 2026). A correction
    ("not just 8 weeks, I said all surveys") is read the same way, its CORRECTION words aside."""
    rest = FOLLOW_LEAD.sub("", CORRECTION.sub(" ", question.lower()).strip(" ,"), count=1).strip(" ?.!,")
    # A time-only follow-up specifies the analysis window. Inside a full survey question
    # the same words can instead name the period respondents were asked to recall.
    window = re.fullmatch(r"(?:over |in |for )?(?:the )?(?:whole )?past (?:(a couple of|couple of|\d+|"
                          + "|".join(ask_reader.NUMBERS) + r") )?(weeks?|months?|years?|waves?|surveys?)", rest)
    if window:
        amount, unit = window.groups()
        count = 2 if amount and "couple" in amount else ask_reader.number(amount or "one")
        rest = f"last {count} {unit}"
    elif re.fullmatch(r"(?:and )?(?:vs\.?|versus|compared (?:to|with)) (?:the )?(?:last|previous|prior) week[?!. ]*",
                      question.strip().lower()) and ask_reader.read(previous)["when"] in ([], [{"latest": 1}]):
        rest = "this week vs last week"
    new = ask_reader.read(rest)
    labels = index.docs[key].get("labels", []) if key in index.docs else []
    names = focus(rest, labels)
    named_words = {w for i in names for w in re.findall(r"[a-z0-9$&']+", labels[i].lower())}
    if not rest or set(new["about"].split()) - FOLLOW_FILLER - named_words:
        return question, None   # its own subject: a new question
    base = " " + previous.lower().rstrip(" ?.!") + " "
    if new["when"] or new["kind"] == "trend":
        base = re.sub(r"(?:\s(?:in|over|during|for|across|the))+\s*$", " ", ask_reader.periods(base)[1])   # no "in the" left before the new period
    # "and Target", "vs boomers": both, side by side; "and by income" is a new cut, so it replaces
    before = ask_reader.read(previous)["cuts"]
    adds = re.match(r"^(?:and\b|(?:compare|compared) |vs|versus)", question.strip().lower()) and \
        all(before.get(dim) not in (None, "all") and values != "all" for dim, values in new["cuts"].items())
    if new["cuts"] and not adds:
        for pattern, *_ in ask_reader.CUT_DIMS + ask_reader.CUT_VALUES:
            base = re.sub(rf"(?:\b(?:among|for)\s+)?(?:{pattern})", " ", base)
        base = re.sub(r"\s(?:vs\.?|versus|and|or|(?:more |less )?than)\s+(?=(?:among|for|by|in|over)\b|$)", " ", base)
    if names and not adds and (old := focus(base, labels)):   # "what about Target?": Target where Amazon was
        said = " and ".join(labels[i] for i in names)
        for n, i in enumerate(old):
            base = re.sub(rf"\b{re.escape(labels[i].lower())}\b", said if n == 0 else " ", base, count=1)
        for word in sorted(named_words, key=len, reverse=True):
            rest = re.sub(rf"\b{re.escape(word)}\b", " ", rest)
    rest = " ".join(w for w in rest.split() if w not in FOLLOW_FILLER)
    among = "among " if new["cuts"] and not new["when"] and not re.match(r"(by|among|for|in|vs|versus) ", rest) and rest else ""
    return " ".join(f"{base} {among}{rest}".split()), key


def replace_wave_filter(question: str, previous: str, key: str | None, index: Index, visible: set[int]) -> tuple[str, str] | None:
    """Read an option or gender replacement within a previously named US wave."""
    match = REPLACE_FILTER.fullmatch(question.strip(" ?.!"))
    if not match or key not in index.docs:
        return None
    before = ask_reader.read(previous)
    when = before["when"]
    if (before["kind"] not in ("share", "count", "trend") or before["compare"] or before["grain"] or len(when) != 1
            or "from" not in when[0] or "to" not in when[0] or set(before["cuts"]) - {"gender"}
            or len(before["cuts"].get("gender", [])) > 1):
        return None
    counts = index.counts(key)
    fig = ask_figures.compute(counts, {**before, "cuts": {}}, visible)
    if len(fig["periods"]) != 1 or len(fig["periods"][0]["waves"]) != 1:
        return None
    [wave] = fig["periods"][0]["waves"]
    if index.country[wave] != "US":
        return None
    labels = fig["answers"]
    available = {label for label, pct in zip(labels, fig["pct"][0, 0]) if not np.isnan(pct)}
    old = [(label, found) for label in available if (found := re.search(rf"(?<!\w){re.escape(label)}(?![\w+])", previous, re.I))]
    if len(old) != 1:
        return None
    [(prior_option, span)] = old
    target = match["target"].strip()
    option = next((label for label in labels if label.casefold() == target.casefold()), None)
    gender_words = [(pattern, value) for pattern, dimension, value in ask_reader.CUT_VALUES if dimension == "gender"]
    gender = next((value for pattern, value in gender_words
                   if re.fullmatch(rf"(?:{pattern})(?: respondents)?", target, re.I)), None)
    if gender and not option:
        lead, tail = previous[:span.start()], previous[span.end():].rstrip(" ?.!")
        for pattern, _ in gender_words:
            remove = rf"(?:\b(?:among|for|of)\s+)?(?:{pattern})(?: respondents)?"
            lead, tail = (re.sub(remove, "", part, flags=re.I) for part in (lead, tail))
        subject = " ".join(f"{lead}{span[0]}{tail}".split())
        return f"{subject} among {'women' if gender == 'Female' else 'men'}", prior_option
    if option and not gender:
        return previous[:span.start()] + option + previous[span.end():], option
    return None


def fmt(pct: float) -> str:
    return f"{pct:.1f}%"


def say_share(pct: float) -> str:
    """A share as people say it, within 2.5 points of a plain fraction ("About two in three (67.2%)"), else its figure."""
    share, words = min(SHARES, key=lambda s: abs(pct - 100 * s[0]))
    if abs(pct - 100 * share) > 2.5:
        return fmt(pct)
    return f"{'' if abs(pct - 100 * share) < 0.5 else 'about '}{words}".capitalize() + f" ({fmt(pct)})"


PREDICATE = re.compile(r"^(are|is|was|were|have|has|had|say|said|expect|expects|use|uses|used|using|buy|buys|bought|"
                       r"buying|shop|shops|shopped|shopping|own|owns|plan|plans|planning|feel|feels|think|thinks|made|make|"
                       r"purchased|purchase|eat|eating|prefer|prefers|went|go|visit|visited|subscribe|pay|paid|started|"
                       r"\w+ed)\b", re.I)


def subject_of(question: str) -> str | None:
    """What the question asks people did, in its own words ("bought anything online in the past two weeks" from "In the
    9 Nov survey, what share bought anything ONLINE in the past two weeks?"), for a lead an analyst can quote; None when
    the question is not worded as "what share / how many … did something"."""
    q = re.sub(r"\([^)]*\)", " ", question.strip().rstrip("?.! "))
    q = re.sub(r"^(?:in|on|over|across|from|for)\b[^,]*,\s*", "", q, flags=re.I)
    q = re.sub(r"^(?:what|which)\s+(?:share|percentage|percent|proportion)\s+(?:of\s+(?:people|respondents|us adults|adults|consumers|"
               r"americans|shoppers)\s+)?(?:who\s+|that\s+)?|^(?:the\s+)?(?:share|percentage|percent|proportion)\s+(?:of\s+\w+\s+)?"
               r"(?:who|that)\s+|^how many\s+(?:people|respondents|adults|consumers|americans|shoppers)\s+", "", q, flags=re.I)
    q = re.sub(r"^(?:do|does|did)\s+(?:\w+\s+)?(?:people|consumers|americans|shoppers|adults|respondents)\s+", "", q, flags=re.I)
    q = re.sub(r"^(are|is|were|was)\s+(?:\w+\s+)?(?:people|consumers|americans|shoppers|adults|respondents)\s+", lambda m: m[1].lower() + " ", q, flags=re.I)
    q = re.sub(r"\s*,\s*(?:in each|for each|by|across|in every|for men|oldest|newest)\b.*$|\s+(?:in each|by|across) "
               r"(?:income|generation|age|gender|region)\b.*$", "", q, flags=re.I)
    q = re.sub(r"\s+(?:week by week|each week|every week|wave by wave|over time|in every survey(?: that asked it)?|"
               r"in each of the .*?(?:surveys|weeks|waves)|(?:in|for) each (?:wave|week|survey)|"
               r"across (?:the |these |all )?.*?(?:waves|weeks|surveys)|oldest first|newest first)\b.*$", "", q, flags=re.I)
    # a period the question names is said by the figures' own dates ("in October vs September" is not what people did)
    q = re.sub(r"\s+(?:in|during|over)\s+(?:(?:january|february|march|april|may|june|july|august|september|october|november|"
               r"december)|20\d\d|q[1-4])\b(?:\s*(?:20\d\d|vs\.?|versus|and|to|-|(?:january|february|march|april|may|june|july|"
               r"august|september|october|november|december)))*\s*$|\s+(?:in the )?latest wave\s*$", "", q, flags=re.I)
    q = re.sub(r"\b(currently|still|also|recently|actually)\s+", lambda m: m[0] if m[1].lower() == "currently" else "", q, flags=re.I)
    q = " ".join(w.lower() if w.isupper() and len(w) > 1 and w not in ("US", "AI", "GLP-1") else w for w in q.split())
    return q if q and PREDICATE.match(q.removeprefix("currently ")) and len(q.split()) <= 20 else None


def in_words(question: str, fig: dict, named: list[int], family: str, condition: dict | None, everyone: bool = True) -> str | None:
    """The lead in plain English for one figure, or the two sides of a scale, from the latest period: "About four in five
    US adults (79.2%) bought anything online in the past two weeks (320 of 404, 9 Nov 2026)", ChatGPT's way of saying
    it with the survey's own numbers (benchmark of 22 Nov 2026). None leaves the brief's lead."""
    if len(fig["columns"]) != 1 or not named:
        return None
    period = fig["periods"][-1]
    when = period["label"]
    # unweighted figures: "adults surveyed", not "US adults are" (Pew; style guide of 22 Nov 2026). EC6: online shoppers only
    who = {"CSI-US": "US adults surveyed", "CSI-CN": "Chinese adults surveyed"}.get(family, "respondents") if everyone else "those asked"
    among = f"Among {condition['text']}, " if condition else ""
    if len(named) == 2 and not all(re.fullmatch(r"\w+ \(.+ \+ .+\)", fig["answers"][a]) for a in named):
        return None   # two named answers that are not a scale's sides ("Walmart or Target"): the brief compares them
    if len(named) == 2:   # "better or worse": the bigger side first
        (hi, ph), (lo, pl) = sorted(((fig["answers"][a].split(" (")[0].lower(), fig["pct"][-1, 0, a]) for a in named), key=lambda x: -x[1])
        if np.isnan(ph) or np.isnan(pl):
            return None
        base = int(fig["bases"][-1, 0, named[0]])
        # two answers of one sample: their difference's own z (multinomial); "more said worse" only when it is real
        p1, p2 = ph / 100, pl / 100
        spread = math.sqrt(max(p1 + p2 - (p1 - p2) ** 2, 1e-9) / base)
        sure = math.erfc(abs(p1 - p2) / spread / math.sqrt(2)) < 0.05
        if sure:
            return f"{among}{'more' if among else 'More'} said {hi} ({ph:.1f}%) than {lo} ({pl:.1f}%), of {base:,} asked, {when}."
        return (f"{among}{'views' if among else 'Views'} are split: {ph:.1f}% said {hi} and {pl:.1f}% {lo}, a gap too small to call "
                f"with {base:,} asked ({when}).")
    a = named[0]
    pct, people, base = fig["pct"][-1, 0, a], int(fig["people"][-1, 0, a]), int(fig["bases"][-1, 0, a])
    subject = subject_of(question)
    if np.isnan(pct) or not subject:
        return None
    if fig["answers"][a].startswith("Likely ("):   # the likely side of a how-likely scale, not use itself
        subject = re.sub(r"^(use|uses|using)\b", "are likely to use", subject)
    share, words = min(SHARES, key=lambda s: abs(pct - 100 * s[0]))
    lead = f"{'About ' if abs(pct - 100 * share) >= 0.5 else ''}{words}{' of' if (words == 'half' or not everyone) and not among else ''} {'' if among else who + ' '}({pct:.1f}%)" if abs(pct - 100 * share) <= 2.5 \
        else f"{pct:.1f}% {'' if among else 'of ' + who}".rstrip()
    lead = lead[0].lower() + lead[1:] if among else lead[0].upper() + lead[1:]
    said = f"{among}{lead} {subject} ({people:,} of {base:,}, {when})."
    if len(fig["periods"]) > 1 and not np.isnan(fig["pct"][0, 0, a]):
        first, then = fig["periods"][0]["label"], fig["pct"][0, 0, a]
        sure = ask_figures.significant(float(pct), base, float(then), int(fig["bases"][0, 0, a]))
        said += (f" That is about the same as {first} ({then:.1f}%)." if not sure else
                 f" That is {'up' if pct > then else 'down'} {abs(exact(fig, -1, 0, a) - exact(fig, 0, 0, a)):.1f} points from {first} ({then:.1f}%), a significant change.")
    return said


def elsewhere(key: str, answer_label: str, index: Index, visible: set[int]) -> list[dict]:
    """The same question in every other study, by its latest figure for the same answer (or the same answers summed, for
    a total such as "Use Amazon Prime (own + household)"): what "How many people use Amazon Prime?" means with no survey
    named. Studies are matched by wording (Index.alike) and must offer every one of those answers."""
    parts = re.search(r"\((.+ \+ .+)\)$", answer_label)
    parts = parts[1].split(" + ") if parts else [answer_label]
    plain = lambda t: " ".join(re.findall(r"[a-z0-9]+", t.lower()))   # noqa: E731
    wanted = {plain(p) for p in parts}
    out = []
    near = {h["key"] for h in index.find(index.docs[key]["text"], None, 12, visible) if h["match"] >= 0.5}   # reworded ("GLP-1 medication")
    alike = lambda a, b: difflib.SequenceMatcher(None, a, b).ratio() >= 0.9   # noqa: E731  "an Amazon Prime membership" too
    for other, doc in index.docs.items():
        if other == key or visible.isdisjoint(doc["surveys"]) or not (other in near or index.alike(key, other)):
            continue
        counts = index.counts(other)
        fig = ask_figures.compute(counts, {"kind": "share", "when": [{"latest": 1}], "grain": None, "cuts": {}}, visible)
        if not fig["periods"]:
            continue
        picked = [i for i, a in enumerate(fig["answers"]) if any(alike(plain(a), w) for w in wanted)]
        if len(picked) != len(wanted) or np.isnan(fig["pct"][0, 0, picked]).any():
            continue
        people, base = int(fig["people"][0, 0, picked].sum()), int(fig["bases"][0, 0, picked].max())
        sid = fig["periods"][0]["waves"][-1]
        out.append({"name": FAMILY.get(doc["family"], doc["family"].replace("_", " ").title()), "qcode": counts["sources"][sid][0],
                    "text": f"{100 * people / base:.1f}% ({people:,} of {base:,}), {fig['periods'][0]['label']}",
                    "link": f"/w/{sid}/questions/{counts['sources'][sid][0]}", "date": fig["periods"][0]["to"]})
    return sorted(out, key=lambda o: o["date"], reverse=True)[:8]


def ranked(fig: dict, period: int = -1) -> list[int]:
    """Answers biggest first in a period (averaged over the cut columns shown), leaving out none/other/don't know."""
    shown = ~np.isnan(fig["pct"][period])
    values = np.where(shown.any(axis=0), np.nansum(fig["pct"][period], axis=0) / np.maximum(shown.sum(axis=0), 1), np.nan)
    order = [i for i in np.argsort(-np.nan_to_num(values, nan=-1)) if not math.isnan(values[i]) and not SKIP.match(fig["answers"][i])]
    # a yes/no question is about its yes: "Are people using GLP-1 by generation?" led with No 75.9-91.6% (21 Nov 2026)
    return sorted(order, key=lambda i: fig["answers"][i].lower() != "yes")


def say_period(label: str) -> str:
    """A period as a sentence says it: on a wave's day ("on 9 Nov 2026"), over a span, in a month, quarter or year."""
    return f"over {label}" if "–" in label else f"on {label}" if label[:1].isdigit() else f"in {label}"


def single_choice(fig: dict, column: int = 0) -> bool:
    """Whether every period's answers add up to 100% in this column (one answer a person): a whole split into parts,
    not a list of answers to rank."""
    totals = [t for t in np.nansum(fig["pct"][:, column], axis=1) if t]
    return bool(totals) and all(abs(t - 100) <= 1.5 for t in totals)


def common_base(cells) -> int:
    """Return the base shared by every displayed cell, or zero if no one base applies."""
    bases = set(cells) - {None}
    return bases.pop() if len(bases) == 1 else 0


def chart(fig: dict, shown: list[int], named: bool = False) -> dict | None:
    """The chart that fits the figures (the dataviz skill's forms, 15 Nov 2026). Over time: a line (a yes/no draws its
    main answer alone: the other line only mirrors it), a dumbbell for two periods compared (before → after per answer), one line
    per group by a cut. One period by a cut: 100% stacked bars for a single choice of a few answers, a heatmap for many
    answers by four groups or more, else grouped bars. One period: one segmented bar for a single choice of up to six
    answers, else bars, biggest first. None when no answer has a figure to draw (a cut whose groups were never asked it:
    the question bank found two, 12 Nov 2026), so the answer is the table and its sentences."""
    if not shown:
        return None
    pct = lambda p, c, a: None if math.isnan(fig["pct"][p, c, a]) else float(fig["pct"][p, c, a])   # noqa: E731
    periods, columns, answers = fig["periods"], fig["columns"], fig["answers"]
    # every answer with a figure in the survey's own order (a scale or a progress keeps it: dataviz), none/other/don't
    # know last: the parts that make a single choice's 100%
    every = sorted((a for a in range(len(answers)) if not np.all(np.isnan(fig["pct"][-1, :, a]))), key=lambda a: (bool(SKIP.match(answers[a])), a))
    if len(periods) > 1:
        if len(columns) > 1:   # a trend by a cut: one line per group for the main answer, never one group unlabelled
            series = [{"name": f"{v}: {answers[shown[0]]}", "data": [pct(p, c, shown[0]) for p in range(len(periods))]}
                      for c, (_, v) in enumerate(columns)]
            return {"type": "line", "categories": [p["label"] for p in periods], "series": series, "unit": "%"}
        if len(periods) == 2 and not fig["grain"]:   # two periods compared (first vs latest), not a trend that has two
            return {"type": "dumbbell", "categories": [answers[a] for a in shown],
                    "series": [{"name": periods[p]["label"], "data": [pct(p, 0, a) for a in shown]} for p in (0, 1)], "unit": "%"}
        lines = shown[:1] if len(every) == 2 and single_choice(fig) else shown   # a yes/no: the other line only mirrors it
        return {"type": "line", "categories": [p["label"] for p in periods],
                "series": [{"name": answers[a], "data": [pct(p, 0, a) for p in range(len(periods))]} for a in lines], "unit": "%"}
    if len(columns) > 1:
        stacked = all(single_choice(fig, c) for c in range(len(columns))) and len(every) <= SPLIT_MAX
        rows = every if stacked else ((shown if len(shown) >= HEATMAP_MIN or named else ranked(fig)[:8]) if len(columns) >= HEATMAP_MIN else shown)
        bases = {v: base for c, (_, v) in enumerate(columns)
                 if (base := common_base(int(fig["bases"][0, c, a]) for a in rows if pct(0, c, a) is not None))}
        if stacked:
            return {"type": "stacked", "categories": [v for _, v in columns], "bases": bases,
                    "series": [{"name": answers[a], "data": [pct(0, c, a) for c in range(len(columns))]} for a in rows], "unit": "%"}
        return {"type": "heatmap" if len(columns) >= HEATMAP_MIN and len(rows) >= HEATMAP_MIN else "grouped", "categories": [answers[a] for a in rows], "bases": bases,
                "series": [{"name": v, "data": [pct(0, c, a) for a in rows]} for c, (_, v) in enumerate(columns)], "unit": "%"}
    if single_choice(fig) and len(every) <= SPLIT_MAX:
        return {"type": "split", "categories": [answers[a] for a in every],
                "series": [{"name": periods[0]["label"], "data": [pct(0, 0, a) for a in every]}], "unit": "%"}
    keep = shown if len(shown) > 1 else ranked(fig)[:12]
    return {"type": "bar", "categories": [answers[a] for a in keep],
            "series": [{"name": periods[0]["label"], "data": [pct(0, 0, a) for a in keep]}], "unit": "%"}


def write(plan: dict, fig: dict, doc: dict, named: list[int]) -> tuple[list[str], list[int]]:
    """The answer's sentences, and the answers they are about."""
    periods, columns, kind = fig["periods"], fig["columns"], plan["kind"]
    asked = fig["asked"]
    say = [f"From “{doc['text'][:220]}” ({FAMILY.get(doc['family'], doc['family'].replace('_', ' ').title())}, "
           f"{doc['qcode']}, asked in {len(asked)} {'wave' if len(asked) == 1 else 'waves'}, "
           f"{ask_figures.label_date(asked[0])} – {ask_figures.label_date(asked[-1])})."]
    base = lambda p, c, a: int(fig["bases"][p, c, a])   # noqa: E731
    people = lambda p, c, a: int(fig["people"][p, c, a])   # noqa: E731
    shown = named or ranked(fig)[: (plan["top"] or TOP) if kind == "top" else (SERIES if len(periods) > 1 else 3)]
    if kind == "top":   # biggest first, whatever order they were named in
        shown = sorted(shown, key=lambda a: -np.nan_to_num(fig["pct"][-1, 0, a], nan=-1))
    if len(columns) > 1:
        dim = columns[0][0].replace("_", " ")
        for a in shown[:3]:
            parts = [f"{v} {fmt(fig['pct'][-1, c, a])}" for c, (_, v) in enumerate(columns) if not math.isnan(fig['pct'][-1, c, a])]
            say.append(f"By {dim}, “{fig['answers'][a]}” {say_period(periods[-1]['label'])}: " + ", ".join(parts) + ".")
    elif len(periods) > 1 and (kind == "trend" or fig["grain"]):
        grain = {"wave": "wave by wave", "biweek": "every two weeks", "4week": "every four weeks", "month": "by month",
                 "quarter": "by quarter", "year": "by year"}.get(fig["grain"], "")
        latest = max((p for p in range(len(periods)) if periods[p]["waves"]), default=len(periods) - 1)
        for a in shown[:1]:   # the newest figure first: what an analyst asks "how many" or "what share" about
            if not math.isnan(fig["pct"][latest, 0, a]):
                n, b = people(latest, 0, a), base(latest, 0, a)
                among = f" among {PEOPLE.get(columns[0][1], columns[0][1])}" if columns[0][0] != "total" else ""
                # the finding first, then when and of how many (Pew Research's headlines; the page shows this sentence first)
                say.append(f"{n:,} of {b:,} respondents{among} ({fmt(fig['pct'][latest, 0, a])}) said {quote(fig['answers'][a])} {say_period(periods[latest]['label'])}, the latest."
                           if plan["kind"] == "count" else
                           f"{fmt(fig['pct'][latest, 0, a])}{among} said {quote(fig['answers'][a])} {say_period(periods[latest]['label'])}, the latest ({n:,} of {b:,} respondents).")
        say.append(f"{len(periods)} periods, {grain}, {periods[0]['label']} to {periods[-1]['label']}:")
        for a in shown:
            line = [(p, fig["pct"][p, 0, a]) for p in range(len(periods)) if not math.isnan(fig["pct"][p, 0, a])]
            if not line:
                continue
            (p0, v0), (p1, v1) = line[0], line[-1]
            high = max(line, key=lambda x: x[1])
            low = min(line, key=lambda x: x[1])
            change = ask_figures.moved(fig, a)
            sig = f"; latest change {change[0]:+.1f} pts{', significant' if change[1] else ''}" if change else ""
            say.append(f"“{fig['answers'][a]}”: {fmt(v0)} ({periods[p0]['label']}) → {fmt(v1)} ({periods[p1]['label']}), "
                       f"{v1 - v0:+.1f} pts. Highest {fmt(high[1])} ({periods[high[0]]['label']}), "
                       f"lowest {fmt(low[1])} ({periods[low[0]]['label']}){sig}.")
    elif len(periods) == 2:
        for a in shown:
            change = ask_figures.moved(fig, a)
            if change is None:
                continue
            say.append(f"“{fig['answers'][a]}”: {fmt(fig['pct'][0, 0, a])} {say_period(periods[0]['label'])} (n={base(0, 0, a):,}) vs "
                       f"{fmt(fig['pct'][1, 0, a])} {say_period(periods[1]['label'])} (n={base(1, 0, a):,}), {change[0]:+.1f} pts"
                       f"{' — a significant change' if change[1] else ', not a significant change'}.")
    else:
        when = periods[0]["label"] + (f" ({len(periods[0]['waves'])} waves pooled)" if len(periods[0]["waves"]) > 1 else "")
        among = f" among {PEOPLE.get(columns[0][1], columns[0][1])}" if columns[0][0] != "total" else ""   # one cut value asked for: "Gen Z"
        if kind == "top":   # the group named too: "Top 5 in 9 Nov" for Gen Z alone read as everyone's (13 Nov 2026)
            say.append(f"Top {len(shown)}{among} {say_period(when)}: " + "; ".join(
                f"{i + 1}. {fig['answers'][a]} {fmt(fig['pct'][0, 0, a])}" for i, a in enumerate(shown)) + ".")
        given = [a for a in shown if not math.isnan(fig["pct"][0, 0, a])]
        whole = kind == "count" and len(given) > 1 and single_choice(fig)   # "how many, and the gender breakdown": all of it, once
        if whole:
            say.append(f"Of {base(0, 0, given[0]):,} respondents{among} {say_period(when)}: " + ", ".join(
                f"{people(0, 0, a):,} {quote(fig['answers'][a])} ({fmt(fig['pct'][0, 0, a])})" for a in given) + ".")
        for a in [] if whole else shown if kind != "top" else shown[:1]:
            if math.isnan(fig["pct"][0, 0, a]):
                continue
            say.append(f"{people(0, 0, a):,} of {base(0, 0, a):,} respondents{among} ({fmt(fig['pct'][0, 0, a])}) said {quote(fig['answers'][a])} {say_period(when)}."
                       if kind == "count" else
                       f"{fmt(fig['pct'][0, 0, a])}{among} said {quote(fig['answers'][a])} {say_period(when)} ({people(0, 0, a):,} of {base(0, 0, a):,} respondents).")
    if len(doc.get("codes", [])) > 1 and len({v for p in periods for v in p["versions"]}) > 1:
        say.append(f"Includes the same question asked under {len(doc['codes']) - 1} earlier code{'s' if len(doc['codes']) > 2 else ''} "
                   f"({', '.join(doc['codes'][:3])}{', …' if len(doc['codes']) > 3 else ''}).")
    few = fig["bases"][:, :, shown]
    few = few[(few > 0) & (few < SMALL_BASE)]
    if few.size:
        say.append(f"Note: small base, as few as {int(few.min()):,} respondents: read with caution.")
    gaps = [p["label"] for p in periods if not p["waves"]]
    if gaps:
        say.append(f"Not asked in: {', '.join(gaps[:12])}{'…' if len(gaps) > 12 else ''} (gaps in the chart).")
    if fig["missing"]:
        say.append("Note: some periods asked about had no wave asking this question" +
                   f" (it was asked {ask_figures.label_date(fig['asked'][0])} – {ask_figures.label_date(fig['asked'][-1])}).")
    if plan["cuts"] and len(plan["cuts"]) > 1:
        say.append(f"Shown by {columns[0][0].replace('_', ' ')} only; ask again for another cut.")
    return say, shown


LOWER_FIRST = {"About", "More", "Views", "The", "Yes,", "Most", "Half", "One", "Two", "Three", "Four", "Nine"}   # ordinary words, not names


def side_word(answers: list[str], side: list[int], which: str) -> str:
    """The one word a scale's side is said by ("better", "worse", "positive"), from its answers' own words."""
    words = [w for w in REPORT["net_words"][which] if all(w in answers[a].lower() for a in side)]
    return words[0] if words else which


def quote(label: str) -> str:
    """An answer as said in a sentence: a short name bare (Walmart, Gen Z), a longer answer in quotes."""
    return label if len(label.split()) <= 3 and not re.search(r"[“”\"]", label) else f"“{label}”"


def since(now: float, was: float, then: str, sure: bool) -> str:
    """A change said plainly, the earlier figure shown: "up 5.7 points from 47.2% in Q4 2020, a significant rise", or "about
    the same as in Q4 2020 (47.2%)" when the test (95%) cannot tell it from chance (Pew; style guide of 22 Nov 2026)."""
    if not sure or round(now - was, 1) == 0:
        return f"about the same as {say_period(then)} ({was:.1f}%)"
    return f"{'up' if now > was else 'down'} {abs(now - was):.1f} points from {was:.1f}% {say_period(then)}, a significant {'rise' if now > was else 'fall'}"


def exact(fig: dict, p: int, c: int, a: int) -> float:
    """A share before rounding, so sums and changes are of the real figures: 93 of 404 better is 23.0%, not the 23.1% of
    two rounded parts, and 42.6% to 51.7% is up 9.2 points, not 9.1 (ChatGPT's answer key, 22 Nov 2026). Weighted
    figures (with "tested") have no exact count, so their shown share."""
    base = fig["bases"][p, c, a] if "bases" in fig else 0
    return float(fig["pct"][p, c, a]) if "tested" in fig or "people" not in fig or not base else float(100 * fig["people"][p, c, a] / base)


def week_by_week(fig: dict, series: list[tuple[str, list]]) -> str:
    """Every week's figure in one sentence, for a short weekly series (3 to 6 waves): "Week by week (26 Oct, 2 Nov, 9 Nov,
    16 Nov 2026): 42.6%, 58.8%, 52.2%, 51.7%." What "in each of the four weeks" asks; a lead with only the first and
    the latest left the two between unsaid (ChatGPT's answer key, 22 Nov 2026)."""
    if fig.get("grain") != "wave" or not 3 <= len(fig["periods"]) <= 6 or not series:
        return ""
    dates = [p["label"] for p in fig["periods"]]
    year = dates[-1][-4:]
    when = ", ".join(d.removesuffix(" " + year) if all(x.endswith(year) for x in dates) else d for d in dates[:-1]) + f", {dates[-1]}"
    said = lambda values: ", ".join("–" if v is None else f"{v:.1f}%" for v in values)   # noqa: E731
    if len(series) == 1:
        return f"Week by week ({when}): {said(series[0][1])}."
    return f"Week by week ({when}): " + "; ".join(f"{label} {said(values)}" for label, values in series) + "."


def brief(plan: dict, fig: dict, doc: dict, shown: list[int], named: bool = False) -> dict:
    """The answer at a glance, from the same figures as its sentences (the Ask page leads with it): up to three stat
    tiles, the main figure first (by a cut: highest, lowest and their gap, tested; over time: latest, change since the
    first, latest change; one period: the answers shown), and one sentence on what the figures tell (a gap, a change and
    a record, a lead). 15 Nov 2026."""
    periods, columns, answers = fig["periods"], fig["columns"], fig["answers"]
    pct = lambda p, c, a: None if math.isnan(fig["pct"][p, c, a]) else exact(fig, p, c, a)   # noqa: E731
    respondents = lambda p, c, a: f"{int(fig['people'][p, c, a]):,} of {int(fig['bases'][p, c, a]):,} respondents"   # noqa: E731
    if not shown:
        return {"tiles": [], "takeaway": ""}
    main, tiles, takeaway, series = shown[0], [], "", []
    # a yes or a no is said with its question: a bare "Yes, Nov 2026" told a client nothing (the gas-prices answer)
    name = (doc.get("name") or doc["text"][:60]).strip().rstrip("?.")
    plain = lambda a: f"{name}: {answers[a].lower()}" if answers[a].lower() in ("yes", "no") else answers[a]   # noqa: E731
    yes_no = answers[main].lower() in ("yes", "no")
    subject, chose = (name, f"said {answers[main].lower()} to") if yes_no else (quote(answers[main]), "said")
    # a better/worse scale (config/weekly_report.yml net_words): said as its net, better minus worse, as the weekly report does
    sides = {side: [a for a in range(len(answers)) if any(w in answers[a].lower() for w in REPORT["net_words"][side])
                    and pct(len(periods) - 1, 0, a) is not None]   # answers the latest waves offer: a reused code's others are not this scale
             for side in ("positive", "negative")}
    amounts = any(re.search(r"[$%\d]", answers[a]) for side in sides.values() for a in side)
    scale = len(columns) == 1 and not named and all(sides.values()) and single_choice(fig) and not amounts
    net = lambda p, side: sum(pct(p, 0, a) or 0 for a in sides[side])   # noqa: E731
    say_net = lambda value: "More positive than negative" if value >= 5 else "More negative than positive" if value <= -5 else "Mixed"   # noqa: E731
    if len(columns) > 1 and named and len(shown) >= 2:   # "Walmart and Target by income": the two, group by group
        p, other = len(periods) - 1, shown[1]
        gaps = [(pct(p, c, main) - pct(p, c, other), v) for c, (_, v) in enumerate(columns)
                if pct(p, c, main) is not None and pct(p, c, other) is not None
                and min(fig["bases"][p, c, main], fig["bases"][p, c, other]) >= SMALL_BASE]
        if gaps:
            ahead = sum(g > 0 for g, _ in gaps)
            lead, behind = (main, other) if ahead * 2 >= len(gaps) else (other, main)
            sized = sorted(abs(g) for g, _ in gaps)
            widest = max(gaps, key=lambda x: abs(x[0]))
            when = say_period(periods[p]["label"])
            kind = {"income_band": "income", "age_band": "age", "census_region": "region", "urbanicity": "area"}.get(columns[0][0], columns[0][0])
            left_out = len(columns) - len(gaps)
            takeaway = (f"“{answers[lead]}” is ahead of “{answers[behind]}” in all {len(gaps)} {kind} groups {when}, by {sized[0]:.1f} to {sized[-1]:.1f} points"
                        if ahead in (0, len(gaps)) else
                        f"“{answers[lead]}” is ahead of “{answers[behind]}” in {max(ahead, len(gaps) - ahead)} of {len(gaps)} {kind} groups {when}; "
                        f"the widest gap is {abs(widest[0]):.1f} points among {widest[1]}, where “{answers[main if widest[0] > 0 else other]}” leads") + \
                (f" ({left_out} {'group' if left_out == 1 else 'groups'} under {SMALL_BASE} respondents left out)." if left_out else ".")
            tiles = [{"label": f"Widest gap: {widest[1]}", "value": f"{abs(widest[0]):.1f} pts", "note": f"{answers[main]} vs {answers[other]}"}] + [
                {"label": f"{answers[a]}: highest", "value": fmt(top[0]), "note": top[1]}
                for a in (main, other) if (top := max(((pct(p, c, a), v) for c, (_, v) in enumerate(columns) if pct(p, c, a) is not None
                                                       and fig["bases"][p, c, a] >= SMALL_BASE), default=None))]
            return {"tiles": tiles, "takeaway": takeaway}
    if len(columns) > 1:
        p = len(periods) - 1
        groups = sorted(((pct(p, c, main), v, int(fig["bases"][p, c, main])) for c, (_, v) in enumerate(columns)
                         if pct(p, c, main) is not None and fig["bases"][p, c, main] >= SMALL_BASE), reverse=True)   # never a "highest" of 3 people
        if len(groups) >= 2:
            (high, top, top_base), (low, bottom, bottom_base) = groups[0], groups[-1]
            tested = "significant" if ask_figures.significant(high, top_base, low, bottom_base) else "not significant"
            note = f"{plain(main)}, {periods[p]['label']}"
            tiles = [{"label": f"Highest: {top}", "value": fmt(high), "note": note}, {"label": f"Lowest: {bottom}", "value": fmt(low), "note": note},
                     {"label": "Gap", "value": f"{high - low:.1f} pts", "note": f"{top} vs {bottom}, {tested}"}]
            left_out = sum(1 for c in range(len(columns)) if pct(p, c, main) is not None and fig["bases"][p, c, main] < SMALL_BASE)
            times = high / low if low else 0
            kind = {"income_band": "income", "age_band": "age", "census_region": "region", "urbanicity": "area"}.get(columns[0][0], columns[0][0])
            named_as = lambda v: f"ages {v}" if columns[0][0] == "age_band" and v[0].isdigit() else f"{v.lower()}s" if v == "Over 60" else PEOPLE.get(v, v)   # noqa: E731
            top, bottom = named_as(top), named_as(bottom)
            what, when = f"{answers[main].lower()} to “{name}”" if yes_no else quote(answers[main]), say_period(periods[p]["label"])
            if tested == "not significant":
                takeaway = (f"{top} are highest ({fmt(high)}) and {bottom} lowest ({fmt(low)}) for {what} {when}, "
                            "a gap that could be chance")
            elif times >= 1.8:
                takeaway = (f"{top} are about {'twice' if times < 2.5 else 'three times' if times < 3.5 else f'{times:.0f} times'} as likely as "
                            f"{bottom} to {'say' if yes_no else 'choose'} {what}: {fmt(high)} against {fmt(low)} {when}")
            else:
                takeaway = f"{top} are highest ({fmt(high)}) and {bottom} lowest ({fmt(low)}) for {what} {when}, a real gap of {high - low:.1f} points"
            takeaway = takeaway[0].upper() + takeaway[1:] + (f" (groups under {SMALL_BASE} people not compared)." if left_out else ".")
    elif len(periods) > 1:
        line = [(p, pct(p, 0, main)) for p in range(len(periods)) if pct(p, 0, main) is not None]
        if line:
            (first, was), (latest, now) = line[0], line[-1]
            tiles = [{"label": f"{plain(main)}, {periods[latest]['label']}", "value": fmt(now), "note": respondents(latest, 0, main)}]
            if len(line) > 1:
                tiles.append({"label": f"Change since {periods[first]['label']}", "value": f"{now - was:+.1f} pts", "note": f"{fmt(was)} → {fmt(now)}"})
            change = ask_figures.moved(fig, main)
            if change and len(line) > 2:
                tiles.append({"label": "Latest change", "value": f"{change[0]:+.1f} pts", "note": "significant" if change[1] else "not significant"})
            values = [v for _, v in line]
            record = "" if len(line) < 3 else "; the highest since it was first asked" if now == max(values) else "; the lowest since it was first asked" if now == min(values) else ""
            tested = fig.get("tested", fig["pct"])
            moved_far = len(line) > 1 and ask_figures.significant(float(tested[latest, 0, main]), int(fig["bases"][latest, 0, main]),
                                                                  float(tested[first, 0, main]), int(fig["bases"][first, 0, main]))
            share_now = say_share(now)[0].lower() + say_share(now)[1:]
            takeaway = ((f"{name}: {share_now} said {answers[main].lower()}" if yes_no else
                         f"{name}, any of them: {share_now}" if answers[main].startswith("Any (") else f"{quote(answers[main])}: {share_now}")
                        + f" {say_period(periods[latest]['label'])}"
                        + (f", {since(now, was, periods[first]['label'], moved_far)}" if len(line) > 1 else "")
                        # and against the period before, as the weekly report and ChatGPT's answer key give both changes
                        + (f", and {since(now, line[-2][1], periods[line[-2][0]]['label'], change[1])}" if change and len(line) > 2 else "")
                        + f"{record}.")
            if scale and len(line) > 1:
                now_net, was_net = net(latest, "positive") - net(latest, "negative"), net(first, "positive") - net(first, "negative")
                good, bad = side_word(answers, sides["positive"], "positive"), side_word(answers, sides["negative"], "negative")
                hi, lo = ((bad, net(latest, "negative")), (good, net(latest, "positive"))) if now_net < 0 else ((good, net(latest, "positive")), (bad, net(latest, "negative")))
                takeaway = (f"{'More said “' + hi[0] + '” than “' + lo[0] + '”' if abs(now_net) >= 5 else 'Views are split'} "
                            f"{say_period(periods[latest]['label'])}: {hi[1]:.1f}% {hi[0]}, {lo[1]:.1f}% {lo[0]}. {say_period(periods[first]['label'])[0].upper() + say_period(periods[first]['label'])[1:]} "
                            f"it was {net(first, 'positive'):.1f}% {good}, {net(first, 'negative'):.1f}% {bad}.")
                series = [(good, [net(p, "positive") for p in range(len(periods))]), (bad, [net(p, "negative") for p in range(len(periods))])]
            elif named and len(shown) >= 2:   # "Walmart and Amazon across the four waves": both, every period (it said Walmart alone)
                other = shown[1]
                both = [(pct(p, 0, main), pct(p, 0, other)) for p in range(len(periods)) if None not in (pct(p, 0, main), pct(p, 0, other))]
                ahead = sum(x > y for x, y in both)
                lead, behind = (main, other) if ahead * 2 >= len(both) else (other, main)
                x, y = both[-1] if lead == main else both[-1][::-1]
                unit = "weeks" if fig.get("grain") == "wave" else "periods"
                takeaway = (f"{quote(answers[lead])} is ahead of {quote(answers[behind])} "
                            f"{f'in all {len(both)} {unit}' if ahead in (0, len(both)) else f'in {max(ahead, len(both) - ahead)} of {len(both)} {unit}'}: "
                            f"{fmt(x)} against {fmt(y)} {say_period(periods[latest]['label'])}.")
                series = [(answers[a], [pct(p, 0, a) for p in range(len(periods))]) for a in (main, other)]
            else:
                series = [(answers[main], [pct(p, 0, main) for p in range(len(periods))])]
    else:
        rows = sorted(((pct(0, 0, a), a) for a in shown if pct(0, 0, a) is not None), reverse=True)
        tiles = [{"label": plain(a), "value": f"{int(fig['people'][0, 0, a]):,}" if plan["kind"] == "count" else fmt(share),
                  "note": respondents(0, 0, a)} for share, a in rows[:3]]
        if not yes_no and scale:   # a better/worse scale: its net (no "About the same is up" after it)
            better, worse = net(0, "positive"), net(0, "negative")
            tiles.append({"label": "Net (better minus worse)", "value": f"{better - worse:+.1f}", "note": periods[0]["label"]})
            good, bad = side_word(answers, sides["positive"], "positive"), side_word(answers, sides["negative"], "negative")
            hi, lo = ((bad, worse), (good, better)) if worse > better else ((good, better), (bad, worse))
            return {"tiles": tiles[-3:], "net": True, "takeaway": (f"{'More said “' + hi[0] + '” than “' + lo[0] + '”' if abs(better - worse) >= 5 else 'Views are split'}: "
                        f"{hi[1]:.1f}% {hi[0]}, {lo[1]:.1f}% {lo[0]} {say_period(periods[0]['label'])}.")}
        elif plan.get("top") and len(rows) >= 3 and not yes_no and ranked(fig)[:1] == [rows[0][1]]:   # "which five retailers": all five
            takeaway = f"Top {min(plan['top'], len(rows))} {say_period(periods[0]['label'])}: " + ", ".join(
                f"{quote(answers[a])} ({fmt(share)})" for share, a in rows[:plan["top"]]) + "."
        elif len(rows) >= 2 and not yes_no:
            (top_share, top), (next_share, runner_up) = rows[0], rows[1]
            # "most common" and "leads" only for the first of all the answers, not of the few named (Better and Worse of three)
            first = ranked(fig)[:1] == [top]
            close = not ask_figures.significant(top_share, int(fig["bases"][0, 0, top]), next_share, int(fig["bases"][0, 0, runner_up]))
            lead = ("is the most common answer at" if single_choice(fig) else "leads clearly at" if top_share - next_share >= 10 else "leads at") \
                if first else "is at"
            when = say_period(periods[0]["label"])
            takeaway = (f"{quote(answers[top])} ({fmt(top_share)}) and {quote(answers[runner_up])} ({fmt(next_share)}) are close {when}; the gap could be chance."
                        if first and close else
                        f"The most common answer {when} is {quote(answers[top])} ({fmt(top_share)}), ahead of {quote(answers[runner_up])} ({fmt(next_share)})."
                        if first and single_choice(fig) else
                        f"{quote(answers[top])} leads {when} at {fmt(top_share)}, {'well ' if top_share - next_share >= 10 else ''}ahead of "
                        f"{quote(answers[runner_up])} ({fmt(next_share)})." if first else
                        f"{quote(answers[top])} is at {fmt(top_share)} {when}, {quote(answers[runner_up])} at {fmt(next_share)}.")
        elif pct(0, 0, main) is not None:
            share = pct(0, 0, main)
            verdict = ("" if not yes_no or answers[main].lower() != "yes" else
                       "Yes, most do: " if share >= 55 else "About half do: " if share >= 45 else "Most don't: ")
            low = say_share(share)[0].lower() + say_share(share)[1:]
            takeaway = (f"{verdict}{low} said {answers[main].lower()} to “{name}” {say_period(periods[0]['label'])}." if yes_no else
                        f"{quote(answers[main])}: {low} {say_period(periods[0]['label'])}.")
    if takeaway and len(columns) == 1 and str(columns[0][1]).startswith("Among "):   # "Among current GLP-1 users, …"
        first = takeaway.split()[0]
        takeaway = f"{columns[0][1]}, {first.lower() if first in LOWER_FIRST else first}{takeaway[len(first):]}"
    return {"tiles": tiles, "takeaway": takeaway, "series": series}


def follow_ups(plan: dict, fig: dict, doc: dict, named: list[int]) -> list[dict]:
    """Questions to continue the analysis, made from what this survey question can answer (a cut its data holds, its other
    waves, its first and latest wave): no model and nothing stored, each answerable by construction. Each carries its
    survey question's key for api/main.py ask: by words alone, shared names sent 20 of 521 to another question (15 Nov 2026)."""
    # a period in a name or wording ("Previous year's…", "…last year") would narrow every follow-up; "current" is the latest
    name = (doc.get("name") or doc["text"][:80]).strip().rstrip("?.")
    if names_a_period(name):   # "Previous year's Prime Day purchases": the wording instead, whose own time words are checked below
        name = doc["text"][:120].strip().rstrip("?.")
    lead = [fig["answers"][a] for a in named[:1] if not GENERIC.match(fig["answers"][a])]   # "Amazon …", never "Yes …"
    subject = f"{lead[0]} {name[:1].lower()}{name[1:]}" if lead else name
    # the wording too has a period ("…the Prime Day promotion last year"): every follow-up would ask about it. And a
    # demographic question is the sample's make-up: its "Age group over time" read "age group" as a cut (15 Nov 2026)
    if names_a_period(subject) or doc.get("area") == "demographics":
        return []
    questions = []   # (question, the chip's short label)
    if not plan["cuts"]:
        questions += [(f"{subject} by {words}", label) for dim, words, label in FOLLOW_CUTS["CN" if doc.get("family") == "CSI-CN" else "US"] if dim in doc["cuts"]]
    if len(fig["periods"]) == 1 and doc["waves"] >= 3:
        questions.append((f"{subject} over time", "Over time"))
    elif len(fig["periods"]) > 2 and len(fig["columns"]) == 1:
        questions.append((f"{subject} in the first and latest wave", "First vs latest"))   # the subject first, as written: no capital mid-sentence
    return [{"question": q, "label": label, "key": doc["key"]} for q, label in questions[:4]]


def period_of(when: list[dict]) -> str:
    """A plan's period in the verified library's words (api/ask_model.py SCHEMA p): dates named stay with the rules."""
    if when == [{"all": True}]:
        return "all"
    if when == [{"latest": 1}]:
        return "latest"
    if when == [{"latest": 2}]:
        return "previous"
    return "first_vs_latest" if when == [{"first": 1}, {"latest": 1}] else "named"


def save_verified(entry: dict, index: Index) -> dict:
    """An admin's verified question (Ask page, "Save as verified"): kept in logs/ask-verified.json (on /home, so a
    deploy keeps it), and in use at once. config/ask_verified.yml is the reviewed list in git."""
    keep = {k: entry[k] for k in ("question", "key", "code", "family", "focus", "kind", "cut", "period") if k in entry}
    if not str(keep.get("question", "")).strip() or not keep.get("code"):
        raise ValueError("a question and its survey question code are needed")
    if keep.get("key") in index.docs:   # its survey question's wording: found again if a publish renumbers the key
        keep["text"] = index.docs[keep["key"]]["text"]
    path = ask_model.LOGS / "ask-verified.json"
    with ANSWERS_LOCK:
        try:
            saved = json.loads(path.read_text())
        except FileNotFoundError:
            saved = []
        except ValueError as exc:   # saving over it kept only the new answer: every admin's verified answer lost (15 Nov 2026)
            raise ValueError(f"{path.name} cannot be read ({exc}): repair or move it, then save again") from exc
        saved = [v for v in saved if v["question"].lower() != keep["question"].lower()] + [keep]
        path.parent.mkdir(exist_ok=True)
        part = path.with_suffix(f".{os.getpid()}.part")   # written whole, then put in place: a kill mid-write left half a file
        part.write_text(json.dumps(saved, indent=1))
        os.replace(part, path)
        clear_answers()
    index.load_verified()
    return {"saved": keep, "verified": len(index.verified)}


def normalised(text: str) -> str:
    """A question as saved plans are matched: lower case, single spaces, no end punctuation."""
    return re.sub(r"[\s?.!]+$", "", " ".join(str(text).lower().split()))


def learn(reading: dict, index: Index) -> None:
    """Keeps the AI check's reading of a question (logs/ask-learned.json, on /home so a deploy keeps it, newest LEARNED_KEPT)
    and loads it at once: the same question (Index.verified_for, matched exactly in answer) is then answered from it with no AI call. The
    small model learns from the large one as it is used ("Cache & Distil", ACL 2024); the file is also training data."""
    keep = {k: reading[k] for k in ("question", "key", "code", "family", "focus", "kind", "cut", "period") if k in reading}
    keep["model"] = ask_model.model()   # reused only while this model is the AI (Index.load_verified)
    keep["text"] = index.docs.get(keep.get("key"), {}).get("text", "")   # found again by wording if a publish renumbers the key
    if not keep.get("question") or not keep.get("key"):
        return
    with LEARN_LOCK:
        learned = [v for v in read_json(LEARNED) or [] if v.get("question", "").lower() != keep["question"].lower()]
        LEARNED.parent.mkdir(exist_ok=True)
        part = LEARNED.with_suffix(f".{os.getpid()}.part")
        part.write_text(json.dumps((learned + [keep])[-LEARNED_KEPT:], indent=0))
        os.replace(part, LEARNED)
    index.load_verified()
    with ANSWERS_LOCK:   # a kept quick answer to it, or to a close question, is out of date: the same wording showed it
        clear_answers()


def read_with_model(plan: dict, reading: dict) -> dict:
    """The rules' plan with the model's reading: its kind, cut and grain, and its period unless the question named dates
    (the rules read those exactly: "October 2026", "last 8 weeks")."""
    when = plan["when"]   # the time the question names, read by the rules from its own words, always wins; with none,
    if not when:          # only a comparison the model reads is added, and the answer is the trend over every wave
        when = {"previous": [{"latest": 2}], "first_vs_latest": [{"first": 1}, {"latest": 1}]}.get(reading["period"], [])
    asks_group = re.search(r"\b(young|younger|old|older|age|ages|aged|generation|gender|sex|male|female|men|women|income|"
                           r"rich|poor|wealthy|region|regions|urban|rural|suburban|demographic)", plan["question"])
    cuts = plan["cuts"] or ({reading["cut"]: "all"} if reading["cut"] != "none" and asks_group else {})   # a group the words name
    kind = plan["kind"] if plan["kind"] != "share" else reading["kind"]   # "top", "how many", "trend" in the words win
    grain = plan["grain"] or (reading["grain"] if kind == "trend" and reading["grain"] != "auto" else None)   # a series only for a trend
    return {**plan, "kind": kind, "when": when, "cuts": cuts, "grain": grain, "compare": plan["compare"] or len(when) > 1}


def lacks_group(fig: dict, plan: dict) -> bool:
    """A demographic group the question asks about has no figures in fig: answer() tries the next close match, then says so."""
    if not plan["cuts"]:
        return False
    dimension, groups = next(iter(plan["cuts"].items()))
    groups = list(plan["merge"]) if plan.get("merge") else groups   # named groups are columns of their own ("High income")
    available = {value for col, (cut, value) in enumerate(fig["columns"])
                 if cut == dimension and not np.isnan(fig["pct"][:, col]).all()}
    return not available or (groups != "all" and bool(set(groups) - available))


def add_net(question: str, fig: dict, counts: dict, nets: list[tuple[str, list[int]]]) -> int | None:
    """The answer a dashboard tile's name in the question stands for, and its place in fig; None when none fits. The
    most specific name wins ("not started" is Not yet started, not Started). A tile counting several answers is added
    to fig as one more answer, its people summed, on a single-choice question only (its people add up). "What share
    started holiday shopping?" led with Still shopping alone; Started is Still shopping plus Finished shopping, as the
    Holiday dashboard shows it (21 Nov 2026)."""
    words = set(stems(question)) | ({"not"} if re.search(r"n't\b|\bnever\b", question.lower()) else set())
    for label, codes in sorted(nets, key=lambda net: -len(stems(net[0]))):
        here = set(answers_given(fig))
        parts = [i for i, (_, code, _) in enumerate(counts["answers"]) if code in codes and i in here]
        if not parts or not set(stems(label)) <= words:
            continue
        if len(parts) == 1:
            return parts[0]
        if not single_choice(fig):
            continue
        people = fig["people"][:, :, parts].sum(axis=2)
        bases = fig["bases"][:, :, parts].max(axis=2)   # one base a column: a single choice
        hidden = np.isnan(fig["pct"][:, :, parts]).all(axis=2)   # one wording a wave: an older version's labels are blank then
        pct = np.array([np.nan if off else round(100 * n / b, 1) for n, b, off in zip(people.ravel(), bases.ravel(), hidden.ravel())]).reshape(people.shape)
        fig["people"], fig["bases"], fig["pct"] = (np.concatenate([fig[k], new[:, :, None]], axis=2)
                                                   for k, new in (("people", people), ("bases", bases), ("pct", pct)))
        fig["answers"] = fig["answers"] + [f"{label} ({' + '.join(fig['answers'][i] for i in parts)})"]
        return len(fig["answers"]) - 1
    return None


NONE_ANSWER = re.compile(r"^(none of (these|the above)|none|have not|haven't|did not|didn't|do not|don't)\b", re.I)
SIDES = [("better", "worse"), ("more", "less"), ("increase", "decrease"), ("positive", "negative"), ("likely", "unlikely"),
         ("agree", "disagree"), ("satisfied", "dissatisfied"), ("good", "bad")]


def best_of_pairs(doc: dict) -> bool:
    """A "which matters more to you" exercise stored as statement pairs ("…: This one"): its shares are 50.0% by design and
    say nothing a question asked of it wants (HOLIDAY_SHOPPING AT3, 22 Nov 2026)."""
    labels = doc.get("labels", [])
    return bool(labels) and sum(label.endswith(": This one") for label in labels) * 2 >= len(labels)


def answers_given(fig: dict) -> list[int]:
    """The answers with a figure in these periods: a question file joined across reused codes holds every code's labels
    (CS2's has 1,996, Q22 and Q31 of other years among them), and a total over labels never offered is blank: GLP-1's
    "Using a GLP-1 drug" summed code 1 of 41 other questions and drew an empty chart on staging (22 Nov 2026)."""
    return [a for a in range(len(fig["answers"])) if not np.isnan(fig["pct"][:, :, a]).all()]


def append_answer(fig: dict, label: str, people: np.ndarray, bases: np.ndarray, hidden: np.ndarray) -> int:
    """One more answer in fig from its people and bases (a total of others), rounded as compute rounds; its place."""
    pct = np.array([np.nan if off or not b else round(100 * n / b, 1) for n, b, off in zip(people.ravel(), bases.ravel(), hidden.ravel())]).reshape(people.shape)
    fig["people"], fig["bases"], fig["pct"] = (np.concatenate([fig[k], new[:, :, None]], axis=2)
                                               for k, new in (("people", people), ("bases", bases), ("pct", pct)))
    fig["answers"] = fig["answers"] + [label]
    return len(fig["answers"]) - 1


def any_answer(question: str, fig: dict, named: bool = True) -> int | None:
    """"Bought anything online", "used any AI tool": everyone but those who chose the list's "None of these" ("Have not
    used AI…"), as one more answer. A select-all list never adds up to it: 80.0% bought something online on 16 Nov 2026,
    which no single answer says (the 20-question benchmark, 22 Nov 2026)."""
    asked = question.lower()
    # "How many people use generative AI?" with no tool named is anyone who used one (D28 led with ChatGPT, 22 Nov 2026)
    # and "how does recent AI-tool use compare" (ChatGPT's key, 22 Nov 2026); a ranking ("which tools most") stays a list
    uses = not named and re.search(r"\b(use|uses|used|using|usage)\b", asked) and not re.search(r"\b(which|top|most|rank|ranking)\b", asked) \
        and re.search(r"^(how many|what share|what percentage|what percent|share of)\b|\b(compare|compared|change|changed|trend)\b", asked)
    if not (re.search(r"\b(any|anything|at least one|something)\b", asked) or uses) or single_choice(fig):
        return None
    none = next((i for i in answers_given(fig) if NONE_ANSWER.match(fig["answers"][i])), None)
    if none is None:
        return None
    hidden = np.isnan(fig["pct"][:, :, none])
    return append_answer(fig, f"Any (everyone but “{fig['answers'][none]}”)", fig["bases"][:, :, none] - fig["people"][:, :, none],
                         fig["bases"][:, :, none], hidden)


def side_answers(question: str, fig: dict) -> list[int]:
    """The sides of a scale the question names, each as one total: "better or worse" gives Better (Much + Somewhat) and
    Worse; "eating less" gives Less (A lot + A little). A single choice only, so its people add up."""
    if not single_choice(fig):
        return []
    words = set(re.findall(r"[a-z]+", question.lower()))
    if re.match(r"\s*(how many|what share|what percentage)\b", question.lower()) and words & {"use", "uses", "using"} \
            and not words & {w for pair in SIDES for w in pair}:
        words.add("likely")   # "How many people use BNPL…?" on a how-likely scale: the likely ones (it led with Not likely)
    out = []
    for pair in SIDES:
        for side in pair:
            other = pair[1] if side == pair[0] else pair[0]
            parts = [i for i in answers_given(fig) if re.search(rf"\b{side}\b", fig["answers"][i].lower())
                     and not re.search(rf"\b{other}\b", fig["answers"][i].lower())
                     and not (side == pair[0] and re.search(r"\bnot\b|n't\b", fig["answers"][i].lower()))]   # "Not likely" is not likely
            if side in words and len(parts) >= 2:
                hidden = np.isnan(fig["pct"][:, :, parts]).all(axis=2)
                out.append(append_answer(fig, f"{side.capitalize()} ({' + '.join(fig['answers'][i] for i in parts)})",
                                         fig["people"][:, :, parts].sum(axis=2), fig["bases"][:, :, parts].max(axis=2), hidden))
        if out:
            return out
    return out


# how an analyst asks, not what about: "holiday shopping retailers list" lost the unsure reader's right pick for lacking
# "list" (211 of 3,000 wrong picks in the 52,707-question Colab replay, 22 Nov 2026). The not-asked refusal (unasked)
# still counts them: skipped there, 1,598 refused questions were answered, 601 right but 997 from another question
ANALYST_WORDS = frozenset("""doing going faring performing performance perform growing declining shrinking trend trends
trending evolving evolved evolution changing changes vary varies varied often frequently commonly common main key seeing
used use usage ranked ranking level levels status behavior behaviour segment segments overall popular popularity rate rates
list lists individuals stats statistics breakdown insights median average mean typical""".split())   # the last four: an amount asked (ASKS_AMOUNT)


# how a verdict is asked ("How is Amazon doing lately?"): never a subject a survey question must name (22 Nov 2026)
HOW_IT_IS = frozenset("doing going faring performing performance lately nowadays recently currently affect affects affecting "
                      "gaining losing".split())   # "how are gas prices affecting spending", "gaining or losing shoppers"


def amount_bands(doc: dict) -> bool:
    """Whether a survey question's answers are amount bands ($50-$99, ...), which ask_figures.middle reads."""
    return sum(bool(ask_figures.band(label)) for label in doc.get("labels", [])) >= 3


def lacking(plan: dict, key: str, index: Index, skip: frozenset = ANALYST_WORDS) -> tuple[list[str], int, bool]:
    """The question's subject words that a survey question never uses (its wording, name, aliases, topic or answers, or
    a synonym of the word), how many subject words there are, and whether one of them no survey uses at all."""
    lacking, unknown, words = [], False, 0
    for word in dict.fromkeys(w for w in re.findall(r"[a-z0-9]+", plan["about"].replace("'", ""))
                              if w not in FRAME_WORDS and w not in skip and stems(w)):   # as the index splits ("glp-1")
        # a misspelt word counts as the word it is close to, a synonym list's word as its list ("glp1" is GLP-1)
        stem = index.known(word) or next((s for s in stems(word) if s in index.synonyms), None)
        words += 1
        if stem is None:
            unknown = True
            lacking.append(word)
        elif not any(key in index.postings.get(s, ()) for s in index.synonyms.get(stem, set()) | {stem}):
            lacking.append(word)
    return lacking, words, unknown


def unasked(plan: dict, key: str, index: Index) -> list[str]:
    """The subject words the chosen survey question lacks, when they show it asks about something else: all of two or
    more, three or more, or two with one no survey uses at all. "Fed rate cuts" and "saving more money" were answered
    from the gas-prices question; right answers in the golden, fresh and researched sets miss at most two such words, never
    every one and none unknown (21 Nov 2026), so an empty list means the pick stands."""
    missing, words, unknown = lacking(plan, key, index, HOW_IT_IS)
    # ponytail: counts words, not meaning; the reranker in the Colab plan can replace it once it beats the golden set
    # a whole subject of one word no survey uses ("immigration", after typos are corrected by Index.known) answered from
    # the state-of-residence question (22 Nov 2026)
    return missing if len(missing) >= 3 or (unknown and len(missing) >= 2) or (len(missing) == words and (words >= 2 or unknown)) else []


REPORT = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "weekly_report.yml").read_text())
OVERVIEW = re.compile(r"\b(summar(?:y|ise|ize)|overview|snapshot|big picture|key (?:findings|takeaways|figures)|highlights|"
                      r"state of the (?:us |american )?consumers?|consumer (?:mood|pulse)|"
                      r"how (?:do|are) (?:us |american )?(?:consumers|people|shoppers|americans) (?:feel(?:ing)?|doing)|"
                      r"(?:this|latest) week'?s? (?:survey|results|findings|picture))\b")


DASHBOARDS = {code: board for code, board in (yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "dashboards.yml").read_text()) or {}).items()
              if isinstance(board, dict) and board.get("ask")}
# "how is it doing?": the words of a question that ask for a verdict on a topic, not for one measure of it
VERDICT_WORDS = {"how", "good", "well", "bad", "badly", "perform", "performs", "performing", "performance", "doing", "going",
                 "faring", "trend", "trends", "trending", "growing", "declining", "shrinking", "rising", "falling", "popular",
                 "popularity", "state", "overview", "summary", "summarize", "summarise", "outlook", "overall", "really", "is",
                 "are", "the", "of", "use", "usage", "adoption", "lately", "now", "currently", "today", "market", "category",
                 "sector", "consumer", "consumers", "people", "americans", "shoppers", "us", "a", "an", "and", "what", "about", "tell", "me",
                 "happening", "with", "s", "update", "updates", "news"}   # "What's happening with geopolitics?" (30 Nov 2026)


ASKS_VERDICT = {"good", "well", "bad", "badly", "perform", "performs", "performing", "performance", "doing", "going", "faring",
                "trend", "trends", "trending", "growing", "declining", "shrinking", "rising", "falling", "popular", "popularity",
                "state", "overview", "summary", "summarize", "summarise", "outlook", "overall", "happening", "update", "updates", "news"}


EXPLAIN_WORDS = {"tracker", "dashboard", "explain", "describe", "show"}   # "tell me about the tariffs tracker"


def topic_of(text: str, known=None) -> tuple[str, str] | None:
    """The dashboard topic a question is only about (config/dashboards.yml ask words) and the words naming it, when the
    rest of the question asks how it is doing: "How good is GLP1 performing?", "How are tariffs affecting people?" is
    not (its own subject: "affecting"). None otherwise. The longest naming words win ("holiday outlook" over "holiday").
    Also an explainer, answered with the same summary: "tell me about the tariffs tracker", "social commerce tracker", or
    the name alone when it is two words or more ("holiday outlook", "gas prices") or a word no survey uses (known:
    Index.known; "geopolitics"). "tariffs" alone stays a search: the surveys ask about it in many ways."""
    for code, words in sorted(((c, w) for c, b in DASHBOARDS.items() for w in b["ask"]), key=lambda cw: -len(cw[1])):
        if re.search(rf"(?<![a-z0-9]){re.escape(words)}(?![a-z0-9])", text):
            rest = text
            for name in sorted(DASHBOARDS[code]["ask"], key=len, reverse=True):   # "tariffs and inflation": one topic
                rest = re.sub(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", " ", rest)
            said = set(re.findall(r"[a-z0-9]+", rest))
            if said - VERDICT_WORDS - EXPLAIN_WORDS:
                continue
            if said & (ASKS_VERDICT | EXPLAIN_WORDS) or {"tell", "about"} <= said or "what" in said or \
                    (not said and (" " in words or (known is not None and known(words) is None))):
                return code, words
    return None


def topic_verdict(code: str, plan: dict, index: Index, visible: set[int]) -> dict | None:
    """A verdict on a tracked topic in plain words, then its evidence: "How good is GLP-1 performing?" → "GLP-1 use is
    rising: 15.8% of US adults are using a GLP-1 drug (16 Nov 2026), up 4.6 points since Jul 2025 (significant)", the
    dashboard's other figures as lines, its headline figure's trend as the chart, each line linked to its survey
    question. From the topic dashboard's published payloads (api/v1/dashboards/<code>/<wave>.json.gz, built by the
    ETL), so no figure is computed here and none is invented. The verdict word is the headline figure's change since
    the dashboard's first wave, rising or falling only when significant (ask_figures.significant). 21 Nov 2026."""
    board, folder = DASHBOARDS[code], index.root.parent / "dashboards" / code
    payloads = {}
    for path in folder.glob("*.json.gz"):
        if path.name[:-8].isdigit() and int(path.name[:-8]) in visible:
            payloads[int(path.name[:-8])] = json.loads(gzip.decompress(path.read_bytes()))
    if not payloads:
        return None
    latest = max(payloads.values(), key=lambda d: d["wave"]["week_of"] or "")

    def figure(payload: dict, tile: dict) -> dict:   # a wave may hold an empty tile
        if "item" in tile:   # a dashboard of lists only (mass_warehouse): its first list's #1 answer, followed across waves
            return next((i for i in (payload.get("lists") or {}).get(tile["list"], []) if i.get("label") == tile["item"]), {})
        return (payload.get("tiles") or {}).get(tile["code"]) or {}
    specs = board.get("tiles") or [{"code": s["code"], "list": s["code"], "item": top["label"], "qcode": s["qcode"],
                                    "label": f"{s['tile']}: {top['label']}", "say": f"{s['of']} chose {top['label']}"}
                                   for s in board.get("lists", [])[:1] if s.get("tile")
                                   for top in (latest.get("lists") or {}).get(s["code"], [])[:1]]
    tiles = [(t, figure(latest, t)) for t in specs if figure(latest, t).get("pct") is not None]
    if not tiles:
        return None
    head_tile, head = tiles[0]
    series = sorted(((d["wave"]["week_of"], figure(d, head_tile)) for d in payloads.values()
                     if figure(d, head_tile).get("pct") is not None), key=lambda x: x[0])
    (first_day, first), (last_day, last) = series[0], series[-1]
    change = round(last["pct"] - first["pct"], 1)
    sure = len(series) > 1 and ask_figures.significant(last["pct"], last["base"], first["pct"], first["base"])
    when, since = ask_figures.label_date(last_day), ask_figures.label_date(first_day)
    # the figure first, then the change in plain words: "holding steady" said nothing an analyst could quote (22 Nov 2026)
    moved = ("" if len(series) < 2 else f" That is about the same as on {since} ({first['pct']:.1f}%)." if not sure else
             f" That is {'up' if change > 0 else 'down'} {abs(change):.1f} points from {first['pct']:.1f}% on {since}, a significant change.")
    also = "; ".join(f"{fig['pct']:.1f}% {tile['say']}" for tile, fig in tiles[1:3])
    headline = (f"{head['pct']:.1f}% {head_tile['say']} ({head['n']:,} of {head['base']:,}, {when}).{moved}"
                + (f" Also, {also}." if also else ""))
    docs = {d["qcode"].upper(): (k, d) for k, d in sorted(index.docs.items(), key=lambda kd: kd[1]["last"])
            if d["family"] == "CSI-US" and not visible.isdisjoint(d["surveys"])}
    link = lambda qcode: f"/w/{latest['wave']['survey_id']}/questions/{qcode}"   # noqa: E731
    prior_day = ask_figures.label_date(latest["prior"]["week_of"]) if latest.get("prior") else None
    lines = []
    for tile, fig in tiles:
        vs = f" ({fig['vs_prior']:+.1f} points since {prior_day})" if fig.get("vs_prior") is not None and prior_day else ""
        lines.append({"name": tile["label"], "text": f"{fig['pct']:.1f}% {tile['say']}{vs}", "qcode": tile["qcode"], "link": link(tile["qcode"])})
    for spec in board.get("lists", []):
        items = [i for i in latest.get("lists", {}).get(spec["code"], []) if i.get("pct") is not None][:3]
        if items:
            lines.append({"name": spec["head"], "text": "; ".join(f"“{i['label']}” {i['pct']:.1f}%" for i in items) + f" ({spec['say']})",
                          "qcode": spec["qcode"], "link": link(spec["qcode"])})
    sources = [{"id": f"S{n + 1}", "key": docs[q][0], "qcode": q, "question": docs[q][1]["text"], "name": docs[q][1].get("name", ""),
                "family": "CSI-US", "survey_id": latest["wave"]["survey_id"], "wave_date": last_day, "waves": len(series), "link": link(q)}
               for n, q in enumerate(dict.fromkeys(line["qcode"].upper() for line in lines)) if q in docs]
    if not sources:
        return None
    sources[0]["link"] = f"/trackers/{code}"   # the topic's own dashboard, where every figure above is shown
    labels = [ask_figures.label_date(day) for day, _ in series]
    small = [line["name"] for (tile, fig), line in zip(tiles, lines) if fig["base"] < SMALL_BASE]
    return {"answer": "\n".join([headline] + [f"{line['name']}: {line['text']}" for line in lines]), "headline": headline, "takeaway": "",
            "points": [], "overview": lines, "mode": "figures", "understood": "topic", "check": False, "plan": plan,
            "tiles": [{"label": f"{head_tile['label']}, {when}", "value": f"{head['pct']:.1f}%", "note": f"{head['n']:,} of {head['base']:,} respondents"},
                      {"label": f"Change since {since}", "value": f"{change:+.1f} pts", "note": "significant" if sure else "not significant"},
                      *([{"label": f"Since {prior_day}", "value": f"{head['vs_prior']:+.1f} pts", "note": "the wave before"}]
                        if head.get("vs_prior") is not None and prior_day else [])],
            "chart": {"type": "line", "categories": labels, "series": [{"name": head_tile["label"], "data": [fig["pct"] for _, fig in series]}], "unit": "%"},
            "table": {"head": ["Week", head_tile["label"]], "rows": [[label, fig["pct"]] for label, (_, fig) in zip(labels, series)],
                      "bases": [fig["base"] for _, fig in series], "cell_bases": [[fig["base"]] for _, fig in series]},
            "scope": {"country": "US", "period": f"{since} – {when}", "waves": len(series), "base": head["base"]},
            "source_line": f"From the {board['title']} dashboard: {len(series)} waves, {since} – {when}.",
            "notes": [f"Changes are tested at 95% against the first wave, {since}."] +
                     ([f"Note: small base, under {SMALL_BASE} respondents, for {', '.join(small)}: read with caution."] if small else []),
            "sources": sources, "suggestions": [], "weighting": "unweighted",
            "next": [{"question": f"{docs[head_tile['qcode'].upper()][1].get('name') or head_tile['label']} by {words}", "key": docs[head_tile["qcode"].upper()][0]}
                     for _, words, _ in FOLLOW_CUTS["US"] if head_tile["qcode"].upper() in docs]}


def overview(question: str, plan: dict, index: Index, visible: set[int], quick: bool) -> dict | None:
    """"Summarize this week", "How do consumers feel?": one line from each question the weekly report reads
    (config/weekly_report.yml ask_overview), each answered by answer() from its own survey question with the
    question's period and group, the sentiment ones as net better (% better − % worse, as the report says it). What
    ChatGPT does with several sources, from the survey's own figures (21 Nov 2026). None when no line can be answered."""
    rest = OVERVIEW.sub(" ", plan["question"])
    rest = " ".join(w for w in re.findall(r"[a-z0-9$'-]+", rest) if w not in {
        "how", "do", "does", "are", "is", "what", "feel", "feeling", "doing", "the", "of", "us", "american", "consumer", "consumers",
        "people", "shoppers", "americans", "me", "give", "show", "please", "can", "you", "survey", "results", "findings", "an", "a"})
    if ask_reader.read(rest)["about"]:   # "Summarize tariff concerns": a subject of its own, answered as any question
        return None
    lines, parts, tiles, first = [], [], [], None
    for item in REPORT.get("ask_overview", []):
        docs = [(k, d) for k, d in index.docs.items() if d["family"] == REPORT["family"] and d["qcode"] == item["question"]
                and not visible.isdisjoint(d["surveys"])]
        if not docs:
            continue
        key = max(docs, key=lambda kd: kd[1]["last"])[0]
        found = answer(rest or "latest", index, visible, quick, key)
        if found["mode"] != "figures" or not found.get("table"):
            continue
        rows, said = found["table"]["rows"], found.get("takeaway") or found.get("headline", "")
        if item.get("net") and len(found["table"]["head"]) == 2:
            share = lambda words: sum(r[1] or 0 for r in rows if any(w in r[0].lower() for w in words))   # noqa: E731
            better, worse = share(REPORT["net_words"]["positive"]), share(REPORT["net_words"]["negative"])
            said = f"net better {better - worse:+.1f} ({better:.1f}% better, {worse:.1f}% worse)"
            tiles.append({"label": item["name"], "value": f"{better - worse:+.1f}", "note": f"net better, {found['scope']['period']}"})
        first = first or found
        parts.append({"name": item["name"], "text": said, "qcode": found["sources"][0]["qcode"], "link": found["sources"][0]["link"]})
        lines.append(f"{item['name']}: {said}")
        found["sources"][0]["id"] = f"S{len(parts)}"
        parts[-1]["source"] = found["sources"][0]
    if not parts:
        return None
    scope = first.get("scope")
    when = scope["period"] if scope else ""
    base = f" ({scope['base']:,} respondents)" if scope and scope.get("base") else ""
    lead = (", ".join(f"{t['label'].lower()} net better {t['value']}" for t in tiles) + "." if tiles else lines[0])
    groups = [v for values in plan["cuts"].values() if values != "all" for v in values]
    base = (f" among {' and '.join(groups)}" if groups else "") + base
    return {**first, "answer": "\n".join([f"The weekly US survey, {when}{base}:"] + lines), "chart": None, "table": None,
            "headline": f"The weekly US survey, {when}{base}: {lead}", "takeaway": "", "points": [], "notes": [],
            "overview": [{k: p[k] for k in ("name", "text", "qcode", "link")} for p in parts], "tiles": tiles[:3],
            "sources": [p["source"] for p in parts], "understood": "named", "check": False,
            "next": [{"question": f"{p['name']} over time", "key": p["source"]["key"]} for p in parts[:3]]}


@functools.lru_cache(maxsize=2048)
def weights_of(path: Path) -> np.ndarray | None:
    """One wave's Census weight per respondent, in people.json's seat order: the ETL's (shared/data/payloads.py
    people, from 21 Nov 2026), or for a publication before them raked here from the same file's gender, age and
    region, as etl/weighting.py does. None when the wave has no people file."""
    try:
        people = json.loads(gzip.decompress(path.read_bytes()))
    except OSError:
        return None
    if "weights" in people:
        return np.array(people["weights"], float)
    size = max((int(h, 16).bit_length() for h in [*(h for values in people["cuts"].values() for h in values.values()),
                                                   *(h for q in people["questions"].values() for h in q["bits"].values())]), default=0)
    config = weighting.targets()
    seats: dict[int, dict] = {i: {} for i in range(size)}
    for margin in config["margins"]:
        for value, hexed in people["cuts"].get(margin, {}).items():
            for i in np.flatnonzero(bit_mask(hexed, size)):
                seats[int(i)][margin] = value
    raked = weighting.rake(seats, config["margins"], (config["trim_low"], config["trim_high"]))
    return np.array([raked[i] for i in range(size)], float)


def weighted_counts(people: dict, weights: np.ndarray, qcode: str, answers: list[str], groups: list[np.ndarray | None]):
    """Weighted people and bases (answers × groups) of one wave's question, a group a respondent mask (None: everyone);
    an answer the wave does not have stays NaN. A single choice's base is those who answered its row, a select-all's
    those who answered the question (bit 0,0), as srv_result counts them."""
    size, question = len(weights), question_in(people, qcode)
    n, b = np.full((len(answers), len(groups)), np.nan), np.full((len(answers), len(groups)), np.nan)
    if not question:
        return n, b
    rows, items = {}, {}
    for item_id, option_id, item_label, _, option_label in question["rows"]:
        chosen = bit_mask(question["bits"].get(f"{item_id},{option_id}"), size)
        name = f"{item_label}: {option_label}" if item_label and option_label and item_label != option_label else option_label or item_label
        rows[name] = (item_id, option_id, chosen)
        rows.setdefault(option_label or item_label, (item_id, option_id, chosen))   # the cross-tab files' label
        if option_id:
            items[item_id] = items.get(item_id, np.zeros(size, bool)) | chosen
    answered = bit_mask(question["bits"].get("0,0"), size) if "0,0" in question["bits"] else None
    for a, name in enumerate(answers):
        if name not in rows:
            continue
        item_id, option_id, chosen = rows[name]
        base = items[item_id] if option_id else answered
        if base is None:
            continue
        for g, group in enumerate(groups):
            inside = np.ones(size, bool) if group is None else group
            n[a, g], b[a, g] = weights[chosen & inside].sum(), weights[base & inside].sum()
    return n, b


def weigh(fig: dict, counts: dict, index: Index):
    """fig's shares Census-weighted (gender, age, region) for any group, from each wave's respondents and weights
    (people.json): a pooled period sums its waves' weighted people and bases. A period where a shown figure has no
    weighted twin (a wave with no people file) is all NaN, and answer() leaves it out: never half and half. 21 Nov 2026."""
    folder, out = index.root.parent / "waves", np.full(fig["pct"].shape, np.nan)
    for p, period in enumerate(fig["periods"]):
        people_n = np.zeros(out.shape[1:][::-1])
        people_b = np.zeros(out.shape[1:][::-1])
        for sid in period["waves"]:
            path = folder / str(sid) / "people.json.gz"
            weights = weights_of(path)
            if weights is None or sid not in counts["sources"]:
                people_b[:] = np.nan
                break
            people = json.loads(gzip.decompress(path.read_bytes()))
            groups = [None if dim == "total" else bit_mask(people["cuts"].get(dim, {}).get(value), len(weights)) for dim, value in fig["columns"]]
            n, b = weighted_counts(people, weights, counts["sources"][sid][0], fig["answers"], groups)
            people_n, people_b = people_n + np.nan_to_num(n), people_b + np.nan_to_num(b)
        with np.errstate(divide="ignore", invalid="ignore"):
            out[p] = np.where(people_b.T > 0, np.round(100 * people_n.T / people_b.T, 1), np.nan)
    for a, label in enumerate(fig["answers"]):   # a total no respondent chose by name: its parts' weighted shares (add_net,
        parts = re.search(r"\((.+ \+ .+)\)$", label)   # any_answer); "Started (Still + Finished)" left XM3 unweighted (22 Nov 2026)
        none = re.fullmatch(r"Any \(everyone but “(.+)”\)", label)
        if parts and all(x in fig["answers"] for x in parts[1].split(" + ")):
            out[:, :, a] = out[:, :, [fig["answers"].index(x) for x in parts[1].split(" + ")]].sum(axis=2)
        elif none and none[1] in fig["answers"]:
            out[:, :, a] = 100 - out[:, :, fig["answers"].index(none[1])]
    out[(~np.isnan(fig["pct"]) & np.isnan(out)).any(axis=(1, 2))] = np.nan
    out[np.isnan(fig["pct"])] = np.nan
    return out


# "among GLP-1 users, what share eat less?": a group defined by another question's answer. Three of the 20-question
# benchmark's misses (22 Nov 2026); ChatGPT answered them by filtering the raw rows, which each wave's people.json holds
AMONG = re.compile(r"\bamong\s+(?:(?:those|people|respondents|consumers|shoppers|adults|americans)\s+)?(?:who\s+|that\s+)?([^,?]+?)\s*,\s*", re.I)


def among_condition(question: str, index: Index, visible: set[int]) -> dict | None:
    """The group "among …" names, when it is another question's answer: its survey question (key), the answers that
    make it (labels) and the question without the clause (main). None for a demographic group ("among high-income
    respondents" is a cut, read by the rules) or a group no survey question names."""
    m = AMONG.search(question)
    if not m:
        return None
    said = m[1].strip()
    reading = ask_reader.read(said)
    if reading["cuts"] and not reading["about"].strip():
        return None
    period = " ".join(re.findall(r"\b(?:in|on|over|from)\s+the\s+[^,]*?\bsurveys?\b", question, re.I))
    found = answer(f"{said} {period}".strip(), index, visible, True)
    if found.get("mode") != "figures" or not found.get("sources"):
        return None
    key = found["sources"][0]["key"]
    labels = [part for name in (found.get("verify") or {}).get("focus", [])   # a plan's answer has no verify (29 Nov 2026)
              for part in (re.search(r"\((.+)\)$", name)[1].split(" + ") if re.search(r"\((.+ \+ .+)\)$", name) else [name])]
    if not labels:   # "GLP-1 users" on a yes/no question: those who said Yes; "recent AI users" on a list of AI tools
        latest = ask_figures.compute(index.counts(key), {"kind": "share", "when": [{"latest": 1}], "grain": None, "cuts": {}}, visible)
        given = [latest["answers"][a] for a in answers_given(latest)]
        # (D28): anyone who chose one, not "None of these" (it read them as a "Yes" no wave offers: ChatGPT's key, 22 Nov 2026)
        # only for a group of users or buyers: "those expecting to spend more" found a back-to-school list (22 Nov 2026)
        users = re.search(r"\b(users?|use|used|using|buyers?|shoppers?|owners?|customers?)\b", said, re.I)
        labels = [a for a in given if a.lower() == "yes"] or ([a for a in given if not NONE_ANSWER.match(a)] if users and not single_choice(latest) else [])
    if not labels:
        return None
    shown = re.sub(r"^among\s+|\s*,\s*$", "", m[0].strip(), flags=re.I)   # "people who expect the economy to get worse"
    return {"text": shown, "key": key, "labels": labels, "main": (question[:m.start()] + question[m.end():]).strip()}


def people_figures(fig: dict, counts: dict, index: Index, columns: list, groups) -> dict:
    """fig counted again from each wave's respondents (people.json, unweighted as published), one column per group:
    groups(people, size, sid) gives each wave's respondent masks, None for a wave that cannot say. A wave without both
    the question and its people file adds nothing."""
    folder = index.root.parent / "waves"
    n = np.zeros((len(fig["periods"]), len(columns), len(fig["answers"])))
    b = np.zeros_like(n)
    for p, period in enumerate(fig["periods"]):
        for sid in period["waves"]:
            path = folder / str(sid) / "people.json.gz"
            weights = weights_of(path)
            if weights is None or sid not in counts["sources"]:
                continue
            people = json.loads(gzip.decompress(path.read_bytes()))
            masks = groups(people, len(weights), sid)
            if masks is None:
                continue
            wn, wb = weighted_counts(people, np.ones(len(weights)), counts["sources"][sid][0], fig["answers"], masks)
            n[p] += np.nan_to_num(wn).T
            b[p] += np.nan_to_num(wb).T
    pct = np.where(b > 0, np.round(100 * n / np.where(b > 0, b, 1), 1), np.nan)
    return {**fig, "columns": columns, "people": n, "bases": b, "pct": pct}


def among_figures(fig: dict, counts: dict, condition: dict, index: Index) -> dict:
    """fig counted again among the condition's respondents only (people_figures): one column, "Among …"."""
    asked = index.counts(condition["key"])["sources"]

    def group(people: dict, size: int, sid: int):
        if sid not in asked:
            return None
        question = question_in(people, asked[sid][0]) or {"rows": [], "bits": {}}
        inside = np.zeros(size, bool)
        for item_id, option_id, item_label, _, option_label in question["rows"]:
            names = {option_label or item_label, f"{item_label}: {option_label}"}   # a select-all's answer is its item ("ChatGPT")
            if names & set(condition["labels"]):
                inside |= bit_mask(question["bits"].get(f"{item_id},{option_id}"), size)
        return [inside]
    return people_figures(fig, counts, index, [["total", f"Among {condition['text']}"]], group)


def merged_figures(fig: dict, counts: dict, plan: dict, index: Index) -> dict:
    """Named groups of a cut ("high income") from each wave's respondents, when a suppressed small band leaves the published
    sum blank: "Do high-income shoppers buy groceries online more?" fell to another study for its 2021 wave's finer bands."""
    dim = next(iter(plan["cuts"]))

    def groups(people: dict, size: int, sid: int):
        masks = []
        for values in plan["merge"].values():
            inside = np.zeros(size, bool)
            for value, hexed in people["cuts"].get(dim, {}).items():
                floor = ask_figures.income_floor(value)
                if (isinstance(values, tuple) and floor is not None and values[0] <= floor < values[1]) or (not isinstance(values, tuple) and value in values):
                    inside |= bit_mask(hexed, size)
            masks.append(inside)
        return masks
    return people_figures(fig, counts, index, [[dim, label] for label in plan["merge"]], groups)


PEOPLE = {"Male": "men", "Female": "women", "GenZ": "Gen Z", "Millennial": "Millennials", "GenX": "Gen X", "Boomer": "Boomers"}


def tested(fig: dict, answer: int) -> str | None:
    """The answer to "is the difference significant?": the two groups (the two largest of one period) or the two periods
    of one answer, their figures and people, and the portal's two-sided pooled z-test at 95% (etl/serving.py p_value)."""
    if len(fig["periods"]) == 1 and len(fig["columns"]) >= 2:
        sides = sorted(range(len(fig["columns"])), key=lambda c: -fig["bases"][0, c, answer])[:2]
        named = [(fig["columns"][c][1], fig["pct"][0, c, answer], fig["people"][0, c, answer], fig["bases"][0, c, answer]) for c in sides]
    elif len(fig["periods"]) == 2 and len(fig["columns"]) == 1:
        named = [(fig["periods"][k]["label"], fig["pct"][k, 0, answer], fig["people"][k, 0, answer], fig["bases"][k, 0, answer]) for k in (0, 1)]
    else:
        return None
    (g1, p1, x1, n1), (g2, p2, x2, n2) = named
    if np.isnan(p1) or np.isnan(p2):
        return None
    if "tested" in fig:   # weighted: tested on the unweighted shares (etl/weighting.py); weighted people gave p = 1.000
        k1, k2 = ((0, sides[0]), (0, sides[1])) if len(fig["periods"]) == 1 else ((0, 0), (1, 0))
        x1, x2 = (fig["tested"][k, c, answer] * fig["bases"][k, c, answer] / 100 for k, c in (k1, k2))
    p = p_value(float(x1), int(n1), float(x2), int(n2))
    g1, g2 = (PEOPLE.get(g, g) for g in (g1, g2))
    said = (f"{p1:.1f}% of {g1} ({int(x1)} of {int(n1)}) and {p2:.1f}% of {g2} ({int(x2)} of {int(n2)}) said {quote(fig['answers'][answer])}.")
    if p >= 0.05:   # the conclusion first, then the figures, the test last (UK Analysis Function; Pew)
        return (f"No clear difference between {g1} and {g2}: {said} A {abs(p1 - p2):.1f}-point gap could be chance in groups this size "
                f"(p = {p:.3f}, not significant at 95%).")
    (hi, lo) = (g1, g2) if p1 > p2 else (g2, g1)
    return f"Yes, {hi} differ from {lo}: {said} The {abs(p1 - p2):.1f}-point gap is significant at 95% (p = {p:.3f})."


def said_as(dim1: str, value1: str, dim2: str, value2: str) -> str:
    """Two groups as people say them: "Gen Z women", "women in the South", "men aged 18-29"."""
    names = {dim1: PEOPLE.get(value1, value1), dim2: PEOPLE.get(value2, value2)}
    if "gender" in names and names.get("generation", "").endswith("s"):   # "Boomer women", not "Boomers women"
        names["generation"] = names["generation"][:-1]
    who = " ".join(names[d] for d in ("generation", "income_band", "urbanicity", "gender") if d in names) or ""
    for dim, words in (("census_region", "in the {}"), ("age_band", "aged {}")):
        if dim in names:
            who = f"{who or 'people'} {words.format(names[dim])}"
    return who or f"{names[dim1]} {names[dim2]}"


POOL_WEEKS = 4   # two groups at once ("Gen Z women") are few in one wave of ~400: the Cross-tab screen's 4-week pool


def two_groups(question: str, plan: dict, index: Index, visible: set[int], quick: bool, key: str | None = None,
               weighted: bool = False) -> dict | None:
    """A question naming two kinds of group at once ("Gen Z women", "Amazon by generation and gender"): the survey
    question found as for any question, then its figures by both cuts from each wave's published cut file (the
    Cross-tab screen's, shared/data/payloads.py crosstab_from), the latest POOL_WEEKS waves pooled. None when the
    question without its groups is not about anything. 21 Nov 2026."""
    text = " " + plan["question"] + " "
    for pattern, *_ in ask_reader.CUT_DIMS + ask_reader.CUT_VALUES:
        text = re.sub(rf"(?:\b(?:among|for|by)\s+)?(?:{pattern})", " ", text)
    text = re.sub(r"\s(?:and|vs\.?|versus|or)\s+(?=(?:and|vs\.?|versus|or|among|in|over)\b|\W*$)", " ", text)
    if not ask_reader.read(text)["about"]:
        return None
    inner = answer(text, index, visible, quick, key)
    if inner["mode"] != "figures":
        return inner
    source = inner["sources"][0]
    survey_id, qcode = source["survey_id"], source["qcode"]
    folder = index.root.parent / "waves"
    # the wave's own spelling of the code: the weekly core is q1-q6 in a wave, Q5 in the joined question file (staging,
    # case-sensitive): "women in the South" found no cut file for Q5 beside q5.json.gz (22 Nov 2026)
    qcode = next((p.name.removesuffix(".json.gz") for p in (folder / str(survey_id) / "cuts").glob("*.json.gz")
                  if p.name.lower() == f"{qcode.lower()}.json.gz"), qcode) if (folder / str(survey_id) / "cuts").is_dir() else qcode
    if not (folder / str(survey_id) / "cuts" / f"{qcode}.json.gz").exists():
        return no_figure("Figures by two groups at once are not published for this survey question. Try one group, or open Cross-tabs.", plan, inner["suggestions"])
    family = {sid: {**w, "prior_survey_id": w.get("prior_survey_id")} for sid, w in index.waves.items()
              if sid in visible and w.get("survey_family") == index.waves[survey_id].get("survey_family")}
    parts = {w["survey_id"]: json.loads(gzip.decompress(path.read_bytes())) for w in payloads.chain(family, survey_id, POOL_WEEKS)
             if (path := folder / str(w["survey_id"]) / "cuts" / f"{qcode}.json.gz").exists()}
    pool = [family[sid] for sid in parts]
    (first, wanted1), (second, wanted2) = plan["cuts"].items()
    rows = payloads.crosstab_from(survey_id, qcode, (first, second), pool, parts)["rows"]
    rows = [r for r in rows if (wanted1 == "all" or r[0] in wanted1) and (wanted2 == "all" or r[1] in wanted2) and r[7] is not None]
    if not rows:
        return no_figure("At least one requested demographic group is unavailable for this survey question. Try a different group or ask for all respondents.", plan, inner["suggestions"])
    label = lambda r: r[4] or r[2]   # noqa: E731  a single choice's option, a select-all's item
    combos = list(dict.fromkeys(f"{r[0]} · {r[1]}" for r in rows))
    cell = {(label(r), f"{r[0]} · {r[1]}"): r for r in rows}
    weighting = "unweighted"
    if weighted:   # each wave's respondents in both groups, Census-weighted (weigh), pooled as the counts are
        pairs = [tuple(c.split(" · ")) for c in combos]
        names = list(dict.fromkeys(label(r) for r in rows))
        n, b = np.zeros((len(names), len(pairs))), np.zeros((len(names), len(pairs)))
        for sid in parts:
            path = folder / str(sid) / "people.json.gz"
            weights = weights_of(path)
            if weights is None:
                b[:] = np.nan
                break
            people = json.loads(gzip.decompress(path.read_bytes()))
            groups = [bit_mask(people["cuts"].get(first, {}).get(v1), len(weights)) & bit_mask(people["cuts"].get(second, {}).get(v2), len(weights))
                      for v1, v2 in pairs]
            wn, wb = weighted_counts(people, weights, qcode, names, groups)
            n, b = n + np.nan_to_num(wn), b + np.nan_to_num(wb)
        if not np.isnan(b).any() and all(b[names.index(label(r)), combos.index(f"{r[0]} · {r[1]}")] > 0 for r in rows):
            weighting = "weighted"
            cell = {(a, c): [*cell[a, c][:5], round(n[i, j] * cell[a, c][6] / b[i, j]), cell[a, c][6], 100 * n[i, j] / b[i, j], *cell[a, c][8:]]
                    for (a, c) in cell for i, j in [(names.index(a), combos.index(c))]}
    answers = list(dict.fromkeys(label(r) for r in rows))
    pooled = lambda a: sum(r[5] for r in rows if label(r) == a) / max(1, sum(r[6] for r in rows if label(r) == a))   # noqa: E731
    named = [a for a in inner.get("verify", {}).get("focus", []) if a in answers]
    shown = named or sorted(answers, key=pooled, reverse=True)[:1 if len(combos) > 1 else 8]
    main = shown[0]
    dates = sorted(index.waves[sid]["wave_date"] for sid in parts)
    span = ask_figures.label_date(dates[0]) + (f" – {ask_figures.label_date(dates[-1])}" if len(dates) > 1 else "")
    period = f"on {span}" if len(dates) == 1 else f"over {span} ({len(dates)} waves pooled)"
    figure = lambda a, c: round(cell[a, c][7], 1) if (a, c) in cell else None   # noqa: E731
    sure = [(round(cell[main, c][7], 1), c, cell[main, c]) for c in combos if (main, c) in cell and cell[main, c][6] >= SMALL_BASE]
    group = said_as(first, combos[0].split(" · ")[0], second, combos[0].split(" · ")[1])   # "women in the South", "Gen Z women"
    if len(combos) == 1 and plan["kind"] == "top":
        headline = f"Top {min(len(shown), plan['top'] or TOP)} among {group} {period}: " + "; ".join(
            f"{i + 1}. {a} {figure(a, combos[0]):.1f}%" for i, a in enumerate(shown[:plan["top"] or TOP])) + "."
    elif len(combos) == 1:
        r = cell.get((main, combos[0]))
        headline = f"{round(r[7], 1):.1f}% of {group} said {quote(main)} {period} ({r[5]:,} of {r[6]:,})." if r else ""
    elif len(sure) >= 2:
        (high, top, _), (low, bottom, _) = max(sure), min(sure)
        left_out = len([c for c in combos if (main, c) in cell]) - len(sure)
        headline = (f"“{main}” runs from {low:.1f}% among {bottom} to {high:.1f}% among {top} {period}, a {high - low:.1f}-point gap"
                    + (f" ({left_out} {'group' if left_out == 1 else 'groups'} under {SMALL_BASE} respondents left out)." if left_out else "."))
    else:
        headline = f"Every group but one has under {SMALL_BASE} respondents for “{main}” {period}: read the figures below with caution."
    listed = shown if len(combos) == 1 else list(dict.fromkeys(shown + sorted(answers, key=pooled, reverse=True)[:5]))
    chart_type = "bar" if len(combos) == 1 else "heatmap" if len(combos) >= HEATMAP_MIN else "grouped"
    series = ([{"name": period, "data": [figure(a, combos[0]) for a in listed]}] if len(combos) == 1 else
              [{"name": c, "data": [figure(a, c) for a in listed]} for c in combos])
    bases = {c: max(r[6] for r in rows if f"{r[0]} · {r[1]}" == c) for c in combos}
    small = [c for c, b in bases.items() if b < SMALL_BASE]
    notes = [f"Figures by {first.replace('_', ' ')} and {second.replace('_', ' ')} at once, from the latest {len(dates)} "
             f"{'wave' if len(dates) == 1 else 'waves'} of this question pooled so each group has more respondents."] + \
            ([("Census-weighted figures (gender, age, region): counts of people are weighted estimates." if weighting == "weighted"
               else "Unweighted figures: these waves have no respondent file to weight.")] if weighted else []) + \
            ([f"Note: small base, under {SMALL_BASE} respondents in {', '.join(small)}: read with caution."] if small else [])
    # the manager's layout (T20): the pair of groups against all adults over the same pooled surveys, or the pairs compared
    doc = {**index.docs[source["key"]], "text": source["question"]}
    what, start = ask_layout.answer_phrase(doc, main), ask_layout.opening(dates[0], dates[-1], index.newest)
    pairs = [(said_as(first, c.split(" · ")[0], second, c.split(" · ")[1]), cell[main, c][7], cell[main, c][5], cell[main, c][6])
             for c in combos if (main, c) in cell]
    if len(pairs) == 1 and weighting == "unweighted":
        pooled_all = ask_figures.compute(index.counts(source["key"]), {"kind": "share", "grain": None, "cuts": {},
                                                                        "when": [{"from": dates[0], "to": dates[-1]}]}, set(parts))
        at = pooled_all["answers"].index(main) if main in pooled_all["answers"] else None
        if at is not None and pooled_all["periods"]:
            pairs.append(("all US adults" if plan["country"] == "US" else "all adults in China", float(pooled_all["pct"][0, 0, at]),
                          int(pooled_all["people"][0, 0, at]), int(pooled_all["bases"][0, 0, at])))
    layout = ask_layout.compared_rows(pairs, what, start, "T20", notes[:1])
    if layout:
        layout.update(survey=ask_layout.survey_name(doc["family"], plan["country"]), source=f"{ask_layout.survey_name(doc['family'], plan['country'])}, {span}",
                      title=(doc.get("name") or "").strip())
    return {**inner, "answer": "\n".join([inner.get("source_line", ""), headline] + notes), "headline": headline, "takeaway": "", "layout": layout,
            "points": [], "notes": notes, "tiles": [{"label": c, "value": f"{v:.1f}%", "note": f"{main}, {r[6]:,} respondents"}
                                                     for v, c, r in sorted(sure, reverse=True)[:3]],
            "chart": {"type": chart_type, "categories": listed, "series": series, "bases": bases, "unit": "%"},
            "table": {"head": ["Answer", *combos], "rows": [[a, *(figure(a, c) for c in combos)] for a in listed],
                      "bases": [bases[c] for c in combos], "cell_bases": [[cell[a, c][6] if (a, c) in cell else None for c in combos] for a in listed]},
            "scope": {**inner["scope"], "period": span, "waves": len(dates), "base": bases[combos[0]] if len(combos) == 1 else 0},
            "sources": [{**source, "waves": len(dates), "link": f"/w/{survey_id}/crosstab/{qcode}?mode=two&a={first}&b={second}&weeks={POOL_WEEKS}"}],
            "next": [], "check": False, "plan": plan, "weighting": weighting}


def no_figure(message: str, plan: dict, suggestions=()) -> dict:
    """Explain why a requested analysis has no sound figure."""
    return {"answer": message, "chart": None, "table": None, "sources": [], "suggestions": list(suggestions),
            "plan": plan, "mode": "none", "no_source": True}


def answer(question: str, index: Index, visible: set[int], quick: bool = False, key: str | None = None, weighted: bool = False,
           combined: bool = True, market: str | None = None, weights_allowed: bool = True, focus_option: str | None = None) -> dict:
    """{answer, chart, table, sources, suggestions, plan, mode, check, tiles, takeaway, next}: mode "figures" when
    answered, "none" when nothing in the surveys matches (then suggestions lists the closest questions, if any). quick:
    the nearest survey question by meaning and the rules, no model (~100 ms); check is then true when the model's reading
    may differ, and the page asks again without quick to have it read (the Ask page shows the quick answer meanwhile).
    key: a follow-up's survey question (follow_ups), answered from it when this person may see it; else ignored. market:
    the country the page's selector chose (US or CN), unless the question names one; None reads the country from the words.
    weights_allowed: whether this person has the weighted feature; without it "Census-weighted" in the words is ignored.
    focus_option: the exact answer label a single-wave follow-up selected (replace_wave_filter)."""
    question = index.correct_spelling(" ".join(str(question).split())[:500])   # "walmrt shoppers" is Walmart's
    original = question
    # a question joining survey questions, groups, weeks or a test: its plan, run on each week's respondents
    # (api/ask_plan.py, api/ask_engine.py); its parts are answered here as before (combined=False), and a question the
    # plan cannot place goes on below. Held-out questions right 20 of 29 this way, 14 before (22 Nov 2026)
    if combined and key is None and (planned := ask_plan.answer(question, index, visible, weighted, quick, market)):
        return planned
    condition = among_condition(question, index, visible) if key is None else None
    # "how has spending on apparel changed" among GLP-1 users is GP9 with its group as context, not the general apparel
    # spending question AP9; "which 3 retailers" among holiday starters is XM2 alone (22 Nov 2026). Counted among the group only
    if condition:   # the answers the group's question offers now (its file holds every reused code's labels)
        latest_fig = ask_figures.compute(index.counts(condition["key"]), {"kind": "share", "when": [{"latest": 1}], "grain": None, "cuts": {}}, visible)
        own = [latest_fig["answers"][a] for a in answers_given(latest_fig)]
    else:
        own = []
    # a short main question naming one answer of the group's own question: "what share have finished" among holiday
    # starters is XM3's Finished shopping (it took CS3, 22 Nov 2026); words of the group itself do not count
    said = {x for x in stems(ask_reader.read(condition["main"])["about"]) if len(x) >= 4} - set(stems(condition["text"])) if condition else set()
    ranks = condition and re.search(r"\b(which|top|most|rank|ranking)\b", condition["main"].lower())   # a list asked: never one answer
    owns = [a for a in own if said & set(stems(a))] if condition and len(said) <= 2 and not ranks else []
    if condition and len(set(owns)) == 1:
        key, question = condition["key"], condition["main"]
    elif condition:   # the main question alone, or, when that pick was never asked of the same people, with its group as context
        alone = answer(condition["main"], index, visible, True)
        pick = alone["sources"][0]["key"] if alone.get("mode") == "figures" and alone.get("sources") else None
        together = pick and not set(index.docs[pick]["surveys"]).isdisjoint(index.docs[condition["key"]]["surveys"])
        context = " ".join(ask_reader.periods(condition["text"].lower())[1].split())   # its words, not its period ("in the last two weeks")
        question = condition["main"] if together else f"{condition['main'].rstrip('?. ')} ({context})?"
    # "is the difference … statistically significant?": the figures without those words, then the portal's test on them
    asks_test = bool(re.search(r"\bsignifican(t|tly|ce)\b", question, re.I))
    if asks_test:
        question = re.sub(r"\bis (?:the|there a) difference (?:in|of)\b|\b(?:statistically\s+)?significan(?:t|tly|ce)\b(?:\s+at\s+95%)?|\bat 95%",
                          " ", question, flags=re.I)
    plan = ask_reader.read(question)
    text = plan["question"]
    if re.search(r"\b(?:census|survey|population)[ -]weighted\b|\b(?<!un[- ])(?<!not )weighted (?:[\w-]+ ){0,2}?"   # "the weighted latest started-shopping percentage"
                 r"(?:share|percentage|proportion|averages?|means?|medians?|rates?|estimates?|results?|figures?|counts?|data|by)\b|"
                 r"\b(?<!not )(?<!don't )(?:use|apply) (?:survey |census |population )?(?:weights|weighting)\b", text):
        weighted = weighted or weights_allowed   # "the Census-weighted share": the weighted figures (weigh) for who may have them, the subject without the weighting words
        question = re.sub(r"\b(?:census|survey|population)[ -]weighted\b|\bweighted\b|\b(?:use|apply|with) (?:survey |census |population )?"
                          r"(?:weights|weighting)\b|\b(?:census|survey) weights\b", " ", question, flags=re.I)
        plan = ask_reader.read(question)
        text = plan["question"]
    if market in ask_reader.COUNTRY_WORDS and not named_country(original):   # the selector's market; a named country wins
        plan["country"] = market
    by_age = plan["country"] == "CN" and "generation" in plan["cuts"]   # China records age groups, not generations (01 T12)
    if by_age:
        plan["cuts"] = {**{k: v for k, v in plan["cuts"].items() if k != "generation"}, "age_band": "all"}
    # "What about Gen Z?" alone, no topic: a follow-up asked first (ask() joins it to the last question when there is one)
    if re.match(r"\s*(?:what|how) about\b|\s*and (?:for|among|by)\b", original, re.I) and not plan["about"].strip(" ?.") and key is None:
        return no_figure("This reads as a follow-up. Ask it right after another question, or name the topic too, for example "
                         "“Amazon shoppers among Gen Z”.", plan)
    if FOLLOWED.search(text):   # the same people in two weeks: answered by luck before, from a question not asked then
        # (hard set H129 "also answered the 16 Nov survey", held-out-2 Y029 "also answered on 2 Nov", 28 Nov 2026)
        return no_figure("Each week's survey asks different people, so no one can be followed from one week to another. Try comparing the two weeks' answers instead.", plan)
    if re.search(r"\b(?:who also (?:bought|purchased|used|shopped|selected|chose|answered)|"
                 r"(?:bought|purchased|shopped) (?:from|at) both)\b", text):
        return no_figure("This question needs a count of people who did both things. Try Audiences to check for overlap within a survey wave, or ask about each group separately.", plan)
    # "Did the tariffs cause people to spend less?": what people said tariffs did to their shopping, said as their report,
    # not a measured cause (real questions, 23 Nov 2026); "what caused" and causal effects stay refused
    if (said := re.match(r"\s*did (?:the )?(.{2,40}?) (?:cause|make|lead) (?:people|consumers|shoppers|you) (?:to )?(.+)", question, re.I)):
        reported = answer(f"{said[1]} {said[2]}", index, visible, quick, key, weighted, combined)
        # only a question that asks about the cause and names the effect: "dine out less" is not in what tariffs changed
        # its subject, not its period: "spend less? latest wave" asked for "wave" in what tariffs changed (real set, 28 Nov 2026)
        effect = {w[:5] for w in re.findall(r"[a-z]{4,}", ask_reader.read(said[2])["about"])}
        source = reported.get("sources", [{}])[0].get("question", "").lower() if reported.get("sources") else ""
        shown = f"{source} {reported.get('answer', '')}".lower()
        if reported["mode"] == "figures" and said[1].lower().rstrip("s")[:6] in source and effect and \
                all(any(w.startswith(e) for w in re.findall(r"[a-z]{4,}", shown)) for e in effect):
            reported["notes"] = [f"What people said about {said[1]}: the surveys record their own report, not a measured cause."] + reported.get("notes", [])
            return reported
    if re.search(r"\b(?:causal effect|causal impact|did .{1,80} cause|what caused|how much did .{1,80} cause)\b", plan["question"]):
        return no_figure("These survey results cannot establish what caused the change. Try asking what respondents reported or how their answers changed over time.", plan)
    if key is None and not plan["cuts"] and not plan["when"] and (topic := topic_of(text, index.known)) and \
            (verdict := topic_verdict(topic[0], plan, index, visible)):
        return verdict
    if key is None and OVERVIEW.search(text) and (summed := overview(question, plan, index, visible, quick)):
        return summed
    if len(plan["cuts"]) == 2 and (both := two_groups(question, plan, index, visible, quick, key, weighted)):
        return both
    if len(plan["cuts"]) > 1:
        return no_figure("Ask CIP can show at most two kinds of group at once (for example Gen Z women). Try fewer groups, or Cross-tabs.", plan)
    if re.search(r"\baverage (?:price|cost)\b", plan["question"]):   # a median or average of an amount asked in bands is worked out (ask_figures.middle)
        return no_figure("Ask CIP cannot calculate that spending or price statistic from its published response shares. Try a spending range or ask what share chose one.", plan)
    # an acronym no survey uses ("OTT", "DTC", "HBO"): the surveys do not ask about it, so no nearby figure stands in for it
    # ("How many people has subcription of OTT?" was answered from a meal-kit question, fresh set, 20 Nov 2026). Not when
    # the whole question is in capitals
    missing = [w for w in re.findall(r"\b[A-Z]{3,6}\b", question) if w.lower() not in STOP and not index.known(w.lower())
               and not any(words.search(w.lower()) for words in ask_reader.COUNTRY_WORDS.values())]
    if missing and key not in index.docs and sum(c.islower() for c in question) > sum(c.isupper() for c in question):
        near = index.find(plan["about"] or plan["question"], plan, 4, visible)
        return no_figure(f"None of our surveys asks about {missing[0]}. These are the closest questions we have:", plan,
                         [{"qcode": h["qcode"], "text": h["text"][:200], "family": h["family"], "key": h["key"]} for h in near])
    selected = next((sid for sid in reversed(index.docs[key]["surveys"]) if sid in visible), None) if key in index.docs else None
    if selected is not None:   # a follow-up keeps the selected question's country
        plan["country"] = index.country.get(selected, "US")
    topic = {w for w in stems(question) if len(w) >= 4}   # the question's own words: which answers and questions name it
    visible = {s for s in visible if index.country.get(s, "US") == plan["country"]}   # a US question never reads China's waves
    hits = []   # the topic words, and the whole question (a cut can be the subject: "What is your age group?"), best kept
    if len(question) >= 3:
        best = {}
        for words in dict.fromkeys([plan["about"] or question, question]):
            for h in index.find(words, plan, 8, visible):
                if h["score"] > best.get(h["key"], {"score": -1})["score"]:
                    best[h["key"]] = h
        hits = sorted(best.values(), key=lambda h: -h["score"])[:8]
    by_words = {h["key"]: h["score"] for h in hits}   # the word search's own scores, kept after the reader reorders hits
    understood = "rules"
    margin = None   # how far the question found by meaning beats the next different one (etl/ask_quality.py calibrates the gate on it)
    reading = None
    named, sure = index.named(question, visible, plan)
    if named and best_of_pairs(index.docs[named]):   # never answered from (AT3 "Holiday shopping concerns" led with 50.0% "This one")
        named, sure = None, False
    # an analyst name that belongs to a study asked over a year ago: the search instead, unless the question names a period
    # that study covers ("in 2022"). "Top 5 nonfood retailers this week" (22 Nov), "in the latest survey" (Y021, 29 Nov)
    # and the page's own example "Top food retailers, last 8 weeks" (30 Nov 2026) took a 2022 one-off of that name
    # with no period named the name stands: a seasonal question asked last autumn ("Thanksgiving spending", TH3) is right
    if named and plan["when"] and index.docs[named]["last"] < str(date.fromisoformat(index.newest) - timedelta(days=CURRENT_DAYS)) and \
            not any(in_period(spec, index.docs[named]["dates"]) for spec in plan["when"]):
        named, sure = None, False
    if selected is not None:
        named, sure = key, True                                                   # its survey question, by key, the rules reading the rest
    shared = [] if sure or not named else [named] + [k for k in index.names.get(name_key(question), []) if k != named]
    if named and sure:   # the question uses a survey question's own analyst name (the stored patterns): that question, no
        understood = "named"   # search or model; its periods, cuts and kind are the rules' reading of this question
        hits = [{**index.docs[named], "key": named, "match": 1.0}] + [h for h in hits if h["key"] != named]
    named = named if sure else None   # a name different questions share: the search picks among them (shared, below)
    alternative = None   # the model's second choice: shown first as "did you mean", never answered instead
    # the model reads a new question unless the rules need no help: nothing in the surveys matches (below MIN_MATCH, the
    # closest are shown), or the question is a survey question's own wording. The rules alone pick right only ~65% of
    # analysts' questions and their confidence does not tell which (scripts/ask_golden.py, 11 Nov 2026)
    own_words = hits and len(set(re.findall(r"[a-z0-9]+", question.lower())) & set(re.findall(r"[a-z0-9]+", hits[0]["text"].lower()))) \
        >= OWN_WORDING * len(set(re.findall(r"[a-z0-9]+", hits[0]["text"].lower())))
    unsure = bool(hits) and hits[0]["match"] >= JUNK_BELOW and not own_words and not named
    subject = plan["about"] if len(plan["about"]) >= 3 else question   # time and cut words are the rules'; search the subject
    # the subject's vector searches the survey questions; verified and learned questions are matched by subject and by the
    # whole question (a subject alone missed an exact repeat of a learned question, 13 Nov 2026)
    # a stored name's question is matched against the verified ones too: an admin's check beats the AI's name ("Categories
    # purchased online in the latest survey" is the weekly q3, verified; its words are EC4's name, 8 waves; 14 Nov 2026)
    # local, ~3 ms each; one when the subject is the whole question (it was embedded twice, review of 15 Nov 2026)
    made = ask_model.embed(list(dict.fromkeys([ask_model.as_query(subject), ask_model.as_query(question)]))) if selected is None and (unsure or named) else None
    asked = made[0] if made is not None else None
    # only the same question (or the same subject) reuses a verified or learned plan: questions 0.92-0.996 close in meaning
    # with the same names have other answers ("Walmart shoppers who bought at Target" and the reverse; "a personal Prime
    # membership" 53.0% vs any 68.3%; measured with bge-small in Gemini's review, 29 Nov 2026)
    same = {normalised(question), normalised(subject)}
    found = [v for v in (index.verified_for(asked), index.verified_for(made[-1] if made is not None else None)) if v
             and normalised(v["question"]) in same and not (named and v.get("learned"))]   # an AI's earlier pick never overrules a stored name
    verified = max(found, key=lambda v: v["near"]) if found else None   # the closer of subject and whole question
    # (a short question matches by its subject: "Top holiday retailers"; a repeat matches as a whole)
    if verified and visible.isdisjoint(index.docs[verified["key"]]["surveys"]):
        verified = None
    if verified:   # an approved question with the same names and groups: its plan, no model (Snowflake's verified queries)
        doc_labels = index.docs[verified["key"]].get("labels", [])
        same_names = set(focus(question, doc_labels)) == set(focus(verified["question"], doc_labels))
        same_groups = set(plan["cuts"]) == set(ask_reader.read(verified["question"])["cuts"])
        if not (same_names and same_groups):
            verified = None
    # a learned entry is the AI's earlier pick: the reader reads the question too, and a sure reader's pick stands (below)
    learned = bool(verified and verified.get("learned"))
    candidates = index.retrieve(subject, plan, CANDIDATES, visible, asked) if unsure and asked is not None and (learned or not verified) else []
    closeness = [c["near"] for c in candidates if "near" in c]   # only the ones found by meaning carry a closeness
    # never when the question names an answer of a long-running question ("Share using Gemini": an AI tool the weekly
    # list asks, refused on its one word, held-out set 22 Nov 2026); the answer-name rule below brings that question in
    names_an_answer = lambda: any(d["waves"] >= TREND_FROM * 5 and not visible.isdisjoint(d["surveys"]) and focus(question, d.get("labels", []))   # noqa: E731
                                  for d in index.docs.values())
    if not verified and closeness and max(closeness) < NEAR_FLOOR and hits[0]["match"] < EVERY_WORD and not names_an_answer():   # nothing close in meaning or words ("walmrt" is corrected): free, no model
        return {"answer": "None of our surveys asks this. These are the closest questions we have:", "chart": None, "table": None,
                "sources": [], "plan": plan, "mode": "none", "no_source": True, "understood": "meaning",
                "suggestions": [{"qcode": c["qcode"], "text": c["text"][:200], "family": c["family"], "key": c["key"]} for c in candidates[:4]]}
    # "How many people bought Amazon prime?" is the Prime membership question, not "Amazon" in the retailer lists: the
    # lists went first and the reader took them, sure (fresh set, 15 Nov 2026). A name the questions found by meaning
    # write in full ("Amazon Prime") is read whole, before "latest" drops the older ones.
    # ponytail: any Title Case run counts ("Grocery Shopping" too); 3,211 test questions unchanged; brand names only if one misfires
    full_names = frozenset(n.lower() for c in candidates for n in re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)+", c["text"]))
    if any("latest" in w or "last" in w for w in plan["when"]):   # "latest", "last 8 weeks": questions still being asked
        recent = [c for c in candidates if c["last"] >= str(date.fromisoformat(index.newest) - timedelta(days=CURRENT_DAYS))]
        candidates = recent or candidates
    # a retailer or brand named among a long-running question's answers brings it in even when its wording is far in
    # meaning: "Amazon in 2025 vs 2026" is the weekly retailer lists, not one of the Amazon studies (golden set, 11 Nov 2026)
    candidates = [c for c in candidates if not best_of_pairs(c)] or candidates
    seen = {c["key"] for c in candidates}
    # the three longest-running: in file order the footwear and apparel lists came first once they ran 15 weeks and
    # pushed out the weekly retailer lists (266 weeks; "amazon", golden and fresh sets, 22 Nov 2026)
    candidates += sorted((d for k, d in index.docs.items() if candidates and k not in seen and d["waves"] >= TREND_FROM * 5
                          and not visible.isdisjoint(d["surveys"]) and focus(question, d.get("labels", []), full_names)),
                         key=lambda d: -d["waves"])[:3]
    if not EVENT.search(question.lower()):   # "Walmart shoppers" is not the holiday retailers question
        candidates = [c for c in candidates if not EVENT.search(c["text"].lower())] or candidates
    # the same wording asked by several studies is one choice, the longest-running standing for it: four of fourteen
    # places the AI read held "When do you expect to start holiday shopping?" (13 Nov 2026)
    longest_of = {}
    for c in candidates:
        if c["waves"] > longest_of.get(c["text"].lower(), {"waves": -1})["waves"]:
            longest_of[c["text"].lower()] = c
    candidates = list({c["text"].lower(): longest_of[c["text"].lower()] for c in candidates}.values())
    by_meaning = list(candidates)   # the order with no reader and no AI: nearest first
    # a retailer or brand the question names among a question's answers ("Amazon" in the retailer lists) goes first, the
    # longest-running first: the model otherwise favours a question with the name in its wording (Amazon's Big Deal Days)
    candidates.sort(key=lambda c: (0, -c["waves"]) if focus(question, c.get("labels", []), full_names) else (1, 0))
    listed = [{"number": i, "text": c["text"], "name": c.get("name", ""), "family": FAMILY.get(c["family"], c["family"]),
               "waves": c["waves"], "first": c["first"], "last": c["last"],
               "answers": sorted(c.get("labels", []), key=lambda l: -len(topic & set(stems(l))))}   # the answers the question
              for i, c in enumerate(candidates)]   # names first: six are read ("movie theater" was 13th of 15, 13 Nov)
    # Ask's own reader picks from the lines the AI reads (~70 ms, no cost); the AI reads the question only when the
    # reader is unsure (or absent) and a key is set; rules keep any dates the question names
    reader_pick = ask_model.read_pick(ask_reader.by_cut(question), listed) if listed else None
    reader_sure = reader_pick is not None and reader_pick[1] >= READER_SURE
    if learned and reader_sure and not AI_EVERY:   # the AI's earlier pick only where the AI would be asked: staging reused gpt-4o-mini's pick
        verified = None           # for "Do GLP-1 users eat less?" on "Which foods…", over a reader sure at a lead of 7 (14 Nov 2026)
    if listed and not quick and (AI_EVERY or not reader_sure) and not verified:
        reading = ask_model.plan(question, listed)
        # a reader's pick that uses every word of the subject stands over the AI's "none of these" or a pick missing one:
        # Gemini Flash-Lite refused "tariffs" and "Valentine's Day spending", and took noticed price changes for "the pace
        # of price increases"; each right refusal it gave lacked a word, such as "turkey" or "Fed" (23 Nov 2026)
        if reading and reader_pick and reader_pick[0] is not None and not lacking(plan, candidates[reader_pick[0]]["key"], index)[0] \
                and (reading["pick"] is None or lacking(plan, candidates[reading["pick"]]["key"], index)[0]):
            reading = None
    # and the reader's "none of these" stands over an AI pick lacking a subject word: asked every question, gpt-4o-mini
    # answered "How many people have health insurance?", rent, Venmo and three more no survey asks from nearby questions (29 Nov 2026)
    if reading and reading["pick"] is not None and reader_pick and reader_pick[0] is None \
            and lacking(plan, candidates[reading["pick"]]["key"], index)[0]:
        reading = {**reading, "pick": None}
    by_reader = reading is None and reader_pick is not None
    if by_reader:   # its pick only: the rules read the kind, period and group, as the reading's defaults say
        reading = {"pick": reader_pick[0], "alt": None, "focus": [], "kind": "share", "grain": "auto", "cut": "none", "period": "all"}
    if verified:
        understood = "learned" if verified.get("learned") else "verified"
        reading = {"pick": None, "focus": verified.get("focus", []), "kind": verified.get("kind", "share"),
                   "grain": verified.get("grain", "auto"), "cut": verified.get("cut", "none"), "period": verified.get("period", "all")}
        chosen = {**index.docs[verified["key"]], "key": verified["key"]}
        hits = [chosen] + [h for h in hits if h["key"] != chosen["key"]]
        plan = read_with_model(plan, reading)
    if candidates and not verified:   # the reader's or the AI's pick, or with neither the nearest by meaning
        understood = "reader" if by_reader else "model" if reading else "meaning"
        if reading and reading["pick"] is None:
            return {"answer": "None of our surveys asks this. These are the closest questions we have:", "chart": None, "table": None,
                    "sources": [], "plan": plan, "mode": "none", "no_source": True, "understood": understood,
                    "check": quick and not reader_sure and ask_model.ready(),   # an unsure "none": the AI may find one
                    "suggestions": [{"qcode": c["qcode"], "text": c["text"][:200], "family": c["family"], "key": c["key"]} for c in candidates[:4]]}
        chosen = candidates[reading["pick"]] if reading else by_meaning[0]
        alternative = candidates[reading["alt"]] if reading and reading.get("alt") is not None and reading["alt"] != reading["pick"] else None
        # rules the model was told but breaks, enforced here for free: a retailer or brand named among a long-running
        # question's answers is that question unless an event is named; a trend needs a question with history
        named = [c for c in candidates if c["waves"] >= TREND_FROM * 5 and focus(question, c.get("labels", []), full_names)]
        longest = max(named, key=lambda c: c["waves"], default=None)
        names = [longest["labels"][i] for i in focus(question, longest["labels"], full_names)] if longest else []
        named_stems = {s for n in names for s in stems(n)}
        rest = {s for s in stems(question) if len(s) >= 4} - named_stems   # quick: "Costco shoppers" is not "why Costco"
        # a reading's pick with the name in its wording stands only when the question asks more than the name and a time:
        # "Amazon in 2025 vs 2026" is the retailer lists, though the AI picked Prime membership (14 Nov 2026)
        # "doing", "performing": how a verdict is asked, not more than the name ("How is Walmart doing?" took the reasons
        # people choose Walmart for online groceries over the retailer lists, 22 Nov 2026)
        verdict_stems = {x for w in ANALYST_WORDS | ASKS_VERDICT for x in stems(w)}
        about_stems = set(stems(plan["about"])) - named_stems - verdict_stems
        asks_more = bool({s for s in about_stems if len(s) >= 4})
        # Ask's own reader counts as a reading too, and "buy" as asking more: "What do people buy on TikTok?" is the
        # TikTok purchases question it picked, not the beauty retailers list with TikTok among its answers (21 Nov 2026)
        asks_more = asks_more or by_reader and bool(about_stems)
        own_name = any(n.lower() in chosen["text"].lower() for n in names) and ((bool(reading) or by_reader) and asks_more or bool(rest & set(stems(chosen["text"]))))
        # the pick shares more of the question's other words than the list: it asks what the question asks ("How do people
        # feel about Target?" is the feelings question, not the purchases list that has Target among its answers, 13 Nov)
        asks_else = longest is not None and len(rest & set(stems(chosen["text"]))) > len(rest & set(stems(longest["text"])))
        if longest and not own_name and not asks_else and not EVENT.search(question.lower()) and (   # "Amazon Prime" questions keep their own
                not focus(question, chosen.get("labels", []), full_names) or chosen["waves"] * 3 < longest["waves"]):   # q5 (195 waves) over EC2 (22)
            chosen = longest
        # an unsure reader's pick asked only years ago, with no period named: the nearest question still asked, with
        # history, among the three nearest by meaning ("Personal finances outlook" took a 2022 one-off over CS1, 71 waves;
        # applied to sure picks too it broke three right answers, 21 Nov 2026)
        current = str(date.fromisoformat(index.newest) - timedelta(days=CURRENT_DAYS))
        if by_reader and not reader_sure and not plan["when"] and chosen["last"] < current:
            # a yes/no pick only for another yes/no question ("bought groceries online?" gave way to a grocery categories
            # list, 22 Nov 2026); other picks as before ("Why buy on social media…" moves to the current reasons question)
            yes_no = lambda c: {a.lower() for a in c.get("labels", [])} <= {"yes", "no", "cannot remember", "don't know", "not sure"}   # noqa: E731
            same = lambda c: not yes_no(chosen) or yes_no(c)   # noqa: E731
            chosen = next((c for c in by_meaning[:3] if c["waves"] >= TREND_FROM and c["last"] >= current and same(c)), chosen)
        if chosen["waves"] <= 2:   # the same question asked over more waves is the better source: most of its own,
            own = {a.lower() for a in chosen.get("labels", []) if not GENERIC.match(a)}   # specific answers alike
            # a short list such as a 5-point scale (much better … much worse) is shared by different questions: then the
            # wording must be alike too ("your finances" is not "the economy", 13 Nov 2026)
            longer = [c for c in candidates if c["waves"] >= TREND_FROM * 2 and len(own) >= 3
                      and len(own & {a.lower() for a in c.get("labels", [])}) >= SAME_ANSWERS * len(own)
                      and (len(own) > SCALE_ANSWERS or index.alike(chosen["key"], c["key"]))]
            chosen = max(longer, key=lambda c: c["waves"], default=chosen)
        if (plan["grain"] or plan["kind"] == "trend" or (reading or {}).get("kind") == "trend") and chosen["waves"] < TREND_FROM:
            # the one with history that names most of what the question is about, then the longest-running: the first one
            # found answered "online grocery trend" from grocery categories (3 waves), not online purchases (219, 13 Nov)
            history = [c for c in candidates if c["waves"] >= TREND_FROM]
            # a word none of them uses counts by its synonyms ("dining out" is "Gone to a restaurant (dine in)"); a word one
            # uses counts alone (by its synonyms, "online" found "app" in a beauty retailer list, 14 Nov 2026)
            said = {c["key"]: set(stems(c["text"] + " " + " ".join(c.get("labels", [])))) for c in history}
            wanted = topic | {s for w in topic - set().union(*said.values()) for s in index.synonyms.get(w, ())}
            chosen = max(history, key=lambda c: (len(wanted & said[c["key"]]), c["waves"]), default=chosen)
        if by_reader and not reader_sure and any(index.idf.get(index.known(w) or "", 99) >= RARE_WORD for w in lacking(plan, chosen["key"], index)[0]):
            # an unsure reader's pick missing a specific word of the subject: the first candidate that uses every one
            # ("Holiday progress" took the recent purchases question over the shopping status one). Sure picks keep
            # theirs: for them it broke 14 right answers that miss only a common word ("plans", "bought", 21 Nov 2026).
            # Only one found by meaning and about as near: "cutting back on dining out" went to "Why spend less on
            # clothing?", found by its words alone (Phase 4, 28 Nov 2026)
            chosen = next((c for c in candidates if "near" in chosen and "near" in c and c["near"] >= chosen["near"] - NEAR_SWAP
                           and not lacking(plan, c["key"], index)[0]), chosen)
        if ASKS_AMOUNT.search(original) and not amount_bands(chosen):
            # an amount asked is answered from a question in dollar bands: "median holiday spend" took the spending-change
            # question, then refused (real set, 28 Nov 2026)
            amounts = [c for c in candidates if amount_bands(c)]   # one naming the subject ("holiday", not back-to-school)
            chosen = next((c for c in amounts if not lacking(plan, c["key"], index)[0]), chosen)
        alternative = alternative if alternative and alternative["key"] != chosen["key"] else None
        # the next question that asks something else: a near-twin from another study (alike wording) is a right answer too
        others = [c["near"] for c in candidates if "near" in c and c["key"] != chosen["key"] and not index.alike(chosen["key"], c["key"])]
        margin = round(chosen["near"] - max(others), 3) if "near" in chosen and others else None
        # unsure between different questions: ask which was meant, but only when no AI check can follow. With one, the
        # best match shows at once and the check confirms or replaces it in about a second: "choose" first made half of
        # people's questions wait for the AI (49% of the golden set live on staging, 12 Nov 2026)
        # a stored name the question uses (shared) is decided by the name step below, not asked about (13 Nov 2026)
        if understood == "meaning" and margin is not None and margin < GATE and not shared and not (quick and ask_model.ready()):
            shown, texts = [], set()
            for c in [chosen] + by_meaning:
                if c["text"].lower() not in texts and len(shown) < 3:
                    texts.add(c["text"].lower())
                    shown.append({"qcode": c["qcode"], "text": c.get("name") or c["text"][:200], "family": c["family"], "key": c["key"]})
            return {"answer": "This could be more than one survey question. Which did you mean?", "chart": None, "table": None,
                    "sources": [], "plan": plan, "mode": "choose", "no_source": True, "understood": understood, "margin": margin,
                    "suggestions": shown, "check": quick and ask_model.ready()}
        if missing := unasked(plan, chosen["key"], index):   # the nearest question, but about something else
            rare = sorted(missing, key=lambda w: (w in ANALYST_WORDS, -index.idf.get(index.known(w) or "", 99)))[:3]   # unknown, then rarest; “used” last
            return {**no_figure(f"None of our surveys asks this: no survey question covers {' and '.join(f'“{w}”' for w in rare)}. "
                                "These are the closest questions we have:", plan,
                                [{"qcode": c["qcode"], "text": c["text"][:200], "family": c["family"], "key": c["key"]} for c in candidates[:4]]),
                    "understood": understood}
        hits = [chosen] + ([alternative] if alternative else []) + [c for c in candidates if c["key"] not in (chosen["key"], (alternative or {}).get("key"))]
        plan = read_with_model(plan, reading) if reading else plan
    if shared:   # a name questions share ("Economic outlook"): the search's pick if it is one of them, else the longest-running
        first = hits[0]["key"] if hits and hits[0]["key"] in shared else shared[0]   # that can answer; a best match, the others listed
        understood = "name"
        hits = [{**index.docs[k], "key": k, "match": 1.0} for k in [first] + [k for k in shared if k != first]] + [h for h in hits if h["key"] not in shared]
    if understood == "rules" and hits and hits[0]["match"] < MIN_MATCH:   # too little matched: the closest, never an answer
        return {"answer": "No survey question matches this well enough to answer it. These are the closest questions we have:",
                "chart": None, "table": None, "sources": [], "plan": plan, "mode": "none", "no_source": True,
                "suggestions": [{"qcode": h["qcode"], "text": h["text"][:200], "family": h["family"], "key": h["key"]} for h in hits[:4]]}
    offered = {}   # one per wording shown: a question asked by several studies was listed up to four times (Q6_2, 12 Nov)
    for h in hits[1:]:   # a question sharing the answer's name is shown by its own wording: the name would not tell them apart
        text = h["text"][:200] if h.get("name") and h["name"].lower() == (hits[0].get("name") or "").lower() else h.get("name") or h["text"][:200]
        if text.lower() != (hits[0].get("name") or hits[0]["text"][:200]).lower():
            offered.setdefault(text.lower(), {"qcode": h["qcode"], "text": text, "family": h["family"], "key": h["key"],
                                              "alt": bool(alternative) and h["key"] == alternative["key"]})
    suggestions = list(offered.values())[:4]
    if not hits:
        return {"answer": "None of our surveys asks this. Try other words, or browse Search questions.",
                "chart": None, "table": None, "sources": [], "suggestions": [], "plan": plan, "mode": "none", "no_source": True}
    if understood == "rules" and hits and hits[0]["waves"] <= 2:   # no model: a near-equal match with history is the better source
        longer = [h for h in hits[1:6] if h["waves"] >= TREND_FROM * 2 and h["score"] >= NEAR_EQUAL * hits[0]["score"]]
        if longer:
            hits = [max(longer, key=lambda h: h["waves"])] + [h for h in hits if h["key"] != max(longer, key=lambda h: h["waves"])["key"]]
    asked_plan = plan
    # the pick, or when it was not asked in the period named the same question asked by another study, or the next match
    # naming the same retailer or brand that was ("Temu over the last year": the retailer lists; "online last month": the
    # weekly online categories, as the quarterly one stopped in September, 13 Nov 2026)
    fallbacks = [] if selected is not None else [
        h for h in hits[1:] if focus(question, h.get("labels", []), full_names) or index.alike(hits[0]["key"], h["key"])]
    # then the next closest matches, for a question naming its periods: "online in October 2026 than September 2026"
    # read the quarterly EC1 (September only); the weekly q3, second closest, holds both months (fresh set, 20 Nov 2026)
    # Only a near-equal match: "ways to save money in October" must never borrow the retailer question (test_assistant)
    top = by_words.get(hits[0]["key"], 0)
    # A group asked about counts as a period does: "Gen Z buying clothing online" read the Amazon apparel study's one wave,
    # which has no Gen Z figures; the weekly q3 has them (20 Nov 2026)
    fallbacks += [h for h in hits[1:3] if h not in fallbacks and top and by_words.get(h["key"], 0) >= NEAR_EQUAL * top] \
        if selected is None and (asked_plan["when"] or asked_plan["cuts"]) else []
    # and the closest by the subject's own words: "groceries online in October vs September" read the annual grocery study
    # (May only); the weekly online categories, first by words, list groceries every week (real questions, 23 Nov 2026)
    if selected is None and (asked_plan["when"] or asked_plan["cuts"]) and asked_plan["about"]:
        fallbacks = fallbacks[:3] + [h for h in index.find(asked_plan["about"], asked_plan, 2, visible)   # every word found:
                                     if h["key"] != hits[0]["key"] and h not in fallbacks and h["match"] >= EVERY_WORD]   # "moved house" never borrows income
    for hit in hits[:1] + fallbacks[:5]:
        doc = index.docs[hit["key"]]
        plan = asked_plan
        if not plan["when"] and not plan["cuts"] and (plan["kind"] in ("share", "count", "change") or plan["grain"]) and doc["waves"] >= TREND_FROM:
            plan = {**plan, "kind": "trend", "when": [{"all": True}]}   # no time named: every wave, the latest figure first
        counts = index.counts(doc["key"])
        fig = ask_figures.compute(counts, plan, visible)
        if plan.get("merge") and fig["periods"] and np.isnan(fig["pct"][-1]).all():   # a suppressed band left the sum blank
            fig = merged_figures(fig, counts, plan, index)
        if hit is hits[0]:
            first = (doc, plan, counts, fig)
        if fig["periods"] and not (len(plan["when"]) > 1 and fig["missing"]) and not lacks_group(fig, plan):
            break
    else:
        doc, plan, counts, fig = first   # none was: say when the pick was asked
    # "beauty purchases last month" on a question not asked then: its latest figures, said so, as a chat answers with what
    # it has (15% of the Colab replay's unanswered, 22 Nov 2026); a year or two periods named stay refused
    not_then = None
    if not fig["periods"] and fig["asked"] and len(asked_plan["when"]) == 1 and "last" in asked_plan["when"][0]:
        latest = ask_figures.compute(counts, {**plan, "when": [{"latest": 1}]}, visible)
        if latest["periods"]:
            n, unit = asked_plan["when"][0]["last"], asked_plan["when"][0]["unit"]
            not_then = f"Not asked in the last {unit if n == 1 else f'{n} {unit}s'}: these are its latest figures."
            plan, fig = {**plan, "when": [{"latest": 1}]}, latest
    if not fig["periods"]:
        asked = ("never" if not fig["asked"] else f"only on {ask_figures.label_date(fig['asked'][0])}" if fig["asked"][0] == fig["asked"][-1]
                 else f"from {ask_figures.label_date(fig['asked'][0])} to {ask_figures.label_date(fig['asked'][-1])}")
        market_name = MARKET_NAMES.get(plan["country"], plan["country"])
        return {"answer": f"The {market_name} survey did not ask this in the period you named. “{doc['text'][:200]}” was asked {asked}.",
                "next": [{"question": f"{(doc.get('name') or doc['text'][:80]).strip().rstrip('?.')}, latest figures", "key": doc["key"]}],
                "chart": None, "table": None, "sources": [], "suggestions": suggestions, "plan": plan, "mode": "none", "no_source": True}
    said = (reading or {}).get("focus", [])
    if plan["kind"] == "top" or len(said) > 4:   # "top", or the model listing most answers: every answer, ranked
        said = []
    if understood == "model":   # an answer the model names but the question does not ("Which retailers do Gen Z prefer?"
        words = set(re.findall(r"[a-z0-9]{3,}", question.lower()))   # → "Abercrombie & Fitch", staging 12 Nov): ranked instead
        said = [a for a in said if words & set(re.findall(r"[a-z0-9]{3,}", a.lower()))]
    asked_for = condition["main"] if condition else question   # an among group's words name no answer ("started" in its context)
    if focus_option is not None:
        selected_option = fig["answers"].index(focus_option)
        if np.isnan(fig["pct"][:, :, selected_option]).all():
            return no_figure(f"“{focus_option}” has no reportable figures for the requested group and survey wave.", plan, suggestions)
        named = [selected_option]
    else:
        named = [fig["answers"].index(a) for a in said if a in fig["answers"] and (not SKIP.match(a) or a.lower() in asked_for.lower())] \
            or focus(asked_for, ["" if np.all(np.isnan(fig["pct"][:, :, a])) else name for a, name in enumerate(fig["answers"])], full_names, loose=True)
    # an answer these waves never offered is not shown, nor named: "Walmart+" (no figures) hid "Walmart" (21 Nov 2026)
    named = [a for a in named if not np.all(np.isnan(fig["pct"][:, :, a]))]
    rest = question   # words the survey itself uses ("compare to last year", an answer "Spent more than last year") are
    for a in named:   # the question's wording, not a period: without them, the plan is read again
        rest = re.sub(re.escape(fig["answers"][a]), " ", rest, flags=re.I)
    # "than last year" in an answer too; only answers these waves offered: Q4's file also holds a reused code's "Much more
    # than last year", which dropped "vs last year" from "Walmart food shoppers vs last year" (28 Nov 2026)
    given = [name for a, name in enumerate(fig["answers"]) if not np.all(np.isnan(fig["pct"][:, :, a]))]
    own = " ".join(re.findall(r"[a-z0-9]+", " ".join([doc["text"]] + given).lower()))
    for phrase in set(re.findall(r"\b(?:this|last|past|previous|next)\s+(?:\d+\s+|two\s+|three\s+|twelve\s+|few\s+)?(?:weeks?|months?|years?|days?|holiday season)\b", rest.lower())):
        if phrase in own:
            rest = re.sub(re.escape(phrase), " ", rest, flags=re.I)
    if rest != question:
        again = ask_reader.read(rest)
        if (again["when"], again["grain"]) != (plan["when"], plan["grain"]):
            replan = {**plan, **{k: again[k] for k in ("when", "grain", "kind", "compare")}}
            refig = ask_figures.compute(counts, replan, visible)
            if refig["periods"]:   # only when the re-read still finds waves
                plan, fig = replan, refig
    if condition and doc["key"] != condition["key"]:   # the group's own question: its routing already asks only them (HX3)
        fig = among_figures(fig, counts, condition, index)
    nets = index.nets.get(doc["qcode"].upper(), []) if doc["family"] == "CSI-US" else []
    if (net := add_net(asked_for, fig, counts, nets)) is not None:
        named = [net]
    elif (net := any_answer(asked_for, fig, bool(named))) is not None:
        named = [net]
    elif sides := side_answers(asked_for, fig):
        named = sides
    if len(plan["when"]) > 1 and fig["missing"]:   # "October vs July" with one of them not asked (01 T19): when it was, and the latest
        asked = (f"only on {ask_figures.label_date(fig['asked'][0])}" if fig["asked"][0] == fig["asked"][-1] else
                 f"from {ask_figures.label_date(fig['asked'][0])} to {ask_figures.label_date(fig['asked'][-1])}") if fig["asked"] else "never"
        return {**no_figure(f"The {MARKET_NAMES.get(plan['country'], plan['country'])} survey did not ask this in one of the periods you named. "
                            f"“{doc['text'][:200]}” was asked {asked}.", plan, suggestions),
                "next": [{"question": f"{(doc.get('name') or doc['text'][:80]).strip().rstrip('?.')}, latest figures", "label": "Latest figures", "key": doc["key"]}]}
    if plan["cuts"]:
        dimension, groups = next(iter(plan["cuts"].items()))
        groups = list(plan["merge"]) if plan.get("merge") else groups
        if lacks_group(fig, plan):
            return no_figure("At least one requested demographic group is unavailable for this survey question. Try a different group or ask for all respondents.", plan, suggestions)
        if len(plan["when"]) > 1 and not fig["grain"] and groups != "all":
            columns = [col for col, (cut, value) in enumerate(fig["columns"]) if cut == dimension and value in groups]
            present = ~np.isnan(fig["pct"][:, columns])
            if not (present[:, :, named].all() if named else present.any(axis=2).all()):
                return no_figure("A requested group or answer has no reportable figures in one of the periods. Try a single period or ask for all respondents.", plan, suggestions)
    if np.isnan(fig["pct"]).all():
        return no_figure("The survey question matches, but there are no reportable figures for the requested period. Try another period.", plan, suggestions)
    # the periods with weighted figures, significance still on the unweighted ones (weighted_periods)
    fig, weighting = weighted_periods(fig, counts, index) if weighted else (fig, "unweighted")
    periods = [p for p in fig["periods"] if p["waves"]]
    first, last = periods[0], periods[-1]
    source_wave = last["waves"][-1]
    source_code, source_text = counts["sources"][source_wave]
    source_doc = {**doc, "qcode": source_code, "text": source_text}
    sentences, shown = write(plan, fig, source_doc, named)
    sentences += [not_then] if not_then else []   # a note (NOTE_STARTS "Not asked")
    glance = {**brief(plan, fig, source_doc, shown, bool(named)), "next": follow_ups(plan, fig, doc, named)}
    before_survey = None   # the survey before a single latest one, for the layout's "since" (api/ask_layout.py)
    if asks_test and shown and (verdict := tested(fig, shown[0])):
        glance["takeaway"] = verdict
    # one wave alone says nothing of direction: the change since the wave before, tested, as a chat would add (21 Nov 2026)
    if len(fig["periods"]) == 1 and len(fig["periods"][0]["waves"]) == 1 and len(fig["columns"]) == 1 and shown and glance["takeaway"] and not condition \
            and not glance.pop("net", False) \
            and (before := [d for d in fig["asked"] if d < fig["periods"][0]["from"]]):
        pair = ask_figures.compute(counts, {**plan, "kind": "share", "grain": None, "when": [
            {"from": before[-1], "to": before[-1]}, {"from": fig["periods"][0]["from"], "to": fig["periods"][0]["to"]}]}, visible)
        if weighting == "weighted":
            shares = weigh(pair, counts, index)
            pair = {**pair, "tested": pair["pct"], "pct": shares} if shares is not None else {**pair, "periods": []}
        change = ask_figures.moved(pair, shown[0]) if len(pair["periods"]) == 2 and shown[0] < pair["pct"].shape[2] else None
        if change:
            then = ask_figures.label_date(before[-1])
            was = float(pair["pct"][0, 0, shown[0]])
            before_survey = (then, was, change[1])
            glance["takeaway"] += f" That is {since(was + change[0], was, then, change[1])} for {quote(fig['answers'][shown[0]])}."
            since_label = then
            if len(glance["tiles"]) < 3:
                glance["tiles"].append({"label": f"Change since {since_label}", "value": f"{change[0]:+.1f} pts",
                                        "note": "significant" if change[1] else "not significant"})
    waves_used = len({wave for period in periods for wave in period["waves"]})
    period = first["label"] if len(periods) == 1 else f"{first['label']} vs {last['label']}" if plan["compare"] and len(periods) == 2 \
        else f"{ask_figures.label_date(first['from'])} – {ask_figures.label_date(last['to'])}"
    drawn = chart(fig, shown, len(named) >= 2)
    listed = list(dict.fromkeys(shown + [fig["answers"].index(c) for c in (drawn or {}).get("categories", [])
                                       if c in fig["answers"]]))
    if listed != shown:
        drawn = chart(fig, listed, len(named) >= 2)
    table = figure_table(fig, listed)
    notes = [x for x in sentences[1:] if x.startswith(NOTE_STARTS)]
    if weighted:
        notes.append("Census-weighted figures (gender, age, region): counts of people are weighted estimates, and changes are tested on the unweighted figures." if weighting == "weighted" else
                     "Unweighted figures: these waves have no respondent file to weight.")
        if weighting == "weighted" and (dropped := len(ask_figures.compute(counts, plan, visible)["periods"]) - len(fig["periods"])):
            notes.append(f"{dropped} {'period' if dropped == 1 else 'periods'} left out: their waves have no weighted figures.")
    points = [x for x in sentences[1:] if not x.startswith(NOTE_STARTS)]
    # the answer first, in one sentence (ChatGPT's and Tableau Agent's order, 21 Nov 2026): the finding when there is one,
    # else the first sentence with a figure; the figure sentences follow as points ("Top 5: 1. … 2. …" read as a list)
    # not for a count (it leads with people) or one named group (the takeaway does not say "among Gen Z": 13 Nov 2026)
    everyone = len(fig["columns"]) > 1 or fig["columns"][0][0] == "total"
    lead = glance["takeaway"] if plan["kind"] != "count" and everyone else ""
    headline = lead or next((x for x in points if "%" in x), points[0] if points else "")
    sizes = [weights_of(index.root.parent / "waves" / str(sid) / "people.json.gz") for sid in last["waves"]]
    lead_on = named or [a for a in answers_given(fig) if fig["answers"][a].lower() == "yes"][:1]   # a yes/no question: its Yes
    # everyone asked, not a sub-group: the base against the respondents of the wave(s), from the weights file, or the
    # wave's qualified count where there is none (China's waves)
    asked_all = sum(len(w) if w is not None else int(index.waves.get(sid, {}).get("qualified_n") or 0) for w, sid in zip(sizes, last["waves"]))
    checked = (lead_on or shown)[:1]   # a scale names no answer: its first shown
    asked_base = float(np.nansum(fig["bases"][-1, :, checked[0]])) if checked and len(fig["columns"]) > 1 else \
        float(fig["bases"][-1, 0, checked[0]]) if checked else 0   # by a cut: every group's base together
    whole = bool(checked) and asked_all > 0 and asked_base >= ask_layout.WHOLE * asked_all
    # everyone's figure only: a named group (Gen Z, women) or a few groups of a cut are smaller than the survey by design
    screened = ask_layout.screened_note(asked_base, asked_all) if checked and not condition and fig["columns"] == [fig["columns"][0]] \
        and fig["columns"][0][0] == "total" else ""
    if screened:
        notes.append(screened)
    if not asks_test and (plain := in_words(condition["main"] if condition else original, fig, lead_on, doc["family"], condition, bool(whole))):
        headline = plain
    if by_week := week_by_week(fig, glance.get("series", [])):
        headline += " " + by_week
    # "median holiday spend", "average holiday budget": the middle band and an average from band mid-points, as an analyst
    # (or ChatGPT on the raw file) works it out; the shares by band follow as points (real questions, 23 Nov 2026)
    middles = ask_figures.middle(fig) if ASKS_AMOUNT.search(original) else []
    if not middles and re.search(r"\b(?:median|average (?:amount|spend(?:ing)?))\b", original, re.I):   # no amounts asked: no stand-in
        return no_figure("Ask CIP cannot calculate that spending or price statistic from its published response shares. Try a spending range or ask what share chose one.", plan)
    if middles:
        points.insert(0, headline)
        headline = f"{last['label']}: " + "; ".join(
            f"{'everyone' if fig['columns'][c][0] == 'total' else fig['columns'][c][1]}: middle answer {quote(b)}, average about ${m:,}"
            for c, b, m in middles) + " (average estimated from band mid-points; the top band counted at its floor)."
    # no survey named and one figure: the same question in every other study, point by point (asked for 22 Nov 2026)
    if not asked_plan["when"] and not condition and not plan["cuts"] and len(named) == 1 and len(fig["columns"]) == 1 and not glance.get("overview"):
        every = [{"name": f"{FAMILY.get(doc['family'], doc['family'])} (this answer)", "qcode": source_code,
                               "text": f"{fig['pct'][-1, 0, named[0]]:.1f}% ({int(fig['people'][-1, 0, named[0]]):,} of "
                                       f"{int(fig['bases'][-1, 0, named[0]]):,}), {last['label']}", "link": f"/w/{source_wave}/questions/{source_code}"}] \
            + elsewhere(doc["key"], fig["answers"][named[0]], index, visible)
        if len(every) > 1:
            glance["overview"] = every
    if last["to"] < str(date.fromisoformat(index.newest) - timedelta(days=CURRENT_DAYS)):   # an old question: said up front
        headline += f" Last asked {ask_figures.label_date(last['to'])}."   # ("worried about losing their job": 2020)
    main_base = int(fig["bases"][0, 0, shown[0]]) if shown and len(fig["periods"]) == 1 and len(fig["columns"]) == 1 else 0
    # the manager's layout (27 Nov 2026): one direct answer, three cards, the chart kind, the survey and source; None for a
    # kind not laid out yet; two kinds of group at once are laid out by two_groups
    everyone_middle = next(((b, m) for c, b, m in middles if fig["columns"][c][0] == "total"), None)
    layout = None if len(asked_plan["cuts"]) > 1 else ask_layout.build(fig, source_doc, asked_plan, shown, plan["country"], index.newest, bool(whole),
                                                     before_survey, index.waves.get(source_wave, {}).get("title", ""), everyone_middle)
    if layout and screened:
        layout["notes"].insert(0, screened)
    if layout and weighting == "weighted":
        layout["notes"].append("Census-weighted figures (gender, age and region); changes are tested on the unweighted figures.")
    if layout and condition:   # a group defined by another question's answer: the sentence names it ("of GLP-1 users"), a note too
        layout["lead"] = re.sub(r"\b(those asked|US adults|adults in China)\b", condition["text"], layout["lead"], count=1)
        layout["notes"].insert(0, f"Every figure here is among {condition['text']} only.")
    if layout and by_age:
        layout["lead"] = "The China survey records age groups, not generations. " + layout["lead"]
    # "why": the surveys record what people did and said, not why; the reading asked about and the surveys either side follow
    # (01 T15): the one in the period the question names, else the biggest move between two surveys. Not for a reasons question
    if layout and WHY.match(original) and not re.match(r"(?i)\s*(why|what is the main reason|what are the main reasons)\b", source_text):
        a = shown[0]
        points = [p for p in range(len(fig["periods"])) if not math.isnan(fig["pct"][p, 0, a])]
        named = [w for w in asked_plan["when"] if "from" in w]
        at = next((p for p in points if named and named[0]["from"] <= (fig["periods"][p]["to"] or "") <= named[0].get("to", "9999")), None)
        if at is None and len(points) > 1:
            at = max(points[1:], key=lambda p: abs(fig["pct"][p, 0, a] - fig["pct"][points[points.index(p) - 1], 0, a]))
        moved = ask_layout.around(fig, source_doc, a, ask_layout.PEOPLE.get(plan["country"], "adults") if whole else "those asked", at) if at is not None else None
        layout.update(moved or {"lead": "The surveys record what people did and said, not why. " + layout["lead"]})
    return {"answer": "\n".join(sentences), "headline": headline, "points": [x for x in points if x != headline], "notes": notes,
            "scope": {"country": plan["country"], "period": period, "waves": waves_used, "base": main_base},
            "source_line": sentences[0], "weighting": weighting, "understood": understood,
            "check": quick and understood in ("meaning", "reader") and not reader_sure and ask_model.ready(), "margin": margin,
            # a best match Ask is not sure of: the page offers the next questions up front, as Power BI Copilot and ThoughtSpot
            # do (the reader unsure in 37% of the Colab replay's wrong picks, 22 Nov 2026)
            "unsure": understood in ("meaning", "rules", "name") or (understood == "reader" and not reader_sure),
            "verify": {"question": question, "key": doc["key"], "code": doc["qcode"], "family": doc["family"], "focus": [fig["answers"][a] for a in named],
                       "kind": plan["kind"], "cut": next(iter(plan["cuts"]), "none"), "period": period_of(plan["when"])}, "codes": doc.get("codes", [doc["qcode"]]),
            "chart": drawn, "table": table, "plan": plan, "mode": "figures", "no_source": False, "layout": layout,
            "suggestions": suggestions, **glance,
            "sources": [{"id": "S1", "key": doc["key"], "qcode": source_code, "question": source_text, "name": doc.get("name", ""), "family": doc["family"],
                         "survey_id": source_wave, "wave_date": last["to"], "waves": waves_used,
                         "link": f"/w/{source_wave}/{'trends' if len(fig['periods']) > 1 else 'questions'}/{source_code}"}]}


def figure_table(fig: dict, shown: list[int]) -> dict:
    """Serialize the displayed shares and their own bases. Suppressed cells carry neither."""
    columns = fig["columns"]
    head = ["Answer"] + [p["label"] + (f" · {v}" if len(columns) > 1 else "")
                         for p in fig["periods"] for _, v in columns]
    rows, cell_bases = [], []
    for answer in shown if len(fig["answers"]) > 15 else range(len(fig["answers"])):
        values = fig["pct"][:, :, answer].ravel()
        if np.isnan(values).all():
            continue
        shares = [None if math.isnan(value) else float(value) for value in values]
        rows.append([fig["answers"][answer], *shares])
        cell_bases.append([None if share is None else int(base)
                           for share, base in zip(shares, fig["bases"][:, :, answer].ravel())])
    bases = [common_base(column) for column in zip(*cell_bases)] if cell_bases else [0] * (len(head) - 1)
    return {"head": head, "rows": rows, "bases": bases, "cell_bases": cell_bases}


def named_country(question: str) -> str | None:
    """The country a question names ("Chinese consumers" → CN), or None."""
    return next((code for code, words in ask_reader.COUNTRY_WORDS.items() if words.search(question.lower())), None)


def twin_of(key: str, index: Index, visible: set[int]) -> str | None:
    """The other market's question that asks the same (config/countries.yml CN ask_twins), when this person may see it."""
    doc = index.docs[key]
    codes = {c.lower() for c in doc.get("codes", [doc["qcode"]])}
    pairs = [(us, cn) for cn, us in TWINS.items()] if doc["family"] == "CSI-US" else list(TWINS.items()) if doc["family"] == "CSI-CN" else []
    family = "CSI-CN" if doc["family"] == "CSI-US" else "CSI-US"
    wanted = {other.lower() for mine, other in pairs if mine.lower() in codes}
    return next((k for k, d in index.docs.items() if d["family"] == family and wanted & {c.lower() for c in d.get("codes", [d["qcode"]])}
                 and not visible.isdisjoint(d["surveys"])), None)


def ask(question: str, index: Index, visible: set[int], scope: str, quick: bool = False, key: str | None = None,
        previous: str | None = None, previous_key: str | None = None, weighted: bool = False, market: str | None = None,
        weights_allowed: bool = True) -> dict:
    """answer(), kept per published version (the index), access scope, quick or not, follow-up key and question wording; a question
    the AI check settled is learned, so the same or a close question is answered at once next time, with no AI. An answer from
    keywords alone, before the search vectors are ready (the minutes after a deploy), is not kept: it stayed until the next
    publish (15 Nov 2026). previous, previous_key: the question the page's latest answer was for and its survey question,
    so a typed follow-up ("What about Gen Z?") is read with it (follow_on), or by the AI when the rules cannot
    (ask_model.rewrite_follow_up); the answer then says how it was read (asked_as).
    market: the Ask page's selector, US, CN or both (None: the MCP connector, the country read from the words). With Both,
    a question either survey asks is asked back ("US results or China results?", mode "choose" with `markets`); with one
    market, a question that market does not ask is answered from the other, the answer saying so up front (`notice`)."""
    question = " ".join(question.split())[:500]
    asked_as = focus_option = None
    if previous and key is None:
        previous = " ".join(previous.split())[:500]
        if resolved := replace_wave_filter(question, previous, previous_key, index, visible):
            merged, focus_option = resolved
            question, key, asked_as = merged, previous_key, merged
        elif carried := carry_subject(question, previous):   # its own question on the same subject
            question = asked_as = carried
        else:
            merged, follow_key = follow_on(question, previous, previous_key, index)
            if follow_key:
                question, key, asked_as = merged, follow_key, merged
        # one the rules could not read but that leans on the last question (no subject of its own, or LEANS_ON words): the
        # AI writes it out in full, on the page's request only (not quick); the survey question may change, so no key
        if not asked_as and not quick and (LEANS_ON.search(question.lower()) or not set(ask_reader.read(question)["about"].split()) - FOLLOW_FILLER) \
                and (rewritten := ask_model.rewrite_follow_up(previous, question)):
            question = asked_as = " ".join(rewritten.split())[:500]
    kept = (id(index), scope, quick, key, weighted, question.lower(), market, weights_allowed, focus_option)
    with ANSWERS_LOCK:
        cache = ANSWERS
        if kept in ANSWERS:
            ANSWERS.move_to_end(kept)
            return ANSWERS[kept]
    # read before answering, as they can arrive while it runs; an index whose build ended with no vectors (no search model)
    # keeps its answers too, or every repeat was worked out again (second review, 15 Nov 2026)
    vectors_ready = index.vectors is not None or getattr(index, "settled", True)
    named = named_country(question)
    selected_answer = {"focus_option": focus_option} if focus_option is not None else {}
    found = answer(question, index, visible, quick, key, weighted, market=None if market == "both" else market,
                   weights_allowed=weights_allowed, **selected_answer)
    missed = False   # the AI was needed and could not run (cap, allowance, failed call): shown, not kept for everyone
    if not quick and key is None:   # a refusal the rules gave before any AI: the AI may find its survey question (api/ask_rescue.py)
        rescued = ask_rescue.rescue(question, found, index, visible, lambda text: answer(
            text, index, visible, False, None, weighted, market=None if market == "both" else market, weights_allowed=weights_allowed))
        missed = rescued is None
        found = rescued or found
        asked_as = found.get("asked_as", asked_as)
    if quick and not found.get("check") and ask_model.ready() and ask_plan.MAY_JOIN.search(question):
        found = {**found, "check": True}   # a question joining things: the page asks the AI to write its plan (ask_plan.ai_plan)
    if found.get("mode") == "figures" and found.get("sources") and market is not None:   # the page: Same in China, and a related question
        chips = list(found.get("next", []))
        if (twin := twin_of(found["sources"][0]["key"], index, visible)) and twin in index.docs:
            other = index.country.get(index.docs[twin]["surveys"][-1], "US")
            chips.append({"question": question, "label": f"Same in {'China' if other == 'CN' else 'the US'}", "market": other})
        mine = index.docs.get(found["sources"][0]["key"], {}).get("name", "")
        related = next((s for s in found.get("suggestions", []) if s.get("key") in index.docs and s["key"] != found["sources"][0]["key"]), None)
        if related:   # its name, or its wording when the two share a name
            name = index.docs[related["key"]].get("name") or ""
            chips.append({"question": question, "key": related["key"],
                          "label": f"Related: {(name if name and name != mine else related['text'][:60]).strip().rstrip('?.')}"})
        found = {**found, "next": chips[:5]}
    if found.get("mode") == "none" and str(found.get("answer", "")).startswith("None of our surveys asks this.") and (subject := subject_of(question)):
        found = {**found, "answer": found["answer"].replace("asks this.", f"asks whether people {subject}.", 1)}   # the subject named (01 T17)
    if market in ("US", "CN") and not named and found.get("mode") != "figures":   # this market does not ask it: the other
        other = "CN" if market == "US" else "US"
        moved = answer(question, index, visible, quick, key, weighted, market=other, weights_allowed=weights_allowed, **selected_answer)
        if moved.get("mode") == "figures":
            found = {**moved, "notice": f"The {MARKET_NAMES[market]} survey does not ask this, so these are {MARKET_NAMES[other]} results."}
    elif market == "both" and not named and key is None and found.get("mode") == "figures" and found["sources"] \
            and found.get("understood") not in ("plan", "ai plan") \
            and (twin := twin_of(found["sources"][0]["key"], index, visible)):   # a plan runs on the US weekly tracker only: never asked back
        mine = index.docs[found["sources"][0]["key"]]
        sides = sorted([(index.country.get(mine["surveys"][-1], "US"), mine["last"]), (index.country.get(index.docs[twin]["surveys"][-1], "US"), index.docs[twin]["last"])])
        found = {"answer": "Both the US and China surveys ask this. Which results do you want?", "mode": "choose", "no_source": True,
                 "chart": None, "table": None, "sources": [], "suggestions": [], "plan": found["plan"],
                 "markets": [{"market": code, "label": f"{MARKET_NAMES[code]} results (latest {ask_figures.label_date(last)})"}
                             for code, last in sorted(sides, key=lambda s: s[0] != "US")]}
    # each other question offered, said plainly: its name, its survey (naming the country) and when it was last asked, no code
    for offered in found.get("suggestions", []):
        if (doc := index.docs.get(offered.get("key"))) and doc["surveys"]:
            country = index.country.get(doc["surveys"][-1], "US")
            title = index.waves.get(doc["surveys"][-1], {}).get("title", "")
            offered["label"] = (f"{(doc.get('name') or doc['text'][:120]).strip().rstrip('?.')} "
                                f"({ask_layout.survey_name(doc['family'], country, title)}, last asked {ask_figures.label_date(doc['last'])})")
    if (fixed := index.correct_spelling(question)) != question:   # the page says so: "answered as …, the spelling put right"
        found = {**found, "corrected": fixed}
    if asked_as:
        found = {**found, "asked_as": asked_as}
    if found.get("understood") == "model" and found.get("mode") == "figures":
        learn(found["verify"], index)
    if vectors_ready and not missed:
        with ANSWERS_LOCK:
            if cache is ANSWERS:
                ANSWERS[kept] = found
                while len(ANSWERS) > KEEP_ANSWERS:
                    ANSWERS.popitem(last=False)
    return found


def weighted_periods(fig: dict, counts: dict, index: Index) -> tuple[dict, str]:
    """fig Census-weighted as answer() weighs it (weigh): only the periods with weighted figures, the people as the weighted
    share of each base, and the unweighted shares kept as `tested` (significance stays on them, etl/weighting.py); fig
    unchanged and "unweighted" when no period has a respondent file. Called by answer() and api/mcp.py question_trend."""
    shares = weigh(fig, counts, index)
    kept = [p for p in range(len(fig["periods"])) if not np.isnan(shares[p]).all()]
    if not kept:
        return fig, "unweighted"
    return ({**fig, "periods": [fig["periods"][p] for p in kept], "tested": fig["pct"][kept], "pct": shares[kept],
             "bases": fig["bases"][kept], "people": np.round(shares[kept] * fig["bases"][kept] / 100)}, "weighted")
