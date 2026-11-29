"""Ask's plan reader, part 1: the survey questions a question may need, found part by part.

A question such as "Among GLP-1 users on 16 Nov, what share bought footwear?" needs two survey questions (GLP-1 use for
the group, footwear for what is counted). Searched whole, the second often ranks low; searched part by part, and only in
the weeks the question names, every question a plan needs was among the candidates for 124 of the hard test set's 126
plans, against 114 searched whole (scripts/ask_hard.py --candidates, 22 Nov 2026). A trained search model was not the
answer: 12 of them (13-15 Nov) found topics better but were confidently wrong more often
(docs/research/ask-cip-model-training.md).

Who calls it: scripts/ask_hard.py --candidates (the recall check); next, the plan filler that gives each candidate its
role (what is counted, the group, the split) and runs the plan with api/ask_engine.py.
"""
from __future__ import annotations

import json
import re

from etl.serving import p_value

from api import ask_figures, ask_reader
from api.ask_reader import POOLED
from api.ask_index import Index

# where a question splits into the things it joins: "among X, Y", "X who Y", "X and Y", "X vs Y", "Y because of X"
SPLIT = re.compile(r",|;|\?|\b(?:among|of people who|of those who|who|and|vs\.?|versus|or|than|between|because of|due to|for)\b", re.I)
RECALL = re.compile(r"\b(?:in|over|during|within) the (?:last|past) (?:two|2|seven|7|three|3|six|6|twelve|12|30) (?:weeks|days|months)\b")
PER_PART = 10   # candidates kept per part: the needed question was in a part's top 10 for 124 of 126 plans, top 5 for 121


def parts(question: str) -> list[str]:
    """The question and its pieces of two words or more: "Among GLP-1 users on 16 Nov, what share bought footwear?" gives
    the whole, "GLP-1 users on 16 Nov" and "what share bought footwear"."""
    return [question] + [p.strip() for p in SPLIT.split(question) if p and len(p.strip().split()) >= 2]


def weeks(question: str, ids: dict[str, int]) -> set[int] | None:
    """The survey ids of the weeks a question names ("16 Nov", "the last four weeks"), from Ask's own period reading
    over the tracker's fielded dates; None when it names none (every week may answer)."""
    # a question's own recall period is wording, not a time ("used AI in the last two weeks", "over the last 12 months")
    text = RECALL.sub(" ", " ".join(question.lower().replace("’", "'").split()))
    specs, _ = ask_reader.periods(text)
    if not specs and (m := re.search(r"\b(?:last|past) (\d+|four|five|six|eight|ten|twelve)\b(?! (?:weeks|days|months|years))", text)):
        specs = [{"last": ask_reader.number(m[1]), "unit": "wave"}]   # "every week of the last 10"
    if any("from" in s for s in specs):   # a day named ("16 Nov") is the time; "this year" beside it is wording
        specs = [s for s in specs if "from" in s]
    dates = sorted(ids)
    picked = {ids[dates[i]] for spec in specs for i in ask_figures.pick(spec, dates)}
    return picked or None


def candidates(question: str, index: Index, visible: set[int], ids: dict[str, int]) -> list[dict]:
    """Every survey question any part of the question finds, best rank first, each with the part that found it."""
    named = weeks(question, ids)
    within = visible & named if named else visible
    found: dict[str, dict] = {}
    for part in parts(question):
        for rank, hit in enumerate(index.retrieve(part, ask_reader.read(part), PER_PART, within)):
            if hit["key"] not in found or rank < found[hit["key"]]["rank"]:
                found[hit["key"]] = {**hit, "rank": rank, "part": part}
    return sorted(found.values(), key=lambda h: h["rank"])


# ---- the plan filler (v0, rules over Ask's own reader): the question's structure, each part's survey question ----
# Who calls it: scripts/ask_hard.py --filler (scored through api/ask_engine.py against the raw-file figures); next, Ask.
# v0 reads structure with patterns and picks each part's question with Ask's existing answer path; a trained one-pass
# model replaces the pieces the hard test set shows these rules get wrong (step 4 of the Ask rebuild, 22 Nov 2026).

GROUP_WORDS = r"(?:people|those|respondents|shoppers|buyers|users|purchasers|consumers|adults)"
AMONG = re.compile(rf"\bamong\s+(.+?)(?:,|:|\?|\s+(?=(?:what|how|which|do|did|does|are|is|where|why)\b))\s*(.*)$"
                   rf"|\bof\s+(?:the\s+)?{GROUP_WORDS}\s+who\s+(.+?),\s*(.*)$", re.I)
VERSUS = re.compile(r"(.+?)\s+(?:vs\.?|versus|compared with|or)\s+(.+?)(?:[,?.]|$)", re.I)
DID_AND_NOT = re.compile(r"\b(?:who\s+)?did and did not\s+(.+?)(?:\s+because|\s+due|,|\?|$)", re.I)
TOP = re.compile(r"\btop\s*(\d+|three|five|ten)\b|\b(?:which|what|where)\b.*\b(?:most|leading)\b|\b(\d+|three|five|ten) most\b", re.I)
COUNTS = re.compile(r"\b(breakdown|main reason|why are|how satisfied|preferred way|more or less than|for work|compare with 2025|work, personal)\b", re.I)
CHAIN = re.compile(r"\bfunnel\b|→|->|\beach step\b", re.I)
NUMBERS = {"three": 3, "five": 5, "ten": 10}
DATES = re.compile(r"\b(?:on|in|the|from|to|for|of)?\s*\(?\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?: \d{4})?\)?(?: (?:survey|wave|week))?\b"
                   r"|\b(?:in |of |across |over )?(?:the )?(?:latest|(?:each of )?the last (?:\d+|two|three|four|five|six|eight|ten|twelve)(?: (?:survey|wave|week)s?)"
                   r"|last (?:survey|wave|week)|every week|each week)(?: (?:survey|wave|week)s?)?\b"
                   r"|\b(?:per|according to) the [^,?]+ survey\b", re.I)


def demographic(text: str) -> dict | None:
    """A group in people's words as a condition on the survey's own demographics, or None: men, women, 18-34, 55+,
    under 30, urban, strong Republicans, an income range."""
    t = text.lower().strip(" ,.?:-")
    if re.search(r"\b(women|female)\b", t):
        return {"q": "D1", "is": ["Female"]}
    if re.search(r"\b(men|male)\b", t):
        return {"q": "D1", "is": ["Male"]}
    if m := re.search(r"\b(\d{2})\s*[-–]\s*(\d{2})\b", t):
        return {"q": "D2", "between": [int(m[1]), int(m[2])]}
    if m := re.search(r"\b(?:under|younger than)[- ](\d{2})", t):
        return {"q": "D2", "between": [18, int(m[1]) - 1]}
    if m := re.search(r"\b(\d{2})\s*(?:\+|and (?:older|over|up)|or older)|\bover[- ](\d{2})", t):
        return {"q": "D2", "between": [int(m[1] or m[2]), 120]}
    for area in ("urban", "suburban", "rural"):
        if re.search(rf"\b{area}\b", t):
            return {"q": "D6", "is": [area.title()]}
    if "republican" in t:
        return {"q": "D7", "is": ["Strongly agree with most policies of the Republican"]}
    if "democrat" in t:
        return {"q": "D7", "is": ["Strongly agree with most policies of the Democratic"]}
    for label, (pattern, (low, high)) in ask_reader.INCOME_GROUPS.items():
        if re.search(pattern, t):
            bands = {(0, 50_000): ["under $25", "$25,000"], (50_000, 100_000): ["$50,000"], (100_000, 10**9): ["$100,000", "$150,000", "$200,000"]}
            return {"q": "D5", "is": bands[(low, high)]}
    return None


YES_NO = {"yes", "no", "don't know", "not sure", "cannot remember", "can't remember", "can’t remember", "don't recall", "prefer not to say"}
LIST_CUES = re.compile(r"\b(which|where|what (?:kind|type)s?|types?|categories|reasons?|why|how (?:much|satisfied))\b", re.I)


def offered(index: Index, key: str, within: set[int]) -> list[str]:
    """The answers a question offered in the named weeks: its file also holds the answers of codes reused for other
    questions (a "Yes" in the weekly category lists), which a plan must never pick."""
    counts = index.counts(key)
    rows = {i for i, w in enumerate(counts["waves"]) if w[0] in within}
    seen = {int(a) for w, c, a in zip(counts["w"], counts["c"], counts["a"]) if w in rows and c == 0}
    return [counts["answers"][a][2] for a in sorted(seen)]


def screener(index: Index, key: str, text: str, within: set[int]) -> str | None:
    """The module's yes/no question for a group or share of buyers ("off-price buyers" is O1 "Have you purchased from an
    off-price retailer?", not O2's list of stores): same code letters, asked in the same weeks, sharing a word."""
    from api.ask_index import stems
    prefix = re.match(r"[A-Za-z]+", index.docs[key]["qcode"])[0].upper()
    said = set(stems(text))
    for other, doc in sorted(index.docs.items(), key=lambda kv: kv[1]["qcode"]):
        if other != key and re.match(r"[A-Za-z]+", doc["qcode"])[0].upper() == prefix and not within.isdisjoint(doc["surveys"]) \
                and said & set(stems(doc["text"])):
            answers = {a.lower() for a in offered(index, other, within)}
            if "yes" in answers and answers <= YES_NO:
                return other
    return None


GENERIC = {"product", "products", "purchas", "bought", "buy", "share", "people", "past", "two", "week", "weeks", "month", "months",
           "survey", "latest", "each", "last", "online", "store", "stores", "categori"}


def items(text: str, answers: list[str]) -> list[str]:
    """The list answers a phrase names in other words: "grocery" is "Food or beverages (i.e., groceries)", "going to a bar"
    is "Gone to a bar", "none of the activities" is "None of these". The one answer sharing the most of the phrase's own
    words (by stem, the survey's frame words aside); none when two tie or nothing is shared."""
    from api.ask_index import stems
    said = set(stems(text)) - GENERIC
    # "GenAI shoppers", a funnel's "GenAI shopping": those who have done it (the step read as anyone asked, 100%, on staging)
    did = re.search(r"\b(shoppers|users|buyers|purchasers|shopping|buying|using|purchasing)\b", text, re.I)
    scored = sorted(((len(said & (set(stems(a)) - GENERIC)), bool(did and re.match(r"(have|has|yes|purchased|bought|used)\b", a, re.I)), a)
                     for a in answers), reverse=True)
    if not scored or scored[0][0] == 0 or (len(scored) > 1 and scored[1][:2] == scored[0][:2]):
        return []
    return [scored[0][2]]


def condition(text: str, index: Index, within: set[int], avoid: str | None = None) -> dict | None:
    """One part's survey question and answers, read by Ask's own answer path in the named weeks: its named answers (a
    total's parts, "any" for anyone who chose one) among those it offered then, Yes for a yes/no question, else any."""
    from api import assistant   # the answer path reads this module's callers; imported here, never at load
    if group := demographic(text) if len(text.split()) <= 4 else None:
        return group
    # the study's own country, or a China plan's parts were searched in the US waves (none of them in within)
    found = assistant.answer(text, index, within, True, combined=False, market=index.country.get(min(within)) if within else None)
    if found.get("mode") != "figures" or not found.get("sources"):
        return None
    key = found["sources"][0]["key"]
    if avoid and key == avoid:   # what is counted is never the group's own question ("Amazon's share among holiday purchasers")
        found = next((assistant.answer(text, index, within, True, key=c["key"], combined=False) for c in candidates(text, index, within, {})
                      if c["key"] != avoid and c.get("family") == index.docs[avoid]["family"]), None) or {}
        if found.get("mode") != "figures" or not found.get("sources"):
            return None
        key = found["sources"][0]["key"]
    answers = offered(index, key, within)
    yes_no = bool(answers) and {a.lower() for a in answers} <= YES_NO
    named_here = (found.get("verify") or {}).get("focus") or []
    if not yes_no and not named_here and len(answers) >= 4 and not LIST_CUES.search(text) \
            and re.search(r"\b(buy|bought|buyers?|purchas\w*|shop\w*)\b", text, re.I) and (other := screener(index, key, text, within)):
        key, answers, yes_no = other, offered(index, other, within), True
    asked_as = index.counts(key)["sources"]
    codes = {sid: asked_as[sid][0] for sid in within if sid in asked_as}   # each week's own code (FW1's older codes name q6)
    named = (found.get("verify") or {}).get("focus") or [] if key == found["sources"][0]["key"] else []
    if any(n.startswith("Any (") for n in named):
        return {"q": codes, "key": key, "any": True}
    labels = [part for n in named for part in (re.search(r"\((.+ \+ .+)\)$", n)[1].split(" + ") if re.search(r"\((.+ \+ .+)\)$", n) else [n.split(": ")[-1]])]
    labels = [a for a in labels if a in answers] or [answers[i] for i in assistant.focus(text, answers, loose=True)] \
        or (items(text, answers) if not yes_no else [])
    if not labels and "Yes" in answers:
        labels = ["Yes"]
    return {"q": codes, "key": key, **({"is": labels} if labels else {"any": True})}


MORE_LIKELY = re.compile(r"\b(?:are|were|is)\s+(.+?)\s+more likely(?:\s+than\s+(.+?))?\s+to\s+(.+?)(?:[?.]|$)", re.I)
BOTH = re.compile(r"\bboth\s+(.+?)\s+and\s+(.+?)(?=[,?]|$)|(.+?)\s+(?:AND|and also)\s+(.+?)(?=[,?]|$)")
EITHER = re.compile(r"\beither(?: one)?\b|counting each (?:person|one) once|\bor both\b", re.I)
NOT_ALSO = re.compile(r"\b(?:did|do|does) NOT(?: also)?\b")
EACH = re.compile(r"\b(each|every)\b|\bweek by week\b", re.I)
CUT_QUESTIONS = {"gender": "D1", "urbanicity": "D6"}   # "by gender", "urban, suburban and rural": every answer of it


def sides(left: str, right: str) -> tuple[str, dict, str, dict] | None:
    """The two groups of "X vs Y" in people's words: the fewest words next to "vs" that read as a demographic, or one
    said earlier ("What share of women used AI…, compared with men")."""
    for k in range(1, 5):
        b = " ".join(right.split()[:k]).strip("?,.;:")
        if not (gb := demographic(b)):
            continue
        for a in list(reversed(left.split())) + [" ".join(left.split()[-j:]) for j in range(2, 5)]:   # one word first
            if (ga := demographic(a)) and ga != gb:
                return a, ga, b, gb
    return None


def age_bands(text: str) -> dict | None:
    """Several age bands named at once ("18-34, 35-54, 55+"): one group each."""
    found = re.findall(r"\b\d{2}\s*[-–]\s*\d{2}\b|\b\d{2}\s*\+|\b\d{2} and (?:older|over)\b", text)
    return {band: demographic(band) for band in found} if len(found) >= 2 else None


def resolve(text: str, index: Index, within: set[int], joined: str | None, avoid: str | None = None) -> dict | None:
    """What is counted: one part, or two joined by both / either / not ("both ChatGPT and Gemini": one question's two
    answers; "both cut spending and paying attention", "either an off-price retailer or a dollar store": two questions,
    the verb said once carried to the second, "bought from")."""
    cond = condition(text, index, within, avoid)
    if joined and cond and len(cond.get("is", [])) >= 2:   # two answers of one question
        return {"both": [{**cond, "is": [a]} for a in cond["is"]]} if joined == "both" else cond
    split = BOTH.search(text) if joined == "both" else re.search(r"^(.*?)\beither\s+(.+?)\s+or\s+(.+?)(?=[,?]|$)", text, re.I) if joined == "either" else None
    if split:
        if joined == "both":
            left, right = (split[1], split[2]) if split[1] else (split[3], split[4])
            if split[1]:   # "bought groceries both in a store and online": the words before "both" belong to each side
                said = re.sub(r"^\s*(?:what share|how many(?: people)?|share)\s+(?:who\s+)?", "", text[:split.start()], flags=re.I)
                left, right = said + left, said + right
        else:
            verb = re.sub(r"^\s*(?:what share|how many(?: people)?)\s+", "", split[1], flags=re.I)
            left, right = verb + split[2], verb + split[3]
        conds = [condition(left, index, within), condition(right, index, within)]
        if all(conds) and conds[0]["key"] != conds[1]["key"]:
            return {joined: conds}
    return cond


def plan_weeks(question: str, ids: dict[str, int], last: int | None = None) -> list[str]:
    """The weeks a plan runs over: those the question names, else the last `last` (the AI's reading of "each of the last
    four surveys"), else the newest. fill and ai_plan."""
    named = weeks(question, ids)
    if not named and last:
        return sorted(ids)[-last:]
    dates = sorted(d for d, sid in ids.items() if sid in named) if named else [max(ids)]
    days = len(re.findall(r"\b\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", question, re.I))
    if len(dates) > 2 and not EACH.search(question) and (days >= 2 or re.search(r"\bbetween\b", question, re.I)):
        dates = [dates[0], dates[-1]]   # "between 21 Sep and 16 Nov", "28 Sep vs 16 Nov": the two weeks, not those between
    return dates


def fill(question: str, index: Index, visible: set[int], ids: dict[str, int]) -> dict | None:
    """The plan for one question (api/ask_engine.py runs it), or None when a part finds no survey question."""
    dates = plan_weeks(question, ids)
    test = bool(re.search(r"\bsignifican", question, re.I))
    within = visible & {ids[d] for d in dates}
    plan: dict = {"waves": dates}
    if POOLED.search(question):
        plan["per"] = "pooled"
    if test:
        plan["test"] = True
    rest = DATES.sub(" ", question)
    if CHAIN.search(rest):
        body = re.split(r"\bfunnel from\b|:", rest, maxsplit=1)[-1]
        steps = [s for s in re.split(r"→|->|\bthen\b|\bto\b", body) if len(s.split()) >= 2]
        plan.update(op="chain", steps=[c and {**c, "say": " ".join(s.split()).strip(" ,.?")} for s in steps for c in [condition(s, index, within)]])
        return plan if all(plan["steps"]) else None   # each step named in the person's words ("GenAI shopping"), not "step 2"
    among = said_among = ""
    if (m := AMONG.search(rest)) and not re.search(r"\b(vs\.?|versus)\b", m[1] or m[3] or "") and not demographic(m[1] or m[3] or ""):
        among, rest = (m[1], m[2]) if m[1] else (m[3], m[4])
        said_among = among   # as the person said it, for the answer ("people who expect the economy to get worse")
        among = re.sub(rf"^\s*(?:the\s+)?{GROUP_WORDS}\s+(?:who|that|with)\s+", "", among, flags=re.I)
        conds = [condition(g, index, within) for g in re.split(r"\bwho\b", among) if g.strip()]
        if not all(conds):
            return None
        plan["among"] = conds[0] if len(conds) == 1 else {"both": conds}
    # "Are GenAI shoppers more likely than other AI users to …": the group and the rest; never "women or men", a
    # demographic split (it took "women" against everyone else, 38 bank questions, 22 Nov 2026)
    if (m := MORE_LIKELY.search(rest)) and not demographic(m[1]):
        group = condition(m[1], index, within)
        if not group:
            return None
        plan["by"] = {"groups": {m[1].strip(): group, (m[2] or "everyone else").strip(): {"not": group}}}
        rest = m[3]
    elif m := DID_AND_NOT.search(rest):
        split = condition(m[1], index, within)
        if not split:
            return None
        plan["by"] = {"groups": {"did": split, "did not": {"not": split}}}
        rest = rest[:m.start()] + rest[m.end():]
    elif len(incomes := [g for g, (pattern, _) in ask_reader.INCOME_GROUPS.items() if re.search(pattern, rest.lower())]) >= 2:
        plan["by"] = {"groups": {g: demographic(g.lower().split("(")[1]) for g in incomes}}
        for _, (pattern, _) in ask_reader.INCOME_GROUPS.items():   # the dollars said, out of what is counted
            rest = re.sub(pattern, " ", rest, flags=re.I)
    elif bands := age_bands(rest):
        plan["by"] = {"groups": bands}
        for band in bands:
            rest = rest.replace(band, " ")
        rest = re.sub(r"\b(?:for |among )?ages?\b|\b(?:vs\.?|versus|or|and)\b(?=[\s,]*(?:[,?]|$))", " ", rest)
    else:
        for m in re.finditer(r"\s+(?:vs\.?|versus|compared with|or|and)\s+", rest, re.I):
            if found := sides(rest[:m.start()], rest[m.end():]):
                a, ga, b, gb = found
                plan["by"] = {"groups": {a: ga, b: gb}}
                rest = rest[:m.start()].replace(a, " ") + " " + rest[m.end():].replace(b, " ", 1)
                break
    rest = re.sub(r"\b(?:strong(?:ly)?|supporters?|only|(?:for |of )?households(?: earning)?|differ(?: for| on| between)?)\b", " ", rest, flags=re.I) \
        if "by" in plan else rest   # the group's own words, out of what is counted
    rest = re.sub(r"(?:\s*[,;:]\s*(?:and|or|vs\.?)?\s*)+(?=[,?.]|$)|\s+(?:and|or|vs\.?)\s*(?=[,?.]|$)", " ", rest)
    cut = next((CUT_QUESTIONS[d] for d, v in ask_reader.read(rest)["cuts"].items() if v == "all" and d in CUT_QUESTIONS), None)
    if cut and "by" not in plan:
        plan["by"] = {"q": cut}
    if m := TOP.search(rest):
        plan.update(op="top", top=NUMBERS.get((m[1] or m[2] or "5").lower(), int(m[1] or m[2] or 5) if (m[1] or m[2] or "5").isdigit() else 5))
    elif COUNTS.search(rest):
        plan["op"] = "counts"
    joined = "both" if BOTH.search(rest) else "either" if EITHER.search(rest) else None
    asked = NOT_ALSO.sub(" ", rest)
    if among and len(ask_reader.read(asked)["about"].split()) <= 3:   # "what is the main reason", among those spending more
        asked = f"{asked.rstrip(' ?.,')} ({among.strip()})"
    group_key = (plan.get("among") or {}).get("key")
    ask = resolve(asked, index, within, joined, group_key)
    if not ask:
        return None
    if NOT_ALSO.search(rest):
        ask = {"not": ask}
    plan["ask"] = {"q": ask["q"], "key": ask.get("key")} if plan.get("op") in ("top", "counts") and "q" in ask else ask
    plan["say"] = {"among": said_among.strip(" ,?.:"), "ask": NOT_ALSO.sub(" ", rest).strip(" ,?.:")}   # the person's own words, for the answer
    return plan



# ---- the answer from a plan: what Ask shows for a combined question (step 5 of the Ask rebuild, 22 Nov 2026) ----
# Who calls it: api/assistant.py answer, for a question that joins survey questions, groups, weeks or a test (COMBINED),
# before its single-question path; None hands the question back to that path.
COMBINED = re.compile(r"\bamong\b|\bof (?:the )?(?:people|those) who\b|\b(?:vs\.?|versus|compared with)\b|\bmore likely\b"
                      r"|\bdid and did not\b|\bboth\b.+\band\b|\band also\b|(?-i:\bAND\b)|\beither\b|\bcounting each\b|\bfunnel\b|→|->|\bsignifican"
                      r"|\b\d{2}\s*[-–]\s*\d{2}\b|\b\d{2}\s*\+|\bunder[- ]\d{2}|\b(?:did|do|does) NOT\b", re.I)


def described(cond: dict, index: Index) -> str:
    """A condition in plain words: the survey question's name and the answers counted."""
    if "both" in cond or "either" in cond:
        return (" and " if "both" in cond else " or ").join(described(c, index) for c in cond.get("both") or cond["either"])
    if "not" in cond:
        return "not " + described(cond["not"], index)
    if "between" in cond:
        low, high = cond["between"]
        return f"aged {low}+" if high >= 120 else f"aged {low}-{high}"
    if isinstance(cond.get("q"), str):   # a demographic
        return " / ".join(cond.get("is", []))
    doc = index.docs.get(cond.get("key") or "", {})
    name = doc.get("name") or doc.get("text", "")[:60]
    return f"{name}: {'any' if cond.get('any') else ' or '.join(cond.get('is', []))}"


SURVEY_AGE_BANDS = {(18, 29), (30, 44), (45, 60), (61, 120)}   # the age bands Ask's single-question path cuts by already


def joins(cond: dict | None) -> bool:
    return bool(cond) and any(k in cond for k in ("both", "either", "not"))


def needs_plan(plan: dict) -> bool:
    """Whether a plan does what Ask's single-question path cannot: both / either / not, a funnel, groups defined by
    another question's answers or by ages the survey does not cut by, a group across several weeks or of two answers,
    weeks pooled, or a change tested between two weeks. Otherwise that path answers, in its own words: sent here as well, by gender,
    standard age bands and named income groups, the 6,000-question bank lost 257 right answers (22 Nov 2026)."""
    groups = list(((plan.get("by") or {}).get("groups") or {}).values())
    return (plan.get("op") == "chain" or joins(plan.get("ask")) or joins(plan.get("among"))
            or any(isinstance(g.get("q"), dict) or joins(g) for g in groups)
            or any(g.get("q") == "D2" and tuple(g["between"]) not in SURVEY_AGE_BANDS for g in groups)
            or (bool(plan.get("among")) and len(plan["waves"]) > 1)
            or (bool(plan.get("among")) and plan.get("op") in ("top", "counts"))   # a ranking within a group: the single path
            # cannot, and right pattern plans for 8 hard / held-out cases went there (H032, H087, H106, X016…; 30 Nov 2026)
            or (plan.get("per") == "pooled" and len(plan["waves"]) > 1)   # the single path never pools: it answered Y016 from 2019-2026
            or (bool(plan.get("test")) and not groups and len(plan["waves"]) == 2))


def plan_layout(plan: dict, rows: list[dict], shown: list[dict], subject: str, say: dict, index: Index, published, ids: dict) -> dict | None:
    """The combined answer in the manager's layout (api/ask_layout.py): groups split by another question's answers (T6), one
    group against everyone (T6, everyone worked out too), a both/either beside each part (T7), week by week, or a top list;
    None for a funnel, which keeps its own sentence."""
    from api import ask_engine, ask_layout, assistant
    from api.ask_figures import label_date
    weeks = plan["waves"]
    latest = [r for r in shown if r["when"] == shown[-1]["when"]]
    one_week = latest[0]["when"] if latest[0]["when"] != "pooled" else None   # a split or a single figure is one week's
    start = ask_layout.opening(one_week or weeks[0], one_week or weeks[-1], index.newest)
    row = lambda r: (r.get("group") or r["label"], r["pct"], r["n"], r["base"])   # noqa: E731
    wave = index.waves.get(max(ids[w] for w in weeks), {})   # the study's newest wave: its country and survey name
    country = wave.get("country") or "US"
    who = f"{say['among']} in {'China' if country == 'CN' else 'the US'}" if say.get("among") else ask_layout.PEOPLE[country]
    op = plan.get("op", "share")
    if not assistant.subject_of(say.get("ask", "")) and not plan.get("planned_by"):   # no plain phrase for it ("Recent retailers: any"):
        subject = f"gave the answer “{subject}”"   # said as the answer chosen; the AI's say_ask is already one ("did not buy food at Target")
    if op == "chain":
        found = None
    elif op in ("top", "counts"):
        found = ask_layout.ranked_rows([row(r) for r in shown], start, who)
    elif "by" in plan:
        found = ask_layout.compared_rows([row(r) for r in latest], subject, start, "T6")
    elif len(shown) > 1:
        found = ask_layout.series_rows([(r["when"], r["pct"], r["n"], r["base"]) for r in shown], subject, who, index.newest)
    elif plan.get("among"):   # the group against everyone asked the same, worked out the same way
        everyone = [r for r in ask_engine.run({k: v for k, v in plan.items() if k not in ("among", "say")}, published, ids)
                    if r.get("pct") is not None and r["when"] == shown[0]["when"]]   # the same week as the group's figure
        found = ask_layout.compared_rows([(say.get("among") or "the group", *row(shown[0])[1:])] + [(f"all {ask_layout.PEOPLE[country]}", *row(r)[1:]) for r in everyone[:1]],
                                         subject, start, "T6") if everyone else None
    else:   # both / either / not: the result beside each part
        parts = (plan.get("ask") or {}).get("both") or (plan.get("ask") or {}).get("either") or []
        figures = [(described(c, index), *row(r)[1:]) for c in parts[:2]
                   for r in [x for x in ask_engine.run({**plan, "ask": c}, published, ids) if x.get("pct") is not None and x["when"] == shown[0]["when"]][:1]]
        found = ask_layout.single_row(row(shown[0]), subject, start, who, figures)
    if not found:
        return None
    span = label_date(weeks[0]) if len(weeks) == 1 else f"{label_date(weeks[0])} to {label_date(weeks[-1])}"
    survey = ask_layout.survey_name(wave.get("survey_family") or "CSI-US", country, wave.get("title", ""))
    return {**found, "survey": survey, "source": f"{survey}, {span}", "title": subject[0].upper() + subject[1:]}


# ---- the AI's plan (step P3 of docs/research/ask-cip-rebuild-2026-11-27/07-ai-roadmap-architecture.md, 29 Nov 2026) ----
# The patterns above miss wordings people use ("55-and-overs", "strong Republicans", "did NOT also"): the held-out-2
# set's Y003, Y026 and Y017. When the AI is on and the page asks for its check, the AI writes the plan instead
# (api/ask_model.py write_plan) over the same candidates; the fixed checks below run before any figure is shown, and the
# patterns answer when the AI is off or fails twice.
# "than last month" and an unfiltered "top 3" are one survey question: 7 of the real set's 24 joins paid for a plan the
# single-question path then answered (Gemini's review, 30 Nov 2026)
# Nor is a comparison of two periods ("September vs October 2026", "2025 vs 2026", "the first and latest wave", "this week vs
# last week", "26 Oct versus 16 Nov"): one survey question over time, which that path answers (30 Nov 2026). A "vs", "and"
# or "than" with a period after it is no join; a group on either side of "top 3" is ("among Gen Z, top 3", "top 3 among Gen Z")
PERIOD = (rf"(?:(?:in|on|the|of|from)\s+)*(?:(?:\d{{1,2}}\s+)?(?:{'|'.join(sorted(ask_reader.MONTHS, key=len, reverse=True))})|20\d\d|q[1-4])\b"
          r"|(?:(?:in|on|the)\s+)*(?:latest|last|previous|prior|first|second|this|same|past|newest)\s+(?:\w+\s+)?"
          r"(?:week|wave|survey|month|quarter|year|season)s?\b|a year ago\b")
NO_PERIOD = rf"(?!\.?\s+(?:{PERIOD}))"
FILTER = r"(?:\b(?:among|of those|for people|by)\b|\b(?:people|those|shoppers|buyers|users|consumers) who\b)"   # "Who are the top 3…" is not a group
MAY_JOIN = re.compile(COMBINED.pattern.replace(r"compared with)\b", r"compared with)\b" + NO_PERIOD).replace(r"(?-i:\bAND\b)", r"(?-i:\bAND\b)" + NO_PERIOD)
                      + rf"|\bthan\b(?!\s+(?:last\b|a year|prior|previous|before|earlier|usual|expected|{PERIOD}))"
                      r"|\band (?:over|older)\b|-and-overs?\b|\b(?:republicans?|democrats?)\b"
                      rf"|\btop \d+\b(?=.*{FILTER})|{FILTER}.*\btop \d+\b|\beach of the last\b|\b(?:not|never|without)\b"
                      r"|\bwho also\b|\bpooled\b|\bcombined\b", re.I)
AI_CANDIDATES = 14   # candidates the AI reads, best rank first (the needed question was in a part's top 10 for 124 of 126;
# 10 candidates with 15 answers each lost 3 of held-out-2's 18 right answers, slice test of 30 Nov 2026)
NOT_WORDS = re.compile(r"\b(?:not|never|without|didn'?t|don'?t|haven'?t|other than)\b", re.I)
# words that let a not stand where the question has no not: "everyone else", "other AI users", "non-buyers", "except"
OTHERS = re.compile(r"\b(?:else|others?|rest|non-?\w+|except|excluding|aside from)\b", re.I)
DEMOGRAPHICS = ("D1", "D2", "D3", "D4", "D5", "D6", "D7")   # gender, age, relationship, ethnicity, income, area, politics


def ai_plan(question: str, index: Index, visible: set[int], ids: dict[str, int], published) -> dict | None:
    """The AI's plan for a question that joins survey questions, groups or weeks, in api/ask_engine.py's format and
    checked; one second try told what was wrong. None when the AI is off, reads it as one survey question, or fails twice."""
    from api import ask_engine, ask_model
    from api.ask_index import stems
    found = candidates(question, index, visible, ids)[:AI_CANDIDATES]
    if not found:
        return None
    within = visible & {ids[d] for d in plan_weeks(question, ids)}
    newest = max(within or visible & set(ids.values()))
    people = ask_engine.people_of(published / "waves" / str(newest) / "people.json.gz")
    demographics = {code: ask_engine.answers_of(people, code, newest) for code in DEMOGRAPHICS}
    said = set(stems(question))
    answers = {str(n): sorted(offered(index, hit["key"], within), key=lambda a: -len(said & set(stems(a))))
               for n, hit in enumerate(found, 1)}   # those the question names first, as the single-question reading lists them
    lines = [f"{n}. [{hit['qcode']}] " + ask_model.describe_for_ai({**hit, "family": "", "answers": answers[str(n)]}) for n, hit in enumerate(found, 1)]
    prompt = ("Demographic questions:\nD2 age in years: give low and high\n"   # the fixed part first: cached by OpenAI
              + "\n".join(f"{code} {(ask_engine.question_in(people, code) or {}).get('text', '')[:60]}: {'; '.join(labels)}"
                          for code, labels in demographics.items() if code != "D2" and labels)
              + f"\n\nQuestion: {question}\nCandidates:\n" + "\n".join(lines))
    fix = ""
    for _ in range(2):
        written = ask_model.write_plan(prompt, fix)
        if not written or not written.get("compound"):
            return None
        plan, problems = from_ai(written, found, answers, demographics, question, index, ids)
        if not problems and single_question(plan, question):
            return None
        if not problems:
            problems = result_problems(plan, ask_engine.run(plan, published, ids))
        if not problems:
            return {**plan, "planned_by": "ai"}
        fix = f"Your plan: {json.dumps(written)}\nIt was wrong: {' '.join(problems)} Write the corrected plan."
    return None


def from_ai(written: dict, found: list[dict], answers: dict[str, list[str]], demographics: dict[str, list[str]], question: str,
            index: Index, ids: dict[str, int]) -> tuple[dict, list[str]]:
    """The AI's plan (api/ask_model.py PLAN_SCHEMA) in api/ask_engine.py's format, and what is wrong with it: a ref that is
    neither a candidate nor a demographic, an answer the question never offered, an age with no range, groups of one, or
    a question saying "not" with no not in the plan."""
    from api import ask_engine, assistant
    problems: list[str] = []
    op = "chain" if len(written["steps"]) >= 2 else written["op"]   # steps written are a funnel, whatever op says (Y013, 29 Nov)

    def part(p: dict) -> dict | None:
        ref = p["ref"].strip()
        if ref == "D2":
            if p["low"] is None:
                problems.append("D2 (age) needs low and high.")
                return None
            return {"q": "D2", "between": [p["low"], p["high"] or 120]}
        if ref in demographics:
            chosen = [a for a in demographics[ref] if a in ask_engine.picked(demographics[ref], p["answers"])]
            if not chosen:
                problems.append(f"{ref} has no answer {p['answers']}; its answers are {demographics[ref]}.")
            return {"q": ref, "is": chosen} if chosen else None
        if ref not in answers:
            problems.append(f"{ref} is not a candidate number or demographic code.")
            return None
        key = found[int(ref) - 1]["key"]
        asked = index.counts(key)["sources"]
        codes = {sid: asked[sid][0] for sid in ids.values() if sid in asked}   # each week's own code
        chosen = [a for a in answers[ref] if a in ask_engine.picked(answers[ref], p["answers"])]
        if p["any"] and not p["answers"]:   # answers named win over any: "ChatGPT" with any on counted every AI user (Y005, 29 Nov)
            plain = re.sub(r"['’]s\b", "", question)   # "Walmart's share" names Walmart
            if op == "share" and (named := [answers[ref][i] for i in assistant.focus(plain, answers[ref])]):
                problems.append(f"The question names {named}, answers of question {ref}: count those, not any answer.")   # Y027
            return {"q": codes, "key": key, "any": True}
        if p["answers"] and not chosen:
            problems.append(f"Question {ref} has no answer {p['answers']}; copy its answers exactly.")
            return None
        return {"q": codes, "key": key, **({"is": chosen} if chosen else {})}

    def condition_of(c: dict | None) -> dict | None:
        if not c or not c["parts"]:
            return None
        parts = [part(p) for p in c["parts"]]
        if None in parts:
            return None
        joined = parts[0] if c["join"] == "one" or len(parts) == 1 else {c["join"]: parts}
        return {"not": joined} if c["not"] else joined

    plan: dict = {"waves": plan_weeks(question, ids, written["last_n"] if written["when"] == "last_n" else None), "op": op}
    if op == "chain":
        plan["steps"] = [s and {**s, "say": step["say"]} for step in written["steps"] for s in [condition_of(step["cond"])]]
        if len(plan["steps"]) < 2 or None in plan["steps"]:
            problems.append("A funnel needs two or more steps, each a condition.")
    else:
        ask = condition_of(written["ask"])
        if not ask:
            problems.append("ask, what is counted, is missing.")
        elif op in ("top", "counts"):
            if "key" not in ask:
                problems.append("For a top list or breakdown, ask is one candidate question with no answers.")
            ask = {"q": ask.get("q"), "key": ask.get("key")}
            if op == "top":
                plan["top"] = written["top"] or 5
        elif "key" in ask and "is" not in ask and "any" not in ask:
            ask["any"] = True   # a share of a question with no answer named: anyone who chose one
        plan["ask"] = ask
    if among := condition_of(written["among"]):
        plan["among"] = among
    groups = {g["name"]: condition_of(g["cond"]) for g in written["groups"]}
    if len(groups) == 1 or None in groups.values():
        problems.append("groups need two or more, each a condition.")
    elif groups:
        plan["by"] = {"groups": groups}
    if written["per"] == "pooled":
        plan["per"] = "pooled"
    if written["test"]:
        plan["test"] = True
    plan["say"] = {"among": written["say_among"], "ask": written["say_ask"]}
    conditions = [written["ask"], written["among"], *(g["cond"] for g in written["groups"]), *(s["cond"] for s in written["steps"])]
    named = [a for c in conditions if c for p in c["parts"] for a in p["answers"]]
    # an answer that says it ("Not yet started") is the question's not: the check refused H122's right plan (30 Nov 2026)
    if NOT_WORDS.search(question) and not any(c and c["not"] for c in conditions) and not any(NOT_WORDS.search(a) and a.lower() in question.lower() for a in named):
        problems.append("The question says not, never or without, but no condition has not=true.")
    if not NOT_WORDS.search(question) and not OTHERS.search(question) and any(c and c["not"] for c in conditions):
        problems.append("The question never says not: no condition may have not=true.")   # "Perplexity use" read as did not use (Y004)
    return plan, problems


def single_question(plan: dict, question: str) -> bool:
    """Whether the AI's plan is what Ask's single-question path answers already, and better: two answers of one question
    compared ("Walmart vs Target nonfood shoppers", read as people who bought at both), or a standard split by gender,
    generation, income or region drawn as made-up age bands ("by generation"). That path got them right (29 Nov 2026)."""
    if plan.get("among") or plan.get("steps") or plan.get("test") or plan.get("per") == "pooled":   # that path never pools weeks
        return False
    ask = plan.get("ask") or {}
    parts = ask.get("both") or ask.get("either") or []
    one_question = len({json.dumps(p.get("q"), sort_keys=True, default=str) for p in parts}) == 1 and all("key" in p for p in parts)
    groups = list(((plan.get("by") or {}).get("groups") or {}).values())
    if parts and one_question and not groups and re.search(r"\b(?:vs\.?|versus|compared with)\b", question, re.I):
        return True
    standard_split = bool(ask_reader.read(question)["cuts"])
    return standard_split and bool(groups) and all(isinstance(g.get("q"), str) for g in groups) and \
        not re.search(r"\b\d{2}\s*[-–+]|\bunder\b|\bover\b|\bolder\b", question, re.I)


def result_problems(plan: dict, rows: list[dict]) -> list[str]:
    """What the figures show is wrong with a plan: none at all, a group with nobody in it, or every share 100% (what is
    counted is the group itself, or a follow-up asked only of those who did it: Y022 "100% of 37", Y023)."""
    shown = [r for r in rows if r.get("pct") is not None]
    if not shown:
        return ["It gives no figures: those questions were not asked of the same people in those weeks."]
    if any(r.get("group") and not r["base"] for r in rows):
        return ["A group has nobody in it: check its answers."]
    if plan.get("op", "share") == "share" and all(r["pct"] == 100.0 for r in shown):
        return ["Every figure is 100%: what is counted is the group itself, or a question asked only of people who already did "
                "it; count with the question that asks whether they did it."]
    if plan.get("op", "share") == "share" and all(r["pct"] == 0.0 for r in shown):   # Y026: a group put inside what is counted
        return ["Every figure is 0%: a condition contradicts the group (two answers of one question both required?). Compared "
                "groups go in groups, not in ask or among."]
    return []


def studies(question: str, index: Index, visible: set[int], market: str | None = None):
    """The weeks a plan may run over, one study at a time (a plan joins one study's respondents), fielded date → survey id:
    the weekly tracker of the country the question names or the page's market sets (the US when neither); then, when that
    gives no plan, the annual or ad hoc study of the question's best-matching survey question (30 Nov 2026). answer."""
    from api import assistant
    country = assistant.named_country(question) or market or "US"
    home = lambda w: w.get("country", "US") == country   # noqa: E731
    yield {w["wave_date"]: sid for sid, w in index.waves.items() if sid in visible and home(w) and w.get("study_type") == "tracker"}
    mine = {sid for sid in visible if home(index.waves.get(sid, {}))}
    best = index.retrieve(question, ask_reader.read(question), 1, mine)[:1]
    if best and best[0]["study_type"] != "tracker":
        yield {w["wave_date"]: sid for sid, w in index.waves.items() if sid in mine and w.get("survey_family") == best[0]["family"]}


def answer(question: str, index: Index, visible: set[int], weighted: bool = False, quick: bool = True, market: str | None = None) -> dict | None:
    """Ask's answer to a combined question from its plan and the plan engine's figures, or None to answer it as before.
    quick=False (the page's check) lets the AI write the plan when it is on (ai_plan), the patterns (fill) otherwise.
    market: the Ask page's selector (US or CN), unless the question names a country; the US when None."""
    from api import ask_engine, ask_figures as figures, ask_layout, ask_model, assistant
    by_ai = not quick and ask_model.ready() and bool(MAY_JOIN.search(question))
    if not COMBINED.search(question) and not by_ai:
        return None
    published = index.root.parent
    # at most two AI plans a question: the second only when the tracker gave none and the question's best match is an
    # annual or ad hoc study (studies), the case that study is for
    for ids in studies(question, index, visible, market):
        if not ids:
            continue
        plan = ai_plan(question, index, visible, ids, published) if by_ai else None
        if not (plan and needs_plan(plan)) and COMBINED.search(question):   # the patterns when the AI's plan is off or plain (Y019)
            plan = fill(question, index, visible, ids)
        if not plan or not needs_plan(plan):
            continue
        if weighted:
            plan["weighted"] = True   # Census weights per respondent (each wave's people.json), as the single-question path
        rows = ask_engine.run(plan, published, ids)
        shown = [r for r in rows if r.get("pct") is not None]
        if not shown or any(r.get("group") and not r["base"] for r in rows if r.get("when") == shown[-1]["when"]):
            continue   # a group with nobody in it: the plan misread a group, so the single-question path answers
        if plan.get("planned_by") or not result_problems(plan, rows):   # the patterns' plan, checked as the AI's is (Y023's 100%)
            break
    else:
        return None
    when = lambda r: figures.label_date(r["when"]) if r["when"] != "pooled" else "pooled"   # noqa: E731
    say = plan.get("say", {})
    subject = assistant.subject_of(say.get("ask", "")) or (say.get("ask") if plan.get("planned_by") else "") or described(plan.get("ask", {}), index)
    among = f"Among {say['among']}, " if say.get("among") else ""
    op = plan.get("op", "share")
    change = next((r for r in rows if r.get("label") == "change"), None)
    pct = lambda r: f"{r['pct']:.1f}%"   # noqa: E731
    count = lambda r: f"{r['n']:,} of {r['base']:,}"   # noqa: E731
    if op == "chain":
        headline = " → ".join(f"{r['label']} {pct(r)} ({count(r)})" for r in shown) + f", {when(shown[-1])}."
    elif op in ("top", "counts"):
        headline = (f"{among}top {len(shown)}" if op == "top" else f"{among}of {shown[0]['base']:,} asked").strip()
        headline = headline[0].upper() + headline[1:] + f", {when(shown[0])}: " + ", ".join(f"{r['label']} {pct(r)}" for r in shown) + "."
    elif "by" in plan:
        latest = [r for r in shown if r["when"] == shown[-1]["when"]]
        headline = f"{among}{subject}, {when(latest[0])}: " + "; ".join(f"{r.get('group')} {pct(r)} ({count(r)})" for r in latest) + "."
        if len(latest) == 2:
            (a, b) = latest
            p = p_value(a["n"], a["base"], b["n"], b["base"]) if a["base"] and b["base"] else 1.0
            gap = abs(a["pct"] - b["pct"])
            headline += (f" The {gap:.1f}-point gap is significant at 95% (p = {p:.3f})." if p < 0.05 else
                         f" The {gap:.1f}-point gap could be chance (p = {p:.3f}).")
    elif len(shown) > 1:
        series = ", ".join(f"{pct(r)} ({when(r)})" for r in shown)
        headline = f"{among}{subject}: {series}."
        if change:
            headline += (f" A change of {change['points']:+.1f} points, {'significant at 95%' if change['p'] < 0.05 else 'which could be chance'} (p = {change['p']:.3f}).")
    else:
        r = shown[0]
        headline = f"{among}{pct(r)} {subject} ({count(r)}, {when(r)})."
        headline = headline[0].upper() + headline[1:]
    headline = headline[0].upper() + headline[1:]
    groups = sorted({r.get("group") for r in shown if r.get("group")}, key=lambda g: [r.get("group") for r in shown].index(g))
    weeks_seen = list(dict.fromkeys(r["when"] for r in shown))
    if groups:
        head = ["Group", *[when({"when": w}) for w in weeks_seen]]
        table_rows = [[g, *[next((r["pct"] for r in shown if r.get("group") == g and r["when"] == w), None) for w in weeks_seen]] for g in groups]
        bases = [[next((r["base"] for r in shown if r.get("group") == g and r["when"] == w), None) for w in weeks_seen] for g in groups]
    else:
        labels = list(dict.fromkeys(r["label"] for r in shown))
        head = ["Answer", *[when({"when": w}) for w in weeks_seen]]
        table_rows = [[subject if lab == "share" else lab, *[next((r["pct"] for r in shown if r["label"] == lab and r["when"] == w), None) for w in weeks_seen]] for lab in labels]
        bases = [[next((r["base"] for r in shown if r["label"] == lab and r["when"] == w), None) for w in weeks_seen] for lab in labels]
    chart = None
    if len(table_rows) > 1 or len(weeks_seen) > 1:
        line = len(weeks_seen) > 2 and len(table_rows) <= 5
        chart = {"type": "line" if line else "bar", "unit": "%",
                 "categories": head[1:] if line else [str(r[0]) for r in table_rows],
                 "series": [{"name": str(r[0]), "data": r[1:]} for r in table_rows] if line else
                           [{"name": w, "data": [r[i + 1] for r in table_rows]} for i, w in enumerate(head[1:])]}
    keys = []
    for cond in [plan.get("ask"), plan.get("among"), *(plan.get("steps") or []), *((plan.get("by") or {}).get("groups") or {}).values()]:
        stack = [cond] if cond else []
        while stack:
            c = stack.pop()
            stack += c.get("both", []) + c.get("either", []) + ([c["not"]] if "not" in c else [])
            if c.get("key") and c["key"] not in keys:
                keys.append(c["key"])
    last = max(ids[w] for w in plan["waves"])
    sources = [{"id": f"S{i + 1}", "key": k, "survey_id": last, "wave_date": max(plan["waves"]), "qcode": index.docs[k]["qcode"],
                "question": index.docs[k]["text"], "name": index.docs[k].get("name", ""), "family": index.docs[k]["family"],
                "waves": len(plan["waves"]), "link": f"/w/{last}/questions/{index.docs[k]['qcode']}"} for i, k in enumerate(keys) if k in index.docs]
    read_as = [{"label": "Counted", "value": described(plan["ask"], index)}] if plan.get("ask") else []
    read_as += [{"label": "Among", "value": described(plan["among"], index)}] if plan.get("among") else []
    read_as += [{"label": "Split by", "value": " / ".join(plan["by"]["groups"]) if "groups" in plan["by"] else plan["by"]["q"]}] if plan.get("by") else []
    read_as += [{"label": "Steps", "value": " → ".join(described(c, index) for c in plan["steps"])}] if plan.get("steps") else []
    read_as += [{"label": "Weeks", "value": ", ".join(figures.label_date(w) for w in plan["waves"]) + (" pooled" if plan.get("per") == "pooled" else "")}]
    notes = ["Worked out from each week's respondents: every figure is a share of those asked the question, in the group named."]
    latest = shown[-1]
    # one week's share of everyone, no group: a funnel's later steps, groups and pooled weeks (some may not ask it) are smaller by design
    alone = op == "share" and latest["when"] != "pooled" and not plan.get("among") and not plan.get("by")
    screened = ask_layout.screened_note(latest["base"], int(index.waves.get(ids.get(latest["when"]), {}).get("qualified_n") or 0)) if alone else ""
    notes += [screened] if screened else []
    layout = plan_layout(plan, rows, shown, subject, say, index, published, ids)
    if layout and screened:
        layout["notes"].insert(0, screened)
    return {"answer": headline, "headline": headline, "mode": "figures", "no_source": False, "chart": chart, "layout": layout,
            "table": {"head": head, "rows": table_rows, "bases": [b[-1] or 0 for b in bases], "cell_bases": bases},
            "sources": sources, "suggestions": [], "notes": notes, "understood": "ai plan" if plan.get("planned_by") else "plan",
            "read_as": read_as, "plan": plan,
            "source_line": f"From {', '.join(s['qcode'] for s in sources)} ({'; '.join(s['question'][:80] for s in sources)}).",
            "scope": {"country": index.waves.get(last, {}).get("country") or "US", "period": ", ".join(figures.label_date(w) for w in plan["waves"][:3]) + ("…" if len(plan["waves"]) > 3 else ""),
                      "waves": len(plan["waves"]), "base": max((r["base"] for r in shown), default=0)}}
