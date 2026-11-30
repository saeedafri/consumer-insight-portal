"""Ask CIP's final-answer score: every labelled question set asked the way the Ask page asks it, and every answer
scored on what an analyst would check. The page's steps are api/main.py ask_answer: the portal guide first, then
api/assistant.py ask, with a follow-up sent alongside the turn before it, as frontend/src/screens/Ask.tsx sends it. The
analyst's checks are the survey question, the weeks, the group, and whether every figure in its sentences is held by
its own table, chart or tiles. The AI is off and blocked, so a run costs nothing.

    python scripts/ask_score.py                          # every set (about 1,000 turns, a few minutes)
    python scripts/ask_score.py --sets natural real      # some sets
    python scripts/ask_score.py --out score.json         # every turn, to compare two runs
    python scripts/ask_score.py --published /Volumes/cip-cs/published/current/api/v1
    python scripts/ask_score.py --sets natural --agent gpt-5-mini --cap 0.30   # the AI agent instead (spends, capped)

With --agent each turn is answered as the Ask page answers it with the agent on (api/main.py ask_answer): the portal guide
first, then the agent within AGENT_SECONDS, then Ask's own path whenever the page would not show the agent's answer
(api/main.py agent_kept), its own history and memory sent through the API's own functions (agent_turn).

The report shows the combined score and separates portal, agent and pipeline replies. The key number is confident-but-wrong:
of the answers given as sure (the instant path, no AI check asked for), how many
are wrong. It decides which question groups may keep an instant answer once the AI agent becomes Ask's core (the LLM
council of 30 Nov 2026). Sets: natural (scripts/ask_natural.yml: slang, loose periods, follow-ups, the owner's chats),
conversations (scripts/ask_conversations.yml: held-out follow-up chats, never tuned on),
the golden-format sets scored by scripts/ask_golden.py's rule, and the hard sets scored by scripts/ask_hard.py's.
Figures an answer states but does not show are listed apart: Ask's code computes them (a comparison with an earlier
wave), while an AI-written answer must have none. Run by hand before and after a change to Ask's reading, and on every
model in the agent bakeoff.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import logging
import os
import re
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import ask_golden  # noqa: E402  (each older set keeps its own scoring rule)
import ask_hard  # noqa: E402
from api import ask_agent, ask_index, ask_model, ask_portal, assistant  # noqa: E402
from shared.core import access  # noqa: E402
from shared.data import payloads  # noqa: E402

SETS = ["natural", "conversations", "golden", "fresh", "researched", "real", "dev", "hard", "heldout", "heldout2"]
SHARE = re.compile(r"(?<![\w.$])(\d+(?:\.\d+)?)%")
POINTS = re.compile(r"(?<![\w.$])[+-]?(\d+(?:\.\d+)?) (?:pts|points?)\b")
OF_BASE = re.compile(r"(\d[\d,]*) of (\d[\d,]*) (?:respondents|people|adults)")
QUOTED = re.compile(r"“[^”]*”|\"[^\"]*\"")
WAVE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2} \w{3} \d{4}")   # a table column that is a wave's date
# a label's group (scripts/ask_natural.yml `group`) in the words an answer may use, the published cut labels included
GROUP_WORDS = {"women": ("women", "woman", "female"), "men": ("men", "man", "male"), "gen z": ("gen z", "genz", "gen-z", "generation z"),
               "millennials": ("millennials", "millennial"), "gen x": ("gen x", "genx", "gen-x"), "boomers": ("boomers", "boomer")}


def held(found: dict) -> tuple[list[float], list[set[int]], set[int]]:
    """What an answer's own data holds: its shares, the rows and columns a gap in points is taken within (in tenths),
    and its bases. The data is the table, the charts and the tiles (a portal answer's figures)."""
    layout = (found.get("layout") or {}).get("chart") or {}
    blocks = [[row[1:] for row in (found.get("table") or {}).get("rows", [])],
              [s.get("data", []) for s in (found.get("chart") or {}).get("series", [])],
              [s.get("data", []) for s in layout.get("series", [])]]
    lines = [[v for v in line if isinstance(v, (int, float))] for block in blocks for line in (*block, *zip(*block))]
    # a net is two answers of one wave added ("38.4% worse" = much + somewhat worse); a wave's answers are a short line
    lines = [line + [a + b for i, a in enumerate(line) for b in line[i + 1:]] if len(line) <= 40 else line for line in lines]
    tiles = " ".join(f"{t.get('value', '')} {t.get('note', '')}" for t in found.get("tiles") or [])
    shares = [v for line in lines for v in line] + [float(x) for x in SHARE.findall(tiles)]
    table, chart = found.get("table") or {}, found.get("chart") or {}
    bases = {*table.get("bases", []), *(b for row in table.get("cell_bases", []) for b in row),
             *((chart.get("bases") or {}).values() if isinstance(chart.get("bases"), dict) else []),
             (found.get("scope") or {}).get("base"), *(int(m.replace(",", "")) for _, m in OF_BASE.findall(tiles))}
    return shares, [{round(v * 10) for v in line} for line in lines], bases


def prose(found: dict) -> str:
    """The sentences an answer states figures in, without the quoted wording and the answer and column labels
    (an income band's "$25,000" or a date is not a figure)."""
    layout = found.get("layout") or {}
    text = " ".join([*(str(found.get(k) or "") for k in ("headline", "answer", "takeaway")), *map(str, found.get("points") or []),
                     str(layout.get("lead") or ""), *(str(c.get("value", "")) for c in layout.get("cards", []))])
    table, chart = found.get("table") or {}, found.get("chart") or {}
    labels = [*table.get("head", []), *(row[0] for row in table.get("rows", [])), *chart.get("categories", []),
              *(s.get("name", "") for s in chart.get("series", []))]
    for label in sorted({str(x) for x in labels if re.search(r"\d", str(x))}, key=len, reverse=True):
        text = text.replace(label, " ")
    return QUOTED.sub(" ", text)


def untraced(found: dict) -> list[str]:
    """Figures an answer's sentences state that its own data does not hold: a share, a gap in points, or "n of base"
    (an invented or misread figure). [] for an answer without figures."""
    if found.get("mode") != "figures":
        return []
    shares, lines, bases = held(found)
    text = prose(found)
    missing = [f"{x}%" for x in SHARE.findall(text) if not any(abs(float(x) - s) <= 0.051 for s in shares)]
    for gap in POINTS.findall(text):   # the difference of two rounded figures may be 0.1 off the rounded difference
        step = round(float(gap) * 10)
        if not any(v + step + slack in line for line in lines for v in line for slack in (-1, 0, 1)):
            missing.append(f"{gap} pts")
    for people, base in OF_BASE.findall(text):
        people, base = int(people.replace(",", "")), int(base.replace(",", ""))
        if base not in bases or not any(abs(100 * people / base - s) <= 0.05 + 50 / base for s in shares):
            missing.append(f"{people} of {base}")
    return missing


def key_ok(key: str, expect: list[str]) -> bool:
    """Is a survey question key one the label allows: a key prefix, or with a trailing # that code exactly (Q4#, never Q41)."""
    return any((key == e[:-1] or key.startswith(e)) if e.endswith("#") else key.startswith(e) for e in expect)


def link_of(found: dict) -> str:
    """The page an answer links to: a portal answer's link, or a tracker summary's dashboard."""
    source = (found.get("sources") or [{}])[0]
    return (found.get("link") or {}).get("to") or (source.get("link") if found.get("understood") == "topic" else None) or ""


def check_natural(turn: dict, found: dict, index) -> list[str]:
    """What is wrong with one answer to a scripts/ask_natural.yml turn ([] when right): the survey question (or page),
    the weeks its period asks, and the group."""
    expect, mode = turn["expect"], found.get("mode")
    if "none" in expect:
        return ["question: answered a question no survey asks"] if mode == "figures" else []
    if any(link_of(found).startswith(e[5:]) for e in expect if e.startswith("page:")):
        return []   # a page's own words (mode none) or its figures
    if mode != "figures":
        return ["no answer"]
    key = (found.get("sources") or [{}])[0].get("key") or ""
    if not key_ok(key, [e for e in expect if ":" not in e]):
        return [f"question: {key or link_of(found) or '-'}"]
    problems = []
    cut = turn.get("cut")
    if cut and cut not in ((found.get("plan") or {}).get("cuts") or {}):
        problems.append(f"group: not by {cut}")
    table, chart = found.get("table") or {}, found.get("chart") or {}
    plan = found.get("plan") or {}
    cuts = plan.get("cuts") or {}   # Ask's own path: {cut: groups}; the agent: the cuts it read
    # the agent's table holds every group it read, so only the groups it cited count (plan groups); Ask's own path: all
    shown = " ".join(map(str, [found.get("headline"), found.get("answer"), *plan["groups"]] if "groups" in plan else [
        found.get("headline"), found.get("answer"), *table.get("head", []), *(r[0] for r in table.get("rows", [])),
        *chart.get("categories", []), *(s.get("name") for s in chart.get("series", [])), *(cuts.values() if isinstance(cuts, dict) else cuts)]))
    for group in turn.get("group", []):   # "and among women" must be about women, not merely split by gender
        if not any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", shown, re.I) for w in GROUP_WORDS.get(group, (group,))):
            problems.append(f"group: not about {group}")
    doc, scope, period = index.docs.get(key, {}), found.get("scope") or {}, turn.get("period", "any")
    waves, total, last = scope.get("waves") or 0, doc.get("waves") or 0, doc.get("last")
    newest = date.fromisoformat(last) if last else None
    ends_now = not newest or (scope.get("period") or "").endswith(f"{newest.day} {newest:%b %Y}")
    begins = re.match(r"\d{1,2} \w{3} \d{4}", scope.get("period") or "")
    begins = datetime.strptime(begins.group(), "%d %b %Y").date() if begins else None
    # "over the last year" starts within about 13 months of the question's newest wave, not in 2020
    long_ago = bool(newest and begins and (newest - begins).days > 400)
    if {"all": total > 3 and waves < 0.8 * total, "recent": waves <= 1 or not ends_now, "year": not ends_now or long_ago,
            "latest": not ends_now or waves != 1, "two": waves != 2}.get(period, False):
        problems.append(f"weeks: {waves} of {total} waves for '{period}'")
    return problems


def chart_of(found: dict) -> dict:
    """found with the chart scripts/ask_golden.py's rule reads, made from its own table when it draws none (the AI agent
    answers in words and a table): a line when its columns are waves (two dates or more, or a first and a latest), else
    bars; a series per column, a category per row."""
    if found.get("chart") or not found.get("table"):
        return found
    columns = [str(c) for c in found["table"]["head"][1:]]
    waves = len(columns) > 1 and (sum(bool(WAVE.fullmatch(c)) for c in columns) >= 2 or {"first", "latest"} <= set(columns))
    return {**found, "chart": {"type": "line" if waves else "bar", "categories": [r[0] for r in found["table"]["rows"]],
                               "series": [{"name": c} for c in columns]}}


def check_golden(item: dict, found: dict, countries: dict) -> list[str]:
    """scripts/ask_golden.py's rule for its format (want words, country, chart, trend, cut, top), each problem named by
    what it is about."""
    axis = {"no trend": "weeks", "cut not shown": "group", "no chart": "shape", "no ranked list": "shape", "no answer": "no answer"}
    return [f"{axis.get(p, 'question')}: {p}" for p in ask_golden.score(item, chart_of(found), countries)]


def check_hard(case: dict, found: dict) -> list[str]:
    """scripts/ask_hard.py's rule: the right survey question read and every figure worked out from the raw files shown."""
    result = ask_hard.score(case, found)
    if result["right"]:
        return []
    if "refuse" in case:
        return ["question: answered a question it should decline"]
    if found.get("mode") != "figures":
        return ["no answer"]
    if result["pick"] is False:
        return [f"question: {', '.join(s.get('qcode', '') for s in found.get('sources') or [])}"]
    return [f"figures: {result['share']:.0%} of the expected figures shown"]


def verdict(problems: list[str], found: dict) -> str:
    """right; wrong (figures given, something wrong: the confident miss); asked back; or refused."""
    if not problems:
        return "right"
    return {"figures": "wrong", "choose": "asked back"}.get(found.get("mode"), "refused")


def load(name: str) -> list[dict]:
    """A set's cases as conversations ({id, group, turns}), whatever the file's format."""
    items = yaml.safe_load((ROOT / "scripts" / f"ask_{name}.yml").read_text())
    if "turns" in items[0]:   # natural and conversations are written as conversations already
        return items
    if "question" in items[0]:   # the hard sets: one question each, market read from its words as scripts/ask_hard.py asks
        return [{"id": c["id"], "group": name, "market": None, "turns": [{"q": c["question"], "hard": c}]} for c in items]
    return [{"id": f"{name}/{n}", "group": name, "market": None, "turns": [{"q": i["q"], "golden": i}]} for n, i in enumerate(items, 1)]


def score_line(label: str, rows: list[dict]) -> None:
    """Print how often a set or answer route was right and how often its figure replies were wrong."""
    # a rate of wrong answers counts only the replies that gave figures: a right refusal or a page's own words is no figure
    n = Counter(r["verdict"] for r in rows)
    figured = sum(r["mode"] == "figures" for r in rows)
    print(f"{label:18} {len(rows):5} {n['right']:6} {n['wrong']:6} {n['asked back']:6} {n['refused']:8}   "
          f"{n['wrong']} of {figured} ({n['wrong'] / figured if figured else 0:.1%})")


def report(rows: list[dict]) -> None:
    """The score per set, per answer route, per kind of miss, and every figure its data does not hold."""
    columns = f"{'turns':>5} {'right':>6} {'wrong':>6} {'asked':>6} {'refused':>8}   wrong of figure replies"
    print(f"\n{'set':18} {columns}")
    for name in [*dict.fromkeys(r["set"] for r in rows), "all"]:
        score_line(name, [r for r in rows if name in ("all", r["set"])])
    print(f"\n{'answer route':18} {columns}")
    for route in dict.fromkeys(r["route"] for r in rows):
        score_line(route.replace("_", " "), [r for r in rows if r["route"] == route])
    figured = [r for r in rows if r["mode"] == "figures"]
    print(f"\n{'decided by':16} {'sure?':7} {'figures':>8} {'wrong':>6} {'rate':>6}")
    split = defaultdict(list)
    for r in figured:
        split[(r["understood"], "unsure" if r["unsure"] else "sure")].append(r["verdict"] == "wrong")
    for (how, sure), wrong in sorted(split.items(), key=lambda x: -len(x[1])):
        print(f"{how:16} {sure:7} {len(wrong):8} {sum(wrong):6} {sum(wrong) / len(wrong):6.1%}")
    sure = [r for r in figured if not r["unsure"]]
    sure_wrong = sum(r["verdict"] == "wrong" for r in sure)
    print(f"\nconfident-but-wrong: {sure_wrong} of {len(sure)} figure replies given as sure ({sure_wrong / len(sure) if sure else 0:.1%}); "
          f"all figure replies {sum(r['verdict'] == 'wrong' for r in figured)} of {len(figured)} wrong")
    axes = Counter(p.split(":")[0] for r in rows if r["verdict"] == "wrong" for p in r["problems"])
    print("what the wrong answers got wrong: " + " · ".join(f"{a} {n}" for a, n in axes.most_common()))
    groups = defaultdict(list)
    for r in rows:
        if r["set"] == "natural":
            groups[r["group"]].append(r["verdict"] == "right")
    if groups:
        print("\nnatural set by group (right of turns): " + " · ".join(f"{g} {sum(v)}/{len(v)}" for g, v in sorted(groups.items())))
    shown = [r for r in rows if r["untraced"]]
    print(f"\nanswers stating a figure their own table, chart or tiles do not show: {len(shown)} (Ask's code computes "
          "these, often a comparison with an earlier wave; an AI-written answer must have none)")
    for r in shown[:10]:
        print(f"  {r['id']} turn {r['turn']}: {', '.join(r['untraced'])} ({r['q'][:60]})")


def agent_turn(replies: list[dict], question: str, who: dict, model: str, weighted: bool, market: str | None) -> dict:
    """One question to the AI agent (api/ask_agent.py answer) with the conversation before it, sent as the Ask page sends
    it (frontend/src/screens/Ask.tsx history: the last 8 replies' question, asked_as, key, headline and memory) and read
    as the API reads it (api/main.py read_history and agent_messages), with the case's Weighted switch and market: the
    bakeoff gives the agent the page's memory, no more, and the page's time (api/main.py AGENT_SECONDS). None when the page
    would not show the agent's answer (api/main.py agent_kept: the AI stopped, its refusal, a portal reply, too slow):
    the page then answers with Ask's own path."""
    from api import main
    history = main.read_history([{"question": r["q"], "asked_as": r.get("asked_as"), "key": (r.get("sources") or [{}])[0].get("key"),
                                  "headline": r.get("headline"), "memory": r.get("memory")} for r in replies[-8:]])
    while time.time() < ask_model.REFUSED["until"]:   # a free tier's rate limit pauses the AI: wait it out, never score it
        time.sleep(5)
    asked = ask_agent.answer(main.agent_messages(history, question), who, model=model, weighted=weighted, market=market)
    try:
        found = asyncio.run(asyncio.wait_for(asked, main.AGENT_SECONDS))
    except asyncio.TimeoutError:
        return None
    return found if main.agent_kept(found) else None


def main() -> int:
    """Ask every turn of the chosen sets, score it, print the report and write every turn when asked."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sets", nargs="+", choices=SETS, default=SETS)
    ap.add_argument("--published", type=Path, default=ROOT / "data" / "published" / "current" / "api" / "v1")
    ap.add_argument("--out", type=Path, help="write every scored turn here (JSON)")
    ap.add_argument("--agent", metavar="MODEL", help="answer with the AI agent on this model (gpt-5-mini, gemini-2.5-flash-lite…) "
                                                    "instead of Ask's own path: this spends money, at most --cap")
    ap.add_argument("--cap", type=float, default=0.25, help="the most this run may spend on the AI, in dollars (with --agent)")
    ap.add_argument("--only", type=int, default=0, help="only the first N cases of each set (a quick check)")
    ap.add_argument("--ids", nargs="+", help="only these case ids (a rerun of the cases a run got wrong)")
    ap.add_argument("--pause", type=float, default=0, help="seconds between agent questions, under a free tier's rate limit")
    args = ap.parse_args()
    logging.disable(logging.WARNING)
    folder = tempfile.TemporaryDirectory(prefix="cip-ask-score-")
    ask_index.LEARNED = assistant.LEARNED = Path(folder.name) / "learned.json"   # no AI picks learned elsewhere: the code alone
    blocked = []
    if args.agent:   # the run's own spend file, so its cap is this run's and the portal's month is untouched
        ask_model.SPEND, ask_model.READINGS = Path(folder.name) / "spend.json", Path(folder.name) / "readings.json"
        os.environ["CIP_ASK_BUDGET_USD"] = str(args.cap)   # api/ask_model.py ready() reads it at every call
        from api import main
        tools_index, _ = main.read_ask_index()   # the index the agent's tools search (api/mcp.py search_questions)
        while not getattr(tools_index, "settled", True):   # its meaning vectors load in the background, as on the server
            time.sleep(1)
    else:
        os.environ["CIP_ASK_BUDGET_USD"] = "0"

        def no_ai(path: str, *rest, **options) -> dict:   # quick=True never calls it; this makes $0 a guarantee, not a hope
            blocked.append(path)
            raise RuntimeError("scripts/ask_score.py runs with the AI off")
        ask_model.call = no_ai
    domain = access.rules()["staff"]["domains"][0]
    # staff with every product (api/signin.py) and every page, so an answer is never "not on your plan"
    who = {**access.profile(f"ask-score@{domain}"), "products": ["*"], "features": list(access.rules()["features"])}
    waves = [payloads.describe(w) for w in json.loads(gzip.decompress((args.published / "waves.json.gz").read_bytes()))]
    index = ask_index.Index(args.published / "questions", waves)
    ask_golden.add_isolated_vectors(index)   # the portal's vector cache is never rewritten by a test run
    visible, scope = {w["survey_id"] for w in waves if access.sees(who, w)}, access.scope(who)
    countries = {w["survey_id"]: w.get("country") or "US" for w in waves}
    rows, times = [], []
    for name in args.sets:
        for case in [c for c in load(name) if not args.ids or c["id"] in args.ids][:args.only or None]:
            replies = []
            for number, turn in enumerate(case["turns"], 1):
                last = next((r for r in reversed(replies) if r["mode"] == "figures" or r.get("understood") == "portal"), None)
                previous = last and next(v for v in (last.get("asked_as"), last.get("corrected"), last["q"]) if v is not None)
                previous_key = last and last.get("sources") and last["sources"][0]["key"]
                started = time.perf_counter()
                # as api/main.py ask_answer: the portal guide first, then the agent (agent mode), then Ask's own path
                probe = assistant.carry_subject(turn["q"], previous) if previous else None
                found = ask_portal.answer(probe or turn["q"], who, lambda: index)
                route = "portal_bypass"
                if found is not None:
                    found = {**found, "asked_as": probe} if probe else found
                elif args.agent:
                    time.sleep(args.pause)
                    found = agent_turn(replies, turn["q"], who, args.agent, case.get("weighted", False), case.get("market", "US"))
                    route = "agent_served"
                if found is None:   # no agent, or the page would not show its answer: Ask's own path (AI off here; the page's has its AI check)
                    found = ask_portal.hide_tracker(assistant.ask(turn["q"], index, visible, scope, True, None, previous, previous_key or None,
                                                                  case.get("weighted", False), case.get("market", "US")), who)
                    route = "pipeline_fallback" if args.agent else "pipeline_direct"
                times.append(time.perf_counter() - started)
                replies.append({**found, "q": turn["q"]})
                problems = check_hard(turn["hard"], found) if "hard" in turn else \
                    check_golden(turn["golden"], found, countries) if "golden" in turn else check_natural(turn, found, index)
                figures = untraced(found)
                source = (found.get("sources") or [{}])[0]
                rows.append({"set": name, "id": case["id"], "group": case.get("group", name), "turn": number, "q": turn["q"],
                             "verdict": verdict(problems, found), "problems": problems, "untraced": figures, "route": route,
                             "understood": found.get("understood") or "-", "unsure": bool(found.get("unsure")),
                             "mode": found.get("mode"), "key": source.get("key"), "link": link_of(found),
                             "period": (found.get("scope") or {}).get("period"), "waves": (found.get("scope") or {}).get("waves"),
                             "said": (found.get("headline") or found.get("answer") or "")[:200], "rejected": found.get("rejected"),
                             "tools": [t["name"] for t in found.get("tools", [])], "fallback": route == "pipeline_fallback"})
                if args.out:   # each turn as it is scored, so a run that dies (a usage limit, a crash) keeps its turns
                    with args.out.with_suffix(".rows.jsonl").open("a") as kept:
                        kept.write(json.dumps(rows[-1], default=str) + "\n")
    how = f"agent on {args.agent}, AI spend ${ask_model.spent()['usd']:.4f} of ${args.cap}" if args.agent else \
        f"AI off (calls blocked: {len(blocked)})"
    print(f"Ask CIP final-answer score · {how} · {args.published} · {len(rows)} turns · median {statistics.median(times) * 1000:.0f} ms")
    report(rows)
    if args.out:
        args.out.write_text(json.dumps(rows, indent=1))
    folder.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
