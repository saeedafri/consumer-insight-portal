"""Ask CIP V2's answer on the page: the client's five parts (answer sentence, up to three key figures, one chart, the
question asked and its base, three to five follow-ups), written from the figures api/ask_v2.py execute counted.

Who calls it: api/ask_v2.py answer. The page's existing shape is kept (frontend/src/api.ts Answer and AskLayout:
`layout`, `sources`, `next`, `table`), so frontend/src/screens/Ask.tsx draws it as before; V2 adds `status`, `facts`
and a typed `patch` on each follow-up, which the server checks before running it.

Rules (Ask CIP Sample Questions.docx, 30 Nov 2026): the first sentence answers the question; exact figures to one
decimal (Python round), never "two in three"; changes between two shares in percentage points; a net (better minus
worse) is a difference in points, not a share; no "significant" unless the test was run; a small base is said, and never
called highest or lowest. Templates go by the shape of the result, never by the question's wording, and every number
in the text is one of the facts (problems checks it).
"""
from __future__ import annotations

import re

from api import ask_v2_run as run
from api.ask_figures import label_date
from api.ask_layout import survey_name

RULES = run.RULES
PEOPLE = {"US": "US adults", "CN": "adults in China"}


def pct(fact: dict | None) -> str:
    return "n/a" if fact is None else f"{fact['value']:.1f}%"


def points(value: float) -> str:
    return f"{value:+.1f}".replace("-", "−")


def change_words(fact: dict) -> str:
    v = fact["value"]
    return "unchanged" if round(v, 1) == 0 else f"{'up' if v > 0 else 'down'} {abs(v):.1f} percentage points"


def side_word(info: dict, side: str) -> str:
    """The scale's own word for a side ("better", "increase", "more")."""
    for answer, s in info["sides"].items():
        if s == side and (m := run.SIDE_WORDS[side].search(answer)):
            return m[1].lower()
    return "positive" if side == "positive" else "negative"


def who_of(result: dict, info: dict) -> str:
    plan = result["plan"]
    names = [p.get("name") for p in plan.population if p.get("name")]
    if names:
        return " and ".join(names)
    country = "CN" if info["family"].endswith("CN") else "US"
    return PEOPLE[country]


def phrase(label: str) -> str:
    """An answer inside a sentence: a long statement starts lower case and loses its full stop; a name stays as written."""
    label = label.strip().rstrip(".")
    return label[0].lower() + label[1:] if len(label.split()) >= 4 and label[1:2].islower() else label


def listed(facts: list[dict]) -> str:
    parts = [f"{phrase(f['what'])} ({pct(f)})" for f in facts]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def card(label: str, value: str, note: str = "", tone: str = "") -> dict:
    return {"label": label, "value": value, "note": note, "tone": tone}


def status_only(status: str, message: str, options: list[dict] | None = None) -> dict:
    """An answer with no figures: a clarification, not covered, unavailable."""
    return {"answer": message, "headline": message, "no_source": True, "mode": "choose" if options else "none", "chart": None, "table": None,
            "sources": [], "suggestions": [], "status": status, "understood": "v2", "facts": [],
            "next": [{"question": o["label"], "label": o["label"], "patch": o["patch"]} for o in options or []],
            "layout": {"type": status, "lead": message, "cards": [], "chart": {"kind": "bars", "categories": [], "series": []},
                       "notes": [], "survey": "", "source": "", "title": ""}}


def page(question: str, result: dict, index) -> dict:
    """The page's answer for one executed plan."""
    plan = result["plan"]
    if plan.status == "clarify":
        return status_only("needs_clarification", "The surveys measure what consumers expect to spend, not a forecast of what they "
                           "will spend. Choose an occasion to see how consumers expect their spending to change.", plan.options)
    if plan.intent == "movers":
        return finish(question, result, *movers(result), index=index)
    if plan.status == "not_covered":
        return not_covered(question, result)
    main = next((m for m in result["metrics"] if m["metric"].role == "main"), None)
    if main is None:
        return status_only("temporarily_unavailable" if plan.metrics else "not_covered",
                           "No survey this account can see has figures for that question in the period asked.")
    if plan.intent == "compare_metrics" and len(result["metrics"]) >= 2:
        built = two_metrics(result)
    elif plan.intent == "by_group" and main.get("groups"):
        built = by_group(result, main)
    elif main.get("rows"):
        built = grid(result, main, question)
    elif plan.intent == "level" and main["metric"].measure == "share" and main.get("fact") is not None:   # the answer named, never the top one
        built = level(result, main)
    elif main.get("change") and main.get("fact") is not None:
        built = over_time(result, main, question)
    elif main.get("ranking"):
        built = ranking(result, main)
    else:
        built = scale(result, main)
    lead, cards, chart, title, used, *rest = built
    return finish(question, result, lead, cards, chart, title, used, rest[0] if rest else [], index)


# ---------------------------------------------------------------- the shapes
def two_metrics(result: dict) -> tuple:
    """Two survey questions side by side: two scales' better/worse/net, or two lists' reach, with two lines over time."""
    a, b = result["metrics"][:2]
    who = who_of(result, a["info"])
    if a["metric"].measure == "net":
        parts = []
        for m in (a, b):
            up, down = m["sides"]
            parts.append(f"{m['metric'].label.lower()}: {pct(up)} expected {side_word(m['info'], 'positive')} and {pct(down)} "
                         f"{side_word(m['info'], 'negative')} (net {points(m['fact']['value'])} percentage points)")
        mood = "negative" if a["fact"]["value"] < 0 and b["fact"]["value"] < 0 else "positive" if a["fact"]["value"] > 0 and b["fact"]["value"] > 0 else "mixed"
        lead = f"Consumer sentiment was {mood} in {a['label']}. On {parts[0]}; on {parts[1]}."
        cards = [card(f"{m['metric'].label}, net", f"{points(m['fact']['value'])} pts",
                      f"{pct(m['sides'][0])} {side_word(m['info'], 'positive')}, {pct(m['sides'][1])} {side_word(m['info'], 'negative')}",
                      "main" if i == 0 else "") for i, m in enumerate((a, b))]
        answers = [f["what"] for f in a["answers"]]
        chart = {"kind": "columns", "categories": answers,
                 "series": [{"name": m["metric"].label, "data": [next((f["value"] for f in m["answers"] if f["what"] == x), None) for x in answers]}
                            for m in (a, b)]}
        return lead, cards, chart, "every answer", [a, b]
    hi, lo = sorted((a, b), key=lambda m: -m["fact"]["value"])
    gap = result["facts"].add(hi["fact"]["value"] - lo["fact"]["value"], "pts", "gap", period=a["label"])["value"]
    lead = (f"More {who} bought {hi['metric'].label} ({pct(hi['fact'])}) than {lo['metric'].label} ({pct(lo['fact'])}) in {a['label']}, "
            f"a gap of {gap:.1f} percentage points.")
    cards = [card(f"Bought {m['metric'].label}", pct(m["fact"]), f"any category, {m['label']}", "main" if m is hi else "") for m in (hi, lo)]
    cards.append(card("Gap", f"{gap:.1f} pts", f"{hi['metric'].label} minus {lo['metric'].label}"))
    if a["trend"]:
        days = sorted({(d, p) for m in (a, b) for p, _, d in m["trend"]})   # both lines on the same dates; a date one lacks is a gap
        chart = {"kind": "line", "categories": [p for _, p in days], "dates": [d for d, _ in days],
                 "series": [{"name": m["metric"].label, "data": [dict((d, v) for _, v, d in m["trend"]).get(d) for d, _ in days]} for m in (a, b)]}
    else:
        chart = {"kind": "bars", "categories": [m["metric"].label for m in (a, b)], "series": [{"name": a["label"], "data": [a["fact"]["value"], b["fact"]["value"]]}]}
    notes = ["People could choose several categories; a figure is the share who bought at least one, in store and online counted separately (one person can do both)."]
    return lead, cards, chart, "any category", [a, b], notes


def by_group(result: dict, main: dict) -> tuple:
    """Each group's figure: for one answer, the highest and lowest among groups with a reliable base and everyone; for
    several, a bar per group for each answer and which group leads on each."""
    rows = [g for g in main["groups"] if g["values"]]
    labels = list(dict.fromkeys(label for g in rows for label in g["values"]))
    name = lambda label: "the net balance" if label == "net" else "any of the answers" if label == "any" else label   # noqa: E731
    reliable = [g for g in rows if not g["small"]]   # a small group is shown, never called highest or lowest
    notes = [f"{g['group']}: base {g['base']}, read with caution; not ranked." for g in rows if g["small"]]
    who = who_of(result, main["info"])
    if len(labels) == 1 and len([g for g in reliable if labels[0] in g["values"]]) < 2:   # one group with a reliable base: no highest or lowest
        label = labels[0]
        lead = "By group: " + "; ".join(f"{g['group']} {pct(g['values'][label]) if label != 'net' else points(g['values'][label]['value'])}"
                                       f"{' (small base)' if g['small'] else ''}" for g in rows if label in g["values"]) + f" ({main['label']})."
        chart = {"kind": "columns", "categories": [g["group"] for g in rows if label in g["values"]], "small": [g["small"] for g in rows if label in g["values"]],
                 "series": [{"name": name(label), "data": [g["values"][label]["value"] for g in rows if label in g["values"]]}]}
        return lead, [], chart, name(label), [main], notes + ["Too few groups have a reliable base to call one highest or lowest."]
    if len(labels) == 1:
        label = labels[0]
        ranked = [g for g in reliable if label in g["values"]]
        hi, lo = max(ranked, key=lambda g: g["values"][label]["value"]), min(ranked, key=lambda g: g["values"][label]["value"])
        everyone = main.get("fact")
        lead = (f"{hi['group']} were the most likely to name {name(label)} ({pct(hi['values'][label])}) and {lo['group']} the least "
                f"({pct(lo['values'][label])})" + (f", against {pct(everyone)} of all {who}" if everyone else "") + f" in {main['label']}.")
        if label == "net":
            lead = (f"By group, {hi['group']} had the highest net balance ({points(hi['values'][label]['value'])} percentage points) and "
                    f"{lo['group']} the lowest ({points(lo['values'][label]['value'])}), {main['label']}.")
        cards = [card("Highest", pct(hi["values"][label]) if label != "net" else f"{points(hi['values'][label]['value'])} pts", hi["group"], "main"),
                 card("Lowest", pct(lo["values"][label]) if label != "net" else f"{points(lo['values'][label]['value'])} pts", lo["group"])]
        if everyone:
            cards.append(card("All respondents", pct(everyone) if label != "net" else f"{points(everyone['value'])} pts", main["label"]))
        categories = [g["group"] for g in rows] + (["All"] if everyone else [])
        chart = {"kind": "columns", "categories": categories, "small": [g["small"] for g in rows] + ([False] if everyone else []),
                 **({"unit": "pts"} if label == "net" else {}),
                 "series": [{"name": name(label), "data": [g["values"][label]["value"] for g in rows] + ([everyone["value"]] if everyone else [])}]}
        return lead, cards, chart, name(label), [main], notes
    if not reliable:   # every group small: their figures, no group called highest
        chart = {"kind": "columns", "categories": [g["group"] for g in rows], "small": [True for _ in rows],
                 "series": [{"name": label, "data": [g["values"].get(label, {}).get("value") for g in rows]} for label in labels]}
        return (f"By group ({who}, {main['label']}): every group's base is under {RULES['caution_base']}, so none is called highest or lowest.",
                [], chart, ", ".join(labels[:3]), [main], notes)
    leads = []
    for label in labels[:3]:
        ranked = [g for g in reliable if label in g["values"]]
        if ranked:
            top = max(ranked, key=lambda g: g["values"][label]["value"])
            leads.append(f"{label} was highest among {top['group']} ({pct(top['values'][label])})")
    lead = "By group, " + "; ".join(leads) + f" ({who}, {main['label']})."
    cards = [card(label, pct(max((g["values"][label] for g in reliable if label in g["values"]), key=lambda f: f["value"])),
                  f"highest: {max((g for g in reliable if label in g['values']), key=lambda g: g['values'][label]['value'])['group']}")
             for label in labels[:3]]
    chart = {"kind": "columns", "categories": [g["group"] for g in rows],
             "series": [{"name": label, "data": [g["values"].get(label, {}).get("value") for g in rows]} for label in labels]}
    return lead, cards, chart, ", ".join(labels[:3]), [main], notes


def grid(result: dict, main: dict, question: str) -> tuple:
    """A grid's items ranked by net balance (increase minus decrease)."""
    rows = main["rows"]
    top = rows[0]
    if "options" in top:   # a named answer across the grid's rows ("very concerned" about each)
        said = " or ".join(top["options"])
        lead = f"{top['row']} ranks first: {pct(top['net'])} said “{said}” ({who_of(result, main['info'])}, {main['label']})."
        cards = [card(r["row"], pct(r["net"]), " or ".join(r["options"]), "main" if i == 0 else "") for i, r in enumerate(rows[:3])]
        chart = {"kind": "bars", "categories": [r["row"] for r in rows], "series": [{"name": said, "data": [r["net"]["value"] for r in rows]}]}
        return lead, cards, chart, said, [main], []
    up, down = side_word(main["info"], "positive"), side_word(main["info"], "negative")
    pressure = re.search(run.RULES["intents"]["pressure"], question, re.I)
    lead = (f"{top['row']} {'face' if top['row'].endswith('s') else 'faces'} the most pressure: " if pressure else f"{top['row']} ranks first: ") + \
        f"{pct(top['up'])} said spending {up}d, against {pct(top['down'])} who said it {down}d (net {points(top['net']['value'])} percentage points), {main['label']}."
    cards = [card(r["row"], f"{points(r['net']['value'])} pts", f"{pct(r['up'])} {up}, {pct(r['down'])} {down}", "main" if i == 0 else "")
             for i, r in enumerate(rows[:3])]
    chart = {"kind": "bars", "unit": "pts", "categories": [r["row"] for r in rows], "series": [{"name": "Net balance (points)", "data": [round(r["net"]["value"], 1) for r in rows]}]}
    return lead, cards, chart, "net balance", [main], [f"Net balance: the share saying {up} minus the share saying {down}, in percentage points."]


def over_time(result: dict, main: dict, question: str) -> tuple:
    """A figure now against a comparable earlier one, with its line."""
    now, was, change = main["fact"], main["before"], main["change"]
    who = who_of(result, main["info"])
    what = now["what"]
    gaining = re.search(r"\b(gain|los)", question, re.I)
    verb = "gaining" if change["value"] > 0 else "losing" if change["value"] < 0 else "holding steady"
    first = f"{what} is {verb}: " if gaining else ""
    if now["unit"] == "pts":   # a net balance moving: in points, never a share of people
        subject = main["info"]["name"] or main["info"]["text"]
        lead = (f"The net balance on {subject.lower()} ({side_word(main['info'], 'positive')} minus {side_word(main['info'], 'negative')}) was "
                f"{points(now['value'])} percentage points in {main['label']}, against {points(was['value'])} in {was['period']} ({change_words(change)}).")
    elif what.lower() == "yes":   # a yes/no question's figure is its subject: "Current use of GLP-1 drugs rose to 15.8%"
        subject = main["info"]["name"] or main["info"]["text"]
        moved = "rose" if change["value"] > 0 else "fell" if change["value"] < 0 else "held"
        lead = f"{subject} {moved} to {pct(now)} of {who} in {main['label']}, from {pct(was)} in {was['period']} ({change_words(change)})."
    else:
        lead = f"{first}{pct(now)} of {who} named {what} in {main['label']}, {change_words(change)} on {was['period']} ({pct(was)})."
    if main.get("significant") is False:
        lead += " The change is within the survey's margin of error."
    shown = (lambda f: f"{points(f['value'])} pts") if now["unit"] == "pts" else pct
    cards = [card("Now", shown(now), main["label"], "main"), card("Before", shown(was), was["period"]),
             card("Change", f"{points(change['value'])} pts", "statistically significant" if main.get("significant") else
                  "not statistically significant" if main.get("significant") is False else "difference", "up" if change["value"] > 0 else "down" if change["value"] < 0 else "same")]
    chart = line(main, what)
    return lead, cards, chart, what, [main]


def level(result: dict, main: dict) -> tuple:
    """One answer's share, with what those people did next (a follow-up asked only of them) or its line."""
    fact = main["fact"]
    who = who_of(result, main["info"])
    what = fact["what"]
    detail = next((m for m in result["metrics"] if m["metric"].role == "detail" and m.get("ranking")), None)
    yes_no = what.lower() == "yes"
    if yes_no:
        head = f"{pct(fact)} of {who} answered yes to “{main['info']['text'].rstrip('?')}?”"
    elif re.match(r"(have|has) ", what, re.I):   # a statement of what they did: "have used GenAI to shop"
        head = f"{pct(fact)} of {who} {what[0].lower() + what[1:]}"
    else:
        head = f"{pct(fact)} of {who} said “{what}”"
    lead = f"{head} ({main['label']})."
    if main["metric"].base == "all" and main["now"]["asked"] < main["now"]["everyone"]:
        lead = lead[:-2] + f"; only {main['now']['asked']} of {main['now']['everyone']} people surveyed were asked)."
    cards = [card(what if not yes_no else "Yes", pct(fact), main["label"], "main")]
    if main.get("change"):
        cards.append(card("Change", f"{points(main['change']['value'])} pts", f"vs {main['before']['period']}"))
    elif yes_no:
        no = next((f for f in main.get("answers", []) if f["what"].lower() == "no"), None)
        if no:
            cards.append(card("No", pct(no), main["label"]))
    chart = line(main, what)
    if detail and detail["now"]["n"] < RULES["hidden_base"]:   # too few to say what they did (config hidden_base)
        result["notes"].append(f"Only {detail['now']['n']} people were asked the follow-up, too few to show.")
        detail = None
    if detail:
        top = detail["ranking"][:3]
        lead += f" Among them (base {detail['now']['n']}), the most common answers were {listed(top)}."
        cards.append(card("Most common", pct(top[0]), top[0]["what"]))
        if yes_no or not main["trend"]:
            chart = {"kind": "bars", "categories": [f["what"] for f in detail["ranking"]], "series": [{"name": f"Among those who said {what}", "data": [f["value"] for f in detail["ranking"]]}]}
    return lead, cards[:3], chart, what, [main] + ([detail] if detail else [])


def ranking(result: dict, main: dict) -> tuple:
    """A list's answers, highest first, with the change for #1 when a comparable wave exists."""
    rows = main["ranking"]
    who = who_of(result, main["info"])
    a, b = rows[0], rows[1] if len(rows) > 1 else None
    lead = f"{a['what']} was the top answer, at {pct(a)}" + (f", ahead of {b['what']} at {pct(b)}" if b else "") + f" ({who}, {main['label']})."
    cards = [card("#1", pct(a), a["what"], "main")] + ([card("#2", pct(b), b["what"])] if b else [])
    if main.get("change"):
        cards.append(card(f"Change for {a['what']}", f"{points(main['change']['value'])} pts", f"vs {main['before']['period']}" +
                          (", not statistically significant" if main.get("significant") is False else "")))
    shown = rows[:10]
    chart = {"kind": "bars", "categories": [f["what"] for f in shown], "series": [{"name": main["label"], "data": [f["value"] for f in shown]}]}
    notes = ["People could choose more than one answer, so the shares add up to more than 100%."] if main["info"]["shape"] == "multi" else []
    return lead, cards, chart, a["what"], [main], notes


def scale(result: dict, main: dict) -> tuple:
    """A one-answer question: every answer, and for a scale its two sides and the net."""
    who = who_of(result, main["info"])
    answers = main.get("answers", [])
    if main.get("sides"):
        up, down = main["sides"]
        net = main["fact"]["value"] if main.get("fact") else up["value"] - down["value"]
        lean = "more negative than positive" if net < 0 else "more positive than negative" if net > 0 else "evenly split"
        pos, neg = side_word(main["info"], "positive"), side_word(main["info"], "negative")
        lead = (f"{who[0].upper() + who[1:]} are {lean} on {(main['info']['name'] or 'this').lower()}: {pct(down)} expect {neg}, "
                f"against {pct(up)} who expect {pos} (net {points(net)} percentage points, {main['label']}).")
        cards = [card(f"Total {neg}", pct(down), main["label"], "main"), card(f"Total {pos}", pct(up), main["label"]),
                 card(f"Net {pos}", f"{points(net)} pts", f"{pos} minus {neg}")]
    else:
        top = max(answers, key=lambda f: f["value"])
        lead = f"“{top['what']}” was the most common answer, at {pct(top)} of {who} ({main['label']})."
        cards = [card(f["what"], pct(f), main["label"], "main" if f is top else "") for f in sorted(answers, key=lambda f: -f["value"])[:3]]
    chart = {"kind": "columns", "categories": [f["what"] for f in answers], "series": [{"name": main["label"], "data": [f["value"] for f in answers]}]}
    return lead, cards, chart, "every answer", [main]


def line(main: dict, name: str) -> dict:
    points_ = [(p, v, d) for p, v, d in main.get("trend", []) if v is not None]
    if len(points_) < 2:
        return {"kind": "bars", "categories": [main["label"]], "series": [{"name": name, "data": [main["fact"]["value"]]}]}
    return {"kind": "line", "categories": [p for p, _, _ in points_], "dates": [d for _, _, d in points_],
            "series": [{"name": name, "data": [round(v, 1) for _, v, _ in points_]}]}


def movers(result: dict) -> tuple:
    rows = result["movers"]
    plan = result["plan"]
    if not rows:
        return ("No weekly question was asked in both months with enough people to compare.", [], {"kind": "bars", "categories": [], "series": []},
                "movers", [], [])
    def name(r):
        return f"{r['info']['name'] or r['info']['text'][:50]}: {r['row']['answer']}"
    top = rows[0]
    lead = (f"The biggest change in {plan.period.label} was in {top['info']['name'] or 'one question'}: “{top['row']['answer']}” "
            f"{'rose' if top['fact']['value'] > 0 else 'fell'} {abs(top['fact']['value']):.1f} percentage points to {pct(top['now'])}, "
            f"from {pct(top['before'])} in {result['before_label']}.")
    cards = [card(r["info"]["name"] or r["row"]["answer"], f"{points(r['fact']['value'])} pts", f"{r['row']['answer']}: {pct(r['now'])}", "main" if i == 0 else "")
             for i, r in enumerate(rows[:3])]
    chart = {"kind": "bars", "unit": "pts", "categories": [name(r) for r in rows], "series": [{"name": f"Change, {plan.period.label} vs {result['before_label']} (points)", "data": [round(r["fact"]["value"], 1) for r in rows]}]}
    notes = [f"Compared {result['eligible']} weekly questions asked in both months with at least {RULES['movers']['minimum_base']} people each month; "
             "each month is the mean of its weekly shares; the largest change per question is shown; a change in points is not a test of significance."]
    def seen(r):   # the newest wave of it this person may see (run.movers kept it), its date and code
        sid = r["row"]["sid"]
        return sid, next(d for d, s, _ in r["info"]["waves"] if s == sid), next(c for _, s, c in r["info"]["waves"] if s == sid)
    result["sources"] = [{"id": r["row"]["key"], "key": r["row"]["key"], "question": r["info"]["text"], "name": r["info"]["name"], "family": r["info"]["family"],
                          "survey_id": seen(r)[0], "wave_date": seen(r)[1], "qcode": seen(r)[2],
                          "waves": 0, "base": r["row"]["n"], "link": f"/w/{seen(r)[0]}/questions/{seen(r)[2]}"} for r in rows[:3]]
    return lead, cards, chart, "changes", [], notes


def not_covered(question: str, result: dict) -> dict:
    subject = re.sub(run.RULES["intents"]["sales"], " ", question, flags=re.I)
    subject = " ".join(re.sub(r"^\s*(what|which|who)\s+(is|are|was|were)\s+(the\s+)?", "", subject, flags=re.I).strip(" ?.").split())
    lead = f"The surveys do not cover {subject or 'that'}: they ask what people report buying, not sales."
    closest = result.get("closest")
    if closest and closest["fact"]:
        info = closest["info"]
        lead += f" The closest question is {(info['name'] or info['text']).lower()}: {pct(closest['fact'])} named {closest['fact']['what']} ({closest['label']}, base {closest['fact']['base']})."
    out = status_only("not_covered", lead, result["plan"].options)
    out["facts"] = result["facts"].items
    out["sources"] = result["sources"]
    return out


# ---------------------------------------------------------------- the page shape
def finish(question: str, result: dict, lead: str, cards: list, chart: dict, title: str, used: list, notes: list | None = None, index=None) -> dict:
    plan = result["plan"]
    sources = result["sources"]
    for series in chart["series"]:   # shown to one decimal, as every sentence and card (the facts keep the exact values)
        series["data"] = [round(v, 1) if isinstance(v, float) else v for v in series["data"]]
    first = used[0]["info"] if used else None
    family = first["family"] if first else "CSI-US"
    span = used[0]["label"] if used else plan.period.label
    bases = "; ".join(f"{(s['name'] or s['qcode'])}: n={s['base']}" + (f" across {len(s['bases'])} surveys ({min(b for _, b in s['bases'])}–{max(b for _, b in s['bases'])} each)"
                                                                     if len(s.get("bases") or []) > 1 else "") for s in sources[:3])
    weighting = "Census-weighted" if plan.weighted else "unweighted"
    old_chart = {"type": "line" if chart["kind"] == "line" else "bar", "categories": chart["categories"], "unit": "%",
                 "series": [{"name": s["name"], "data": s["data"]} for s in chart["series"]]} if chart["categories"] else None
    out = {"answer": lead, "headline": lead, "no_source": False, "mode": "figures", "chart": old_chart, "status": "answered", "understood": "v2",
           "table": {"head": ["Answer", *[s["name"] for s in chart["series"]]],
                     "rows": [[c, *[s["data"][i] if i < len(s["data"]) else None for s in chart["series"]]] for i, c in enumerate(chart["categories"])], "bases": []},
           "sources": sources, "suggestions": [], "facts": result["facts"].items,
           "scope": scope_of(used, family, span),
           "weighting": "weighted" if plan.weighted else "unweighted",
           "layout": {"type": plan.intent, "lead": lead, "cards": cards[:3], "chart": chart,
                      "notes": list(dict.fromkeys((notes or []) + result["notes"] + [f"Figures are {weighting} shares of people asked unless stated."])),
                      "survey": survey_name(family, "CN" if family.endswith("CN") else "US"),
                      "source": f"{survey_name(family, 'CN' if family.endswith('CN') else 'US')}, {span}; {bases}", "title": title},
           "next": follow_ups(result, index)}
    return out


def scope_of(used: list, family: str, span: str) -> dict:
    """The weeks the answer's figures and line cover ("2 Nov 2026 – 23 Nov 2026"), as the page and the scorer read them."""
    dates = sorted(set().union(*(m.get("covered", set()) for m in used))) if used else []
    period = (label_date(dates[0]) if len(dates) == 1 else f"{label_date(dates[0])} – {label_date(dates[-1])}") if dates else span
    return {"country": "CN" if family.endswith("CN") else "US", "period": period, "waves": len(dates),
            "base": used[0]["now"]["n"] if used else None}


def follow_ups(result: dict, index) -> list[dict]:
    """Three to five next steps the data can take, each a typed patch to this plan (never English re-read)."""
    plan = result["plan"]
    main = next((m for m in result["metrics"] if m["metric"].role == "main"), None)
    out = []
    if main:
        if plan.group_by != "generation":
            out.append(("By generation", {"group_by": "generation"}))
        if plan.group_by != "income_band":
            out.append(("By household income", {"group_by": "income_band"}))
        if plan.trend == "none" and len(main["info"]["waves"]) >= 4:
            out.append(("Over the past year", {"trend": "monthly", "trend_months": 12}))
        if plan.compare != "year_ago":
            out.append(("Compared with a year ago", {"compare": "year_ago"}))
        if not plan.population:
            out.append(("Among women", {"population": [{"cut": "gender", "members": ["Female"], "name": "women"}]}))
        for note in plan.notes:
            if note.startswith("also: ") and (doc := index.docs.get(note[6:])):
                out.append((f"Use “{doc.get('name') or doc['text'][:40]}” instead", {"metrics": [{"key": doc["key"], "measure": "rank"}], "intent": "rank"}))
    return [{"question": label, "label": label, "patch": patch} for label, patch in out[:5]]


NUMBER = re.compile(r"(?<![\w-])[−+-]?\d+(?:\.\d+)?")   # not a name's digits ("GLP-1", "Q4")


def problems(out: dict, result: dict) -> list[str]:
    """What the answer lacks against its plan, and any number in its text or cards that is not one of its facts."""
    plan = result["plan"]
    found = []
    if out["status"] in ("answered", "partial"):
        mains = [m for m in result.get("metrics", []) if m["metric"].role != "detail"]
        if plan.intent != "movers" and len(mains) < len([m for m in plan.metrics if m.role != "detail"]):
            found.append("a metric the plan asked for has no figure")
        if plan.compare != "none" and plan.intent not in ("movers", "compare_metrics", "by_group") and mains and not any(m.get("change") for m in mains):
            found.append("no comparable earlier figure")
        if plan.group_by and plan.intent == "by_group" and mains and not mains[0].get("groups"):
            found.append("no group figures")
    allowed = set()
    for fact in result["facts"].items:
        v = fact["value"]
        allowed |= {f"{v:.1f}", f"{abs(v):.1f}", f"{v:+.1f}", str(fact.get("base", "")), f"{abs(v):.1f}".lstrip("0")}
    for m in result.get("metrics", []):
        allowed |= {str(m["now"]["n"]), str(m["now"]["asked"]), str(m["now"]["everyone"])}
        if m.get("groups") is not None:
            allowed |= {str(g["base"]) for g in m["groups"]}
    if result.get("eligible") is not None:
        allowed |= {str(result["eligible"]), str(RULES["movers"]["minimum_base"])}
    dates = r"\b\d{1,2} \w{3} \d{4}\b|\b(?:19|20)\d\d\b|\$\d+K"
    text = " ".join([out.get("answer", "")] + [c["value"] + " " + c["note"] for c in out.get("layout", {}).get("cards", [])])
    for number in NUMBER.findall(re.sub(dates, " ", text)):
        clean = number.replace("−", "-").lstrip("+")
        if clean not in allowed and clean.lstrip("-") not in allowed and clean not in ("0", "1", "2", "3"):
            found.append(f"number not from a fact: {number}")
    return found
