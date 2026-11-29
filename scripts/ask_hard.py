"""Scores Ask CIP on its hard test set (scripts/ask_hard.yml): multi-step analyst questions with figures worked out from
the raw weekly files by scripts/ask_hard_truth.py.

A case is right when Ask read the right survey question and every expected figure (and, for a test, the change in
points) appears in its answer, points or table, to one decimal; a refusal case is right when Ask gives no figures. It also says whether Ask read the right
survey questions (the plan's codes among the answer's sources). Results are split by what each case combines (`parts`),
so a gap shows where it is. Run by hand before and after any change to Ask's reading (step 1 of the Ask rebuild):
    python scripts/ask_hard.py [--published data/published/current/api/v1] [--out results.json]
"""
import argparse
import gzip
import json
import logging
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ == "__main__":   # quiet when run, never when imported (tests/test_ask_hard.py imports score)
    logging.disable(logging.WARNING)
from api import ask_engine, ask_index, ask_plan, assistant  # noqa: E402


def said(found: dict, table: bool = True) -> set[str]:
    """Every figure the answer shows, as one-decimal text: its sentences and (table=True) its table."""
    text = " ".join(str(found.get(k) or "") for k in ("headline", "answer", "takeaway")) + " " + " ".join(found.get("points") or [])
    shown = {f"{float(x):.1f}" for x in re.findall(r"-?\d+(?:\.\d+)?", text.replace(",", ""))}
    for cells in (found.get("table") or {}).get("rows", []) if table else []:
        shown |= {f"{float(c):.1f}" for c in cells[1:] if isinstance(c, (int, float))}
    return shown


DEMOGRAPHICS = {"D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"}   # gender, age, … state: groups, not what is asked


def codes(plan: dict) -> set[str]:
    """The survey question codes a plan reads (ask, among, groups, steps), not demographics."""
    found = set()

    def walk(node):
        if isinstance(node, dict):
            if "q" in node and node["q"] not in DEMOGRAPHICS:
                found.add(str(node["q"]).upper())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk({k: v for k, v in plan.items() if k != "by"})
    return found


def score(case: dict, found: dict) -> dict:
    if "refuse" in case:
        right = found.get("mode") != "figures"
        return {"right": right, "share": float(right), "pick": None}
    wanted = [f"{r['pct']:.1f}" for r in case["expect"] if r.get("pct") is not None]
    wanted += [f"{r['points']:.1f}" for r in case["expect"] if "points" in r]
    # one figure asked for is the answer's own sentence: Y009 said 68.3% (own and household) with the asked 53.0% only in
    # its table, and was counted right (Gemini's review, 29 Nov 2026); several figures (groups, weeks, a top 3) may be in the table
    shown = said(found, table=len(wanted) > 1) if found.get("mode") == "figures" else set()
    got = sum(w in shown for w in wanted)
    picked = {s.get("qcode", "").upper() for s in found.get("sources") or []}
    pick = bool(codes(case["plan"]) & picked) if codes(case["plan"]) else None   # a demographic breakdown has no code to read
    # a figure found in a table of the wrong question is luck, not an answer (a grid's other row matched once)
    return {"right": bool(wanted) and got == len(wanted) and pick is not False, "share": got / len(wanted) if wanted else 0.0,
            "pick": pick}


def check_engine(cases: list[dict], published: Path) -> None:
    """Every plan through the plan engine, its figures against the raw-file figures: label, share, people and base."""
    ids, wrong, times = ask_engine.surveys(published), [], []
    key = lambda r: (str(r.get("when")), r.get("group"), r.get("label"), r.get("pct"), r.get("n"), r.get("base"), r.get("points"))   # noqa: E731
    for case in (c for c in cases if "plan" in c):
        started = time.perf_counter()
        got = ask_engine.run(case["plan"], published, ids)
        times.append(time.perf_counter() - started)
        if sorted(map(key, got), key=str) != sorted(map(key, case["expect"]), key=str):
            wrong.append(case["id"])
            print(case["id"], "expected", [key(r)[2:6] for r in case["expect"]][:6], "\n     got", [key(r)[2:6] for r in got][:6])
    times.sort()
    print(f"engine: {len(times) - len(wrong)} of {len(times)} plans match the raw files; "
          f"median {times[len(times) // 2] * 1000:.1f} ms, slowest {times[-1] * 1000:.1f} ms (first reads include loading files)")


def check_filler(cases: list[dict], index, visible: set[int], published: Path, out: Path | None) -> None:
    """Each question's plan from the plan filler, run on the plan engine: right when every expected figure comes out."""
    ids, results, by_part, times = ask_engine.surveys(published), [], defaultdict(lambda: [0, 0]), []
    for case in (c for c in cases if "plan" in c):
        started = time.perf_counter()
        plan = ask_plan.fill(case["question"], index, visible, ids)
        rows = ask_engine.run(plan, published, ids) if plan else []
        times.append(time.perf_counter() - started)
        shown = {f"{r[k]:.1f}" for r in rows for k in ("pct", "points") if r.get(k) is not None}
        wanted = [f"{r[k]:.1f}" for r in case["expect"] for k in ("pct", "points") if r.get(k) is not None]
        right = bool(wanted) and all(w in shown for w in wanted)
        results.append({"id": case["id"], "right": right, "question": case["question"], "plan": plan, "want": case["plan"]})
        for part in case.get("parts", []):
            by_part[part][0] += right
            by_part[part][1] += 1
    times.sort()
    print(f"filler + engine: {sum(r['right'] for r in results)} of {len(results)} right; median {times[len(times) // 2] * 1000:.0f} ms, "
          f"slowest {times[-1] * 1000:.0f} ms; no plan for {sum(r['plan'] is None for r in results)}")
    for part, (good, total) in sorted(by_part.items(), key=lambda x: -x[1][1]):
        print(f"  {part:16} {good:3} of {total:3}")
    if out:
        out.write_text(json.dumps(results, indent=1, default=str))


def check_candidates(cases: list[dict], index, visible: set[int], ids: dict) -> None:
    """How often the plan reader's candidates hold every survey question a plan needs, and in how many candidates."""
    held, sizes, times = 0, [], []
    plans = [c for c in cases if "plan" in c and codes(c["plan"])]
    for case in plans:
        started = time.perf_counter()
        found = ask_plan.candidates(case["question"], index, visible, ids)
        times.append(time.perf_counter() - started)
        missing = codes(case["plan"]) - {c.upper() for h in found for c in [h["qcode"], *h.get("codes", [])]}   # EAT9 is GP1 asked earlier
        held += not missing
        sizes.append(len(found))
        if missing:
            print(case["id"], "missing", sorted(missing))
    times.sort()
    print(f"candidates hold every needed question for {held} of {len(plans)} plans; {sorted(sizes)[len(sizes) // 2]} candidates "
          f"(median), median {times[len(times) // 2] * 1000:.0f} ms, slowest {times[-1] * 1000:.0f} ms")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--published", type=Path, default=ROOT / "data" / "published" / "current" / "api" / "v1")
    ap.add_argument("--cases", type=Path, default=ROOT / "scripts" / "ask_hard.yml")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--engine", action="store_true", help="check the plan engine (api/ask_engine.py) on every plan instead of Ask")
    ap.add_argument("--filler", action="store_true", help="score the plan filler (api/ask_plan.py fill) run through the plan engine")
    ap.add_argument("--candidates", action="store_true", help="check that the plan reader's candidates (api/ask_plan.py) hold every question a plan needs")
    args = ap.parse_args()
    cases = yaml.safe_load(args.cases.read_text())
    if args.engine:
        return check_engine(cases, args.published)
    waves = json.loads(gzip.decompress((args.published / "waves.json.gz").read_bytes()))
    index = ask_index.Index(args.published / "questions", waves)
    index.add_vectors()
    visible = {w["survey_id"] for w in waves}
    if args.candidates:
        return check_candidates(cases, index, visible, ask_engine.surveys(args.published))
    if args.filler:
        return check_filler(cases, index, visible, args.published, args.out)
    results, by_part, times = [], defaultdict(lambda: [0, 0]), []
    for case in cases:
        started = time.perf_counter()
        found = assistant.answer(case["question"], index, visible, True)
        times.append(time.perf_counter() - started)
        result = {"id": case["id"], "question": case["question"], **score(case, found), "mode": found.get("mode"),
                  "said": (found.get("headline") or found.get("answer") or "")[:240]}
        results.append(result)
        for part in case.get("parts", []):
            by_part[part][0] += result["right"]
            by_part[part][1] += 1
    right = sum(r["right"] for r in results)
    picks = [r["pick"] for r in results if r["pick"] is not None]
    times.sort()
    print(f"{right} of {len(results)} right ({right / len(results):.0%}); figures found {sum(r['share'] for r in results) / len(results):.0%}; "
          f"right question read {sum(picks)} of {len(picks)}; median {times[len(times) // 2] * 1000:.0f} ms, slowest {times[-1] * 1000:.0f} ms")
    for part, (good, total) in sorted(by_part.items(), key=lambda x: -x[1][1]):
        print(f"  {part:16} {good:3} of {total:3}")
    if args.out:
        args.out.write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
