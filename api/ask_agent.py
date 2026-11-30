"""Ask CIP's agent mode (a prototype, 30 Nov 2026): the AI reads the whole chat and calls the MCP connector's own tools
step by step, the way ChatGPT or Claude answer through the connector, but with our gpt-4o-mini.

Why: Ask's own path decides with small local models and rules, and the AI sees one isolated question and ~12 candidates
only when the reader is unsure; it never sees the conversation and never gets a second try. Through the connector a large
model reads the chat, searches, reads a result, and searches again when the result does not fit.

Who calls it: nothing in the portal yet. A scratch evaluation script, and scripts/ask_score.py's model bakeoff (answer's
`model`), call answer() to measure it against Ask's own path. The tools are api/mcp.py's functions (mcp.CALLS) run as
`who`, so the access rules, errors and figures are exactly the connector's; their results are cut to short text here
(show_*) because every tool result is sent again on each later round. The request, keys, monthly cap and spend file are
api/ask_model.py's (call, charge, ready, route).

Hardened after the first measurement (30 Nov 2026), where follow-ups invented survey_ids and figures were typed by the model:
- The model never types a figure. Each share and base a tool result shows carries a reference ("60.0% [F3]"); the answer
  writes [F3] (a change in points [F3-F2]) and code puts the figure in (render). An answer with a typed figure, a
  reference no tool result gave, a survey_id or code no tool result named, or "rose" next to two figures of one series
  that fell is rejected (problems_in) and rewritten once; a second miss is a refusal, never an unchecked answer.
- Memory: each answer returns `memory`, its text followed by the tools it called and the ids their results named
  (facts_of), never a figure. The caller keeps it as that assistant message's content; the next turn shows it and lets
  the answer name those ids (facts_in), so "and among women" or "since the start" reuses the earlier survey_id and code.
- It returns api/assistant.py ask()'s answer shape, so scripts/ask_score.py scores it like Ask's own path; a portal_help
  answer comes back as the Ask page shows it (api/ask_portal.py reply, with its link).

Fixed after ChatGPT's review (30 Nov 2026), all three found by feeding real agent output to the real consumers:
- Every reply carries every field the Ask page reads (for_page, PAGE): a clarification without `suggestions` crashed it.
- The page round-trips `memory` (frontend/src/screens/Ask.tsx history → api/main.py agent_messages), and the scorer
  replays the same history through the same functions, so the bakeoff measures the memory the page really gives.
- A cited figure must be led into by its own words, never another figure's (mislabelled: "Among women, [F1]" for a Men
  figure is refused), and a figure no words name shows its own label beside it (render).
- Weighted and China questions are the agent's too: Census weights forced on the tools that have them (run_tool), and
  the chosen market's survey (answer's market).

The agent picks, Ask's own code writes (30 Nov 2026): when one survey question answers it, the agent calls show_answer
with that question and the question written out in full (period and group in the words Ask's reader reads), and Ask's
own path answers it (draw: its figures, chart, cards and follow-ups, understood "agent pick"). On the 271 scored turns the
agent read the whole range of "GLP-1 use since the beginning" and cited only the latest week, 10 turns lost so; the
period and group are now Ask's code's, as are the five parts the manager's sample answers show.

Measured 30 Nov 2026 on 42 sampled real, hard and no-survey questions and the user's three chats: right less often than
Ask's own path on clear questions (24 of 42 against 33), better at saying no survey asks it (10 of 10 against 9), ~5 s and
~$0.0007 an answer, against ~0.1 s and almost nothing. So it is not wired in.
"""
from __future__ import annotations

import contextlib
import json
import re
import time
from datetime import date

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from api import ask_model, ask_portal, assistant, mcp
from api.ask_figures import label_date
from api.assistant import common_base
from shared.core import access

# sizes measured on 30 Nov 2026's first 17 answers: rounds past the third were repeat searches, and a 3,000-letter
# result re-sent each round cost most
ROUNDS = 3             # tool rounds; then one last reply must answer from what was read
CALL_SECONDS = 30      # one model reply: the chat grows each round, so longer than ask_model.CALL_SECONDS
HISTORY = 8            # the chat's last messages sent: enough for a correction of a correction
ROWS = 15              # answers shown per question or group, largest first
SEARCH = 6             # search hits shown: ~50 tokens each, re-sent on every later round
TOOL_CHARACTERS = 2400   # ~600 tokens: the most one tool result adds to every later round
FACTS = 6              # ids of each kind kept per tool call in the memory a later turn sees (~150 letters a call)
# `ask` is Ask's own path: agent mode is the model doing that reasoning itself, so it gets the other tools only.
# question_results gains `cuts`: gender and generation columns only when asked (they double every row's length)
TOOLS = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": (
    {**t["inputSchema"], "properties": {**t["inputSchema"]["properties"], "cuts": {
        "type": "boolean", "description": "add gender and generation columns"}}} if t["name"] == "question_results" else t["inputSchema"])}}
    for t in mcp.TOOLS if t["name"] != "ask"] + [{"type": "function", "function": {
        "name": "show_answer", "description": "Show Ask's own answer (its figures, chart and follow-ups) from one survey question.",
        "parameters": {"type": "object", "required": ["survey_id", "qcode", "question"], "properties": {
            "survey_id": {"type": "integer"}, "qcode": {"type": "string"},
            "question": {"type": "string", "description": "the question in full: its subject, period and group"}}}}}]
SYSTEM = ("You answer Coresight Research analysts' questions about Coresight's US consumer surveys: the weekly tracker (family "
          "CSI-US, about 400 adults a week since 2020) and annual and ad hoc studies since 2018. Today is {today}; the newest "
          "weekly wave is {newest}.\n"
          "- Every answer comes from the tools: search, then read the figures, before you reply. You always have them: never "
          "say you cannot access the data, never ask whether to look something up, never answer from memory.\n"
          "- When one survey question answers it, call show_answer with that question's survey_id and code and the question "
          "written out in full, follow-ups included: its subject, then its period in exactly these words: \"in the latest "
          "week\", \"this week vs last week\", \"over the last 3 months\" (any number), \"over the last 12 months\", \"since "
          "the start\", \"in 2025\"; then any group: \"among women\", \"by generation\", \"by household income\". Ask then "
          "shows its own answer and chart, and you write nothing more. Write the answer yourself when it is set against a "
          "year ago (question_results' last-year figure), needs two or more survey questions, run_plan or portal_help, or "
          "when show_answer says it found no figures.\n"
          "- Every figure comes from this turn's tool results: write it exactly as they show it (60.0%, +1.0 pts, n=400) or as "
          "its reference ([F3]). A change in points between two shares is [F3-F2] (F3 minus F2); a total of two answers of one "
          "question is [F3+F2] (a net, such as somewhat worse plus much worse). Any other figure is rejected.\n"
          "- Use a survey_id or code only from a tool result or an earlier answer's \"Tools read for this answer\"; write them "
          "as \"survey_id 123\" and \"code Q4\".\n"
          "- References belong to this turn's tool results only: an earlier answer's figures cannot be cited, so call the tool "
          "again for them in every turn.\n"
          "- Read the whole chat: a follow-up or correction changes the previous question only as it says (\"not just 2022, all "
          "surveys\" means every wave of the same question; \"and among women\" the same question by gender). Reuse the earlier "
          "answer's survey_id and code, and call the tool again for its figures.\n"
          "- search_questions takes the topic's plain words (\"food retailers\", not \"top food retailers\"). Then read the "
          "question that fits best, even in other words, with question_results (one wave), question_trend (several waves: "
          "first, latest and change over every wave, start and end for a period, last=8 for the 8 newest one by one) or "
          "crosstab. Never repeat a search; if a result does "
          "not fit, try other words or another question.\n"
          "- Prefer the weekly tracker and its newest waves unless a study, year or period is named.\n"
          "- Only after searching, if no listed question is about the subject, start with \"No survey asks this.\" and name "
          "the closest questions. A question that asks the same thing in other words answers it: never decline because the "
          "wording differs.\n"
          "- A question joining several survey questions for the same people (either/both, among people who…, a funnel): "
          "run_plan, its waves dates from list_waves.\n"
          "- A question about the portal itself (methodology, weighting, significance, What's new, the databanks, Forsta "
          "checks): portal_help. Its answer and page are shown as they are, so then reply in one short line with no figures.\n"
          "- Answer rather than ask back whenever a sensible reading exists, and say in a few words how you read it: the weekly "
          "tracker's newest waves; a better/worse scale as its net (somewhat + much); income by the survey's own income bands; "
          "a retailer as the share who bought from it. Ask back (one short question ending in \"?\", no figures) only when the "
          "question names something no survey asks, or two things it names conflict.\n"
          "- Periods: latest, now, this week: question_results (the newest wave, with its prior week and last year); vs last "
          "week: its prior week; the last 3 months or past couple of months: question_trend from 3 (or 2) months before the "
          "newest wave; the past year: from 12 months before; since the start or all surveys: question_trend over its whole "
          "range; a named year: start and end in that year.\n"
          "- Answer in at most 8 short lines of plain text (no markdown, no tables): the figures asked for, then the survey, "
          "wave date(s), code, survey_id and base.")
RETRY = ("Your answer was not shown: {problems}. Write it again citing only this turn's tool results: every figure only as its "
         "reference ([F3], a change [F3-F2], a total [F3+F2]), never a number with %, pts or n=, and only survey_ids and codes the tool results "
         "name. If a figure you need is not in this turn's results, call the tool for it first.")
# the last reply has the tools off; untold, gpt-5-mini read that as "I can't access the survey data right now… shall I
# fetch it?" with Walmart's 66.1% against 63.8% last year already read: 7 of the manager's 13 lost so (30 Nov 2026)
LAST_ROUND = ("No more tool calls this turn. Answer now from the tool results above, citing their references. If they "
              "answer only part of the question, answer that part and say in one line what was not read. Never say you "
              "cannot access the survey data or offer to fetch it: you have read it.")
REFUSAL = "Ask CIP could not answer this reliably. Try asking it another way."
MEMORY = "\nTools read for this answer: "   # what follows it in an answer's memory: its tool calls' facts, as JSON
FIGURE = {"share": "{:.1f}%", "base": "n={:,.0f}", "change": "{:+.1f} pts"}   # how each kind of figure is written
REFERENCE = re.compile(r"\[F(\d+)(?:([-+])F(\d+))?\]")   # [F3], a change [F3-F2], a total of two answers [F3+F2]
ANY_REFERENCE = re.compile(r"\[F[^\]]*\]")   # anything written as a reference: one REFERENCE does not read is refused, never shown
# a reference as render replaces it, with the "n=" or unit the model wrote around it: the figure carries its own
PLACED = re.compile(r"(?:[-+−–]\s*(?=\[F))?(?:\bn\s*=\s*)?\[F(\d+)(?:([-+])F(\d+))?\](?:\s*(?:%|percentage points?\b|pts\b|points?\b))?")
TYPED = re.compile(r"\d+(?:\.\d+)?\s*(?:%|percent\b|pts\b|points?\b)|\b\d[\d,]* (?:out )?of \d[\d,]*\b|\bn\s*=\s*\d", re.I)
SURVEY_ID = re.compile(r"\bsurvey[ _]?id\s*[:=#]?\s*(\d+)", re.I)
CODE = re.compile(r"\b(?:qcode|code)\s*[:=]?\s*([A-Za-z][\w#]*\d[\w#]*)", re.I)
DIRECTION = re.compile(r"\b(?:(up|rose|risen|rising|increased?|increases|increasing)|down|fell|fallen|falling|decreased?|decreases|decreasing)\b", re.I)
PAIR = re.compile(r"\[F(\d+)-F(\d+)\]|from \[F(\d+)\] to \[F(\d+)\]|to \[F(\d+)\] from \[F(\d+)\]")
SHARES = {"pct", "share", "Total", "average", "prior_week", "last_year"}   # names api/mcp.py gives a share (show_any)
BASES = {"base_n", "base", "qualified_n", "prior_base", "last_year_base"}   # and a base
FACT_NAMES = {"survey_id": "survey_ids", "latest_survey_id": "survey_ids", "qcode": "codes", "codes": "codes",
              "family": "families", "wave_date": "waves"}   # a tool result's field → the kind of id it is (facts_of)
# the words analysts use for the groups the published cuts name otherwise (etl/serving.py CUTS: Male, GenZ, Boomer…)
SPOKEN = {"male": ("men", "man", "males"), "female": ("women", "woman", "females"),
          "genz": ("gen z", "gen-z", "generation z", "zoomers"), "millennial": ("millennials", "gen y"),
          "genx": ("gen x", "gen-x", "generation x"), "boomer": ("boomers", "baby boomers", "baby boomer")}
# every group the published cuts name (the question files' "cuts", etl/serving.py CUBE_DIMS; income bands left out as no
# sentence names them so), so a sentence naming a group the turn never read is still caught
GROUPS = ("Male", "Female", "Non-binary / third gender", "GenZ", "Millennial", "GenX", "Boomer", "Northeast", "Midwest",
          "South", "West", "Urban", "Suburban", "Rural", "18-29", "30-44", "45-60", "Over 60")
PERIODS = ("prior week", "last year")   # question_results' comparison columns: a figure of the week before or a year before
SPOKEN.update({"priorweek": ("previous week", "week before", "last week", "a week earlier"),
               "lastyear": ("a year ago", "year earlier", "year before")})
# labels too common to bind a figure to: they name no group, answer or wave of their own
COMMON = {"total", "everyone", "first", "latest", "highest", "lowest", "change", "base", "yes", "no", "none", "other", "all", "any"}
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
DAY = re.compile(r"\d{1,2} \w{3} \d{4}")   # a wave date as an answer writes it (api/ask_figures.py label_date)
WEIGHTED_WORDS = re.compile(r"(?<!un)(?<!un-)(?<!not )\bweighted\b", re.I)   # "the Census-weighted share", never "unweighted"
# every field the Ask page reads (frontend/src/api.ts Answer; Ask.tsx Reply reads answer, headline, sources and suggestions
# with no guard), so a reply of any mode renders as Ask's own does (for_page)
PAGE = {"answer": "", "headline": "", "mode": "none", "sources": [], "suggestions": [], "next": [], "notes": [], "table": None,
        "chart": None, "no_source": True, "check": False, "understood": "agent", "unsure": False, "weighting": "unweighted"}
WEIGHTED = ("\n- Weighted is on: question_results, question_trend and run_plan are asked for Census-weighted figures for you "
            "(crosstab has none). Each result says whether its figures came back weighted; never call unweighted ones weighted.")
MARKETS = {"CN": "\n- The person chose the China survey: answer only from family CSI-CN questions.",
           None: "\n- Answer from the US surveys unless the question names China or Chinese consumers (family CSI-CN)."}


async def answer(messages: list[dict], who: dict, *, model: str | None = None, weighted: bool = False,
                 market: str | None = None) -> dict:
    """The answer to the chat's last message ({role, content} list, oldest first; an assistant message's content is the
    `memory` its answer returned, api/main.py agent_messages), read with the chat before it, in the Ask page's answer
    shape (shaped, for_page), plus memory, tools [{name, arguments, error}], usd and seconds. model: a model to try
    instead of today's (ask_model.route sends gemini-* to Google, vendor/model to NVIDIA). weighted, market: the page's
    Weighted switch and market selector (US, CN, both or None). answer is "" when the AI cannot run (no key, the monthly
    cap, an error): the caller then answers with Ask's own path."""
    started, usd, tools, figures, reads, asked, picked = time.perf_counter(), 0.0, [], [], [], set(), None
    name = model or ask_model.model()
    recent = messages[-HISTORY:]
    weighted = weighted or bool(recent and WEIGHTED_WORDS.search(recent[-1]["content"] or "") and access.allows(who, "weighted"))   # as api/assistant.py answer reads it
    newest = await mcp.list_waves(who, "CSI-CN" if market == "CN" else "CSI-US", 1)
    system = SYSTEM.format(today=date.today(), newest=newest[0]["wave_date"] if newest else "not shown") \
        + MARKETS.get(market, MARKETS[None]) + (WEIGHTED if weighted else "")
    chat = [{"role": "system", "content": system}, *({"role": m["role"], "content": m["content"] or ""} for m in recent)]

    async def converse(rounds: int, first: str = "auto") -> str | None:
        """Up to `rounds` rounds of tool calls, then one reply that must answer: the model's text, None when the AI stops.
        first: the first round's tool choice ("required": it must call a tool before it may write anything)."""
        nonlocal usd, picked
        for round_number in range(rounds + 1):
            if round_number == rounds:
                chat.append({"role": "system", "content": LAST_ROUND})
            message, cost = await reply(chat, name, first if round_number == 0 else "auto" if round_number < rounds else "none")
            usd += cost
            if message is None:
                return None
            calls = message.get("tool_calls") or []
            if not calls:
                return message.get("content")
            chat.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
            for call in calls:   # every call gets its reply, or OpenAI refuses the next request
                tool, arguments = call["function"]["name"], call["function"]["arguments"]
                if tool == "show_answer":   # Ask's own answer from the agent's pick ends the turn (draw)
                    picked = await draw(arguments, who, weighted, market)
                    tools.append({"name": tool, "arguments": arguments, "error": picked is None})
                    if picked:
                        reads.append(picked.pop("read"))
                        return ""
                    chat.append({"role": "tool", "tool_call_id": call["id"], "content": "Ask found no figures for that question "
                                 "in that survey question: write the answer yourself from the tool results."})
                    continue
                # the same search three times over was 30 Nov 2026's commonest waste; {}: nothing new read, and no error
                result, read = ("Same call as before: its result is above.", {}) if (tool, arguments) in asked \
                    else await run_tool(tool, arguments, who, figures, weighted)
                asked.add((tool, arguments))
                tools.append({"name": tool, "arguments": arguments, "error": read is None})
                if read:
                    reads.append(read)
                chat.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        return None
    def finish(found: dict) -> dict:
        """found with its memory (the answer, then the ids its tools read), tools, spend and time, in the page's shape."""
        facts = [{key: value for key, value in read.items() if key != "portal"} for read in reads]
        memory = found["answer"] and found["answer"] + (MEMORY + json.dumps(facts, default=str) if facts else "")
        return for_page({**found, "memory": memory or "", "tools": tools, "usd": round(usd, 6),
                         "seconds": round(time.perf_counter() - started, 2)})

    # every answer is read from the tools first: asked to, gpt-5-mini still wrote "I don't have access to the survey data"
    # or "No survey asks that exact phrasing" without a call, 16 of a run's 25 lost turns (30 Nov 2026); now it cannot
    text = await converse(ROUNDS, "required")
    if picked:
        return finish(picked)
    portal = next((r["portal"] for r in reads if (r.get("portal") or {}).get("answer")), None)
    from_portal = portal is not None and text is not None and not REFERENCE.search(text)
    text = adopt(text, figures) if text is not None else None
    problems = problems_in(text, figures, ids_of(reads + facts_in(recent))) if text is not None and not from_portal else []
    if problems:   # one rewrite, told why, with one round of tools: "no i meant online" cited the last turn's figures,
        # which a rewrite with the tools off could never fetch (30 Nov 2026)
        chat += [{"role": "assistant", "content": text}, {"role": "user", "content": RETRY.format(problems="; ".join(problems[:5]))}]
        text = adopt(await converse(1) or "", figures)
        if picked:
            return finish(picked)
        problems = problems_in(text, figures, ids_of(reads + facts_in(recent))) or ([] if text else ["no rewrite"])
    if from_portal:   # the portal guide's own checked words and page, as the Ask page shows them (api/main.py ask_answer)
        found = ask_portal.reply(portal["answer"], portal["link"])
    elif text is None:
        found = no_figures(None, "none")
    elif problems:
        found = {**no_figures(REFUSAL, "none"), "rejected": problems}
    else:
        found = await shaped(text, figures, who, weighted)
    return finish(found)


def for_page(found: dict) -> dict:
    """found with every field the Ask page reads (PAGE), its own values kept: a reply of any mode renders on the page and
    reads in the scorer exactly like Ask's own answer."""
    return {**PAGE, **{key: value for key, value in found.items() if value is not None or key in ("table", "chart", "link")}}


def facts_in(messages: list[dict]) -> list[dict]:
    """The tool calls earlier answers read, from the memory each answer's message keeps after MEMORY."""
    reads = []
    for message in messages:
        if message["role"] == "assistant" and MEMORY in (message.get("content") or ""):
            with contextlib.suppress(ValueError, TypeError):   # a memory cut short or edited: its ids are not known
                reads += [read for read in json.loads(message["content"].rsplit(MEMORY, 1)[1]) if isinstance(read, dict)
                          and all(isinstance(read.get(k, []), list) for k in ("survey_ids", "codes"))
                          and isinstance(read.get("arguments", {}), dict)]   # it comes back from the browser: a malformed one counts for nothing
    return reads


async def reply(chat: list[dict], name: str, tool_choice: str) -> tuple[dict | None, float]:
    """One reply of model `name` to the chat and its price; None when the AI cannot run (no key, the cap, a network error)."""
    if not ask_model.ready(name):
        return None, 0.0
    body = {"model": name, **ask_model.reply_settings(name, 500), "messages": chat, "tools": TOOLS, "tool_choice": tool_choice}
    try:
        response = await run_in_threadpool(ask_model.call, "chat/completions", body, CALL_SECONDS)
    except Exception:   # noqa: BLE001 — network, timeout, refusal: Ask's own path answers
        return None, 0.0
    used = response["usage"]
    return response["choices"][0]["message"], ask_model.charge(name, used["prompt_tokens"], used["completion_tokens"],
                                                                (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)


async def draw(arguments: str, who: dict, weighted: bool = False, market: str | None = None) -> dict | None:
    """show_answer: Ask's own answer (api/assistant.py ask, quick: its rules and search model, no AI) to the question the
    agent wrote out in full, from the survey question it picked, with its tool call as a read (a follow-up reuses its
    ids) and the written-out question as asked_as ("Read as: …" on the page); None when that survey question is not this
    person's, or Ask finds no figures there. Ask's code then writes the answer, chart and follow-ups, so a period or group
    no longer rests on what the model chose to cite ("GLP-1 use since the beginning" → "Yes: 15.8%", 30 Nov 2026). Runs in
    a thread outside Ask's compute slots, as the connector's tools do (~0.1 s)."""
    from api import main
    try:
        given = json.loads(arguments)
        survey_id, code, question = int(given["survey_id"]), str(given["qcode"]), " ".join(str(given["question"]).split())[:500]
    except (ValueError, TypeError, LookupError, AttributeError):   # arguments not as the tool asks
        return None
    index, shown = await main.ask_index(who)
    if survey_id not in shown or not question:
        return None
    try:
        key = mcp.question_key(index, index.waves[survey_id], code)
    except LookupError:   # a code that survey's family never used
        return None
    found = ask_portal.hide_tracker(await run_in_threadpool(
        assistant.ask, question, index, shown, access.scope(who), True, key, None, None, weighted, market,
        weights_allowed=access.allows(who, "weighted")), who)
    return {**found, "understood": "agent pick", "check": False, "asked_as": question,
            "read": {"tool": "show_answer", "arguments": given}} if found.get("mode") == "figures" else None


async def run_tool(name: str, arguments: str, who: dict, figures: list, weighted: bool = False) -> tuple[str, dict | None]:
    """One tool call as api/mcp.py's tools/call runs it (the same function, the same access errors), cut to text whose
    figures are added to `figures` with their references; and what it read (the tool, its arguments, facts_of its
    result, its weighting), None for an error. weighted: the page's Weighted switch (or the question asking for weighted
    figures), set on every tool that weighs, so an answer never mixes weighted and unweighted figures and the model never
    weighs on its own (30 Nov 2026: it did, so its figures differed from the page's); crosstab cannot weigh, so it is
    refused when weighted."""
    try:
        args = json.loads(arguments or "{}")
        cuts = bool(args.pop("cuts", False))
        if name == "ask" or name not in mcp.CALLS:
            raise LookupError(f"unknown tool {name}")
        if weighted and name == "crosstab":
            return ("crosstab has no Census-weighted figures: for gender or generation read question_results with cuts=true, "
                    "for another cut question_trend with by"), None
        if name in ("question_results", "question_trend"):   # the page's switch or the question's words, never the model's choice
            args["weighted"] = weighted
        if name == "run_plan" and isinstance(args.get("plan"), dict):
            args["plan"] = {**args["plan"], "weighted": weighted}
        found = await mcp.CALLS[name](who, **args)
    except HTTPException as exc:   # not visible, not found, not entitled: the model reads why, as through the connector
        return str(exc.detail), None
    except (TypeError, ValueError, LookupError, AttributeError) as exc:   # AttributeError: arguments not a JSON object
        return f"Bad arguments: {exc}", None
    read = {"tool": name, "arguments": {**args, "cuts": True} if cuts else args, **facts_of(found),
            **({"question": found["question"]} if isinstance(found, dict) and found.get("question") else {}),
            **({"weighting": found["weighting"]} if isinstance(found, dict) and found.get("weighting") else {}),
            **({"portal": found} if name == "portal_help" else {})}   # answer() returns its words as they are
    start = len(figures)

    def cite(value, kind, row="", column="", dates=(), base=None, waves=None, group=None) -> str:
        """Add one figure the model may cite (waves: how many it spans, when more than its dates; group: the demographic
        group it is of, Male or Male/GenZ, "" for everyone, None when the tool does not say); its text with its reference,
        60.0% [F3]."""
        if value is None:
            return "-"
        figures.append({"value": float(value), "kind": kind, "row": str(row), "column": str(column), "dates": tuple(dates),
                        "waves": waves or len(dates), "base": base, "read": read, "qcode": str(args.get("qcode", "")).lower(),
                        "group": None if group is None else str(group)})
        return f"{as_text(value, kind)} [F{len(figures)}]"
    try:
        text = show_results(found, cuts, cite) if name == "question_results" else SHOW.get(name, show_any)(found, cite)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):   # api/mcp.py changed this tool's output
        del figures[start:]
        text = show_any(found, cite)
    if len(text) > TOOL_CHARACTERS:   # never half a reference left at the cut
        text = re.sub(r"\[F?\d*$", "", text[:TOOL_CHARACTERS]) + "\n(cut)"
    for number in range(start + 1, len(figures) + 1):   # a figure cut off is one the model never saw: not citable
        if f"[F{number}]" not in text:
            figures[number - 1] = None
    return text, read


def facts_of(found) -> dict:
    """The ids a tool result names anywhere in it (api/mcp.py's outputs change, so it is walked, not read by field): a few
    survey_ids, codes and families, and its waves' dates (first, last and how many past two); never a figure."""
    named: dict[str, dict] = {}

    def walk(value, field=""):
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, key)
        elif isinstance(value, list):
            for item in value:
                walk(item, field)
        elif field in FACT_NAMES and value not in (None, ""):
            named.setdefault(FACT_NAMES[field], {})[str(value) if field == "wave_date" else value] = None
    walk(found)
    facts = {kind: list(values)[:FACTS] for kind, values in named.items() if kind != "waves"}
    if waves := sorted(named.get("waves", {})):
        facts["waves"] = [waves[0], waves[-1], len(waves)] if len(waves) > 2 else waves
    return facts


def ids_of(reads: list[dict]) -> dict:
    """What an answer may name: the survey_ids and codes this chat's tool results named (this turn's reads and the
    earlier turns' facts), with the survey_id and code each call was given (it ran, so they exist)."""
    return {"survey_ids": {str(s) for r in reads for s in [*r.get("survey_ids", []), r.get("arguments", {}).get("survey_id")] if s is not None},
            "codes": {str(c).lower() for r in reads for c in [*r.get("codes", []), r.get("arguments", {}).get("qcode")] if c}}


def problems_in(text: str, figures: list, known: dict) -> list[str]:
    """Why the model's answer may not be shown ([] when it may), each in a few words for its one rewrite: a figure it typed,
    a reference no tool result gave, a change not between two shares, a survey_id or code no tool result named, or
    up/down said of two figures of one series that move the other way (answer)."""
    def at(ref):
        return figures[int(ref) - 1] if ref and 0 < int(ref) <= len(figures) else None
    problems = [f'typed figure "{m.group(0)}"' for m in TYPED.finditer(text)]
    problems += [f'"{x}" is not a reference ([F3], [F3-F2] or [F3+F2])' for x in ANY_REFERENCE.findall(text) if not REFERENCE.fullmatch(x)]
    for m in REFERENCE.finditer(text):
        cited = [at(r) for r in (m[1], m[3]) if r]
        if None in cited:
            problems.append(f"no figure {m.group(0)}")
        elif m[3] and any(f["kind"] != "share" for f in cited):
            problems.append(f"{m.group(0)} is not a {'change' if m[2] == '-' else 'total'} of two shares")
    problems += [f"survey_id {s} is in no tool result" for s in SURVEY_ID.findall(text) if s not in known["survey_ids"]]
    problems += [f"code {c} is in no tool result" for c in CODE.findall(text) if c.lower() not in known["codes"]]
    # the rest of the direction word's sentence: its first pair ([new-old], from old to new, to new from old) of one series,
    # else its first reference when that is a change a tool worked out (question_trend's first to latest)
    for word in DIRECTION.finditer(text):
        rest, moved = re.split(r"[.;\n]", text[word.end():], maxsplit=1)[0], None
        if pair := PAIR.search(rest):
            newer, older = (pair[1], pair[2]) if pair[1] else (pair[4], pair[3]) if pair[3] else (pair[5], pair[6])
            new, old = at(newer), at(older)
            if new and old and (new["qcode"], new["row"]) == (old["qcode"], old["row"]):
                moved = new["value"] - old["value"]
        elif (reference := REFERENCE.search(rest)) and (change := at(reference[1])) and change["kind"] == "change":
            moved = change["value"]
        if moved is not None and moved * (1 if word[1] else -1) <= 0:
            problems.append(f'"{word[0]}" does not fit {(pair or reference)[0]}')
    # "gaining vs last year: 66.1% vs 40.5%" with the 40.5% from Dec 2020 (30 Nov 2026): a period named needs a figure of
    # it, its comparison column or a wave that far before the newest cited (days); the answers' own words do not count
    cited = [f for f in (at(r) for m in REFERENCE.finditer(text) for r in (m[1], m[3]) if r) if f]
    days = [date.fromisoformat(d) for f in cited for d in map(str, f["dates"]) if ISO_DAY.fullmatch(d)]
    words = without([w for f in figures if f for w in labels_of(f)["answer"]], text)   # a slot may be None
    for period, (low, high) in {"prior week": (4, 16), "last year": (330, 400)}.items():
        backed = any(period in labels_of(f)["period"] for f in cited) or any(low <= (max(days) - d).days <= high for d in days)
        if cited and not backed and any(said(w, words) for w in spoken([period])):
            problems.append(f'"{period}" is named but no figure cited is from {period}')
    return problems + mislabelled(text, figures)


def adopt(text: str, figures: list) -> str:
    """The model's text with each figure it typed that is exactly one figure of this turn's tool results ("15.8%", "+0.5
    pts", "n=404") put back as that figure's reference, so the checks and the rendering treat it as cited: gpt-5-mini
    typed figures it had read, and was refused for it (30 Nov 2026). When several figures have that value, the one the
    sentence names (its answer or group) is taken; none or more than one named: left typed, so it is refused."""
    def put(m):
        typed = m.group(0)
        kind = "share" if re.search(r"%|percent", typed, re.I) else "change" if re.search(r"pts|point", typed, re.I) else \
            "base" if typed.lower().startswith("n") else None
        number = re.search(r"\d[\d,]*(?:\.\d+)?", typed)
        if kind is None or number is None:
            return typed
        value = float(number.group().replace(",", ""))
        same = [n for n, f in enumerate(figures, 1) if f and f["kind"] == kind and abs(abs(f["value"]) - value) < 0.051]
        sentence = re.split(r"[.;\n]", text[:m.start()])[-1]
        named = [n for n in same if any(said(w, sentence) for w in labels_of(figures[n - 1])["answer"] + labels_of(figures[n - 1])["group"])]
        pick = same if len(same) == 1 else named if len(named) == 1 else []
        return f"[F{pick[0]}]" if pick else typed
    # a figure typed beside its own reference ("26.6% [F3]") is one figure, not two
    return re.sub(r"(\[F\d+(?:[-+]F\d+)?\])(\s*\(?\1\)?)+", r"\1", TYPED.sub(put, text))


def labels_of(figure: dict) -> dict[str, list[str]]:
    """A figure's own words by kind: its answer (its row without its group), its group (Male, or Male and GenZ for a pair;
    none for everyone), its waves' dates as an answer writes them (23 Nov 2026) and its period when it is the prior week
    or last year, never the generic ones (Total, latest, change, Yes…)."""
    groups = [g.strip() for g in (figure.get("group") or "").split("/") if g.strip()]
    answers = [p.strip() for p in figure["row"].split(" · ") if p.strip() and p.strip() not in groups]
    dates = [label_date(str(d)) for d in figure["dates"] if ISO_DAY.fullmatch(str(d))]
    periods = [figure["column"]] if figure["column"] in PERIODS else []
    return {kind: list(dict.fromkeys(w for w in words if w.lower() not in COMMON))
            for kind, words in (("answer", answers), ("group", groups), ("date", dates), ("period", periods))}


def said(label: str, text: str) -> bool:
    """Whether text names the label, in its own words or the analysts' (SPOKEN: women for Female, gen z for GenZ)."""
    words = (label.lower(), *SPOKEN.get(re.sub(r"[\s-]", "", label.lower()), ()))
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text.lower()) for w in words)


def lead_into(text: str, start: int, after: int) -> str:
    """The words leading into a reference at `start`: since the last reference (`after`) or the sentence's start."""
    return re.split(r"[.;\n]", text[after:start])[-1]


def without(labels, text: str) -> str:
    """text with every one of these labels taken out, longest first: a group word inside an answer's name ("Men's
    clothing", "Boomer favourites") names no group."""
    for label in sorted(labels, key=len, reverse=True):
        text = re.sub(re.escape(label), " ", text, flags=re.I)
    return text


def spoken(labels) -> list[str]:
    """Each label with the analysts' words for it (SPOKEN: women for Female, week before for prior week)."""
    return [w for label in labels for w in (label, *SPOKEN.get(re.sub(r"[\s-]", "", label.lower()), ()))]


def mislabelled(text: str, figures: list) -> list[str]:
    """References led into by another figure's answer, group, date or period and not their own of that kind: "Among women,
    the share was [F1]" when F1 is Male's or everyone's, "Amazon led at [F3]" when F3 is Walmart's, "on 16 Nov 2026, [F4]"
    when F4 is 23 Nov's, "last year [F5]" when F5 is the prior week's. A true number under a false label, which the guard
    let through until ChatGPT's review (30 Nov 2026). Only the words since the last reference lead into one, and the last
    reference's own labels are taken out of them, so "[F5] of men and [F6] of women" or "up from [F7] the week before and
    [F8] a year ago" are not refused (the review of 30 Nov 2026 found them refused). What a whole sentence or a heading
    says of a later figure is shown, not judged: render puts each figure's own group, period or "all adults" beside it."""
    kinds = ("answer", "group", "date", "period")
    words = {kind: list(dict.fromkeys(w for f in figures if f for w in labels_of(f)[kind])) for kind in kinds}
    words["group"] = list(dict.fromkeys([*words["group"], *GROUPS]))   # a group the turn never read is still a group
    words["period"] = list(PERIODS)
    problems, after, before = [], 0, []
    for m in REFERENCE.finditer(text):
        cited = [figures[int(r) - 1] for r in (m[1], m[3]) if r and 0 < int(r) <= len(figures) and figures[int(r) - 1]]
        lead = without(spoken(before), lead_into(text, m.start(), after))   # the last figure's own trailing words are its
        after, before = m.end(), [w for f in cited for k in kinds for w in labels_of(f)[k]]
        if not cited:
            continue
        own = {kind: {w for f in cited for w in labels_of(f)[kind]} for kind in kinds}
        everyone = all(f.get("group") == "" for f in cited)   # Total, as the tool says, not merely no group given
        for kind in kinds:
            named = [w for w in words[kind] if said(w, lead if kind == "answer" else without(words["answer"], lead))]
            if named and not own[kind].intersection(named) and (own[kind] or (kind == "group" and everyone)):
                mine = [w for k in kinds for w in labels_of(cited[0])[k]]
                problems.append(f"{m[0]} is {' · '.join(mine) or 'everyone'}, not {', '.join(named)}")
                break
    return problems


def plain(text: str) -> str:
    """The model's words as the Ask page shows them, plain text: no **bold**, # headings, `code` or list bullets."""
    lines = (re.sub(r"^\s*(?:#+|[-*•]|\d+[.)])\s+", "", line) for line in text.replace("**", "").replace("__", "").replace("`", "").split("\n"))
    return "\n".join(line.strip() for line in lines if line.strip())


EVERYONE = ("overall", "all adults", "everyone", "all respondents", "all consumers", "in total")   # words naming a Total figure


def render(text: str, figures: list) -> str:
    """The model's checked text with each reference replaced by its figure from the tool result: [F3] → 60.0%, a base →
    n=400, [F3-F2] → +1.0 pts, [F3+F2] the two added. Beside a figure goes what its sentence does not say of it: a group's
    share its group ("Walmart led at 61.0% (Male)"); a share whose sentence names nothing of it, its answer; the prior week's
    or last year's figure, its period ("52.0% (last year)"); everyone's figure in a passage that names a group, "all adults"
    ("Among women:\nAmazon: 45.0% (all adults)"). So a number never stands under a subject that is not its own (review of
    30 Nov 2026). A sign typed before a change is dropped (the change has its own), references written back to back are
    parted by a comma, and the same figure twice in a sentence is shown once ("fallen --11.1 pts … -11.1 pts", 30 Nov)."""
    shown = set()

    def put(m):
        where = (m[0].lstrip("-+−– "), len(re.split(r"[.;\n]", text[:m.start()])))   # the reference and its sentence
        if where in shown:
            return ""
        shown.add(where)
        first = figures[int(m[1]) - 1]
        second = figures[int(m[3]) - 1]["value"] if m[3] else None
        figure = as_text(first["value"] - second, "change") if m[2] == "-" else as_text(first["value"] + second, "share") if m[2] == "+" \
            else as_text(first["value"], first["kind"])
        sentence = re.split(r"[.;\n]", text[:m.start()])[-1] + re.split(r"[.;\n]", text[m.end():])[0]
        passage = re.split(r"\n\s*\n", text[:m.start()])[-1] + sentence   # the heading lines a list item sits under, too
        labels = labels_of(first)
        if m[2] == "+":   # a total names both its answers: "Much worse + Somewhat worse", never the first alone
            labels = {**labels, "answer": [" + ".join(labels["answer"] + labels_of(figures[int(m[3]) - 1])["answer"])]}
        named_groups = without(labels["answer"], passage)
        if first["kind"] == "base":
            unnamed = []
        else:
            bare = not any(said(label, sentence) for label in labels["answer"] + labels["group"])   # names nothing of it
            unnamed = (labels["answer"] if bare else []) + [g for g in labels["group"] if not said(g, without(labels["answer"], sentence))]
        unnamed += [p for p in labels["period"] if not said(p, sentence)]
        if first.get("group") == "" and any(said(g, named_groups) for g in GROUPS) and not any(said(w, sentence) for w in EVERYONE):
            unnamed.append("all adults")
        sign = re.match(r"[-+−–]\s*", m[0])
        lead = sign[0] if sign and m[2] != "-" and first["kind"] != "change" else ""   # "Walmart – 61.0%" keeps its dash
        return lead + (figure if not unnamed else f"{figure} ({' · '.join(unnamed)})") + (", " if text.startswith("[F", m.end()) else "")
    return re.sub(r" +([.,;])", r"\1", PLACED.sub(put, text))


async def shaped(text: str, figures: list, who: dict, weighted: bool = False) -> dict:
    """The checked text in the Ask page's answer shape: figures (references put in, the sources in the order first cited,
    each with its newest cited wave, the first source's scope, its table when every figure is from one tool result, the
    cuts read, the weighting), or mode none (nothing cited, or no survey asks it) or choose (it asks which was meant)."""
    from api import main
    cited = [figures[n - 1] for n in dict.fromkeys(int(r) for m in REFERENCE.finditer(text) for r in (m[1], m[3]) if r)]
    written = plain(render(text, figures))
    if not cited or text.startswith("No survey asks this"):
        return no_figures(written, "choose" if not cited and text.rstrip().endswith("?") else "none")
    reads = list({id(f["read"]): f["read"] for f in cited}.values())
    index, _ = await main.ask_index(who)
    sources = []
    for number, read in enumerate(reads, 1):
        mine = [f for f in cited if f["read"] is read]
        days = sorted({d for f in mine for d in f["dates"] if ISO_DAY.fullmatch(str(d))})
        sources.append(source_of(index, read, number, days[-1] if days else "", max([len(days), *(f["waves"] for f in mine)])))
    first = [f for f in cited if f["read"] is reads[0]]
    dates = sorted({d for f in first for d in f["dates"] if ISO_DAY.fullmatch(str(d))})
    bases = {f["base"] for f in first if f["kind"] == "share"} | {f["value"] for f in first if f["kind"] == "base"}
    cuts = []
    for read in reads:   # crosstab's `by` (two cuts, or one), a `cut`, or question_results' gender and generation columns
        arguments = read["arguments"]
        by = arguments.get("by") or arguments.get("cut") or (["gender", "generation"] if arguments.get("cuts") else [])
        cuts += [by] if isinstance(by, str) else by
    # weighted only when every figure read is (api/mcp.py says so per result), as Ask's own answers note it
    weighting = "weighted" if all(read.get("weighting") not in (None, False, "unweighted") for read in reads) else "unweighted"
    notes = ["Census-weighted figures (gender, age, region): counts of people are weighted estimates." if weighting == "weighted"
             else "Unweighted figures: these waves have no respondent file to weight."] if weighted else []
    return {"mode": "figures", "headline": written.split("\n")[0], "answer": written, "sources": sources, "notes": notes,
            "scope": {"country": index.country.get(sources[0]["survey_id"], "US"),
                      "period": label_date(dates[0]) if len(dates) == 1 else f"{label_date(dates[0])} – {label_date(dates[-1])}" if dates else "",
                      "waves": max([len(dates), *(f["waves"] for f in first)]), "base": common_base(bases)},
            "table": table_of(reads[0], figures) if len(reads) == 1 else None, "chart": None,
            "plan": {"cuts": list(dict.fromkeys(cuts)), "groups": sorted({g for f in cited for g in labels_of(f)["group"]})},
            "understood": "agent", "unsure": False, "no_source": False, "weighting": weighting}


def no_figures(text: str | None, mode: str) -> dict:
    """An answer without figures in api/assistant.py ask()'s shape: none (a refusal) or choose (an ask-back)."""
    return {"mode": mode, "headline": (text or "").split("\n")[0], "answer": text, "sources": [], "table": None, "chart": None,
            "understood": "agent", "unsure": False, "no_source": True}


def source_of(index, read: dict, number: int = 1, wave_date: str = "", waves: int = 1) -> dict:
    """A tool call's source as Ask's own sources name it (api/assistant.py answer): the Ask index entry (api/ask_index.py)
    holding its survey and code, its survey_id, wording, short name, newest cited wave and how many waves it spans, and
    its page; key "" and no page for a source no index entry holds (a plan over several questions)."""
    arguments = read["arguments"]
    survey_id = int(arguments.get("survey_id") or 0)
    qcode = str(arguments.get("qcode") or "")
    try:   # the entry the tools themselves read: asked under that code in that wave first (Q6 is not DS1, 30 Nov 2026)
        key = mcp.question_key(index, index.waves[survey_id], qcode) if survey_id in index.waves and qcode else None
    except LookupError:
        key = None
    doc = index.docs.get(key, {})
    return {"id": f"S{number}", "key": key or "", "qcode": qcode, "question": read.get("question") or doc.get("text", ""),
            "name": doc.get("name", ""), "family": doc.get("family") or arguments.get("family") or "", "survey_id": survey_id,
            "wave_date": wave_date, "waves": waves,
            "link": f"/w/{survey_id}/{'trends' if waves > 1 else 'questions'}/{qcode}" if survey_id and qcode else ""}


def table_of(read: dict, figures: list) -> dict:
    """Every share one tool result showed, laid out as api/assistant.py figure_table: a row per answer, a column per wave,
    group or comparison, each cell's base, and each column's base when one applies."""
    cells = {(f["row"], f["column"]): f for f in figures if f and f["read"] is read and f["kind"] == "share"}
    rows, columns = list(dict.fromkeys(r for r, _ in cells)), list(dict.fromkeys(c for _, c in cells))
    cell_bases = [[cells[r, c]["base"] if (r, c) in cells else None for c in columns] for r in rows]
    return {"head": ["Answer", *columns], "rows": [[r, *(cells[r, c]["value"] if (r, c) in cells else None for c in columns)] for r in rows],
            "bases": [common_base(column) for column in zip(*cell_bases)], "cell_bases": cell_bases}


def as_text(value, kind: str, *details, **named) -> str:
    """A figure as text, with no reference: render's, and the cite show_* use when called on their own (tests, a script)."""
    return "-" if value is None else FIGURE[kind].format(value)


def show_search(found: dict, cite=as_text) -> str:
    """search_questions' hits, one line each: code, survey, waves, the survey_id to read, wording."""
    return "\n".join(f"{r['qcode']} | {r['family']} {r['study_type']} | {r['waves']} waves {r['first_asked']} to {r['last_asked']} | "
                     f"survey_id {r['latest_survey_id']} | {r['question'][:160]}" for r in found["results"][:SEARCH]) or "No survey question matches."


def show_results(found: dict, cuts: bool, cite=as_text) -> str:
    """question_results: each group's base and its largest answers' Total %, with the prior week and last year."""
    weighted = found.get("weighting") not in (None, False, "unweighted")
    lines = [f"{found['qcode']}, {found['title']}, {found['wave_date']} (survey_id {found['survey_id']}, "
             f"{'Census-weighted' if weighted else 'unweighted'}): {found['question']}"]
    when = (str(found["wave_date"]),)
    before, year_ago = ((str(found[k]),) if found.get(k) else () for k in ("prior_wave_date", "last_year_wave_date"))
    for group in found["groups"][:ROWS]:
        columns = [c for c in group["bases"] if c != "Total"] if cuts else []
        name = group["group"] or "Everyone"
        lines.append(f"{name}: base {cite(group['base_n'], 'base', name, 'Total', when, group='')}"
                     + "".join(f", {c} {cite(group['bases'][c], 'base', name, c, when, group=c)}" for c in columns))
        for row in sorted(group["rows"], key=lambda r: -(r.get("Total") or 0))[:ROWS]:
            label = f"{group['group']} · {row['answer']}" if group["group"] else row["answer"]
            lines.append(f"- {row['answer']}: {cite(row.get('Total'), 'share', label, 'Total', when, group['base_n'], group='')}"
                         + "".join(f", {c} {cite(row.get(c), 'share', label, c, when, group['bases'][c], group=c)}" for c in columns)
                         + f" (prior week {cite(row['prior_week'], 'share', label, 'prior week', before, row.get('prior_base'), group='')}, "
                         f"last year {cite(row['last_year'], 'share', label, 'last year', year_ago, row.get('last_year_base'), group='')}"
                         + (", significant vs prior week" if row["significant_vs_prior"] else "") + ")")
    return "\n".join(lines)


def show_trend(found: dict, cite=as_text) -> str:
    """question_trend (api/mcp.py fit_trend): over its whole range, each answer's first, latest, highest and lowest share
    and its change first to latest in points (Ask's own arithmetic); then the newest waves one by one, in Total or each
    value of one cut; then the answers left out and where older waves start."""
    lines = [f"{found['qcode']} ({found['family']}, {'Census-weighted' if found.get('weighting') == 'weighted' else 'unweighted'}): {found['question']}"]
    if "summary" not in found:
        return "\n".join(lines + [found.get("note") or "no waves of it you can see"])
    span, waves = found["range"], found["waves"]
    lines.append(f"{span['waves']} waves {span['from']} to {span['to']}" + (f", by {found['by']}" if found.get("by") else ""))
    for name, columns in found["summary"].items():
        for column, s in columns.items():
            row = name if column == "Total" else f"{name} · {column}"
            cut = "" if column == "Total" else column
            lines.append(f"- {row}: " + ", ".join(f"{end} {s[end][0]} {cite(s[end][1], 'share', row, end, (s[end][0],), s[end][2], group=cut)}"
                                                   for end in ("first", "latest", "highest", "lowest"))
                         + f"; change {cite(s['change'], 'change', row, 'change', (s['first'][0], s['latest'][0]), None, s['waves'], group=cut)}"
                         f" over {s['waves']} waves")
    lines.append("by wave: " + ", ".join(waves))
    for name, columns in found["series"].items():
        for column, shares in columns.items():
            row = name if column == "Total" else f"{name} · {column}"
            lines.append(f"- {row}: " + ", ".join(cite(share, "share", row, wave, (wave,), found["bases"][column][i],
                                                        group="" if column == "Total" else column)
                                                   for i, (wave, share) in enumerate(zip(waves, shares))))
    if found.get("left_out"):
        lines.append("left out (read them with answers): " + ", ".join(found["left_out"]))
    if found.get("older_end"):
        lines.append(f"older waves: end={found['older_end']}")
    return "\n".join(lines)


def show_crosstab(found: dict, cite=as_text) -> str:
    """crosstab: the bases of each pair of groups once, then each answer's % in every pair, most chosen answers first."""
    at = {c: i for i, c in enumerate(found["columns"])}
    bases, cells, people = {}, {}, {}
    for row in found["rows"]:
        pair = "/".join(str(row[at[c]]) for c in ("v1", "v2") if c in at)   # one cut: no v2
        label = " · ".join(str(x) for x in (row[at["item_label"]], row[at["option_label"]]) if x)
        bases[pair] = row[at["base_n"]]
        cells.setdefault(label, []).append((pair, row[at["pct"]]))
        people[label] = people.get(label, 0) + (row[at["n"]] or 0)
    lines = [f"{found['qcode']} by {' and '.join(found['by'])}; bases: " + ", ".join(f"{p} {cite(b, 'base', 'base', p, group=p)}" for p, b in bases.items())]
    lines += [f"- {label}: " + ", ".join(f"{pair} {cite(pct, 'share', label, pair, (), bases[pair], group=pair)}" for pair, pct in cells[label])
              for label in sorted(cells, key=lambda k: -people[k])[:ROWS]]
    return "\n".join(lines)


def show_waves(found: list[dict], cite=as_text) -> str:
    """list_waves: one line a wave."""
    return "\n".join(f"survey_id {w['survey_id']} | {w['wave_date']} | {w['survey_family']} {w['study_type']} | "
                     f"{cite(w['qualified_n'], 'base', w['title'], w['wave_date'], (str(w['wave_date']),))} | {w['title']}" for w in found) or "No waves."


def show_any(found, cite=as_text) -> str:
    """Any tool result as compact JSON, each share and base under a name api/mcp.py uses cited: a new tool, or one whose
    output changed under its show_*. Any other number stays bare, so the model cannot cite it and an answer needing it is
    refused, never guessed."""
    def walk(value, field="", row="", dates=()):
        if isinstance(value, dict):
            row = str(value.get("answer") or value.get("label") or row)
            dates = (value["wave_date"],) if isinstance(value.get("wave_date"), str) else dates
            return {key: walk(item, key, row, dates) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item, field, row, dates) for item in value]
        kind = "share" if field in SHARES else "base" if field in BASES else None
        return cite(value, kind, row, field, dates) if kind and isinstance(value, (int, float)) and not isinstance(value, bool) else value
    return json.dumps(walk(found), separators=(",", ":"), default=str)


def show_portal(found: dict, cite=as_text) -> str:
    """portal_help: the Ask page's own answer about the portal and the page to open; a survey question has none."""
    if not found.get("answer"):
        return "Not a question about the portal: read the surveys with search_questions."
    link = found.get("link") or {}
    return found["answer"] + (f"\nPage: {link.get('label')} ({link.get('to')})" if link else "")


def show_plan(found: dict, cite=as_text) -> str:
    """run_plan (api/ask_engine.py run): one line a row, its wave (or pooled), group and answer, share and base; a test's
    change in points and its p; how many rows did not fit."""
    lines = [f"{found['family']}, {found['weighting']}"]
    for r in found["rows"]:
        row = " · ".join(str(x) for x in (r.get("group"), r["label"]) if x)
        if "points" in r:
            lines.append(f"- {row}: {cite(r['points'], 'change', row, 'change', group=r.get('group'))} (p {r['p']})")
            continue
        dates = () if r["when"] == "pooled" else (r["when"],)
        lines.append(f"- {r['when']} {row}: {cite(r['pct'], 'share', row, r['when'], dates, r['base'], group=r.get('group'))}, "
                     f"base {cite(r['base'], 'base', row, r['when'], dates, group=r.get('group'))}")
    return "\n".join(lines + ([f"{found['left_out']} rows left out"] if found.get("left_out") else []))


SHOW = {"search_questions": show_search, "question_trend": show_trend, "crosstab": show_crosstab, "list_waves": show_waves,
        "portal_help": show_portal, "run_plan": show_plan}
