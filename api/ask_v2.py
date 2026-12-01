"""Ask CIP V2: the controller that answers a question with a typed plan, the published figures and one result.

Who calls it: api/main.py ask_answer (POST /api/v1/ask) when the `ask_v2` switch is on (config/access.yml, or the app
setting CIP_ASK_V2), after the portal guide; scripts/ask_v2_score.py for the release checks. Off by default: the old path
answers until V2 passes its gates (owner's master spec, 1 Dec 2026).

One request: the person's visible waves (access already checked by the caller) → the last turn's plan from the server's
own memory (never from the browser) → a plan (api/ask_v2_plan.py build, or a follow-up patch) → figures for every part of
the plan (api/ask_v2_run.py, here in execute) → a check that every part the plan asked for has a figure → the answer
(api/ask_v2_render.py) → the plan kept for the next turn. No AI model is called; a question the data cannot answer gets
a status that says why (not covered, a forecast, unclear), never a figure from somewhere else.
"""
from __future__ import annotations

import calendar
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from api import ask_v2_plan as plans
from api import ask_v2_render as render
from api import ask_v2_run as run
from api.ask_figures import label_date
from shared.core import access

RULES = run.RULES
STATE_TTL = 2 * 3600        # a conversation's plan is kept two hours after its last turn
STATE_MAX = 5000            # and at most this many conversations per worker (oldest dropped first)
STATES: OrderedDict[str, dict] = OrderedDict()
STATE_LOCK = threading.Lock()


def mode() -> str:
    """on or off: the app setting CIP_ASK_V2, else config/access.yml ask_v2 (YAML reads a bare on/off as true/false)."""
    value = os.environ.get("CIP_ASK_V2", "").strip().lower() or str(access.rules().get("ask_v2", "off")).lower()
    return "on" if value in ("on", "true") else "off"


# ---------------------------------------------------------------- conversation memory (server side, per person)
def remember(owner: str, plan: plans.Plan, version: str, state: str | None = None) -> str:
    with STATE_LOCK:
        now = time.time()
        for key in [k for k, v in STATES.items() if now - v["at"] > STATE_TTL]:
            STATES.pop(key)
        state = state if state in STATES and STATES[state]["owner"] == owner else uuid.uuid4().hex
        STATES[state] = {"owner": owner, "plan": plan.model_dump(), "version": version, "at": now}
        STATES.move_to_end(state)
        while len(STATES) > STATE_MAX:
            STATES.popitem(last=False)
        return state


def recall(owner: str, state: str | None) -> tuple[plans.Plan | None, str | None]:
    """The person's last plan in this conversation and the data version it was answered from; another person's state
    id finds nothing."""
    with STATE_LOCK:
        kept = STATES.get(state or "")
        if not kept or kept["owner"] != owner or time.time() - kept["at"] > STATE_TTL:
            return None, None
        return plans.Plan.model_validate(kept["plan"]), kept["version"]


# ---------------------------------------------------------------- periods to waves
def visible_waves(index, key: str, visible: set[int]) -> list[tuple[str, int]]:
    return [(d, sid) for d, sid, _ in run.codes_of(index).get(key, []) if sid in visible]


def month_waves(waves: list[tuple[str, int]], month: str) -> list[int]:
    return [sid for d, sid in waves if d[:7] == month]


def month_name(month: str) -> str:
    return f"{calendar.month_name[int(month[5:7])]} {month[:4]}"


def period_waves(index, key: str, period: plans.Period, visible: set[int], notes: list[str]) -> tuple[list[int], str]:
    """The waves a period covers for one concept, and its label. A period the concept was not asked in falls back to its
    latest survey, said in a note, never shown as if it were the period asked."""
    waves = visible_waves(index, key, visible)
    if not waves:
        return [], ""
    if period.kind == "latest":
        return [waves[-1][1]], f"the survey of {label_date(waves[-1][0])}"
    if period.kind == "wave":
        before = run.prior_wave(index, key, waves[-1][1])
        return ([before], f"the survey of {label_date(index.waves[before]['wave_date'])}") if before in visible else ([], "")
    if period.kind == "all":
        return [sid for _, sid in waves], f"{label_date(waves[0][0])} to {label_date(waves[-1][0])}"
    inside = [sid for d, sid in waves if period.first <= d <= period.last]
    if inside:
        return inside, period.label
    notes.append(f"Not asked in {period.label}; the latest survey that asked it was {label_date(waves[-1][0])}.")
    return [waves[-1][1]], f"the survey of {label_date(waves[-1][0])}"


def compare_waves(index, key: str, plan: plans.Plan, now: list[int], visible: set[int]) -> tuple[list[int], str]:
    """The waves to compare with: the week before, the same week (or month) a year earlier, or the month before."""
    waves = visible_waves(index, key, visible)
    if not now or plan.compare == "none":
        return [], ""
    last = max(now, key=lambda s: index.waves[s]["wave_date"])
    first_day = min(index.waves[s]["wave_date"] for s in now)
    compare = "prior_period" if plan.compare == "prior_wave" and len(now) > 1 else plan.compare   # a month is compared with the month before
    if compare != plan.compare or compare in ("prior_month", "prior_period"):   # strictly before the weeks counted, never inside them
        earlier = sorted({d[:7] for d, _ in waves if d < first_day and d[:7] < first_day[:7]})
        return (month_waves(waves, earlier[-1]), month_name(earlier[-1])) if earlier else ([], "")
    if plan.compare == "period" and plan.compare_period:
        return [sid for d, sid in waves if plan.compare_period.first <= d <= plan.compare_period.last], plan.compare_period.label
    if plan.compare == "prior_wave":
        sid = run.prior_wave(index, key, last)
        return ([sid], f"the survey of {label_date(index.waves[sid]['wave_date'])}") if sid in visible else ([], "")
    if plan.compare == "year_ago":
        if len(now) == 1:
            sid = run.year_ago(index, key, last)
            return ([sid], f"the survey of {label_date(index.waves[sid]['wave_date'])}") if sid in visible else ([], "")
        month = index.waves[last]["wave_date"][:7]
        earlier = f"{int(month[:4]) - 1}{month[4:]}"
        found = month_waves(waves, earlier)
        return (found, month_name(earlier)) if found else ([], "")
    return [], ""


def missing_months(first: str, last: str, present: set[str]) -> list[str]:
    """Calendar months between two months (YYYY-MM) with no point: never drawn as if observed."""
    y, m, out = int(first[:4]), int(first[5:7]), []
    while f"{y}-{m:02d}" < last:
        if f"{y}-{m:02d}" not in present:
            out.append(month_name(f"{y}-{m:02d}"))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def trend_points(index, key: str, plan: plans.Plan, now: list[int], visible: set[int]) -> list[tuple[str, list[int]]]:
    """The line's points: (label, waves) per month, or per wave for a few weeks; from the period's start for a named
    year or range, else trend_months back from the newest wave."""
    waves = visible_waves(index, key, visible)
    if plan.trend == "none" or not waves:
        return []
    last = waves[-1][0]
    if plan.period.kind in ("year", "range", "all") and plan.period.first:
        first = plan.period.first
    elif plan.period.kind == "all":
        first = waves[0][0]
    else:
        months = int(last[:4]) * 12 + int(last[5:7]) - 1 - plan.trend_months   # arithmetic, not a loop (review: a patch of 10^15 months)
        first = f"{months // 12:04d}-{months % 12 + 1:02d}-01"
    inside = [(d, sid) for d, sid in waves if first <= d <= last]
    if plan.trend == "weekly" or len(inside) <= RULES["weekly_points_up_to"] and plan.period.kind == "range":
        return [(d, [sid]) for d, sid in inside]
    out: dict[str, list[int]] = {}
    for d, sid in inside:
        out.setdefault(d[:7], []).append(sid)
    return list(out.items())


# ---------------------------------------------------------------- figures for a plan
class Facts:
    """Every figure an answer may state, numbered; the answer's text, cards and chart are written from these alone."""

    def __init__(self):
        self.items: list[dict] = []

    def add(self, value: float | None, unit: str, what: str, **about) -> dict | None:
        if value is None:
            return None
        fact = {"id": f"F{len(self.items) + 1}", "value": value, "unit": unit, "what": what, **about}
        self.items.append(fact)
        return fact


def headline(metric: plans.Metric, info: dict, found: dict) -> float | None:
    """A metric's one figure: the named answers' share, the scale's net, or 'any' of a list."""
    if found is None:
        return None
    if metric.measure == "reach":
        return found["any"]
    if metric.measure == "net":
        return run.net(found["values"], info["sides"])[2]
    if metric.answers and (info["shape"] != "multi" or len(metric.answers) == 1):   # one side of a scale, or one list answer
        return sum(found["values"].get(a, 0.0) for a in metric.answers)
    return None   # several answers of a list are never added up: each is its own figure


def execute(plan: plans.Plan, index, published: Path, visible: set[int]) -> dict:
    """Every figure the plan needs, as facts, with the waves, bases and periods each comes from."""
    facts, notes = Facts(), []
    result = {"plan": plan, "facts": facts, "notes": notes, "metrics": [], "sources": []}
    if plan.intent == "movers":
        return movers(plan, index, published, visible, result)
    for metric in plan.metrics:
        info = run.concept(index, published, metric.key)
        if not info:
            continue
        population = [p for p in plan.population] + metric.among
        now, label = period_waves(index, metric.key, plan.period, visible, notes)
        if not now:
            continue
        if plan.period.kind == "latest" and plan.population and plan.origins.get("period") == "default":
            sizes = run.measure(index, published, metric.key, now, population, plan.weighted, metric.base == "all")
            if sizes and sizes["n"] < RULES["small_group_base"]:   # a small group: the latest month, said so
                month = index.waves[now[0]]["wave_date"][:7]
                now, label = month_waves(visible_waves(index, metric.key, visible), month), month_name(month)
                notes.append(f"Only {sizes['n']} {population_name(plan)} answered in the latest survey, so the figures cover {label}.")
        if plan.period.kind == "year" and plan.intent != "compare_time" and plan.period.first[:4] == plans.anchor_of(index, info["family"])[:4]:
            now, label = [max(now, key=lambda sid: index.waves[sid]["wave_date"])], ""   # "on Halloween this year": the latest reading
            label = f"the survey of {label_date(index.waves[now[0]]['wave_date'])}"
        if plan.period.kind == "year" and plan.intent == "compare_time":   # "this year": the latest month against the one before
            month = max(index.waves[s]["wave_date"] for s in now)[:7]
            now, label = month_waves(visible_waves(index, metric.key, visible), month), month_name(month)
        found = run.measure(index, published, metric.key, now, population, plan.weighted, metric.base == "all")
        if found is None:
            continue
        entry = {"metric": metric, "info": info, "now": found, "label": label}
        about = {"key": metric.key, "period": label, "base": found["n"], "dates": [d for d, _ in found["waves"]],
                 "population": population_name(plan) if plan.population else "", "method": found["method"]}
        if metric.measure in ("share", "reach", "net"):
            entry["fact"] = facts.add(headline(metric, info, found), "pts" if metric.measure == "net" else "%",
                                      metric.label or ", ".join(metric.answers) or info["name"], **about)
        if metric.measure in ("net", "distribution") or info["shape"] == "single" and metric.measure == "share":
            entry["answers"] = [facts.add(found["values"].get(a), "%", a, **about) for a in info["answers"] if a in found["values"]]
            if info["scale"]:
                up, down, _ = run.net(found["values"], info["sides"])
                entry["sides"] = (facts.add(up, "%", "better side", **about), facts.add(down, "%", "worse side", **about))
        if metric.measure == "rank" or (metric.measure == "share" and info["shape"] == "multi"):
            named = set(metric.answers) if len(metric.answers) > 1 else None   # "Walmart and Target": those two only
            entry["ranking"] = sorted((facts.add(v, "%", a, **about) for a, v in found["values"].items()
                                       if run.ranked(a) and (named is None or a in named)), key=lambda f: -f["value"])
        if metric.measure == "grid_net":   # each row: the named options' share, else the scale's net
            options = [a for a in metric.answers if a in info["answers"]]
            rows = []
            for row in ([a for a in metric.answers if a in info["rows"]] or info["rows"]):
                cell = run.measure(index, published, metric.key, now, population, plan.weighted, False, row)
                if not cell:
                    continue
                here = {**about, "base": cell["n"]}
                if options or not info["scale"]:
                    if not options:   # one answer for every row: the grid's most common answer overall, never each row's own
                        options = [max(info["answers"], key=lambda a: sum((run.measure(index, published, metric.key, now, population, plan.weighted,
                                                                                         False, r) or {"values": {}})["values"].get(a, 0.0) for r in info["rows"]))]
                    chosen = options
                    rows.append({"row": row, "net": facts.add(sum(cell["values"].get(a, 0.0) for a in chosen), "%", f"{row}: {' or '.join(chosen)}", **here),
                                 "options": chosen})
                else:
                    up, down, gap = run.net(cell["values"], info["sides"])
                    rows.append({"row": row, "net": facts.add(gap, "pts", row, **here),
                                 "up": facts.add(up, "%", f"{row}: increased", **here),
                                 "down": facts.add(down, "%", f"{row}: decreased", **here)})
            entry["rows"] = sorted(rows, key=lambda r: -r["net"]["value"])
        before, before_label = compare_waves(index, metric.key, plan, now, visible)
        if before and entry.get("fact") is not None:
            was = run.measure(index, published, metric.key, before, population, plan.weighted, metric.base == "all")
            value = headline(metric, info, was)
            if value is not None:
                entry["before"] = facts.add(value, entry["fact"]["unit"], entry["fact"]["what"], key=metric.key, period=before_label,
                                            base=was["n"], dates=[d for d, _ in was["waves"]], method=was["method"])
                entry["change"] = facts.add(entry["fact"]["value"] - value, "pts", "change", period=f"{label} vs {before_label}")
                labels = ["any"] if metric.measure == "reach" else metric.answers   # the answers the share adds up
                entry["significant"] = None if plan.weighted or metric.measure == "net" or not labels else run.significant(found, was, labels)
        elif before and entry.get("ranking"):   # a ranking: the change for its #1 against the comparable wave
            was = run.measure(index, published, metric.key, before, population, plan.weighted, metric.base == "all")
            top = entry["ranking"][0]
            if was and top["what"] in was["values"]:
                entry["before"] = facts.add(was["values"][top["what"]], "%", top["what"], period=before_label, base=was["n"])
                entry["change"] = facts.add(top["value"] - was["values"][top["what"]], "pts", "change", period=f"{label} vs {before_label}")
                entry["significant"] = run.significant(found, was, [top["what"]]) if not plan.weighted else None
        if plan.group_by and metric.role == "main":
            shown = (["net"] if metric.measure == "net" else ["any"] if metric.measure == "reach" else
                     metric.answers if metric.answers and (info["shape"] == "multi" or len(metric.answers) == 1) else
                     [" or ".join(metric.answers)] if metric.answers else   # one figure: the answers added up, named as such
                     [f["what"] for f in (entry.get("ranking") or sorted(entry.get("answers") or [], key=lambda f: -f["value"]))[:5]])
            entry["groups"] = groups(plan, metric, info, index, published, now, population, facts, about, shown)
        points = trend_points(index, metric.key, plan, now, visible) if metric.role != "detail" else []
        entry["trend"] = []
        entry["covered"] = {d for d, _ in found["waves"]} | set(entry["before"]["dates"] if entry.get("before") and entry["before"].get("dates") else [])
        if points and len(points[0][0]) == 7:
            notes.append("The line shows each month's mean of its weekly shares.")
            gaps = missing_months(points[0][0], points[-1][0], {p for p, _ in points})
            if gaps:
                notes.append(f"No survey asked it in {', '.join(gaps)}; those months are not drawn.")
        for point, sids in points:
            value = headline(metric, info, run.measure(index, published, metric.key, sids, population, plan.weighted, metric.base == "all"))
            entry["covered"] |= {index.waves[sid]["wave_date"] for sid in sids}
            entry["trend"].append((month_name(point)[:3] + " " + point[:4] if len(point) == 7 else label_date(point), value,
                                   f"{point}-15" if len(point) == 7 else point))   # the page draws a real time axis (mid-month)
        result["metrics"].append(entry)
        result["sources"].append(source(index, info, found))
    if plan.status == "not_covered" and plan.options:   # the closest question's own figure, named first
        first = plans.Metric(**plan.options[0]["patch"]["metrics"][0])
        info = run.concept(index, published, first.key)
        now, label = period_waves(index, first.key, plans.Period(), visible, notes)
        found = run.measure(index, published, first.key, now) if now else None
        if info and found:
            result["closest"] = {"info": info, "fact": facts.add(headline(first, info, found), "%", ", ".join(first.answers) or info["name"],
                                                                  key=first.key, period=label, base=found["n"]), "label": label}
            result["sources"].append(source(index, info, found))
    return result


def population_name(plan: plans.Plan) -> str:
    return " and ".join(p.get("name") or ", ".join(p["members"]) for p in plan.population)


def groups(plan, metric, info, index, published, now, population, facts, about, shown: list[str]) -> list[dict]:
    """Each group of the split: its base, whether it is small (config caution_base), and a fact per answer shown
    ("net" for a scale's balance, "any" for a list's reach)."""
    out = []
    sets = [(g["name"], g["members"]) for g in RULES["split_groups"].get(plan.group_by, [])] or \
        [(RULES["group_names"].get(g, g), [g]) for g in group_members(index, published, now[-1], plan.group_by)]
    for name, members in sets:
        found = run.measure(index, published, metric.key, now, population + [{"cut": plan.group_by, "members": members}],
                            plan.weighted, metric.base == "all")
        if found is None:
            continue
        here = {**about, "base": found["n"], "group": name}
        values = {}
        for label in shown:
            value = run.net(found["values"], info["sides"])[2] if label == "net" else found["any"] if label == "any" else \
                (sum(found["values"].get(a, 0.0) for a in metric.answers) if label == " or ".join(metric.answers) and info["shape"] != "multi"
                 else found["values"].get(label))
            if value is not None:
                values[label] = facts.add(value, "pts" if label == "net" else "%", f"{label}, {name}", **here)
        out.append({"group": name, "base": found["n"], "small": found["n"] < RULES["caution_base"], "values": values})
    return out


def group_members(index, published: Path, sid: int, cut: str) -> list[str]:
    found = run.people(published, sid)["cuts"].get(cut, {})
    return [g for g in found if not g.lower().startswith(("prefer", "non-binary"))]


def source(index, info: dict, found: dict) -> dict:
    """The question asked and its base, for the answer's source block."""
    sid = found["waves"][-1][1]
    code = next((c for _, s, c in info["waves"] if s == sid), "")
    return {"id": info["key"], "key": info["key"], "survey_id": sid, "wave_date": index.waves[sid]["wave_date"], "qcode": code,
            "question": info["text"], "name": info["name"], "family": info["family"], "waves": len(found["waves"]),
            "base": found["n"], "bases": found["bases"], "link": f"/w/{sid}/questions/{code}"}


def movers(plan, index, published, visible, result) -> dict:
    """What changed most: every weekly question asked in both months, ranked by change (config movers)."""
    family = "CSI-US"
    if not plan.period.first:   # "what changed the most since the survey began": the latest month against the one before
        newest = plans.anchor_of(index, family)
        first, last = plans.month_bounds(int(newest[:4]), int(newest[5:7]))
        plan.period = plans.Period(kind="month", first=first, last=last, label=month_name(newest[:7]), origin="default")
    first, last = plan.period.first, plan.period.last
    y, m = int(first[:4]), int(first[5:7])
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    before = plans.month_bounds(py, pm)
    rows = run.movers(index, published, family, "tracker", (first, last), before, visible, plan.weighted)
    facts = result["facts"]
    result["movers"] = [{"row": r, "info": run.concept(index, published, r["key"]),
                         "fact": facts.add(r["change"], "pts", r["answer"], key=r["key"], period=f"{plan.period.label} vs {month_name(f'{py}-{pm:02d}')}",
                                           base=r["n"]),
                         "now": facts.add(r["now"], "%", r["answer"], period=plan.period.label, base=r["n"]),
                         "before": facts.add(r["before"], "%", r["answer"], period=month_name(f"{py}-{pm:02d}"), base=r["n_before"])}
                        for r in rows[:RULES["movers"]["show"]]]
    result["eligible"] = len(rows)
    result["before_label"] = month_name(f"{py}-{pm:02d}")
    return result


# ---------------------------------------------------------------- one request
def answer(question: str, index, published: Path, visible: set[int], who: dict, weighted: bool = False,
           state: str | None = None, patch: dict | None = None, market: str | None = None) -> dict:
    """The answer to one turn, in the page's shape (api/ask_v2_render.py), with the plan, its facts and the state id to
    send back with the next turn."""
    started = time.perf_counter()
    owner = who.get("email", "")
    version = os.path.realpath(published)
    previous, kept_version = recall(owner, state)
    plan = None
    if patch is not None:
        if previous is None and not patch.get("metrics"):
            return render.status_only("needs_clarification", "That follow-up has expired: ask the question again.")
        try:
            plan = plans.apply(plans.Patch.model_validate(patch), previous or plans.Plan())
        except ValueError:   # pydantic's ValidationError: a patch this page never sends
            return render.status_only("needs_clarification", "That follow-up could not be read: ask the question again.")
    elif previous is not None:
        found = plans.follow_up(question, previous, index, published, visible)
        plan = plans.apply(found, previous) if found else None
    if plan is None:   # a new question; "they"/"them" keeps the last turn's survey country (China's people stay China's)
        country = None
        if previous is not None and previous.metrics and re.search(r"\b(they|them|their|those)\b", question, re.I):
            info = run.concept(index, published, previous.metrics[0].key)
            country = info["country"] if info else None
        plan = plans.build(question, index, published, visible, weighted, country or (market if market in ("US", "CN") else None))
    plan.weighted = weighted and access.allows(who, "weighted")
    unknown = [m.key for m in plan.metrics if m.key not in index.docs or visible.isdisjoint(index.docs[m.key]["surveys"])]
    if unknown:   # a patch naming a question this person may not see, or that no longer exists: never computed
        return render.status_only("needs_clarification", "That survey question is not available to you: ask the question again.")
    result = execute(plan, index, published, visible)
    out = render.page(question, result, index)
    out["problems"] = render.problems(out, result)
    if out["problems"] and out["status"] == "answered":
        out["status"] = "partial"
    out["state"] = remember(owner, plan, version, state)
    out["plan"] = plan.model_dump()
    out["seconds"] = round(time.perf_counter() - started, 3)
    if kept_version and kept_version != version:
        out.setdefault("layout", {}) and out["layout"]["notes"].append("Newer survey data was published since your last question.")
    return out
