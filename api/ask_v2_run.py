"""Ask CIP V2's figures: every number an answer states, counted from the published respondent files, never by an AI.

Who calls it: api/ask_v2.py (the V2 controller, POST /api/v1/ask when the `ask_v2` switch is on) with a plan from
api/ask_v2_plan.py; api/ask_v2_render.py turns what it returns into the answer. Reads only published files: each wave's
waves/<id>/people.json.gz (one bit per respondent per answer, the cuts, the weights; all 558 waves have one) through the
bit helpers of api/ask_engine.py, and the question index (api/ask_index.py Index) for which survey question a concept
is in each wave. A survey code alone is not a question: the weekly q4 (food retailers since 2024) and the older Q4
(categories bought in store, 2022-23) share it, so a concept is its Index key and each wave's own code (1 Dec 2026 audit).

Rules (config/ask_v2.yml): a calendar period's figure is the mean of its waves' shares (period_value), weighted figures
use the stored Census weights over the sum of weights, and only two independent single waves get a significance test.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

import numpy as np
import yaml

from api.ask_engine import NONE_LIKE, bit_mask, clean, people_of, question_in, size_of
from etl.serving import p_value

RULES = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "ask_v2.yml").read_text())
NOT_RANKED = re.compile("^(" + "|".join(re.escape(w) for w in RULES["not_ranked"]) + ")", re.I)
NOT_DONE = re.compile("^(" + "|".join(re.escape(w) for w in RULES["not_done"]) + ")", re.I)
SIDE_WORDS = {side: re.compile(r"\b(" + "|".join(words) + r")\b", re.I) for side, words in RULES["sides"].items()}


@functools.lru_cache(maxsize=2)
def codes_of(index) -> dict[str, list[tuple[str, int, str]]]:
    """Each concept's waves, oldest first, as (date, survey id, the code that wave asked it under), from the index's
    parts (the waves each wording kept). Built once per index (~20 ms for 3,193 concepts)."""
    out = {}
    for key, doc in index.docs.items():
        seen = {}
        for part in doc["parts"]:
            p = index.parts[part]
            for sid in p["surveys"]:
                if sid in p.get("keep", p["surveys"]) and sid in index.waves:
                    seen[sid] = (index.waves[sid]["wave_date"], sid, p["qcode"])
        out[key] = sorted(seen.values())
    return out


@functools.lru_cache(maxsize=2)
def key_of_code(index) -> dict[tuple[int, str], str]:
    """(survey id, code in lower case) to the concept asked under it there: a skip rule names codes, not concepts."""
    return {(sid, code.lower()): key for key, waves in codes_of(index).items() for _, sid, code in waves}


def people(published: Path, sid: int) -> dict:
    return people_of(published / "waves" / str(sid) / "people.json.gz")


def shape_of(question: dict) -> str:
    """multi (choose any), grid (a row of answers per item) or single (one answer)."""
    rows = question["rows"]
    if rows and all(r[1] == 0 for r in rows):
        return "multi"
    return "grid" if any(r[0] and r[1] for r in rows) else "single"


def answer_of(row: list, shape: str) -> str:
    """An answer's label: a list's item (row[2]), else the option (row[4]); China's files keep some in the other field."""
    return clean((row[2] or row[4]) if shape == "multi" else (row[4] or row[2]))


def labels_of(question: dict) -> tuple[list[str], list[str]]:
    """(answers, grid rows) in survey order; rows is empty unless the question is a grid."""
    shape = shape_of(question)
    answers = list(dict.fromkeys(answer_of(r, shape) for r in question["rows"] if r[0] or r[1]))
    rows = list(dict.fromkeys(clean(r[2]) for r in question["rows"] if r[0] and r[1])) if shape == "grid" else []
    return answers, rows


def side_of(label: str) -> str | None:
    """positive or negative by the answer's words ("Somewhat better", "Notable increase"); None for the middle."""
    found = [side for side, words in SIDE_WORDS.items() if words.search(label)]
    return found[0] if len(found) == 1 else None


def ranked(label: str) -> bool:
    """An answer that may be called the top one: not None/Other/Don't know."""
    return not (NOT_RANKED.match(label) or NONE_LIKE.match(label))


@functools.lru_cache(maxsize=4096)
def concept(index, published: Path, key: str) -> dict | None:
    """What V2 knows of one concept: wording, analyst name, waves with codes, and from its newest wave the answer shape,
    answers, grid rows and the scale's sides. None when no wave of it can be read."""
    waves = codes_of(index).get(key)
    doc = index.docs.get(key)
    if not waves or not doc:
        return None
    question = next((q for _, sid, code in reversed(waves) if (q := question_in(people(published, sid), code))), None)
    if question is None:
        return None
    answers, rows = labels_of(question)
    shape = shape_of(question)
    sides = {a: side_of(a) for a in answers} if shape != "multi" else {}
    country = index.waves[waves[-1][1]].get("country") or ("CN" if doc["family"].endswith("CN") else "US")
    return {"key": key, "text": doc["text"], "name": doc.get("name") or "", "family": doc["family"], "study": doc["study_type"], "country": country,
            "area": doc.get("area", ""), "waves": waves, "shape": shape, "answers": answers, "rows": rows,
            "scale": sum(1 for s in sides.values() if s == "positive") >= 1 and sum(1 for s in sides.values() if s == "negative") >= 1,
            "sides": sides}


def followers(index, published: Path, key: str) -> list[tuple[str, str]]:
    """Questions asked only of people who gave one answer here (the wave's skip rules, waves/<id>/logic.json.gz):
    (their concept key, that answer). TF6 "how have you changed…" follows TF5 "Yes"."""
    info = concept(index, published, key)
    if not info:
        return []
    _, sid, code = info["waves"][-1]
    path = published / "waves" / str(sid) / "logic.json.gz"
    if not path.exists():
        return []
    rules = people_of(path).get("questions", {})
    question = question_in(people(published, sid), code)
    out = []
    for child, rule in rules.items():
        found = re.fullmatch(rf"\(\s*{re.escape(code)}\.r(\d+)\s*\)", rule.strip(), re.I)
        if not found or question is None:
            continue
        number = int(found[1])
        answer = next((clean(r[4]) for r in question["rows"] if r[3] == number), None)
        child_key = key_of_code(index).get((sid, child.lower()))
        if answer and child_key:
            out.append((child_key, answer))
    return out


def group_mask(found: dict, size: int, population: list[dict], sid: int, index) -> np.ndarray:
    """Who is in the population, one wave: every condition met. A condition is a cut's members ({cut, members}) or
    an answer of another concept in the same wave ({key, answers})."""
    among = np.ones(size, bool)
    for cond in population:
        if "cut" in cond:
            cut = found["cuts"].get(cond["cut"], {})
            among &= np.logical_or.reduce([bit_mask(cut.get(m), size) for m in cond["members"]] or [np.zeros(size, bool)])
        else:
            code = next((c for _, s, c in codes_of(index).get(cond["key"], []) if s == sid), None)
            question = question_in(found, code) if code else None
            if question is None:
                return np.zeros(size, bool)
            shape = shape_of(question)
            wanted = {a.lower() for a in cond["answers"]}
            hits = [bit_mask(question["bits"].get(f"{r[0]},{r[1]}"), size) for r in question["rows"]
                    if answer_of(r, shape).lower() in wanted]
            among &= np.logical_or.reduce(hits) if hits else np.zeros(size, bool)
    return among


def tally(found: dict, question: dict, among: np.ndarray, weighted: bool, base_all: bool, row: str | None = None) -> dict:
    """One wave's counts: each answer's people, those asked, and 'any' (anyone choosing a rankable answer of a
    choose-any list). base_all: a share of everyone in the population, not of those asked (a question asked only of
    some, read as a share of all adults)."""
    size = size_of(found)
    weight = np.asarray(found["weights"], float) if weighted and "weights" in found else np.ones(size)
    shape = shape_of(question)
    rows = [r for r in question["rows"] if (r[0] or r[1]) and (row is None or clean(r[2]).lower() == row.lower())]
    bits = {f"{r[0]},{r[1]}": bit_mask(question["bits"].get(f"{r[0]},{r[1]}"), size) for r in rows}
    if shape == "multi" and "0,0" in question["bits"]:
        asked = bit_mask(question["bits"]["0,0"], size)
    else:
        asked = np.logical_or.reduce(list(bits.values())) if bits else np.zeros(size, bool)
    base = (np.ones(size, bool) if base_all else asked) & among
    counts: dict[str, float] = {}
    anyone = np.zeros(size, bool)
    for r in rows:
        label = answer_of(r, shape)
        chosen = bits[f"{r[0]},{r[1]}"] & asked & among
        counts[label] = counts.get(label, 0.0) + float(weight[chosen].sum())
        if shape == "multi" and ranked(label):
            anyone |= chosen
    return {"counts": counts, "any": float(weight[anyone].sum()), "base": float(weight[base].sum()), "n": int(base.sum()),
            "asked": int((asked & among).sum()), "everyone": int(among.sum())}


def measure(index, published: Path, key: str, sids: list[int], population: list[dict] | None = None, weighted: bool = False,
            base_all: bool = False, row: str | None = None) -> dict | None:
    """A concept over some waves: each answer's share (period_value policy across waves), 'any', bases and the waves
    used. None when none of the waves asked it of anyone in the population."""
    by_sid = {sid: (d, code) for d, sid, code in codes_of(index).get(key, [])}
    waves = []
    for sid in sids:
        if sid not in by_sid:
            continue
        found = people(published, sid)
        question = question_in(found, by_sid[sid][1])
        if question is None:
            continue
        among = group_mask(found, size_of(found), population or [], sid, index)
        counted = tally(found, question, among, weighted, base_all, row)
        if counted["base"] > 0:
            waves.append({"sid": sid, "date": by_sid[sid][0], **counted})
    if not waves:
        return None
    labels = list(dict.fromkeys(label for w in waves for label in w["counts"]))
    pooled = RULES["period_value"] == "pooled" or len(waves) == 1
    def share(of) -> float:
        if pooled:
            return 100 * sum(of(w) for w in waves) / sum(w["base"] for w in waves)
        return 100 * float(np.mean([of(w) / w["base"] for w in waves]))
    values = {label: share(lambda w, label=label: w["counts"].get(label, 0.0)) for label in labels}
    return {"key": key, "values": values, "any": share(lambda w: w["any"]), "n": sum(w["n"] for w in waves),
            "bases": [(w["date"], w["n"]) for w in waves], "asked": sum(w["asked"] for w in waves),
            "everyone": sum(w["everyone"] for w in waves), "waves": [(w["date"], w["sid"]) for w in waves],
            "counts": {label: sum(w["counts"].get(label, 0.0) for w in waves) for label in labels},
            "method": "one wave" if len(waves) == 1 else ("pooled" if pooled else "mean of waves")}


def net(values: dict[str, float], sides: dict[str, str | None]) -> tuple[float, float, float]:
    """(positive side, negative side, positive minus negative), in points."""
    up = sum(v for a, v in values.items() if sides.get(a) == "positive")
    down = sum(v for a, v in values.items() if sides.get(a) == "negative")
    return up, down, up - down


def waves_between(index, key: str, first: str, last: str) -> list[int]:
    return [sid for d, sid, _ in codes_of(index).get(key, []) if first <= d <= last]


def year_ago(index, key: str, sid: int) -> int | None:
    """The wave a year before this one for this concept: the publish's linked same-week-last-year wave when it asked
    the concept, else the concept's wave nearest 52 weeks back within year_ago_days."""
    from datetime import date, timedelta
    waves = codes_of(index).get(key, [])
    asked = {s for _, s, _ in waves}
    linked = index.waves.get(sid, {}).get("ly_survey_id")
    if linked in asked:
        return linked
    target = date.fromisoformat(index.waves[sid]["wave_date"]) - timedelta(weeks=52)
    near = min(waves, key=lambda w: abs((date.fromisoformat(w[0]) - target).days), default=None)
    return near[1] if near and abs((date.fromisoformat(near[0]) - target).days) <= RULES["year_ago_days"] else None


def prior_wave(index, key: str, sid: int) -> int | None:
    """The concept's wave before this one (the publish's linked prior week when it asked the concept)."""
    waves = codes_of(index).get(key, [])
    linked = index.waves.get(sid, {}).get("prior_survey_id")
    if linked in {s for _, s, _ in waves}:
        return linked
    earlier = [s for d, s, _ in waves if d < index.waves[sid]["wave_date"]]
    return earlier[-1] if earlier else None


def significant(now: dict, before: dict, labels: list[str]) -> bool | None:
    """The ETL's two-proportion test at 95%, only for two single, unweighted waves (independent samples); None otherwise.
    labels: the answers making the share (added up: one-answer questions only), or ["any"] for a list's reach."""
    if len(now["waves"]) != 1 or len(before["waves"]) != 1:
        return None
    if labels == ["any"]:
        a, b = now["any"] * now["n"] / 100, before["any"] * before["n"] / 100
    else:
        a, b = (sum(found["counts"].get(label, 0.0) for label in labels) for found in (now, before))
    return p_value(a, now["n"], b, before["n"]) < 0.05


def months(index, key: str, first: str, last: str) -> list[tuple[str, list[int]]]:
    """The concept's waves in each calendar month between two dates: [("2026-11", [sids]), ...]."""
    out: dict[str, list[int]] = {}
    for d, sid, _ in codes_of(index).get(key, []):
        if first <= d <= last:
            out.setdefault(d[:7], []).append(sid)
    return list(out.items())


def movers(index, published: Path, family: str, study: str, now: tuple[str, str], before: tuple[str, str],
           visible: set[int], weighted: bool = False) -> list[dict]:
    """Every answer of every concept of one family's study asked in both periods, ranked by its change in points
    (config movers: minimum base each period, areas left out, one row per concept). ~55 weekly concepts a month:
    about a second on the dev Mac; the ETL could precompute it if Azure needs."""
    rules = RULES["movers"]
    out = []
    for key, doc in index.docs.items():
        if doc["family"] != family or doc["study_type"] != study or doc.get("area") in rules["leave_out_areas"]:
            continue
        a = [s for s in waves_between(index, key, *now) if s in visible]
        b = [s for s in waves_between(index, key, *before) if s in visible]
        if not a or not b:
            continue
        info = concept(index, published, key)
        if not info or info["shape"] == "grid":
            continue
        x, y = measure(index, published, key, a, weighted=weighted), measure(index, published, key, b, weighted=weighted)
        if not x or not y or x["n"] < rules["minimum_base"] or y["n"] < rules["minimum_base"]:
            continue
        rows = [{"key": key, "answer": label, "now": x["values"][label], "before": y["values"][label], "sid": max(a, key=lambda s: index.waves[s]["wave_date"]),
                 "change": x["values"][label] - y["values"][label], "n": x["n"], "n_before": y["n"]}
                for label in x["values"] if label in y["values"] and ranked(label)]
        rows.sort(key=lambda r: -abs(r["change"]))
        out += rows[:1] if rules["one_row_per_question"] else rows
    return sorted(out, key=lambda r: -abs(r["change"]))
