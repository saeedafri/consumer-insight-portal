"""Ask CIP's agent mode (a prototype, 30 Nov 2026): the AI reads the whole chat and calls the MCP connector's own tools
step by step, the way ChatGPT or Claude answer through the connector, but with our gpt-4o-mini.

Why: Ask's own path decides with small local models and rules, and the AI sees one isolated question and ~12 candidates
only when the reader is unsure; it never sees the conversation and never gets a second try. Through the connector a large
model reads the chat, searches, reads a result, and searches again when the result does not fit.

Who calls it: nothing in the portal yet. A scratch evaluation script calls answer() to measure it against Ask's own path;
api/main.py and api/assistant.py do not import it. The tools are api/mcp.py's functions (mcp.CALLS) run as `who`, so the
access rules, errors and figures are exactly the connector's; their results are cut to short text here (show_*) because
every tool result is sent again on each later round. The model chooses, reads and writes; every figure is a tool's. The
request, key, monthly cap and spend file are api/ask_model.py's (call, charge, ready).

Measured 30 Nov 2026 on 42 sampled real, hard and no-survey questions and the user's three chats: right less often than
Ask's own path on clear questions (24 of 42 against 33), better at saying no survey asks it (10 of 10 against 9), ~5 s and
~$0.0007 an answer, against ~0.1 s and almost nothing. So it is not wired in.
"""
from __future__ import annotations

import json
import time
from datetime import date
from statistics import mean

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from api import ask_model, mcp

# sizes measured on 30 Nov 2026's first 17 answers: rounds past the third were repeat searches, a trend of 12 weekly
# waves was summarised where the analyst named each week, and a 3,000-letter result re-sent each round cost most
ROUNDS = 3             # tool rounds; then one last reply must answer from what was read
CALL_SECONDS = 30      # one model reply: the chat grows each round, so longer than ask_model.CALL_SECONDS
HISTORY = 8            # the chat's last messages sent: enough for a correction of a correction
ROWS = 15              # answers shown per question or group, largest first
SERIES = 12            # a trend over at most this many waves shows each wave; longer ones are summarised
SEARCH = 6             # search hits shown: ~50 tokens each, re-sent on every later round
TOOL_CHARACTERS = 2400   # ~600 tokens: the most one tool result adds to every later round
# `ask` is Ask's own path: agent mode is the model doing that reasoning itself, so it gets the other five tools only.
# question_results gains `cuts`: gender and generation columns only when asked (they double every row's length)
TOOLS = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": (
    {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "cuts": {
        "type": "boolean", "description": "add gender and generation columns"}}} if t["name"] == "question_results" else t["inputSchema"])}}
    for t in mcp.TOOLS if t["name"] != "ask"]
SYSTEM = ("You answer Coresight Research analysts' questions about Coresight's US consumer surveys: the weekly tracker (family "
          "CSI-US, about 400 adults a week since 2020) and annual and ad hoc studies since 2018. Today is {today}; the newest "
          "weekly wave is {newest}.\n"
          "- Every figure must come from a tool result: never estimate or invent one. Use a survey_id only from a tool result "
          "or the chat.\n"
          "- Read the whole chat: a follow-up or correction changes the previous question only as it says (\"not just 2022, all "
          "surveys\" means every wave of the same question).\n"
          "- search_questions takes the topic's plain words (\"food retailers\", not \"top food retailers\"). Then read the "
          "question that fits best, even in other words, with question_results (one wave), question_trend (several waves: "
          "last=8 for 8 weeks, 300 for all surveys or from the start) or crosstab. Never repeat a search; if a result does "
          "not fit, try other words or another question.\n"
          "- Prefer the weekly tracker and its newest waves unless a study, year or period is named.\n"
          "- Only after searching, if no listed question is about the subject, start with \"No survey asks this.\" and name "
          "the closest questions.\n"
          "- Answer in at most 8 short lines, no tables: the figures asked for, then the survey, wave date(s), question code, "
          "survey_id and base (n).")


async def answer(messages: list[dict], who: dict) -> dict:
    """The answer to the chat's last message ({role, content} list, oldest first), read with the chat before it:
    {answer, sources [{key, qcode, family}], tools [{name, arguments, error}], usd, seconds}. answer is None when the AI
    cannot run (no key, the monthly cap, an error): the caller then answers with Ask's own path."""
    started, usd, tools, read, asked = time.perf_counter(), 0.0, [], [], set()
    newest = await mcp.list_waves(who, "CSI-US", 1)
    chat = [{"role": "system", "content": SYSTEM.format(today=date.today(), newest=newest[0]["wave_date"] if newest else "not shown")},
            *messages[-HISTORY:]]
    text = None
    for round_number in range(ROUNDS + 1):
        if not ask_model.ready():
            break
        # ponytail: gpt-4o-mini's settings; a gpt-5 model refuses temperature and max_tokens (see ask_model.reply_json)
        body = {"model": ask_model.model(), "temperature": 0, "max_tokens": 500, "messages": chat, "tools": TOOLS,
                "tool_choice": "auto" if round_number < ROUNDS else "none"}
        try:
            reply = await run_in_threadpool(ask_model.call, "chat/completions", body, CALL_SECONDS)
        except Exception:   # noqa: BLE001 — network, timeout, refusal: Ask's own path answers
            break
        used = reply["usage"]
        usd += ask_model.charge(body["model"], used["prompt_tokens"], used["completion_tokens"],
                                (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        message = reply["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            text = message.get("content")
            break
        chat.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
        for call in calls:   # every call gets its reply, or OpenAI refuses the next request
            name, arguments = call["function"]["name"], call["function"]["arguments"]
            if (name, arguments) in asked:   # the same search three times over was 30 Nov 2026's commonest waste
                result, source = "Same call as before: its result is above.", None
            else:
                asked.add((name, arguments))
                result, source = await run_tool(name, arguments, who)
            tools.append({"name": name, "arguments": arguments, "error": source is False})
            if source and source not in read:
                read.append(source)
            chat.append({"role": "tool", "tool_call_id": call["id"], "content": result})
    sources = [found for survey_id, qcode in read if (found := await source_of(who, survey_id, qcode))]
    return {"answer": text, "sources": sources, "tools": tools, "usd": round(usd, 6),
            "seconds": round(time.perf_counter() - started, 2)}


async def run_tool(name: str, arguments: str, who: dict) -> tuple[str, tuple | bool | None]:
    """One tool call as api/mcp.py's tools/call runs it (the same function, the same access errors), cut to text; and
    what it read: (survey_id, qcode) for a question's figures, None for a search or a wave list, False for an error."""
    try:
        args = json.loads(arguments or "{}")
        cuts = bool(args.pop("cuts", False))
        if name not in SHOW:
            raise LookupError(f"unknown tool {name}")
        found = await mcp.CALLS[name](who, **args)
    except HTTPException as exc:   # not visible, not found, not entitled: the model reads why, as through the connector
        return str(exc.detail), False
    except (TypeError, ValueError, LookupError, AttributeError) as exc:   # AttributeError: arguments not a JSON object
        return f"Bad arguments: {exc}", False
    text = show_results(found, cuts) if name == "question_results" else SHOW[name](found)
    if len(text) > TOOL_CHARACTERS:
        text = text[:TOOL_CHARACTERS] + "\n(cut)"
    return text, ((int(args["survey_id"]), found["qcode"]) if "survey_id" in args else None)


async def source_of(who: dict, survey_id: int, qcode: str) -> dict | None:
    """The Ask index entry (api/ask_index.py) a figure was read from: its key, as Ask's own sources name it."""
    from api import main
    index, _ = await main.ask_index(who)
    key = next((k for k, d in index.docs.items() if survey_id in d["surveys"] and qcode.lower() in {c.lower() for c in d["codes"]}), None)
    return {"key": key, "qcode": qcode, "family": index.docs[key]["family"]} if key else None


def show_search(found: dict) -> str:
    """search_questions' hits, one line each: code, survey, waves, the survey_id to read, wording."""
    return "\n".join(f"{r['qcode']} | {r['family']} {r['study_type']} | {r['waves']} waves {r['first_asked']} to {r['last_asked']} | "
                     f"survey_id {r['latest_survey_id']} | {r['question'][:160]}" for r in found["results"][:SEARCH]) or "No survey question matches."


def show_results(found: dict, cuts: bool) -> str:
    """question_results: each group's base and its largest answers' Total %, with the prior week and last year."""
    lines = [f"{found['qcode']}, {found['title']}, {found['wave_date']} (survey_id {found['survey_id']}): {found['question']}"]
    for group in found["groups"][:ROWS]:
        columns = [c for c in group["bases"] if c != "Total"] if cuts else []
        lines.append(f"{group['group'] or 'Everyone'}: base n={group['base_n']}" + "".join(f", {c} n={group['bases'][c]}" for c in columns))
        for row in sorted(group["rows"], key=lambda r: -(r.get("Total") or 0))[:ROWS]:
            lines.append(f"- {row['answer']}: {row.get('Total')}%" + "".join(f", {c} {row.get(c)}%" for c in columns)
                         + f" (prior week {row['prior_week']}%, last year {row['last_year']}%"
                         + (", significant vs prior week" if row["significant_vs_prior"] else "") + ")")
    return "\n".join(lines)


def show_trend(found: dict) -> str:
    """question_trend: each answer's average weekly share (the mean of each wave's share: waves of ~400 adults, close to
    the pooled share), with each wave's Total % over a few waves, else the first, latest and yearly averages."""
    answers = found["answers"]
    dates = sorted({p["wave_date"] for points in answers.values() for p in points})
    if not dates:
        return f"{found['qcode']}: no waves of it you can see"
    bases = [p["base_n"] for points in answers.values() for p in points]
    lines = [f"{found['qcode']} ({found['family']}): {found['question']}",
             f"{len(dates)} waves {dates[0]} to {dates[-1]}, base n {min(bases)}-{max(bases)}"]
    ranked = sorted(answers.items(), key=lambda item: -mean(p["pct"] for p in item[1]))[:ROWS]
    if len(dates) <= SERIES:
        lines.append("waves: " + ", ".join(dates))
        for label, points in ranked:
            at = {p["wave_date"]: p["pct"] for p in points}
            lines.append(f"- {label}: {mean(at.values()):.1f}% average; by wave " + ", ".join(str(at.get(d, "-")) for d in dates))
        return "\n".join(lines)
    for label, points in ranked:
        years: dict[str, list[float]] = {}
        for p in points:
            years.setdefault(p["wave_date"][:4], []).append(p["pct"])
        # the average first: the model quoted the latest wave's figure as "all surveys" when it came first (30 Nov 2026)
        lines.append(f"- {label}: {mean(p['pct'] for p in points):.1f}% average of {len(points)} waves (by year "
                     + ", ".join(f"{y} {mean(v):.1f}" for y, v in sorted(years.items()))
                     + f"; first {points[0]['wave_date']} {points[0]['pct']}; latest {points[-1]['wave_date']} {points[-1]['pct']})")
    return "\n".join(lines)


def show_crosstab(found: dict) -> str:
    """crosstab: the bases of each pair of groups once, then each answer's % in every pair, most chosen answers first."""
    at = {c: i for i, c in enumerate(found["columns"])}
    bases, cells, people = {}, {}, {}
    for row in found["rows"]:
        pair = f"{row[at['v1']]}/{row[at['v2']]}"
        label = " · ".join(str(x) for x in (row[at["item_label"]], row[at["option_label"]]) if x)
        bases[pair] = row[at["base_n"]]
        cells.setdefault(label, []).append(f"{pair} {row[at['pct']]:.1f}")
        people[label] = people.get(label, 0) + (row[at["n"]] or 0)
    lines = [f"{found['qcode']} by {' and '.join(found['by'])}; bases: " + ", ".join(f"{p} {b}" for p, b in bases.items())]
    lines += [f"- {label}: " + ", ".join(cells[label]) for label in sorted(cells, key=lambda k: -people[k])[:ROWS]]
    return "\n".join(lines)


def show_waves(found: list[dict]) -> str:
    """list_waves: one line a wave."""
    return "\n".join(f"survey_id {w['survey_id']} | {w['wave_date']} | {w['survey_family']} {w['study_type']} | n={w['qualified_n']} | "
                     f"{w['title']}" for w in found) or "No waves."


SHOW = {"search_questions": show_search, "question_results": show_results, "question_trend": show_trend,
        "crosstab": show_crosstab, "list_waves": show_waves}
