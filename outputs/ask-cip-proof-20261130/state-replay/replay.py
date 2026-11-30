"""Paired offline replay for a single-wave survey share, with contextual filter replacements."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
import gzip
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.request

WORK = Path(__file__).resolve().parent
DATE = "2026-11-23"
FAMILY = "CSI-US"
RETAILERS = ("Amazon", "Walmart", "Costco", "Target")
MEASURES = (("Q4", "food"), ("Q5", "nonfood"))
GENDER = {
    "woman": "Female", "women": "Female", "female": "Female", "female respondents": "Female",
    "man": "Male", "men": "Male", "male": "Male", "male respondents": "Male",
}


@dataclass(frozen=True)
class State:
    key: str
    survey_id: int
    wave_date: str
    option: str
    gender: str | None


def normal(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", s.casefold()))


def query(product: str, retailer: str) -> str:
    return f"What share of US respondents bought {product} products from {retailer} in the survey on 23 November 2026?"


def matrix() -> list[dict]:
    """Freeze the prompts, requested slices, and full exact-cell grader before observing any outputs."""
    cases = []
    for code, product in MEASURES:
        alternate_code, alternate_product = next(m for m in MEASURES if m[0] != code)
        for i, retailer in enumerate(RETAILERS):
            other = RETAILERS[(i + 1) % len(RETAILERS)]
            seed = {"q": query(product, retailer), "code": code, "option": retailer, "gender": None}
            turn = lambda q, g=None, o=retailer: {"q": q, "code": code, "option": o, "gender": g}
            for group, turns in (
                ("gender_replace", [turn("What about women?", "Female"), turn("Same thing, but only men?", "Male")]),
                ("option_after_gender", [turn("For men instead?", "Male"), turn(f"What about {other}?", "Male", other)]),
                ("gender_after_option", [turn(f"Switch to {other} instead.", None, other), turn("What about female respondents?", "Female", other)]),
                ("negative_control", [
                    {"q": f"What about {retailer}'s stock price?", "mode": "none"},
                    {"q": query(alternate_product, retailer), "code": alternate_code, "option": retailer, "gender": None},
                ]),
            ):
                cases.append({"id": f"{code}:{retailer}:{group}", "group": group, "turns": [seed, *turns]})
    return cases


@lru_cache
def compressed(path: Path) -> dict:
    return json.loads(gzip.decompress(path.read_bytes()))


def independent_cell(published: Path, wanted: dict) -> dict:
    """Gold comes directly from the immutable publication. No use of the candidate or incumbent's arithmetic."""
    payload = compressed(published / "questions" / FAMILY / "tracker" / f"{wanted['code']}.json.gz")
    wave, = [i for i, w in enumerate(payload["waves"]) if w[1] == DATE]
    cut, = [i for i, c in enumerate(payload["cuts"]) if c == (["gender", wanted["gender"]] if wanted["gender"] else ["total", "Total"])]
    answer, = [i for i, a in enumerate(payload["answers"]) if a[2] == wanted["option"]]
    cell, = [(n, b) for w, c, a, n, b in zip(*(payload[k] for k in ("w", "c", "a", "n", "b")))
             if (w, c, a) == (wave, cut, answer)]
    n, base = cell
    return {**wanted, "date": DATE, "survey_id": payload["waves"][wave][0], "share": round(100 * n / base, 1), "base": base}


def state_from(reply) -> State | None:
    if reply is None:
        return None
    found = reply["found"]
    scope = found.get("scope") or {}
    plan = found.get("plan") or {}
    verify = found.get("verify") or {}
    sources = found.get("sources") or []
    if (found.get("mode") != "figures" or len(sources) != 1 or len(verify.get("focus", [])) != 1
            or scope.get("waves") != 1 or scope.get("country") != "US" or found.get("weighting", "unweighted") != "unweighted"):
        return None
    src, = sources
    key, survey_id, day = src.get("key"), src.get("survey_id"), src.get("wave_date")
    cuts = plan.get("cuts") or {}
    if not key or not survey_id or not day or cuts not in ({}, {"gender": ["Female"]}, {"gender": ["Male"]}):
        return None
    gender, = cuts.get("gender", [None])
    option, = verify["focus"]
    return State(key, survey_id, day, option, gender)


def interpret(question: str, state: State, labels: list[str]) -> State | None:
    """Resolve only an unambiguous replacement of gender or of one option in the established measure."""
    text = normal(question)
    match = re.fullmatch(r"(?:what about |how about |for |same thing but only |switch to )(.+?)(?: instead)?", text)
    if not match:
        return None
    target = match[1]
    if target in GENDER:
        return replace(state, gender=GENDER[target])
    matched = [label for label in labels if normal(label) == target]
    return replace(state, option=matched[0]) if len(matched) == 1 else None


def execute(question, previous, index, visible, ask_figures):
    """Only model-free inputs used here are the utterance, authorized context, and published question metadata."""
    state = state_from(previous)
    if not state or state.key not in index.docs or state.survey_id not in visible:
        return None
    counts = index.counts(state.key)
    labels = [f"{item}: {label}" if item and item != label else label for item, _, label in counts["answers"]]
    change = interpret(question, state, labels)
    if change is None or labels.count(change.option) != 1:
        return None
    cuts = {"gender": [change.gender]} if change.gender else {}
    plan = {"kind": "share", "when": [{"from": change.wave_date, "to": change.wave_date}], "grain": None, "cuts": cuts}
    fig = ask_figures.compute(counts, plan, {change.survey_id})
    expected_column = ["gender", change.gender] if change.gender else ["total", "Total"]
    if fig["columns"] != [expected_column] or len(fig["periods"]) != 1 or fig["periods"][0]["waves"] != [change.survey_id]:
        return None
    option_id = fig["answers"].index(change.option)
    share, base = float(fig["pct"][0, 0, option_id]), int(fig["bases"][0, 0, option_id])
    if not base or share != share:
        return None
    previous_source = previous["found"]["sources"][0]
    who_label = change.gender or "all respondents"
    headline = f"{change.option}: {share:.1f}% of {who_label} ({base:,} asked), {change.wave_date}."
    return {"mode": "figures", "headline": headline, "answer": headline, "understood": "state prototype",
            "sources": [previous_source], "verify": {"focus": [change.option]}, "suggestions": [],
            "scope": {"waves": 1, "country": "US"}, "weighting": "unweighted", "plan": plan,
            "table": {"rows": [[change.option, share]], "cell_bases": [[base]]}}


def grade(found: dict, wanted: dict) -> list[str]:
    if wanted.get("mode") == "none":
        return [] if found.get("mode") == "none" and not found.get("sources") else ["refusal"]
    if found.get("mode") != "figures":
        return ["no_figures"]
    problems = []
    src = (found.get("sources") or [{}])[0]
    if len(found.get("sources", [])) != 1 or (src.get("family"), src.get("qcode", "").upper(), src.get("survey_id")) != (FAMILY, wanted["code"], wanted["survey_id"]):
        problems.append("source")
    scope = found.get("scope") or {}
    if src.get("wave_date") != wanted["date"] or scope.get("waves") != 1 or scope.get("country") != "US":
        problems.append("period")
    if (found.get("plan") or {}).get("cuts", {}) != ({"gender": [wanted["gender"]]} if wanted["gender"] else {}):
        problems.append("cut")
    if (found.get("verify") or {}).get("focus") != [wanted["option"]]:
        problems.append("option")
    table = found.get("table") or {}
    matching = [
        (row[1:], base)
        for row, base in zip(table.get("rows", []), table.get("cell_bases", []))
        if row[0] == wanted["option"]
    ]
    if matching != [([wanted["share"]], [wanted["base"]])]:
        problems.append("share_or_base")
    return problems


def run(repo: Path, published: Path) -> dict:
    sys.path.insert(0, str(repo))
    os.environ["CIP_ASK_BUDGET_USD"] = "0"
    logging.disable(logging.WARNING)
    tempfile.tempdir = str(WORK)
    outbound = []

    def forbidden(*args, **kwargs):
        outbound.append("blocked")
        raise RuntimeError("Network is off for this replay")

    # Normal offline path. All Ask writes are redirected before the first load or answer.
    urllib.request.urlopen = forbidden
    from api import ask_figures, ask_index, ask_model, ask_portal, assistant
    from shared.core import access
    from shared.data import payloads
    ask_model.call = forbidden
    ask_model.ready = lambda *args, **kwargs: False
    cache = WORK / "cache"
    cache.mkdir(exist_ok=True)
    if ask_model.VECTORS.is_file():
        shutil.copyfile(ask_model.VECTORS, cache / ask_model.VECTORS.name)
    ask_model.SPEND = cache / "spend.json"
    ask_model.READINGS = cache / "readings.json"
    ask_model.VECTORS = cache / ask_model.VECTORS.name
    ask_model.LOGS = cache
    ask_index.LEARNED = assistant.LEARNED = cache / "learned.json"
    waves = [payloads.describe(w) for w in compressed(published / "waves.json.gz")]
    domain = access.rules()["staff"]["domains"][0]
    who = {**access.profile(f"state-proof@{domain}"), "products": ["*"], "features": list(access.rules()["features"])}
    visibility = {w["survey_id"] for w in waves if access.sees(who, w)}
    scope = access.scope(who)
    index = ask_index.Index(published / "questions", waves)
    index.add_vectors()

    def incumbent(q: str, prior):
        prior_answer = prior["found"] if prior else {}
        prior_source = (prior_answer.get("sources") or [{}])[0]
        prior_q = (prior_answer.get("asked_as") or prior_answer.get("corrected") or prior["q"]) if prior else None
        probed = assistant.carry_subject(q, prior_q) if prior_q else None
        portal = ask_portal.answer(probed or q, who, lambda: index)
        if portal is not None:
            return {**portal, **({"asked_as": probed} if probed else {})}
        answer = assistant.ask(q, index, visibility, scope, quick=True, previous=prior_q, previous_key=prior_source.get("key"), market="US")
        return ask_portal.hide_tracker(answer, who)

    results = []
    for case in matrix():
        contexts = {"incumbent": None, "candidate": None}
        for i, turn in enumerate(case["turns"]):
            q = turn["q"]
            wanted = independent_cell(published, turn) if "code" in turn else turn
            results.append({"case": case["id"], "group": case["group"], "turn": i, "q": q, "gold": wanted})
            for branch in contexts:
                prior = contexts[branch]
                prototype = execute(q, prior, index, visibility, ask_figures) if branch == "candidate" and i else None
                found = prototype if prototype else incumbent(q, prior)
                if found.get("mode") == "figures" or found.get("understood") == "portal":
                    contexts[branch] = {"q": q, "found": found}
                source = (found.get("sources") or [{}])[0]
                results[-1][branch] = {
                    "problems": grade(found, wanted), "applied": prototype is not None, "key": source.get("key"),
                    "focus": (found.get("verify") or {}).get("focus"), "cuts": (found.get("plan") or {}).get("cuts"),
                    "headline": found.get("headline"),
                }
    totals = {}
    for group in ("seed", "eligible", "gender_replace", "option_after_gender", "gender_after_option", "negative_control"):
        selected = [r for r in results if (r["turn"] == 0 if group == "seed" else
                    r["turn"] > 0 and (r["group"] != "negative_control" if group == "eligible" else r["group"] == group))]
        totals[group] = {"n": len(selected), "applied": sum(r["candidate"]["applied"] for r in selected)}
        for branch in contexts:
            totals[group][branch] = sum(not r[branch]["problems"] for r in selected)
            totals[group][branch + "_errors"] = dict(Counter(err for r in selected for err in r[branch]["problems"]))
        totals[group]["unchanged"] = sum(
            {k: v for k, v in r["incumbent"].items() if k != "applied"} ==
            {k: v for k, v in r["candidate"].items() if k != "applied"} for r in selected)
    return {"publication": str(published), "code": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "blocked_outbound_attempts": len(outbound), "totals": totals, "turns": results}


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("--repo", type=Path, required=True)
    options.add_argument("--published", type=Path, required=True)
    args = options.parse_args()
    result = run(args.repo.resolve(), args.published.resolve())
    (WORK / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "turns"}, indent=2))
