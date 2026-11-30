#!/usr/bin/env python3
"""Recompute the 30 Nov Ask CIP handoff from its original score artifacts, offline.

Run from the repo root with Python 3. Pass --scratch if the handoff's copy moved.
Outputs aggregate counts and timings only. No provider or application imports.
"""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re


SCORES = {
    "pipeline_ai_off": "pipeline-nc.json",
    "round_1_mini": "bake-gpt-5-mini.json",
    "round_1_nano": "bake-gpt-5-nano.json",
    "round_3": "bake3-gpt-5-mini.json",
    "round_4_selected_replay": "bake4-rerun.json",
    "run_5": "bake5-confirm.json",
    "run_6": "bake6-lastround.json",
    "run_7": "bake7-pick.json",
    "gemini_conversations": "bake-gemini-conv.json",
    "gemini_interrupted": "bake-gemini.json",
    "nemotron_partial": "bake3-nemotron-super.rows.jsonl",
}
PAID_HEADER = re.compile(r"AI spend \$([\d.]+) of \$([\d.]+).*?(\d+) turns .*?median ([\d.]+) ms")
HANDOFF_LEDGER_USD = [0.473, 0.407, 0.017, 0.015, 0.052, 0.003, 0.362, 0.324, 0.150, 0.317, 0.348, 0.168, 0.246]
CAP_PREFIX = 205  # Run 6 cutoff documented in status/ask-cip-agent.md.


def rows_of(path):
    data = path.read_text()
    return [json.loads(line) for line in data.splitlines()] if path.suffix == ".jsonl" else json.loads(data)


def row_id(row):
    return row["set"], row["id"], row["turn"]


def path_of(row):
    if row.get("fallback"):
        return "pipeline fallback"
    if row["understood"] in {"portal", "agent", "agent pick"}:
        return row["understood"]
    return "other"


def tally(rows):
    figures = [r for r in rows if r["mode"] == "figures"]
    sure = [r for r in figures if not r["unsure"]]
    return {
        "turns": len(rows), "verdicts": dict(sorted(Counter(r["verdict"] for r in rows).items())),
        "figure_replies": len(figures), "wrong_figure_replies": sum(r["verdict"] == "wrong" for r in figures),
        "sure_figure_replies": len(sure), "sure_wrong": sum(r["verdict"] == "wrong" for r in sure),
        "diagnostic_untraced": sum(bool(r["untraced"]) for r in figures),
        "diagnostic_untraced_scored_right": sum(bool(r["untraced"]) and r["verdict"] == "right" for r in figures),
    }


def splits(rows, field):
    return {name: tally([r for r in rows if field(r) == name]) for name in sorted({field(r) for r in rows})}


def paired(before, after):
    left, right = ({row_id(row): row for row in rows} for rows in (before, after))
    common = left.keys() & right.keys()
    labels = {(False, True): "gained", (True, False): "lost", (True, True): "right_both", (False, False): "missed_both"}
    transitions = Counter(labels[(left[key]["verdict"] == "right", right[key]["verdict"] == "right")] for key in common)
    return {"matched_turns": len(common), "different_question_text": sum(left[k]["q"] != right[k]["q"] for k in common),
            **{label: transitions[label] for label in sorted(labels.values())}}


def run_summary(path, rows):
    assert len({row_id(r) for r in rows}) == len(rows), f"Duplicate turn identifiers in {path.name}"
    summary = {"source_file": path.name, **tally(rows), "by_set": splits(rows, lambda r: r["set"]),
               "by_path": splits(rows, path_of)}
    base = path.name.removesuffix(".rows.jsonl").removesuffix(".json")
    terminal = path.with_name(base + ".txt")
    if terminal.exists() and (meter := PAID_HEADER.search(terminal.read_text(errors="replace"))):
        assert int(meter[3]) == len(rows), f"Terminal report disagrees with row count for {path.name}"
        summary.update(metered_usd=float(meter[1]), cap_usd=float(meter[2]), median_ms=float(meter[4]))
    append_log = path.with_suffix(".rows.jsonl")
    if path.suffix == ".json" and append_log.exists():
        summary["append_log_agrees"] = rows_of(append_log) == rows
    return summary


def manager_summary(scratch):
    names = ("results-pipeline", "results-agent-low-before", "results-agent-low", "results-agent-minimal-before-pick",
             "results-agent-minimal")
    result = {}
    for name in names:
        rows = rows_of(scratch / "manager" / (name + ".json"))
        over = [row["n"] for row in rows if (row.get("seconds") or 0) > 20]
        fallback = [row["n"] for row in rows if row.get("path") == "agent fell back"]
        result[name] = {"rows": len(rows), "over_20_seconds_case_numbers": over, "fallback_case_numbers": fallback,
                        "unsupported_case_return_mode": rows[-1]["mode"]}
    return result


def main():
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scratch", type=Path)
    options = parser.parse_args()
    scratch = options.scratch
    if scratch is None:
        status = Path("status/ask-cip-agent.md").read_text()
        scratch = Path(re.search(r"^Scratch: `([^`]+)`", status, re.M)[1])
    paths = {key: scratch / "score" / file for key, file in SCORES.items()}
    runs = {key: rows_of(path) for key, path in paths.items()}
    base, r3, r4, r5, r6, r7 = (runs[k] for k in ("pipeline_ai_off", "round_3", "round_4_selected_replay", "run_5", "run_6", "run_7"))
    assert [row_id(r) for r in r6] == [row_id(r) for r in r7], "Run 6 and run 7 used different turn orders"
    comparisons = {
        "run_5_vs_pipeline": paired(base, r5), "run_5_vs_round_3": paired(r3, r5),
        "selected_round_4_vs_round_3": paired(r3, r4), "run_6_first_205_vs_run_5": paired(r5, r6[:CAP_PREFIX]),
        "run_6_first_205_vs_pipeline": paired(base, r6[:CAP_PREFIX]), "run_7_first_205_vs_run_6": paired(r6[:CAP_PREFIX], r7[:CAP_PREFIX]),
    }
    selected = comparisons["selected_round_4_vs_round_3"]
    manager_spend = json.loads((scratch / "manager" / "spend.json").read_text())
    print(json.dumps({
        "runs": {key: run_summary(path, runs[key]) for key, path in paths.items()}, "paired": comparisons,
        "round_4_imputed_not_observed": tally(r3)["verdicts"]["right"] + selected["gained"] - selected["lost"],
        "cutoff_is_from_handoff": CAP_PREFIX,
        "cap_slices": {"run_6_first_205": splits(r6[:CAP_PREFIX], path_of), "run_6_last_66": splits(r6[CAP_PREFIX:], path_of),
                       "run_7_first_205": splits(r7[:CAP_PREFIX], path_of)},
        "manager": manager_summary(scratch), "manager_spend_meter": {k: manager_spend[k] for k in ("usd", "calls")},
        "handoff_ledger_arithmetic_usd": round(sum(HANDOFF_LEDGER_USD), 3),
    }, indent=2))


if __name__ == "__main__":
    main()
