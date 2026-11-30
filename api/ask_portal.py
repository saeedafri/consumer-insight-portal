"""Ask CIP's guide to the portal itself: questions about its menus, research operations, retail events and databanks,
answered from config and the ETL's prebuilt published files in about a millisecond, with no AI and no survey search.

Who calls it: api/main.py ask_answer, first, right after the Ask feature check and per-minute limit, with a reader of
the Ask index. answer() returns an answer in Ask's own shape (api/assistant.py: mode, answer, headline, sources,
suggestions, next) plus `link`, the portal page to open; or None, and the question goes on to the survey search (and
api/assistant.py topic_of for a tracker: "What's happening with geopolitics?") as before. Four kinds, matched conservatively so a survey question ("what share bought from Amazon") is never taken:
  1. expected vs actual for a retail event ("expected vs actual Halloween"): api/v1/expectations.json.gz (etl/expectations.py)
  2. a databank figure ("clothing in the sector databank", "Walmart in the retailer databank"): api/v1/sectors.json.gz
     and api/v1/retailers.json.gz (etl/sectors.py, etl/retailers.py)
  3. a menu item or topic ("what is the sector databank", "how do I upload a survey"): config/portal_help.yml
  4. by meaning, when no exact words matched (nearest): "How does weighting work in CIP?", "How did Valentine's Day turn
     out compared to what people planned?". One local-model vector per portal item (catalog), and the question goes to
     the portal only when it sits closer to one of them than to any survey question (portal_help.yml semantic_floor).
Access follows the left menu (config/access.yml, shared/core/access.py): without the feature, a person gets a plain
description and "not on your plan" (an admin page: "available to admins"), never its figures, live lines or link.
"""
from __future__ import annotations

import functools
import gzip
import json
import os
import re
import threading
from pathlib import Path

import numpy as np
import yaml

from api import ask_model, ask_reader
from api.ask_figures import label_date
from etl.publish import ROOT as PUBLISH_ROOT
from shared.core import access

REPO = Path(__file__).resolve().parents[1]
HELP = yaml.safe_load((REPO / "config" / "portal_help.yml").read_text(encoding="utf-8"))
PUBLISHED = PUBLISH_ROOT / "current" / "api" / "v1"
CATALOG = {"texts": None, "vectors": None}   # catalog_vectors(): the catalog's vectors, for the texts they were made from
CATALOG_LOCK = threading.Lock()
# the only words a portal question may hold besides the menu's own name: "where is methodology", "how do I upload a
# survey"; any other word ("show me a crosstab of holiday shopping by generation") leaves it to the survey search
HELP_WORDS = set("""what what's whats is are was where where's how do does did i we can could to tell me about explain describe
show open find get see use using make create add access download read run work works which who may there it its my our a an
the page menu screen tab section please in on of for cip portal platform help with go take link mean means purpose guide look at up
this that you your have has need want should and""".split())
EXPECTED = re.compile(r"\b(?:expect(?:ed|ations?)|plan(?:ned|s))\b")
# "expected" (or "planned") set against what happened: "expected vs actual", "did people spend what they planned"; "How
# much do people expect to spend on Halloween?" and "What share planned to shop on Black Friday?" are survey questions
CONTRAST = re.compile(r"\b(?:actual\w*|really|reality|turn(?:ed)? out)\b|\bexpected (?:vs\.?|versus|against) (?:actual|reality)\b|"
                      r"\bwhat (?:they|people|consumers|shoppers) (?:expected|planned)\b|\b(?:than|as) (?:they |people )?(?:expected|planned)\b")


@functools.lru_cache(maxsize=16)
def load(path: str, stamp: float):
    """A file parsed once per version (stamp: its modification time): a published .json.gz, a .yml, else its text."""
    raw = Path(path).read_bytes()
    if path.endswith(".json.gz"):
        return json.loads(gzip.decompress(raw))
    return yaml.safe_load(raw) if path.endswith(".yml") else raw.decode("utf-8")


def read(path: Path):
    """load() at the file's current version (a publish points `current` at a new folder); None while it is missing."""
    try:
        real = os.path.realpath(path)
        return load(real, os.stat(real).st_mtime)
    except OSError:
        return None


def opens(who: dict, feature: str | None) -> bool:
    """May this person open the menu `feature` (None: everyone), as their left menu shows it (components/Shell.tsx):
    their features, or for an admin page (config/access.yml chosen_only) an admin's permission.
    ponytail: the menu only; api/main.py tracker_view also refuses someone who may not see every weekly wave (a client
    with restricted studies, none set up yet): add that check here when config/access.yml lists one."""
    return not feature or access.allows(who, feature) or (feature in access.rules().get("chosen_only", []) and access.can(who, "admin_pages"))


def hide_tracker(found: dict, who: dict) -> dict:
    """A tracker's summary (api/assistant.py topic answers) only for who may open that tracker, as /api/v1/dashboards/{code}
    decides: its own feature (else dashboards) and the subscription's products; else its name and "not on your plan".
    api/main.py ask_answer, after every answer (the security review of 30 Nov 2026 found explainers gave them to anyone)."""
    if found.get("understood") != "topic" or not found.get("sources"):
        return found
    code = found["sources"][0]["link"].rsplit("/", 1)[-1]
    tracker = f"tracker_{code}"
    products = who.get("products") or []
    if access.allows(who, tracker if tracker in access.rules()["features"] else "dashboards") and ("*" in products or code in products):
        return found
    name = (access.rules().get("feature_labels") or {}).get(tracker, code.replace("_", " "))
    return reply(f"The {name} tracker is not on your plan, so Ask CIP cannot show its figures.")


def longest(text: str, words: list[str]) -> str | None:
    """The longest of `words` found in text as whole words."""
    return max((w for w in words if re.search(rf"(?<![\w']){re.escape(w)}(?![\w'])", text)), key=len, default=None)


def first_sentences(text: str, count: int = 1) -> str:
    """The first `count` sentences of a text, its spaces tidied: a live line from a config file or the changelog."""
    return " ".join(re.findall(r".+?\.(?=\s|$)", " ".join(str(text).split()))[:count])


def money(value: float) -> str:
    """Dollars as the Expected vs actual screen writes them: $14 or $14.50."""
    return f"${value:,.0f}" if value == int(value) else f"${value:,.2f}"


def reply(text: str, link: dict | None = None, **figures) -> dict:
    """An answer in Ask's own shape: words only (mode none, as the page shows a reply with no figures), or with figures."""
    return {"answer": text, "headline": text.split("\n")[0], "mode": "figures" if figures else "none", "no_source": not figures,
            "understood": "portal", "check": False, "plan": None, "chart": None, "table": None, "sources": [],
            "suggestions": [], "next": [], "notes": [], "link": link, **figures}


def link_to(key: str, address: str | None = None) -> dict:
    """{to, label} for a topic's page (config/portal_help.yml link), named as the menu names its feature."""
    topic = HELP["topics"][key]
    label = (access.rules().get("feature_labels") or {}).get(topic.get("feature"), key.replace("_", " ").capitalize())
    return {"to": address or topic["link"], "label": label.split(" (")[0]}


def live_line(key: str) -> str:
    """The topic's line read live, for those who may open it: what config, docs and the published files say today."""
    if key == "methodology":
        rules = read(REPO / "config" / "methodology.yml") or {}
        return " ".join(first_sentences(rules[part]) for part in ("panel", "weighting_text", "small_cells", "significance") if rules.get(part))
    if key == "whats_new":
        day, items = None, []
        for line in (read(REPO / "docs" / "CHANGELOG.md") or "").splitlines():
            day = line[3:].strip() if line.startswith("## ") else day
            if line.startswith("### ") and day and len(items) < 3:
                items.append(f"{line[4:].strip()} ({day})")
        return "Newest: " + "; ".join(items) + "." if items else ""
    if key == "api_guide":
        intro = next((p for p in (read(REPO / "docs" / "API.md") or "").split("\n\n") if p.strip() and not p.startswith("#")), "")
        return first_sentences(intro.replace("**", "").replace("`", ""), 2)
    if key == "crosstab":
        banners = read(REPO / "config" / "crosstab_banners.yml") or {}
        sets = [f"{name.replace('_', ' ')} ({len(b['segments'])} columns)" for name, b in banners.items() if isinstance(b, dict) and "segments" in b]
        return "The research team's Forsta banners it follows: " + ", ".join(sets) + "." if sets else ""
    names = {"expectations": ("expectations", "events", "Events"), "sector_databank": ("sectors", "sectors", "Sectors"),
             "retailer_databank": ("retailers", "markets", "Markets")}.get(key)
    if names:
        listed = [item["name"] for item in (read(PUBLISHED / f"{names[0]}.json.gz") or {}).get(names[1], [])]
        return f"{names[2]}: {', '.join(listed)}." if listed else ""
    return ""


def guide(key: str, who: dict) -> dict:
    """A menu item or topic in plain words, its live line and its link; without its feature, the description alone."""
    topic = HELP["topics"][key]
    if not opens(who, topic.get("feature")):
        admin = topic["feature"] in access.rules().get("chosen_only", [])
        return reply(f"{topic['answer']} " + ("It is available to admins: the super admin can turn it on for you on the Access page."
                                              if admin else "It is not on your plan."))
    link = link_to(key) if topic.get("link") else None
    return reply(" ".join(filter(None, [topic["answer"], live_line(key), topic.get("how"), link and f"Open it: {link['label']}."])), link)


def method_reply(part: str, who: dict) -> dict:
    """One part of config/methodology.yml in full ("How does weighting work?"), for who may open Methodology."""
    if not opens(who, "methodology"):
        return guide("methodology", who)
    link, text = link_to("methodology"), " ".join(str((read(REPO / "config" / "methodology.yml") or {}).get(part, "")).split())
    return reply(f"{text} Open it: {link['label']}.", link)


def event_reply(name: str, who: dict) -> dict:
    """One retail event's expected against actual, the Expected vs actual screen's first comparison (the newest
    expectations against the newest survey after the event), every figure as published."""
    if not opens(who, "expectations"):
        return guide("expectations", who)
    link = link_to("expectations", f"/expectations?event={name}")
    event = next((e for e in (read(PUBLISHED / "expectations.json.gz") or {}).get("events", []) if e["name"] == name and e["comparisons"]), None)
    if event is None:
        return reply(f"Expected vs actual has no {name} comparison yet: no survey asked after it has been published.", link)
    pair = event["comparisons"][0]
    before, after = label_date(pair["expected"]["date"]), label_date(pair["actual"]["date"])
    spend = pair.get("spend") or {}
    planned, did = spend.get("expected") or {}, spend.get("actual") or {}
    said, tiles = [], []
    for part, label, say, show in (("spenders", "Spend on it", "{} expected to spend, {} said they did", "{:.1f}%".format),
                                   ("median", "Median spend", "median spend {} expected against {} actual", money),
                                   ("market_billions", "Market size", "a market of {} expected against {} actual", "${:.1f} billion".format)):
        if planned.get(part) is not None and did.get(part) is not None:
            said.append(say.format(show(planned[part]), show(did[part])))
            tiles.append({"label": label, "value": f"{show(planned[part])} → {show(did[part])}", "note": f"expected {before}, actual {after}"})
    lead = pair["questions"][0]
    rows = [r for r in lead["rows"] if r["expected"] is not None and r["actual"] is not None]
    if not said and rows:
        top = max(rows, key=lambda r: r["expected"])
        said.append(f"“{top['label']}” {top['expected']:.1f}% expected against {top['actual']:.1f}% actual")
    headline = f"{name}, expected ({before}) against actual ({after}): {'; '.join(said)}."
    lines = []
    for question in pair["questions"]:
        moved = sorted((r for r in question["rows"] if r["expected"] is not None and r["actual"] is not None),
                       key=lambda r: -abs(r["difference"] or 0))[:3]
        text = "; ".join(f"“{r['label']}” {r['expected']:.1f}% expected, {r['actual']:.1f}% actual{' (significant)' if r['significant'] else ''}"
                         for r in moved)
        if question.get("net"):
            text += f"; net more {question['net']['expected']:+.1f} expected, {question['net']['actual']:+.1f} actual"
        lines.append({"name": question["actual_text"], "text": text, "qcode": question["expected_code"], "link": link["to"]})
    notes = [f"Expected and actual come from two different weekly surveys ({lead['expected_base']:,} and {lead['actual_base']:,} "
             "answered the first question); significant: a 95% test of the difference."]
    if not pair["same_season"]:
        notes.append(f"The actual figures are from the year before ({after}): no survey after this year's {name} is published yet.")
    return reply("\n".join([headline] + [f"{line['name']}: {line['text']}" for line in lines]), link,
                 headline=headline, takeaway="", tiles=tiles, overview=lines, notes=notes, weighting="unweighted",
                 chart={"type": "bar", "unit": "%", "categories": [r["label"] for r in rows],
                        "series": [{"name": f"Expected, {before}", "data": [r["expected"] for r in rows]},
                                   {"name": f"Actual, {after}", "data": [r["actual"] for r in rows]}]},
                 table={"head": ["Answer", f"Expected, {before}", f"Actual, {after}"], "rows": [[r["label"], r["expected"], r["actual"]] for r in rows],
                        "bases": [lead["expected_base"]] * len(rows), "cell_bases": [[lead["expected_base"], lead["actual_base"]] for _ in rows]})


def sector_reply(sector: dict) -> dict:
    """A sector's newest wave in the Sector databank: its purchase rate and the databank's own cards, as published."""
    wave = sector["waves"][-1]
    when = label_date(wave["date"])
    values = (sector.get("purchase") or {}).get("values") or []
    bought = (f"{values[-1]:.1f}% {sector['purchase']['label'][0].lower()}{sector['purchase']['label'][1:]}; "
              if len(values) == len(sector["waves"]) and values[-1] is not None else "")
    cards = sector.get("cards") or []
    headline = (f"{sector['name']} in the Sector databank, {when} ({wave['respondents']:,} respondents): {bought}"
                + "; ".join(f"{c['title'].lower()} {c['value']} ({c['note']})" for c in cards) + ".")
    return reply(headline, link_to("sector_databank"), headline=headline, takeaway="", weighting="unweighted",
                 tiles=[{"label": c["title"], "value": c["value"], "note": c["note"]} for c in cards[:3]])


def retailer_reply(shop: dict, market: dict, data: dict) -> dict:
    """A retailer's share in the Retailer databank: its shoppers over the last weeks the screen pools (data pool), out of
    everyone asked in them, as the screen adds the published weekly counts up."""
    weeks = market["weeks"][-data["pool"]:]
    asked = sum(market["asked"][-data["pool"]:])
    shoppers = sum((shop["weeks"].get(str(w)) or [0])[0] for w in weeks)
    first, last = label_date(data["weeks"][weeks[0]]["date"]), label_date(data["weeks"][weeks[-1]]["date"])
    share = f"{100 * shoppers / asked:.1f}%"
    headline = (f"{shop['name']}: {share} of {market['base']} bought from it in the past two weeks ({shoppers:,} of {asked:,}, "
                f"the last {len(weeks)} weekly surveys pooled, {first} – {last}), in the Retailer databank.")
    return reply(headline, link_to("retailer_databank"), headline=headline, takeaway="", weighting="unweighted",
                 tiles=[{"label": shop["name"], "value": share, "note": f"{shoppers:,} of {asked:,} respondents, {first} – {last}"}])


def databank_reply(text: str, who: dict) -> dict | None:
    """A sector or retailer named in a databank question, from the databank's published file; None when none is named."""
    text = text.replace("e-commerce", "ecommerce")
    for sector in (read(PUBLISHED / "sectors.json.gz") or {}).get("sectors", []):
        if any(re.search(rf"(?<!\w){re.escape(key.rstrip('s'))}", text) for key in re.split(r" / | and ", sector["name"].lower())):
            return sector_reply(sector) if opens(who, "sectors") else guide("sector_databank", who)
    data = read(PUBLISHED / "retailers.json.gz") or {}
    weekly = next((m for m in data.get("markets", []) if not m["sector"]), None)
    for shop in (weekly or {}).get("retailers", []):
        if any(len(part) > 2 and re.search(rf"(?<!\w){re.escape(part.strip().lower())}(?!\w)", text) for part in shop["name"].split("/")):
            return retailer_reply(shop, weekly, data) if opens(who, "retailers") else guide("retailer_databank", who)
    return None


def catalog() -> list[tuple[str, str, str]]:
    """(kind, key, text) for each portal item a question may mean, as nearest() compares them: every topic, the
    methodology parts (portal_help.yml methodology parts), every event and every Sector databank sector (the published
    file's). No trackers: a single word ("beauty", "tariffs", "savings") took survey questions such as "Top beauty
    retailers"; api/assistant.py topic_of answers a tracker asked about ("What's happening with geopolitics?")."""
    rules = read(REPO / "config" / "methodology.yml") or {}
    return ([("topic", key, f"{first_sentences(t['answer'])} {', '.join(t['words'])}") for key, t in HELP["topics"].items()]
            + [("method", part, f"Methodology, {label}: {first_sentences(rules[part], 2)}")
               for part, label in HELP["topics"]["methodology"]["parts"].items() if rules.get(part)]
            + [("event", name, f"expected vs actual {name}: what people planned against what they did") for name in HELP["events"]]
            + [("sector", s["name"], f"{s['name']} sector: who shops it, leading retailer, top category, median spend")
               for s in (read(PUBLISHED / "sectors.json.gz") or {}).get("sectors", [])])


def catalog_vectors(texts: tuple[str, ...]) -> np.ndarray | None:
    """The catalog's vectors from the local search model, kept in memory until the catalog changes (a publish changes the
    sectors): 61 × 384 numbers, 94 KB, made in ~0.6 s. Built by api/main.py warm_ask at start, else the first question
    nearest() reaches; the lock makes the other wait for that build, never run a second. Not in the survey vectors' file:
    add_vectors prunes it to the survey questions at each publish. None without the search model, tried again next time:
    kept, a model still loading at the first question left the catalog without vectors until a restart."""
    with CATALOG_LOCK:
        if CATALOG["texts"] != texts:
            vectors = ask_model.embed([ask_model.as_survey_question(t) for t in texts])
            if vectors is None:
                return None
            CATALOG.update(texts=texts, vectors=vectors)
        return CATALOG["vectors"]


def nearest(text: str, who: dict, read_index) -> dict | None:
    """answer()'s fallback when no exact words matched: the catalog entry closest in meaning, when it is closer than any
    survey question (read_index(): api/ask_index.py Index, its question and analysts' ask vectors); None: the question is
    for the survey search. One embedding, ~3 ms."""
    plan = ask_reader.read(text)
    # groups, a grain or weeks ("by income", "biweekly", "in the 9 Nov survey") make it a survey question: 515 of the 882
    # measured were, and none of the portal questions ("the latest" is no period: "What's the latest on the conflict?")
    if read_index is None or plan["cuts"] or plan["grain"] or any(w != {"latest": 1} for w in plan["when"]):
        return None
    try:
        index = read_index()
    except Exception:   # noqa: BLE001 — api/main.py read_ask_index's 503 while a publish has no waves: the survey search says so
        return None
    if index is None or index.vectors is None:   # index.vectors: added in the background after a publish
        return None
    entries = catalog()
    vectors = catalog_vectors(tuple(t for _, _, t in entries))
    asked = ask_model.embed([ask_model.as_query(text)])
    if vectors is None or asked is None:
        return None
    scores = vectors @ asked[0]
    survey = max(float((table @ asked[0]).max()) for table in (index.vectors, index.ask_vectors) if table is not None)
    best = int(np.argmax(scores))
    # the rule: closer to a portal item than to any survey question or analyst's ask, and close enough to mean it at all
    if scores[best] < HELP["semantic_floor"] or scores[best] < survey:
        return None
    kind, key, _ = entries[best]
    if kind == "sector":   # a publish may have dropped it since catalog() read the file
        sector = next((s for s in (read(PUBLISHED / "sectors.json.gz") or {}).get("sectors", []) if s["name"] == key), None)
        if sector is None:
            return None
        return sector_reply(sector) if opens(who, "sectors") else guide("sector_databank", who)
    return {"topic": guide, "method": method_reply, "event": event_reply}[kind](key, who)


def answer(question: str, who: dict, read_index=None) -> dict | None:
    """The portal's own answer to a question about the portal, or None: the question is for the survey search. Exact words
    first (~1 ms), then nearest, the only caller of read_index (api/main.py: `lambda: read_ask_index()[0]`), so an exact
    answer never waits on the index nor fails with it."""
    text = " ".join(question.lower().replace("’", "'").split()).strip(" ?.!")
    if EXPECTED.search(text) and CONTRAST.search(text):
        found = [(phrase, name) for name, words in HELP["events"].items() if (phrase := longest(text, words))]
        if found:
            return event_reply(max(found, key=lambda match: len(match[0]))[1], who)
    if re.search(r"\bdata ?bank\b", text) and (figures := databank_reply(text.replace("data bank", "databank"), who)):
        return figures
    found = [(phrase, key) for key, topic in HELP["topics"].items() if (phrase := longest(text, topic["words"]))]
    if found:
        phrase, key = max(found, key=lambda match: len(match[0]))
        if set(re.findall(r"[a-z0-9']+", text.replace(phrase, " "))) <= HELP_WORDS:
            return guide(key, who)
    return nearest(text, who, read_index)
