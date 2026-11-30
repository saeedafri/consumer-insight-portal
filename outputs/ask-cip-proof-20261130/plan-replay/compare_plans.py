"""Pair exact replay of supplied survey plans with the no-AI scorer from this checkout."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

import yaml


SETS = ("hard", "heldout", "heldout2")
ROW_FIELDS = ("when", "group", "label", "pct", "n", "base", "points", "p")


def cells(rows):
    return Counter(tuple(row.get(name) for name in ROW_FIELDS) for row in rows)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan_codes(value):
    if isinstance(value, dict):
        here = {value["q"].upper()} if isinstance(value.get("q"), str) else set()
        return here.union(*(plan_codes(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(plan_codes(v) for v in value))
    return set()


def recall(question, plan, index, visible, ids, case_module):
    needed = plan_codes(plan) - set(case_module.DEMOGRAPHICS)
    if not needed:
        return None
    hits = case_module.candidates(question, index, visible, ids)

    def codes(candidates):
        return {c.upper() for hit in candidates for c in (hit["qcode"], *hit.get("codes", []))}

    prompt = hits[:case_module.AI_CANDIDATES]
    return {
        "required_codes": sorted(needed), "candidate_count": len(hits),
        "missing_from_candidate_union": sorted(needed - codes(hits)),
        "missing_from_planner_top_k": sorted(needed - codes(prompt)),
        "planner_top_k": case_module.AI_CANDIDATES,
        "passes_paid_plan_trigger": bool(case_module.MAY_JOIN.search(question)),
    }


def compare(records):
    planned = [r for r in records if r["supplied_plan"]]
    refusals = [r for r in records if not r["supplied_plan"]]
    baseline_right = lambda r: r["baseline_verdict"] == "right"
    recall_rows = [r for r in planned if r.get("candidate_recall") is not None]
    misses_with_recall = [r for r in recall_rows if not baseline_right(r)]

    def coverage(rows):
        return {
            "measured_cases": len(rows),
            "candidate_union_has_all_codes": sum(not r["candidate_recall"]["missing_from_candidate_union"] for r in rows),
            "planner_top_k_has_all_codes": sum(not r["candidate_recall"]["missing_from_planner_top_k"] for r in rows),
            "passes_paid_plan_trigger": sum(r["candidate_recall"]["passes_paid_plan_trigger"] for r in rows),
            "no_candidate_union": [r["id"] for r in rows if r["candidate_recall"]["missing_from_candidate_union"]],
            "missing_in_top_k": [r["id"] for r in rows if r["candidate_recall"]["missing_from_planner_top_k"]],
        }

    return {
        "cases": len(records),
        "baseline_right_all": sum(map(baseline_right, records)),
        "planned_cases": len(planned),
        "baseline_right_on_plans": sum(map(baseline_right, planned)),
        "supplied_plans_exact": sum(r["exact"] for r in planned),
        "expected_rows": sum(r["expected_rows"] for r in planned),
        "paired": {
            "both_pass": sum(baseline_right(r) and r["exact"] for r in planned),
            "baseline_only": sum(baseline_right(r) and not r["exact"] for r in planned),
            "supplied_plan_only": sum(not baseline_right(r) and r["exact"] for r in planned),
            "neither_pass": sum(not baseline_right(r) and not r["exact"] for r in planned),
        },
        "baseline_plan_misses": dict(Counter(
            r["baseline_problems"][0].split(":", 1)[0] if r["baseline_problems"] else "unclassified"
            for r in planned if not baseline_right(r)
        )),
        "refusal_cases": len(refusals),
        "baseline_correct_on_refusals": sum(map(baseline_right, refusals)),
        "refusal_verdicts": dict(Counter(r["baseline_verdict"] for r in refusals)),
        "candidate_recall_all_plans": coverage(recall_rows) if recall_rows else None,
        "candidate_recall_baseline_misses": coverage(misses_with_recall) if recall_rows else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--published", type=Path, required=True, help="Pinned publication api/v1 directory")
    parser.add_argument("--baseline", type=Path, required=True, help="AI-off scripts/ask_score.py output on the same snapshot")
    parser.add_argument("--prior-baseline", type=Path, help="Optional scoreboard to compare with the rerun")
    parser.add_argument("--raw-dir", type=Path, help="Optional folder of original Forsta Excel workbooks")
    parser.add_argument("--candidate-recall", action="store_true", help="Also measure the local combined planner's candidate recall")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    repo, published = args.repo.resolve(), args.published.resolve()
    sys.path.insert(0, str(repo))
    from api import ask_engine

    baseline_list = [r for r in json.loads(args.baseline.read_text()) if r["set"] in SETS]
    baseline = {(r["set"], r["id"], r["turn"]): r for r in baseline_list}
    if len(baseline) != len(baseline_list):
        raise ValueError("Duplicate baseline rows")
    prior = None
    if args.prior_baseline:
        prior = {(r["set"], r["id"], r["turn"]): r for r in json.loads(args.prior_baseline.read_text()) if r["set"] in SETS}
        if prior.keys() != baseline.keys():
            raise ValueError("Prior and rerun baseline identifiers differ")

    raw_waves = None
    if args.raw_dir:
        from scripts import ask_hard_truth
        raw_waves = ask_hard_truth.load(args.raw_dir)
        if not raw_waves:
            raise ValueError(f"No matching workbooks in {args.raw_dir}")

    ids = ask_engine.surveys(published)
    if args.candidate_recall:
        from api import ask_index, ask_model, ask_plan
        from scripts.ask_golden import add_isolated_vectors

        # Match the offline scoreboard. Missing local assets must not trigger an external fallback.
        ask_model.embed_elsewhere = lambda *a, **k: None
        waves = json.loads(gzip.decompress((published / "waves.json.gz").read_bytes()))
        index = ask_index.Index(published / "questions", waves)
        add_isolated_vectors(index)
        if index.vectors is None:
            raise RuntimeError("No local semantic index vectors were built")
        visible = {w["survey_id"] for w in waves}

    records = []
    all_case_files = {}
    for dataset in SETS:
        path = repo / "scripts" / f"ask_{dataset}.yml"
        all_case_files[dataset] = {"path": str(path), "sha256": digest(path)}
        for case in yaml.safe_load(path.read_text()):
            key = dataset, case["id"], 1
            base = baseline.pop(key)
            if case["question"] != base["q"]:
                raise ValueError(f"Baseline wording differs for {key}")
            has_plan = "plan" in case
            if has_plan == ("refuse" in case):
                raise ValueError(f"Expected either one plan or a refusal for {key}")
            planned = {
                "set": dataset, "id": case["id"], "question": case["question"],
                "supplied_plan": has_plan, "baseline_verdict": base["verdict"],
                "baseline_problems": base["problems"], "baseline_source": base.get("key"),
                "baseline_path": base.get("understood"),
                "prior_baseline_equal": prior[key] == base if prior is not None else None,
            }
            if has_plan:
                wanted = cells(case["expect"])
                if raw_waves is not None:
                    planned["fresh_excel_exact"] = cells(ask_hard_truth.run(case["plan"], raw_waves)) == wanted
                started = perf_counter()
                rows = ask_engine.run(case["plan"], published, ids)
                actual = cells(rows)
                planned.update(exact=actual == wanted, expected_rows=wanted.total(), actual_rows=actual.total(),
                               elapsed_ms=round((perf_counter() - started) * 1000, 4),
                               missing_rows=list((wanted - actual).elements()), extra_rows=list((actual - wanted).elements()))
                if args.candidate_recall:
                    planned["candidate_recall"] = recall(case["question"], case["plan"], index, visible, ids, ask_plan)
            records.append(planned)
    if baseline:
        raise ValueError(f"Unpaired baseline rows: {sorted(baseline)}")

    report = {
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "repo_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
        "checkout_inputs": {str(path): digest(repo / path) for path in ("api/ask_engine.py", "api/assistant.py", "scripts/ask_score.py")},
        "publication": str(published), "publication_wave_index_sha256": digest(published / "waves.json.gz"),
        "baseline_path": str(args.baseline.resolve()), "baseline_sha256": digest(args.baseline),
        "prior_baseline_path": str(args.prior_baseline.resolve()) if args.prior_baseline else None,
        "prior_baseline_differences": [r["id"] for r in records if r["prior_baseline_equal"] is False],
        "case_files": all_case_files, "oracle_comparison_fields": ROW_FIELDS,
        "label_origin": "Checked-in expect rows generated from raw Forsta Excel by scripts/ask_hard_truth.py",
        "fresh_excel_recount": str(args.raw_dir.resolve()) if args.raw_dir else None,
        "baseline_definition": "AI-off Ask CIP replay scored by scripts/ask_hard.score using figure membership and source overlap; not exact cell equality",
        "comparison_scope": "Supplied plans skip question interpretation/retrieval and answer formatting. Refusals have no supplied plan.",
        "candidate_recall_scope": "Local combined planner's catalog code recall, including aliases and non-demographic codes from filters and groups. It does not verify options, wave-level availability, the final paid prompt, or the branch taken by the offline baseline." if args.candidate_recall else None,
        "overall": compare(records),
        "by_set": {dataset: compare([r for r in records if r["set"] == dataset]) for dataset in SETS},
        "records": records,
    }
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps({k: report[k] for k in ("overall", "by_set", "prior_baseline_differences")}, indent=2))


if __name__ == "__main__":
    main()
