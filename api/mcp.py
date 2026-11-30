"""The portal as an MCP connector: Claude (or any MCP client) searches the question library and reads results,
trends and cross-tabs, as the person whose API key it uses (shared/core/api_keys.py), with that person's access.

Who calls it: api/main.py mounts the router (POST /mcp); api/ask_agent.py runs the same functions (CALLS) for Ask's
agent mode. Streamable HTTP, stateless: each POST /mcp carries one JSON-RPC message and gets one JSON answer. No vector
database: the client's model does the reasoning and calls search_questions (Ask's index, api/ask_index.py: words,
synonyms, typos, plain-English questions and question codes) to find what to read. Connect with, for example:

    claude mcp add --transport http cip https://<portal>/mcp --header "Authorization: Bearer cip_…"
"""
from __future__ import annotations

import bisect
import itertools
import json
import time

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from api import ask_engine, ask_figures, ask_portal
from api.signin import user
from shared.core import access
from etl.serving import CUTS

router = APIRouter()
VERSION = "2025-06-18"
# the most one trend or plan result holds (~1,500 tokens): a model re-sends every result on each later turn, and Q4's
# full history was ~220,000 characters (30 Nov 2026)
RESULT_CHARACTERS = 6000
PAGE = 12          # question_trend: waves shown one by one unless `last` asks for more
PLAN_WAVES = 26    # run_plan: weeks one plan may read (each a ~35 KB respondent file); half a year of the weekly tracker
# run_plan: answers one plan may read over its waves (waves x groups x questions and answers read). The hard test set's
# 127 plans read at most 30; counting a 53-answer list by itself over 26 weeks read ~75,000 in 6.3 s (30 Nov 2026)
PLAN_WORK = 2000
INSTRUCTIONS = ("Coresight Research's Consumer Intelligence Platform: weekly US consumer surveys since 2020 and annual and ad hoc "
                "studies since 2018 (about 400 adults a week). Ask anything with ask; or find questions with search_questions, then read one wave "
                "with question_results, its history with question_trend, or demographic cuts with crosstab. Questions about the portal "
                "itself (methodology, What's new, databanks) go to portal_help; ones joining several questions for the same people "
                "(either/both, among people who…, a funnel) to run_plan. "
                "Figures are unweighted percentages unless weighted=true; cite the survey, wave date and base (n).")

TOOLS = [
    {"name": "ask", "description": "Ask CIP: any question about the surveys in plain words (a share, how many people, "
     "top answers, a trend by wave, 2 weeks, 4 weeks, month, quarter or year, a comparison, a cut such as generation). Returns "
     "the answer, every figure with its base, the chart that fits and the source question, from the surveys only; "
     "\"mode\": \"none\" with the closest questions when no survey question matches.",
     "inputSchema": {"type": "object", "required": ["question"], "properties": {
         "question": {"type": "string", "description": "e.g. 'What share bought from Amazon in all waves?'"}}}},
    {"name": "search_questions", "description": "Find survey questions by topic, words, brand or question code. Plain English works.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {
         "query": {"type": "string", "description": "e.g. 'holiday shopping status', 'GLP-1', 'XM3'"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}}}},
    {"name": "list_waves", "description": "Survey waves, newest first, optionally of one family (e.g. CSI-US).",
     "inputSchema": {"type": "object", "properties": {
         "family": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}},
    {"name": "question_results", "description": "One question in one wave: each answer's % for Total, gender and "
     "generation, the prior week and last year, and whether the change is significant.",
     "inputSchema": {"type": "object", "required": ["survey_id", "qcode"], "properties": {
         "survey_id": {"type": "integer"}, "qcode": {"type": "string"},
         "weighted": {"type": "boolean", "default": False, "description": "Census-weighted (gender, age, region)"}}}},
    {"name": "question_trend", "description": "One question over every wave it was asked in, under any code or wording Ask "
     "joins. summary: per answer its first, latest, highest and lowest % as [date, %, base] and the change in points, over "
     "the waves from start to end (all by default); then the newest `last` of those waves one by one (waves, survey_ids, "
     "bases, series). by: one demographic cut instead of Total. At most ~6,000 characters: answers left out for size are "
     "named in left_out (ask for them with answers); for the waves before the page, call again with end=older_end.",
     "inputSchema": {"type": "object", "required": ["survey_id", "qcode"], "properties": {
         "survey_id": {"type": "integer", "description": "any wave of the family that asked it"}, "qcode": {"type": "string"},
         "last": {"type": "integer", "minimum": 2, "maximum": 300, "default": PAGE, "description": "how many recent waves one by one"},
         "start": {"type": "string", "description": "first wave date, YYYY-MM-DD"},
         "end": {"type": "string", "description": "last wave date, YYYY-MM-DD"},
         "by": {"type": "string", "enum": list(CUTS)},
         "answers": {"type": "array", "items": {"type": "string"}, "description": "only the answers holding these words"},
         "weighted": {"type": "boolean", "default": False, "description": "Census-weighted (gender, age, region), US waves only; waves without weighted figures are left out"}}}},
    {"name": "crosstab", "description": f"One question in one wave by one demographic cut, or two at once. Cuts: {', '.join(CUTS)}.",
     "inputSchema": {"type": "object", "required": ["survey_id", "qcode", "by"], "properties": {
         "survey_id": {"type": "integer"}, "qcode": {"type": "string"},
         "by": {"type": "array", "items": {"type": "string", "enum": list(CUTS)}, "minItems": 1, "maxItems": 2}}}},
    {"name": "portal_help", "description": "Questions about the portal itself, answered as the Ask CIP page does: methodology "
     "(weighting, significance, small bases), What's new, the Sector and Retailer databanks, expected against actual for a "
     "retail event, Forsta checks, archive and deletion, what a page is for. Returns the answer and the page to open; "
     "answer null when it is a survey question (use ask or search_questions).",
     "inputSchema": {"type": "object", "required": ["question"], "properties": {
         "question": {"type": "string", "description": "e.g. 'How does weighting work in CIP?'"}}}},
    {"name": "run_plan", "description": "A question joining several survey questions for the same respondents, which the "
     "other tools cannot compute: either/both, among people who…, groups defined by answers, a funnel, a top list within a "
     "group, weeks pooled or tested. Plan: {waves: [wave dates from list_waves], ask: condition, among?: condition, "
     "by?: {q: CODE} or {groups: {name: condition}}, op?: share|top|counts|chain, top?: N, steps?: [conditions] (chain), "
     "per?: wave|pooled, base?: all, test?: true, weighted?: true}. Condition: {q: CODE, is: [answers or their first words]}, "
     "{q: CODE, any: true}, {q: CODE, item: ROW, is: [...]}, {q: D2, between: [18, 34]} (age), {either: [...]}, "
     "{both: [...]}, {not: {...}}. Demographics (api/ask_plan.py DEMOGRAPHICS): D1 gender, D2 age, D3 relationship, "
     "D4 ethnicity, D5 income, D6 area, D7 politics. Returns rows {when, label, group, "
     f"pct, n, base}} and, with test, the change in points and its p. At most {PLAN_WAVES} waves.",
     "inputSchema": {"type": "object", "required": ["plan"], "properties": {
         "plan": {"type": "object"},
         "family": {"type": "string", "default": "CSI-US", "description": "the survey family whose respondents are read"}}}},
]


@router.post("/mcp")
async def mcp(request: Request, who: dict = Depends(user)) -> Response:
    try:
        message = json.loads(await request.body())
    except ValueError:
        return JSONResponse(error(None, -32700, "Parse error"))
    if not isinstance(message, dict):
        return JSONResponse(error(None, -32600, "Send one JSON-RPC message per request"))
    if "id" not in message:   # a notification (notifications/initialized): nothing to answer
        return Response(status_code=202)
    method, params, ask = message.get("method"), message.get("params") or {}, message["id"]
    if method == "initialize":
        return JSONResponse(result(ask, {"protocolVersion": params.get("protocolVersion") or VERSION,
                                         "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS,
                                         "serverInfo": {"name": "coresight-consumer-insight-portal", "version": "1.0"}}))
    if method == "ping":
        return JSONResponse(result(ask, {}))
    if method == "tools/list":
        return JSONResponse(result(ask, {"tools": TOOLS}))
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in CALLS:
            return JSONResponse(error(ask, -32602, f"Unknown tool: {name}"))
        try:
            found = await CALLS[name](who, **args)
        except HTTPException as exc:      # not visible, not found, not entitled: the model reads why
            return JSONResponse(result(ask, {"content": [{"type": "text", "text": str(exc.detail)}], "isError": True}))
        except (TypeError, ValueError, LookupError) as exc:
            return JSONResponse(result(ask, {"content": [{"type": "text", "text": f"Bad arguments: {exc}"}], "isError": True}))
        return JSONResponse(result(ask, {"content": [{"type": "text", "text": json.dumps(found, default=str)}]}))
    return JSONResponse(error(ask, -32601, f"Method not found: {method}"))


@router.get("/mcp")
async def no_stream() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})   # stateless: no server-sent event stream


def result(ask, body: dict) -> dict:
    return {"jsonrpc": "2.0", "id": ask, "result": body}


def error(ask, code: int, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": ask, "error": {"code": code, "message": text}}


async def ask(who: dict, question: str) -> dict:
    """The Ask CIP page's answer (api/main.py ask_answer): the same engine, limits, access and log (api/ask_log.py)."""
    from api import ask_log, main
    started, question = time.monotonic(), str(question)[:500]
    found = await main.ask_answer(who, question)
    ask_log.record(None, who, question, found, started, via="mcp")
    return {k: found[k] for k in ("answer", "mode", "table", "chart", "sources", "suggestions")}


async def search_questions(who: dict, query: str, limit: int = 10) -> dict:
    """Ask CIP's own candidates (api/ask_index.py retrieve: nearest by meaning, its analysts' asks and the keyword ranking,
    as api/assistant.py answer finds them): one entry per question over every code it was asked under. A query that is
    a question code ("XM3", "cs2") lists the questions asked under it first: the ranking reads words, never codes. Words
    alone missed the weekly food retailers for "top food retailers" ("top" matched "top three things", 30 Nov 2026)."""
    from api import main
    main.require_feature(who, "search")
    index, shown = await main.ask_index(who)
    query, limit, seen = str(query)[:100], max(1, min(int(limit), 50)), index.allowed(shown)
    code = query.strip().lower()
    coded = sorted((d for k, d in index.docs.items() if k in seen and code in {c.lower() for c in d["codes"]}),
                   key=lambda d: (d["qcode"].lower() == code, d["last"]), reverse=True)   # its current code first, then the newest
    taken = {d["key"] for d in coded}
    hits = await run_in_threadpool(index.retrieve, query, None, limit, shown)   # one embedding of the query, off the event loop
    found = (coded + [h for h in hits if h["key"] not in taken])[:limit]
    return {"total": len(found), "results": [
        {"qcode": h["qcode"], "codes": h.get("codes", [h["qcode"]]), "question": h["text"], "family": h["family"],
         "study_type": h["study_type"], "latest_survey_id": index.parts[h["key"]]["surveys"][-1],
         "first_asked": h["first"], "last_asked": h["last"], "waves": h["waves"]} for h in found]}


async def list_waves(who: dict, family: str = "", limit: int = 20) -> list[dict]:
    from api import main
    from shared.core import access
    waves = [w for w in await run_in_threadpool(main.all_waves) if access.sees(who, w) and (not family or w["survey_family"] == family)]
    waves.sort(key=lambda w: str(w["wave_date"]), reverse=True)
    return [{k: w.get(k) for k in ("survey_id", "title", "wave_date", "survey_family", "study_type", "qualified_n")}
            for w in waves[:max(1, min(int(limit), 100))]]


async def question_results(who: dict, survey_id: int, qcode: str, weighted: bool = False) -> dict:
    from api import main
    main.require_feature(who, "explorer")   # the Question explorer's own rule, as on the screen and the API
    with main.read_generation():
        wave = await main.visible(who, int(survey_id))
        book = await run_in_threadpool(main.book_data, int(survey_id))
        question = next((q for q in (book or {}).get("questions", []) if q["id"].lower() == str(qcode).lower()), None)
        if question is None:
            raise LookupError(f"{qcode} is not a charted question in survey {survey_id}")
        book_wave = book["wave"]
        # The publisher records which surveys it actually compared. Dates need not be seven days or one year apart.
        prior_id = book_wave.get("prior_survey_id", wave.get("prior_survey_id"))
        year_id = book_wave.get("ly_survey_id", wave.get("ly_survey_id"))
        linked = {prior_id, year_id} - {None}
        dates = {w["survey_id"]: str(w["wave_date"]) if w.get("wave_date") else None
                 for w in await run_in_threadpool(main.all_waves) if w["survey_id"] in linked and access.sees(who, w)} if linked else {}
    # Older data without a link can still have a comparison figure, with no date to report.
    prior_visible, year_visible = [sid is None or sid in dates for sid in (prior_id, year_id)]
    weighted = bool(weighted) and bool(book_wave.get("weighting_available")) and access.allows(who, "weighted")
    groups = []
    for g in question["groups"]:
        rows = []
        for r in g["rows"]:
            figures = {**r, **(r.get("w") or {})} if weighted else r
            # the pipeline tests the unweighted figures: weighted ones are not tested (None), never given its verdict;
            # and each comparison carries its base (security review, 15 Nov 2026)
            rows.append({"answer": r["label"], **{c: figures.get(c) for c in book["columns"] if c in figures},
                         "prior_week": figures.get("prior") if prior_visible else None,
                         "prior_base": r.get("prior_base") if prior_visible else None,
                         "last_year": figures.get("ly") if year_visible else None,
                         "last_year_base": r.get("ly_base") if year_visible else None,
                         "significant_vs_prior": None if weighted or not prior_visible else "sig_prior" in r.get("flags", ""),
                         "significant_vs_last_year": None if weighted or not year_visible else "sig_ly" in r.get("flags", "")})
        groups.append({"group": g["label"], "base_n": g["base"], "bases": g["bases"], "rows": rows})
    return {"survey_id": wave["survey_id"], "title": wave["title"], "wave_date": wave["wave_date"], "qcode": question["id"],
            "question": question["text"], "weighting": book_wave.get("weighting_available") if weighted else "unweighted",
            "prior_wave_date": dates.get(prior_id), "last_year_wave_date": dates.get(year_id),
            "coded_open_end": question.get("coded"), "groups": groups}


def question_key(index, wave: dict, qcode: str) -> str:
    """The Ask index entry (api/ask_index.py) for a code in a wave's family: the one asked under that code in that wave,
    else the one whose current code it is, else the newest that ever used it (Q4 is today's food retailers, and once a
    code of the in-store question). LookupError when the family never used the code."""
    code = qcode.lower()
    found = [k for k, d in index.docs.items() if (d["family"], d["study_type"]) == (wave["survey_family"], wave["study_type"])
             and code in {c.lower() for c in d["codes"]}]
    if not found:
        raise LookupError(f"{qcode} is not a charted question in {wave['survey_family']}")
    asked_here = lambda k: any(index.parts[p]["qcode"].lower() == code and wave["survey_id"] in index.parts[p].get("keep", ())   # noqa: E731
                               for p in index.docs[k]["parts"])
    return max(found, key=lambda k: (asked_here(k), index.docs[k]["qcode"].lower() == code, index.docs[k]["last"]))


def trend_summary(fig: dict, a: int, c: int) -> dict | None:
    """One answer in one column over every wave of fig: first, latest, highest and lowest as [date, %, base], and the
    change from first to latest in points of the exact shares, as ask_figures.moved counts it; None if never shown."""
    pct, at = fig["pct"][:, c, a], [p for p in range(len(fig["periods"])) if not np.isnan(fig["pct"][p, c, a])]
    if not at:
        return None
    point = lambda p: [fig["periods"][p]["from"], float(pct[p]), int(fig["bases"][p, c, a])]   # noqa: E731
    # weighted (api/assistant.py weighted_periods keeps the unweighted as `tested`): its people are rounded estimates, so
    # the change is the shares' own difference, never one that disagrees with the first and latest it shows
    share = (lambda p: pct[p]) if "tested" in fig else (lambda p: 100 * fig["people"][p, c, a] / fig["bases"][p, c, a])   # noqa: E731
    return {"first": point(at[0]), "latest": point(at[-1]), "highest": point(max(at, key=lambda p: pct[p])),
            "lowest": point(min(at, key=lambda p: pct[p])), "change": round(float(share(at[-1]) - share(at[0])), 1), "waves": len(at)}


async def question_trend(who: dict, survey_id: int, qcode: str, last: int = PAGE, start: str = "", end: str = "", by: str = "",
                         answers: list | None = None, weighted: bool = False) -> dict:
    """One question over every wave it was asked in, under any code or wording Ask joins (api/ask_index.py counts), with
    Ask's own arithmetic (api/ask_figures.py compute): each answer's summary over the waves from start to end, and the
    newest `last` of them one by one, in Total or the values of one cut, at most RESULT_CHARACTERS (fit_trend). weighted:
    Census-weighted as Ask weighs them (api/assistant.py weighted_periods), for who has weighted figures."""
    from api import assistant, main
    main.require_feature(who, "trends")
    wave = await main.visible(who, int(survey_id))
    if by and by not in CUTS:
        raise ValueError(f"by takes one cut from: {', '.join(CUTS)}")
    index, shown = await main.ask_index(who)
    key = question_key(index, wave, str(qcode))
    plan = {"kind": "trend", "when": [{"from": start or "0000", "to": end or "9999"}], "grain": "wave", "cuts": {by: "all"} if by else {}}
    counts = index.counts(key)
    fig = await run_in_threadpool(lambda: ask_figures.compute(counts, plan, shown))
    if by and fig["columns"][0][0] != by:   # compute falls back to Total for a cut the question has no figures for
        raise LookupError(f"{qcode} has no {by} figures")
    weighting = "unweighted"
    # Census weights are US adults': a China question stays unweighted, as run_plan has it
    if weighted and access.allows(who, "weighted") and fig["periods"] and index.waves[wave["survey_id"]].get("country", "US") == "US":
        fig, weighting = await run_in_threadpool(assistant.weighted_periods, fig, counts, index)
    words = [str(w).lower() for w in ([answers] if isinstance(answers, str) else answers or [])]
    return await run_in_threadpool(fit_trend, fig, index.docs[key], by, words, max(2, min(int(last), 300)), weighting)


def fit_trend(fig: dict, doc: dict, by: str, words: list[str], last: int, weighting: str = "unweighted") -> dict:
    """question_trend's result from Ask's figures, cut to RESULT_CHARACTERS: the waves past PAGE go first, then the least
    chosen answers (named in left_out, to ask for with answers), then waves again; older_end pages back."""
    about = {"qcode": doc["qcode"], "codes": doc["codes"], "family": doc["family"], "question": doc["text"], "by": by or None,
             "weighting": weighting}
    kept = [a for a, name in enumerate(fig["answers"]) if fig["periods"] and not np.isnan(fig["pct"][:, :, a]).all()
            and (not words or any(w in name.lower() for w in words))]
    if not kept:
        return {**about, "note": "no figures you can see in that range" + (f" for answers holding {words}" if words else "")}
    kept.sort(key=lambda a: -float(np.nanmean(fig["pct"][:, :, a])))   # the most chosen first, the last left out
    columns = [value for _, value in fig["columns"]]
    names = [fig["answers"][a] for a in kept]
    summary = {name: {col: s for c, col in enumerate(columns) if (s := trend_summary(fig, a, c))} for name, a in zip(names, kept)}
    dates = [p["from"] for p in fig["periods"]]

    def shaped(count: int, first: int) -> dict:
        page = range(first, len(dates))
        return {**about, "range": {"from": dates[0], "to": dates[-1], "waves": len(dates)},
                "summary": {name: summary[name] for name in names[:count]},
                "waves": [dates[p] for p in page], "survey_ids": [fig["periods"][p]["waves"][0] for p in page],
                "bases": {col: [int(fig["bases"][p, c].max()) for p in page] for c, col in enumerate(columns)},
                "series": {name: {col: [None if np.isnan(x := fig["pct"][p, c, a]) else float(x) for p in page]
                                  for c, col in enumerate(columns)} for name, a in zip(names[:count], kept)},
                "older_end": dates[first - 1] if first else None, "left_out": names[count:]}

    def fewest(low: int, high: int, size) -> int:   # the smallest n in low..high whose result fits; size falls as n grows
        return min(high, low + bisect.bisect_left(range(low, high + 1), True, key=lambda n: size(n) <= RESULT_CHARACTERS))
    measure = lambda count, first: len(json.dumps(shaped(count, first)))   # noqa: E731
    first = max(0, len(dates) - last)
    first = fewest(first, max(first, len(dates) - PAGE), lambda f: measure(len(kept), f))
    count = len(kept) - fewest(0, len(kept) - 1, lambda dropped: measure(len(kept) - dropped, first))
    first = fewest(first, len(dates) - 1, lambda f: measure(count, f))
    return shaped(count, first)


async def crosstab(who: dict, survey_id: int, qcode: str, by: list) -> dict:
    from api import main
    main.require_feature(who, "crosstab")
    await main.visible(who, int(survey_id))
    if not 1 <= len(by) <= 2 or len(set(by)) != len(by) or not set(by) <= set(CUTS):
        raise ValueError(f"by takes one cut, or two different ones, from: {', '.join(CUTS)}")
    cuts = (by[0], by[0]) if len(by) == 1 else tuple(by)   # one cut: paired with itself (payloads.crosstab_from takes two)
    item = await main.cached_payload(
        (main.SERVING, "crosstab", int(survey_id), str(qcode), cuts, 1),
        main.crosstab_payload,
        int(survey_id),
        str(qcode),
        cuts,
        1,
    )
    found = json.loads(item.body)
    if len(by) == 1:   # v2 repeats v1
        drop = found["columns"].index("v2")
        return {"qcode": found["qcode"], "by": by, "columns": [c for c in found["columns"] if c != "v2"],
                "rows": [row[:drop] + row[drop + 1:] for row in found["rows"]]}
    return {"qcode": found["qcode"], "by": found["by"], "columns": found["columns"], "rows": found["rows"]}


async def portal_help(who: dict, question: str) -> dict:
    """The Ask CIP page's answer about the portal itself (api/ask_portal.py answer, called as api/main.py ask_answer calls
    it): a page's figures and link only for who may open it there; answer None when it is a survey question."""
    from api import main
    main.require_feature(who, "ask")   # the page's own rule: the portal guide is part of Ask CIP
    found = await run_in_threadpool(ask_portal.answer, str(question)[:500], who, lambda: main.read_ask_index()[0])
    return {"answer": found["answer"], "link": found["link"]} if found else {"answer": None, "link": None}


PLAN_KEYS = {"waves", "per", "ask", "among", "by", "op", "top", "steps", "base", "test", "weighted"}
CONDITION_KEYS = {"q", "is", "any", "item", "between", "either", "both", "not", "say"}


def check_condition(cond, depth: int = 0) -> int:
    """A plan condition as api/ask_engine.py reads it: known keys, plain values, at most 4 levels of either, both and not
    (a deeper one would exhaust the engine's recursion). Returns how many questions it reads; anything else is a
    ValueError the model reads."""
    if depth > 4 or not isinstance(cond, dict) or not cond or not set(cond) <= CONDITION_KEYS:
        raise ValueError(f"not a condition (keys {sorted(CONDITION_KEYS)}, at most 4 levels deep): {str(cond)[:120]}")
    joined = cond.get("either", cond.get("both"))
    if joined is not None:
        if not isinstance(joined, list) or not 2 <= len(joined) <= 10:
            raise ValueError("either and both take 2 to 10 conditions")
        return sum(check_condition(part, depth + 1) for part in joined)
    if "not" in cond:
        return check_condition(cond["not"], depth + 1)
    codes = [cond.get("q")] if isinstance(cond.get("q"), str) else cond.get("q")
    named, between = cond.get("is", []), cond.get("between", [0, 0])
    if not (isinstance(codes, list) and 0 < len(codes) <= 10 and all(isinstance(c, str) for c in codes)
            and isinstance(named, list) and len(named) <= 50 and all(isinstance(a, str) for a in named)
            and isinstance(between, list) and len(between) == 2 and all(isinstance(x, (int, float)) for x in between)
            and isinstance(cond.get("item", ""), str) and isinstance(cond.get("say", ""), str)):
        raise ValueError(f"a condition is {{q: CODE}} with is: [answers], any: true, item: ROW or between: [low, high]: {str(cond)[:120]}")
    return 1


def check_plan(plan) -> tuple[int, int]:
    """A whole plan in api/ask_engine.py's format: known keys, an op with what it needs, 1 to PLAN_WAVES wave dates,
    2 to 10 groups, 2 to 6 steps, top 1 to 20. Returns the questions read for each group and those the groups read."""
    if not isinstance(plan, dict) or not set(plan) <= PLAN_KEYS:
        raise ValueError(f"a plan takes only {sorted(PLAN_KEYS)}")
    waves, op, by, top = plan.get("waves"), plan.get("op", "share"), plan.get("by"), plan.get("top", 5)
    if not isinstance(waves, list) or not 0 < len(waves) <= PLAN_WAVES or not all(isinstance(w, str) for w in waves):
        raise ValueError(f"waves: 1 to {PLAN_WAVES} wave dates, YYYY-MM-DD as list_waves gives them")
    if op == "chain":
        if not isinstance(plan.get("steps"), list) or not 2 <= len(plan["steps"]) <= 6:
            raise ValueError("a chain takes 2 to 6 steps")
        each = sum(check_condition(step) for step in plan["steps"])
    elif op in ("share", "top", "counts"):
        each = check_condition(plan.get("ask"))
        if op != "share" and "q" not in plan["ask"]:
            raise ValueError("top and counts list one question's answers: ask is {q: CODE}")
    else:
        raise ValueError("op is share, top, counts or chain")
    each += check_condition(plan["among"]) if "among" in plan else 0
    groups = by.get("groups") if isinstance(by, dict) else None
    if by is not None and not (isinstance(groups, dict) and 2 <= len(groups) <= 10) and \
            not (isinstance(by, dict) and set(by) == {"q"} and isinstance(by["q"], str)):
        raise ValueError("by is {q: CODE} or {groups: {name: condition}} with 2 to 10 groups")
    if plan.get("per", "wave") not in ("wave", "pooled") or plan.get("base", "all") != "all" or not isinstance(top, int) or not 1 <= top <= 20:
        raise ValueError("per is wave or pooled, base is all, top is 1 to 20")
    return each, sum(check_condition(group) for group in groups.values()) if groups else 0


async def run_plan(who: dict, plan: dict, family: str = "CSI-US") -> dict:
    """A checked plan (check_plan) over the respondents of one family's waves this person may see, as Ask CIP computes a
    question joining several questions (api/ask_plan.py answer runs api/ask_engine.py the same way); weighted only for
    who has weighted figures, on US waves (Census weights). Refused past PLAN_WORK; rows past RESULT_CHARACTERS are left
    out and counted."""
    from api import main
    main.require_feature(who, "ask")   # Ask CIP answers these questions on the page
    each, group_reads = check_plan(plan)
    index, shown = await main.ask_index(who)
    ids = {w["wave_date"]: sid for sid, w in index.waves.items() if sid in shown and w.get("survey_family") == family}
    # every wave asked must be one of these: given no ids at all, ask_engine.run would read every weekly wave
    missing = [day for day in plan["waves"] if day not in ids]
    if missing:
        raise LookupError(f"not {family} waves you can see: {', '.join(missing[:5])}; list_waves gives their dates")
    weighted = bool(plan.get("weighted")) and access.allows(who, "weighted") and \
        all(index.waves[ids[day]].get("country", "US") == "US" for day in plan["waves"])
    published = index.root.parent

    def figures() -> list[dict]:
        newest = ask_engine.people_of(published / "waves" / str(ids[max(plan["waves"])]) / "people.json.gz")
        by, op = plan.get("by") or {}, plan.get("op", "share")
        groups = len(by["groups"]) if "groups" in by else len(ask_engine.answers_of(newest, by["q"])) if by else 1
        answers = len(ask_engine.answers_of(newest, plan["ask"]["q"])) if op in ("top", "counts") else 0
        work = len(plan["waves"]) * (groups * (each + answers) + (group_reads if "groups" in by else groups if by else 0))
        if work > PLAN_WORK:
            raise ValueError(f"this plan reads about {work:,} answers over its waves, at most {PLAN_WORK:,}: fewer waves, groups or answers")
        return ask_engine.run({**plan, "weighted": weighted}, published, ids)
    rows = await run_in_threadpool(figures)
    # rows that fit with ~200 characters left for the family, weighting and left_out around them
    fits = bisect.bisect_right(list(itertools.accumulate(len(json.dumps(r)) + 2 for r in rows)), RESULT_CHARACTERS - 200)
    return {"family": family, "weighting": "Census-weighted" if weighted else "unweighted", "rows": rows[:fits], "left_out": len(rows) - fits}


CALLS = {"ask": ask, "search_questions": search_questions, "list_waves": list_waves, "question_results": question_results,
         "question_trend": question_trend, "crosstab": crosstab, "portal_help": portal_help, "run_plan": run_plan}
