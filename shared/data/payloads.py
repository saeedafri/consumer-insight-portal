"""The portal's payloads, built from the ETL's serving tables (sql/005_serving.sql). Pure: each returns plain data
for one screen request. The API serves them (api/main.py) and the ETL publishes the standard ones as static
files (etl/publish.py), so both always produce the same bytes. A wave or question that does not exist raises
LookupError."""
from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml

from sqlalchemy import bindparam, text

from shared.core import access
from shared.core.database import get_engine
from etl.harmonise import normalise_text
from etl import open_ends, survey_calendar, weekly_topics, weighting
from etl.serving import CUTS, SMALL_BASE, TEST_BASE, without_parallel_panels  # noqa: F401  TEST_BASE: one significance rule, read here by etl/publish.py

COLUMNS = ("qcode", "dim", "dim_value", "item_label", "option_code", "option_label", "n", "base_n",
           "pct", "prior_pct", "prior_base_n", "ly_pct", "ly_base_n", "flags")
CROSSTAB_COLUMNS = ("v1", "v2", "item_label", "option_code", "option_label", "n", "base_n", "pct", "flags")
BANNER = (("Total", "total", "Total"), ("Male", "gender", "Male"), ("Female", "gender", "Female"),
          ("Gen Z", "generation", "GenZ"), ("Millennial", "generation", "Millennial"), ("Gen X", "generation", "GenX"),
          ("Boomer", "generation", "Boomer"))   # dashboard column, srv_result dim, dim_value
HIDDEN_BASE = 1    # respondents: every figure is shown, however few answered (the user's rule, 23 Oct 2026); only a group of 0 has none
COUNTRIES = Path(__file__).resolve().parents[2] / "config" / "countries.yml"
METHODOLOGY = Path(__file__).resolve().parents[2] / "config" / "methodology.yml"
# Where a wave came from, for every screen's source line and export: platform, fielding window, source reference
SOURCE = "s.country, s.platform, s.source_ref, s.field_start, s.field_end, s.load_status"


@lru_cache(maxsize=1)
def countries() -> dict:
    return yaml.safe_load(COUNTRIES.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def populations() -> dict:
    return yaml.safe_load(METHODOLOGY.read_text(encoding="utf-8"))["population"]


def describe(wave: dict) -> dict:
    """The wave with its provenance, for every screen's source line and export: population (config/methodology.yml),
    weighting, in_field (still collecting answers), verified (its load was checked against Forsta; srv_wave holds
    only verified waves, so a file without load_status is verified), client (who commissioned it, or None),
    visibility (config/access.yml) and listed (the Survey Library lists and counts it: a study under config/methodology.yml
    smallest_study respondents is a test or a stub). Needs survey_id, survey_family and study_type."""
    found = populations()
    population = (found.get("ids") or {}).get(wave["survey_id"]) or (found.get("families") or {}).get(wave.get("survey_family")) \
        or (found.get("study_types") or {}).get(wave.get("study_type")) or found["default"]
    return {**wave, "population": population, "weighting": "unweighted", "in_field": bool(wave.get("in_field")),
            "verified": wave.get("load_status", "verified") == "verified", **access.owner(wave),
            "listed": wave.get("study_type") == "tracker" or (wave.get("qualified_n") or 0) >= found["smallest_study"]}


def encode(data) -> bytes:
    """Compact JSON: decimals as numbers, dates as text."""
    return json.dumps(data, default=lambda v: float(v) if isinstance(v, Decimal) else str(v), separators=(",", ":")).encode()


def results(survey_id: int, qcodes: tuple, dims: tuple) -> dict:
    """One primary-key range read per question on srv_result; the rows are already finished."""
    with get_engine("app").connect() as conn:
        rows = conn.execute(text(
            f"SELECT {', '.join(COLUMNS)} FROM srv_result WHERE survey_id = :s AND qcode IN :q AND dim IN :d"
            " ORDER BY qcode, dim, dim_value, sort_order").bindparams(bindparam("q", expanding=True),
                                                                      bindparam("d", expanding=True)),
            {"s": survey_id, "q": list(qcodes), "d": list(dims)}).all()
    def masked(r):   # under HIDDEN_BASE only the base goes out, like every other screen and file
        r = dict(zip(COLUMNS, r))
        if (r["base_n"] or 0) < HIDDEN_BASE:
            r["n"] = r["pct"] = None
        for pct, base in (("prior_pct", "prior_base_n"), ("ly_pct", "ly_base_n")):
            if (r[base] or 0) < HIDDEN_BASE:
                r[pct] = None
        return list(r.values())
    return {"survey_id": survey_id, "columns": COLUMNS, "rows": [masked(r) for r in rows]}


WAVE = ("survey_id", "title", "wave_label", "wave_date", "survey_family", "study_type", "qualified_n", "prior_survey_id",
        "ly_survey_id", "ly_status")


def waves(dashboards: dict) -> list[dict]:
    with get_engine("app").connect() as conn:   # w.*: in_field once the ETL has added it (sql/005_serving.sql)
        rows = [{k: r[k] for k in (*WAVE, "rows_built", "country", "platform", "source_ref", "field_start", "field_end", "load_status")}
                | {"in_field": r.get("in_field")} for r in conn.execute(text(
            f"SELECT w.*, s.title, s.wave_label, {SOURCE} FROM srv_wave w"
            " JOIN cip_survey s ON s.survey_id = w.survey_id ORDER BY w.wave_date DESC, w.survey_id DESC")).mappings()]
        modules = defaultdict(list)
        for survey_id, name in conn.execute(text(
                "SELECT survey_id, module_name FROM cip_wave_module WHERE survey_id IS NOT NULL ORDER BY is_lead DESC, module_name")):
            modules[survey_id].append(name)
    return [describe({**r, "modules": modules.get(r["survey_id"], []), "events": survey_calendar.events(r["title"]),
                      "dashboards": sorted(dashboards.get(r["survey_id"], []))}) for r in rows]


def book(survey_id: int, memo: dict | None = None) -> dict:
    """Every reportable question of one wave with Total, gender and generation columns, in the shape the
    dashboard was designed on: {n: {column: base}, questions: [{id, text, groups: [{label, base, rows:
    [{label, column: pct}]}]}]}. A grid row is a group; a multi-select item or a single-choice answer is
    a row. Extra fields (type, section, per-column bases, prior week, flags) ride along. memo: etl/publish.py's, for
    one publish run (remembered)."""
    columns = {(dim, value): name for name, dim, value in BANNER}
    with get_engine("app").connect() as conn:
        wave = conn.execute(text(
            f"SELECT w.*, s.title, s.wave_label, {SOURCE} FROM srv_wave w JOIN cip_survey s ON s.survey_id = w.survey_id"
            " WHERE w.survey_id = :s"), {"s": survey_id}).mappings().first()
        if wave is None:
            raise LookupError("No such wave")
        wave = describe({k: wave[k] for k in (*WAVE, "country", "platform", "source_ref", "field_start", "field_end", "load_status")}
                        | {"in_field": wave.get("in_field")})
        questions = conn.execute(text(
            "SELECT q.qcode, q.qtext, q.qtext_short, q.qtype, q.base_desc, t.topic_name FROM cip_question q"
            " LEFT JOIN cip_topic t ON t.topic_id = q.topic_id WHERE q.survey_id = :s AND q.is_technical = 0"
            " AND q.is_virtual = 0 ORDER BY q.sort_order, q.question_id"), {"s": survey_id}).mappings().all()
        rows = conn.execute(text(
            "SELECT qcode, dim, dim_value, item_id, option_id, item_label, option_code, option_label, n, base_n, pct, prior_pct,"
            " prior_base_n, ly_pct, ly_base_n, flags FROM srv_result WHERE survey_id = :s AND dim IN ('total', 'gender', 'generation')"
            " ORDER BY qcode, sort_order"), {"s": survey_id}).mappings().all()
        modules = [r[0] for r in conn.execute(text("SELECT module_name FROM cip_wave_module WHERE survey_id = :s"), {"s": survey_id})]
        people = conn.execute(text(   # qualified respondents per banner column
            "SELECT p.gender, p.generation, p.respondent_id FROM cip_profile p JOIN cip_respondent r ON r.respondent_id = p.respondent_id"
            " AND r.is_qualified = 1 WHERE p.survey_id = :s"), {"s": survey_id}).all()
        mine = weighted(conn, survey_id, columns, memo=memo)
        # the next week's and next year's books compare with these too: worked out once per publish (remembered)
        then = {key: remembered(memo, ("labelled", wave[key]), lambda sid=wave[key]: labelled(conn, sid, memo))
                for key in ("prior_survey_id", "ly_survey_id") if mine and wave.get(key)}
    n = {"Total": wave["qualified_n"]} | {name: 0 for name, _, _ in BANNER[1:]}
    for gender, generation, _ in people:
        for dim, value in (("gender", gender), ("generation", generation)):
            if (dim, value) in columns:
                n[columns[(dim, value)]] += 1
    cells: dict = {}
    for r in rows:
        name = columns.get((r["dim"], r["dim_value"]))
        if name is None:
            continue
        cells.setdefault(r["qcode"], []).append((name, r))
    out = []
    themes = open_ends.coded(survey_id)
    groups_of = {rid: [columns[k] for k in (("gender", g), ("generation", gen)) if k in columns] for g, gen, rid in people}
    for q in questions:
        if q["qcode"] in themes:   # open-ended: the share of those who wrote something, by theme (etl/open_ends.py)
            section = q["topic_name"] if q["topic_name"] not in (None, "Unclassified") else module_section(q["qcode"], modules)
            out.append({"id": q["qcode"], "text": q["qtext"], "short": q["qtext_short"], "type": "single", "section": section,
                        "base_desc": "Open-ended answers, coded into themes", "coded": themes[q["qcode"]]["method"],
                        "groups": [open_group(themes[q["qcode"]], groups_of)]})
            continue
        if q["qcode"] not in cells:
            continue   # numeric answers have no percentages
        multi = q["qtype"] in ("multi", "grid_multi")
        groups: dict = {}
        for name, r in cells[q["qcode"]]:
            group_label, row_label = ("", r["item_label"]) if multi else (r["item_label"], r["option_label"])
            group = groups.setdefault(group_label, {"label": group_label, "base": 0, "bases": {}, "rows": {}})
            group["bases"][name] = r["base_n"]
            row = group["rows"].setdefault(row_label, {"label": row_label, "code": r["option_code"]})
            row[name] = share(r["n"], r["base_n"])
            if mine:   # Census-weighted: the same answer, each person counted by their weight (etl/weighting.py)
                row.setdefault("w", {})[name] = mine.get((r["qcode"], r["item_id"], r["option_id"]), {}).get(name, 0.0)
            if mine and name == "Total":
                label = (r["qcode"], normalise_text(r["item_label"]), r["option_code"])
                for key, field in (("prior_survey_id", "prior"), ("ly_survey_id", "ly")):
                    found = then.get(key, {}).get(label, {}).get("Total")
                    row["w"][field] = round(found, 1) if found is not None and r[f"{field}_pct"] is not None else None
            if name == "Total":
                group["base"] = r["base_n"]
                for field in ("prior", "ly"):   # the week compared with, and the change from it, each rounded once
                    # srv_result keeps that week's % (3 dp) and base, not its count: the count comes back exactly while a
                    # base stays under 100,000 (the % is off by at most 0.0005, so by base / 200,000 people)
                    earlier, asked = r[f"{field}_pct"], r[f"{field}_base_n"]
                    chose = None if earlier is None else round(float(earlier) * asked / 100)
                    row[field], row[f"{field}_base"] = share(chose, asked), asked
                    row["change" if field == "prior" else "change_ly"] = None if row[name] is None or row[field] is None \
                        else round(100 * r["n"] / r["base_n"] - 100 * chose / asked, 1)
                row["flags"] = r["flags"] or ""
        for g in groups.values():   # the cube keeps no cell for an answer nobody gave: a group that was asked shows 0 %
            for row in g["rows"].values():
                for name, base in g["bases"].items():
                    if base and name not in row:
                        row[name] = 0.0
                    if base and "w" in row:
                        row["w"].setdefault(name, 0.0)
                row.setdefault("flags", "")
        section = q["topic_name"] if q["topic_name"] not in (None, "Unclassified") else module_section(q["qcode"], modules)
        out.append({"id": q["qcode"], "text": q["qtext"], "short": q["qtext_short"], "type": q["qtype"],
                     "section": section, "base_desc": q["base_desc"],
                     "groups": [{**g, "rows": list(g["rows"].values())} for g in groups.values()]})
    if mine:
        wave = {**wave, "weighting_available": "Census (gender, age, region)"}
    return {"wave": wave, "columns": [name for name, _, _ in BANNER], "n": n, "questions": out}


def share(n, base) -> float | None:
    """A percentage as every screen shows it, rounded once from its count: srv_result's pct is already rounded to 3 dp,
    and rounding that again read 81 of 404 (20.0495 %) as 20.1 (the E2E check of 28 Nov 2026). None under HIDDEN_BASE."""
    return None if n is None or (base or 0) < HIDDEN_BASE else round(100 * n / base, 1)


def open_group(coded: dict, groups_of: dict) -> dict:
    """One chart group from an open-ended question's coding: each theme's share of those who wrote an answer."""
    bases, counts = defaultdict(int), defaultdict(int)
    for rid, theme in coded["codes"].items():
        for name in ["Total", *groups_of.get(int(rid), [])]:
            bases[name] += 1
            counts[(theme, name)] += 1
    rows = [{"label": label, "code": i + 1, "prior": None, "prior_base": None, "ly": None, "ly_base": None, "change": None,
             "change_ly": None, "flags": "",
             **{name: round(100 * counts[(i, name)] / b, 1) for name, b in bases.items()}}
            for i, label in enumerate(coded["themes"])]
    rows.sort(key=lambda r: -r["Total"] if r["label"] not in (open_ends.NOTHING, open_ends.OTHER) else 1)
    return {"label": "", "base": bases["Total"], "bases": dict(bases), "rows": rows}


MEMO_SIZE = 64   # entries one publish run keeps (remembered): ~20 waves, as a full rebuild must not hold every wave's


def remembered(memo: dict | None, key, build):
    """build(), kept in memo (one publish run's dict, etl/publish.py; None: not kept) so a wave's Census weights and
    labelled figures are worked out once, not by its people file, its book and the books comparing with it. Past
    MEMO_SIZE the oldest entries go: the next week's book asks soon after; next year's misses and works them out."""
    if memo is None:
        return build()
    found = memo.get(key)
    if found is None:
        found = memo[key] = build()
        for old in list(memo)[:-MEMO_SIZE]:
            memo.pop(old, None)
    return found


def weighted(conn, survey_id: int, columns: dict, memo: dict | None = None) -> dict:
    """The wave's Census-weighted percentages from its respondent answers (srv_answer): {(qcode, item_id, option_id):
    {column: pct}}. Empty when the wave has no profile to weight on (every weight 1)."""
    weights = remembered(memo, ("weights", survey_id), lambda: weighting.wave_weights(conn, survey_id))
    if all(abs(w - 1) < 1e-9 for w in weights.values()):
        return {}
    dims = sorted({dim for dim, _ in columns if dim != "total"})
    rows = conn.execute(text(f"SELECT qcode, item_id, option_id, respondent_id{''.join(', ' + d for d in dims)}"
                             " FROM srv_answer WHERE survey_id = :s"), {"s": survey_id}).all()
    n, base = defaultdict(float), defaultdict(float)
    for qcode, item, option, rid, *values in rows:
        w = weights.get(rid, 0.0)
        names = ["Total"] + [columns[(d, v)] for d, v in zip(dims, values) if (d, v) in columns]
        for name in names:
            if item == 0 and option == 0:   # multi base row: answered the question
                base[(qcode, None, name)] += w
            elif option:                    # single choice: base = answered this row
                base[(qcode, item, name)] += w
                n[(qcode, item, option, name)] += w
            else:                           # a multi item chosen
                n[(qcode, item, 0, name)] += w
    out: dict = defaultdict(dict)
    for (qcode, item, option, name), count in n.items():
        b = base.get((qcode, None if option == 0 else item, name))
        if b:
            out[(qcode, item, option)][name] = round(100 * count / b, 1)
    return dict(out)


def labelled(conn, survey_id: int, memo: dict | None) -> dict:
    """The wave's weighted Total keyed (qcode, item label, option code), to match another wave's rows (book)."""
    out = weighted(conn, survey_id, {("total", "Total"): "Total"}, memo=memo)
    if not out:
        return {}
    labels = conn.execute(text("SELECT qcode, item_id, option_id, item_label, option_code FROM srv_result"
                               " WHERE survey_id = :s AND dim = 'total'"), {"s": survey_id}).all()
    return {(q, normalise_text(label), code): out[(q, i, o)] for q, i, o, label, code in labels if (q, i, o) in out}


def versions(rows) -> dict[int, int]:
    """Which waves asked the same question under one code: {survey_id: group}. Waves join
    a group on the same wording or a shared harmonised answer (etl/serving.same_question). A code reused for a new topic starts a new version, so a trend or comparison never joins the two."""
    texts, concepts = {}, defaultdict(set)
    for r in rows:
        texts[r["survey_id"]] = r["qtext"] or ""
        if r["concept_option_id"]:
            concepts[r["concept_option_id"]].add(r["survey_id"])
    parent = {sid: sid for sid in texts}
    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def join(group):
        group = [root(g) for g in group]
        for g in group[1:]:
            parent[g] = group[0]
    by_text = defaultdict(list)
    for sid, t in texts.items():
        by_text[normalise_text(t)].append(sid)
    for group in [*by_text.values(), *map(list, concepts.values())]:
        join(group)
    return {sid: root(sid) for sid in texts}


def _trend(qcode: str, dim: str, value: str, waves: list[dict], rows: list, version: dict | None = None) -> dict:
    """One trend from a family's waves and the question's rows for one cut value: answers matched across waves by
    label and code, the latest wave's wording first. Each wave carries its question version (versions()); screens
    draw one version at a time."""
    asked = {r["survey_id"] for r in rows}
    waves = [dict(w) for w in waves if w["survey_id"] in asked]
    version = version if version is not None else versions(rows)
    number: dict = {}
    wording = {r["survey_id"]: r["qtext"] for r in rows}
    texts: dict = {}
    for w in waves:                  # oldest first: version 1 is the first wording
        w["version"] = number.setdefault(version.get(w["survey_id"]), len(number) + 1)
        texts[w["version"]] = wording.get(w["survey_id"]) or texts.get(w["version"])   # the version's latest wording
    at = {w["survey_id"]: i for i, w in enumerate(waves)}
    series: dict = {}
    for r in sorted(rows, key=lambda r: -at[r["survey_id"]]):
        s = series.setdefault((r["item_label"], r["option_code"]), {
            "item_label": r["item_label"], "code": r["option_code"], "label": r["option_label"] or r["item_label"],
            "sort": r["sort_order"], "pct": [None] * len(waves), "base": [None] * len(waves)})
        s["pct"][at[r["survey_id"]]] = share(r["n"], r["base_n"])
        s["base"][at[r["survey_id"]]] = r["base_n"]
    return {"qcode": qcode, "dim": dim, "value": value, "waves": waves, "versions": [texts[v] for v in sorted(texts)],
            "series": sorted(series.values(), key=lambda s: s["sort"])}


def family_waves(conn, family: str, study_type: str) -> list[dict]:
    """A family's built waves, oldest first, for its trends and question files: a parallel panel fielded the same week
    as the main survey is left out (etl/serving.without_parallel_panels), or the week showed twice. etl/publish.py
    reads it once per family and hands it to question() for each of the family's files."""
    panels, words = without_parallel_panels("s.title")
    return [dict(w) for w in conn.execute(text(
        "SELECT w.survey_id, w.wave_date FROM srv_wave w JOIN cip_survey s ON s.survey_id = w.survey_id"
        f" WHERE w.survey_family = :f AND w.study_type = :t{panels} ORDER BY w.wave_date, w.survey_id"),
        {"f": family, "t": study_type, **words}).mappings()]


TREND_COLUMNS = [(dim, value) for _, dim, value in BANNER]   # the trends the ETL publishes (etl/publish.py)
_TREND_ROWS = ("SELECT survey_id, dim, dim_value, item_label, option_code, option_label, sort_order, n, base_n, concept_option_id"
               " FROM srv_result WHERE survey_id IN :ids AND qcode = :q AND dim IN :d")


def worded(conn, rows, qcode: str) -> list[dict]:
    """rows with each wave's question wording added (read once per wave, not once per row)."""
    ids = sorted({r["survey_id"] for r in rows})
    texts = dict(conn.execute(text("SELECT survey_id, qtext FROM cip_question WHERE survey_id IN :ids AND qcode = :q")
                              .bindparams(bindparam("ids", expanding=True)), {"ids": ids or [-1], "q": qcode}).all())
    return [{**r, "qtext": texts.get(r["survey_id"], "")} for r in rows]


def family_trend(family: str, study_type: str, qcode: str, dim: str, value: str) -> dict:
    """The question's answers (Total, or one cut value) in every built wave of one family and study type, oldest
    first. Empty when nobody in that group answered."""
    with get_engine("app").connect() as conn:
        waves = family_waves(conn, family, study_type)
        rows = conn.execute(text(_TREND_ROWS + " AND dim_value = :v").bindparams(bindparam("ids", expanding=True), bindparam("d", expanding=True)),
                            {"ids": [w["survey_id"] for w in waves] or [-1], "q": qcode, "d": [dim], "v": value}).mappings().all()
        rows = worded(conn, rows, qcode)
        if dim != "total":   # versions come from Total, so every column of a question numbers them alike
            total = conn.execute(text(_TREND_ROWS + " AND dim_value = 'Total'").bindparams(
                bindparam("ids", expanding=True), bindparam("d", expanding=True)),
                {"ids": [w["survey_id"] for w in waves] or [-1], "q": qcode, "d": ["total"]}).mappings().all()
            return _trend(qcode, dim, value, waves, rows, versions(worded(conn, total, qcode)))
    return _trend(qcode, dim, value, waves, rows)


def trend(survey_id: int, qcode: str, dim: str, value: str) -> dict:
    """family_trend for the wave's family; LookupError if the wave did not ask the question."""
    with get_engine("app").connect() as conn:
        wave = conn.execute(text("SELECT survey_family, study_type FROM srv_wave WHERE survey_id = :s"), {"s": survey_id}).first()
        asked = wave and conn.execute(text("SELECT 1 FROM srv_result WHERE survey_id = :s AND qcode = :q LIMIT 1"),
                                      {"s": survey_id, "q": qcode}).first()
    if not asked:
        raise LookupError("That question is not in that wave")
    return family_trend(wave[0], wave[1], qcode, dim, value)


def module_section(qcode: str, modules: list[str]) -> str:
    """A section for a question the topic map has not classified: the wave module whose initials begin with
    the code's letters (HI → "Home improvement / DIY", BD → "Big Deal Days Retro"), else "<letters> block"."""
    letters = "".join(ch for ch in qcode.split("_")[0] if ch.isalpha()).upper()
    for name in modules:
        initials = "".join(w[0] for w in name.replace("/", " ").split() if w[0].isalpha()).upper()
        if letters and initials.startswith(letters):
            return name
    return f"{letters} block"


def chain(family: dict, survey_id: int, weeks: int) -> list[dict]:
    """The wave and up to weeks - 1 earlier ones of {survey_id: wave}, following the prior-week chain as srv_result does."""
    waves = []
    while survey_id in family and len(waves) < weeks:
        waves.append(family[survey_id])
        survey_id = family[survey_id]["prior_survey_id"]
    return waves


def pool(conn, survey_id: int, weeks: int) -> list[dict]:
    family = {r["survey_id"]: dict(r) for r in conn.execute(text(   # one round trip: the family's latest waves up to this one
        "SELECT w.survey_id, w.wave_date, w.prior_survey_id FROM srv_wave w JOIN srv_wave me ON me.survey_id = :s"
        " AND w.survey_family = me.survey_family AND w.wave_date <= me.wave_date ORDER BY w.wave_date DESC LIMIT 20"),
        {"s": survey_id}).mappings()}
    return chain(family, survey_id, weeks)


def people(conn, survey_id: int, memo: dict | None = None) -> dict:
    """Who gave which answer in one wave, for Audiences (api/team.py): each respondent is one bit, so every cut value
    and every answer row is a bitset (hex) and an audience is ANDs plus bit counts, no database. A 2,300-person wave
    is ~250 KB raw. Respondent-level: published next to the book but never served (nginx and the API expose no route).
    {"cuts": {dim: {value: hex}}, "questions": {qcode: {"text": normalised wording, "rows": [[item_id, option_id,
    item_label, option_code, option_label], ...] in sort order, "bits": {"item_id,option_id": hex}}},
    "weights": [each respondent's Census weight, bit order]}: Ask CIP's weighted figures for any group (21 Nov 2026).
    memo: etl/publish.py's, for one publish run (remembered)."""
    rows = conn.execute(text(
        f"SELECT respondent_id, qcode, item_id, option_id, {', '.join(CUTS)} FROM srv_answer"
        " WHERE survey_id = :s").execution_options(stream_results=True, max_row_buffer=1000), {"s": survey_id})
    respondents = set()
    members: dict = defaultdict(set)
    cuts: dict = {dim: defaultdict(set) for dim in CUTS}
    seen = set()
    try:
        for r in rows:
            respondents.add(r[0])
            members[(r[1], r[2], r[3])].add(r[0])
            if r[0] not in seen:   # a respondent's cuts are the same on every row
                seen.add(r[0])
                for dim, value in zip(CUTS, r[4:]):
                    if value not in (None, ""):   # no value for the cut: not a group, as in srv_result
                        cuts[dim][value].add(r[0])
    finally:
        rows.close()
    seat = {rid: i for i, rid in enumerate(sorted(respondents))}

    def mask(found: set[int]) -> int:
        out = 0
        for rid in found:
            out |= 1 << seat[rid]
        return out

    bits = {key: mask(found) for key, found in members.items()}
    cuts = {dim: {value: mask(found) for value, found in values.items()} for dim, values in cuts.items()}
    questions: dict = {}
    for a in conn.execute(text(
            "SELECT r.qcode, r.item_id, r.option_id, r.item_label, r.option_code, r.option_label, q.qtext FROM srv_result r"
            " JOIN cip_question q ON q.question_id = r.question_id WHERE r.survey_id = :s AND r.dim = 'total'"
            " ORDER BY r.qcode, r.sort_order"), {"s": survey_id}):
        q = questions.setdefault(a[0], {"text": normalise_text(a[6]), "rows": [], "bits": {}})
        q["rows"].append(list(a[1:6]))
    for (qcode, item, option), b in bits.items():
        if qcode in questions:
            questions[qcode]["bits"][f"{item},{option}"] = format(b, "x")
    weights = remembered(memo, ("weights", survey_id), lambda: weighting.wave_weights(conn, survey_id))
    return {"cuts": {dim: {v: format(b, "x") for v, b in values.items()} for dim, values in cuts.items()}, "questions": questions,
            "weights": [round(weights.get(rid, 0.0), 4) for rid in sorted(respondents)]}


def question_cuts(conn, ids: list[int], qcode: str | None = None) -> dict:
    """{(survey_id, qcode): {"answers": [...], "counts": [[item_id, option_id, *CUTS, n], ...]}}: srv_answer counted
    by every cut at once and the question's answer labels, enough for any two-cut crosstab. The ETL publishes one
    per wave and question (etl/publish.py); crosstab() builds it live for the rest."""
    where = "survey_id IN :ids" + (" AND qcode = :q" if qcode else "")
    params = {"ids": ids, **({"q": qcode} if qcode else {})}
    cuts = ", ".join(CUTS)
    out: dict = defaultdict(lambda: {"answers": [], "counts": []})
    for r in conn.execute(text(
            f"SELECT survey_id, qcode, item_id, option_id, {cuts}, COUNT(*) FROM srv_answer WHERE {where}"
            f" GROUP BY survey_id, qcode, item_id, option_id, {cuts}").bindparams(bindparam("ids", expanding=True)), params):
        out[(r[0], r[1])]["counts"].append(list(r[2:]))
    for a in conn.execute(text(
            "SELECT r.survey_id, r.qcode, r.item_id, r.option_id, r.item_label, r.option_code, r.option_label, r.sort_order,"
            " r.flags, r.concept_option_id, q.qtext FROM srv_result r JOIN cip_question q ON q.question_id = r.question_id"
            f" WHERE r.{where.replace(' AND qcode', ' AND r.qcode')} AND r.dim = 'total'").bindparams(bindparam("ids", expanding=True)), params).mappings():
        out[(a["survey_id"], a["qcode"])]["answers"].append({k: a[k] for k in list(a.keys())[2:]})
    return dict(out)


def crosstab(survey_id: int, qcode: str, by: tuple, weeks: int) -> dict:
    with get_engine("app").connect() as conn:
        waves = pool(conn, survey_id, weeks)
        found = question_cuts(conn, [w["survey_id"] for w in waves] or [-1], qcode)
    return crosstab_from(survey_id, qcode, by, waves, {sid: part for (sid, _), part in found.items()})


def crosstab_from(survey_id: int, qcode: str, by: tuple, waves: list[dict], parts: dict) -> dict:
    """One question by two cuts, pooled across waves on the answer's label and code (ids differ per wave, as in
    srv_result's comparisons), then bases, percentages and flags. parts is question_cuts' {survey_id: part}.
    Respondents with no value for a cut are left out, as in srv_result. Cells nobody chose come back as n = 0."""
    first, second = (2 + CUTS.index(cut) for cut in by)
    answers = [{**a, "survey_id": sid} for sid, part in parts.items() for a in part["answers"]]
    if answers and "qtext" in answers[0]:   # pool only waves that asked this wave's question, not a reused code
        version = versions(answers)
        mine = version.get(survey_id)
        parts = {sid: part for sid, part in parts.items() if version.get(sid) == mine}
        answers = [a for a in answers if version.get(a["survey_id"]) == mine]
    counts = [(sid, c[0], c[1], c[first], c[second], c[-1]) for sid, part in parts.items() for c in part["counts"]]
    if not any(a["survey_id"] == survey_id for a in answers):
        raise LookupError("That question is not in that wave")
    label = {(a["survey_id"], a["item_id"], a["option_id"]): a for a in answers}
    order = {}   # answer → (sort order, label), the requested wave's wording first
    for a in sorted(answers, key=lambda a: a["survey_id"] != survey_id):
        order.setdefault((a["item_label"], a["option_code"]), (a["sort_order"], a["option_label"]))
    n, base = defaultdict(int), defaultdict(int)
    for sid, item, option, v1, v2, count in counts:
        if "" in (v1, v2):
            continue
        if item == 0 and option == 0:            # multi base row: answered the question
            base[(v1, v2, None)] += count
            continue
        a = label.get((sid, item, option))
        if a is None:
            continue
        n[(v1, v2, a["item_label"], a["option_code"])] += count
        if option:                               # single choice: base = answered this row
            base[(v1, v2, a["item_label"])] += count
    multi = all(a["option_id"] == 0 for a in answers)
    cells = sorted({(v1, v2) for v1, v2, _ in base})
    rows = []
    for v1, v2 in cells:
        for (item_label, code), (_, option_label) in sorted(order.items(), key=lambda kv: kv[1][0]):
            b = base.get((v1, v2, None if multi else item_label), 0)
            if not b:
                continue
            count = n.get((v1, v2, item_label, code), 0)
            if b < HIDDEN_BASE:
                rows.append([v1, v2, item_label, code, option_label, None, b, None, "suppressed"])
            else:
                rows.append([v1, v2, item_label, code, option_label, count, b, round(100 * count / b, 3),
                             "small_base" if b < SMALL_BASE else ""])
    asked = {a["survey_id"] for a in answers}
    waves = [w for w in waves if w["survey_id"] in asked]
    # a wave whose question base moved against its prior week, when both are in the pool, mixes populations
    inside = {w["survey_id"] for w in waves if w["prior_survey_id"] in asked}
    warnings = ["base_changed_within_pool"] if any(
        "base_changed_prior" in (a["flags"] or "") and a["survey_id"] in inside for a in answers) else []
    return {"survey_id": survey_id, "qcode": qcode, "by": list(by), "weeks": len(waves),
                  "waves": [{"survey_id": w["survey_id"], "wave_date": w["wave_date"]} for w in waves],
                  "warnings": warnings, "columns": CROSSTAB_COLUMNS, "rows": rows}



_QUESTION_ROWS = ("SELECT survey_id, dim, dim_value, item_label, option_code, option_label, sort_order, n, base_n, concept_option_id"
                  " FROM srv_result WHERE survey_id IN :ids AND qcode = :q")


SAME_ANSWERS = 0.6   # share of a borrowed wave's answers that must be the question's own (Ask's index uses the same share)
_OTHER_CODE_ROWS = ("SELECT survey_id, dim, dim_value, item_label, option_code, option_label, sort_order, n, base_n,"
                    " concept_option_id FROM srv_result WHERE ")   # then (qcode = :cK AND survey_id IN :wK) OR … per code


def family_wordings(family: str, study_type: str) -> dict[str, list[tuple[int, str, str]]]:
    """Every question wording in a family's waves: normalised wording -> [(survey_id, qcode, wording)], sorted. etl/publish.py
    reads it once per family and hands it to question() for each of the family's hundreds of question files."""
    with get_engine("app").connect() as conn:
        ids = [w["survey_id"] for w in family_waves(conn, family, study_type)]
        found = conn.execute(text("SELECT survey_id, qcode, qtext FROM cip_question WHERE survey_id IN :ids")
                             .bindparams(bindparam("ids", expanding=True)), {"ids": ids or [-1]}).all()
    index: dict = defaultdict(list)
    for sid, code, wording in sorted(r for r in found if r[2]):
        index[normalise_text(wording)].append((sid, code, wording))
    return dict(index)


def same_wording_rows(conn, wordings: dict, qcode: str, rows: list[dict]) -> tuple[list[dict], list[str]]:
    """The same question asked under another code: the tracker renumbers its questions (q1 was Q8_2, Q10_1 and Q3 in
    earlier waves), and a file of one code saw only its own waves (15 Nov 2026: 16,196 waves of the US tracker missing
    from Compare and Trends). Adds the rows of every wave that never asked `qcode` but asked one of its wordings under
    another code. Only the exact wording joins (normalise_text: "dollar store" never joins "drug store"), and only when
    most of the wave's answers are the question's own (SAME_ANSWERS): a generic wording over another list stays out.
    A wave that asked `qcode` for another question keeps its own rows, and the wording's rows come too, marked `joined`:
    q2 was a Covid question from Aug 2022 to Dec 2023 while Q4 asked in-store buying, and the in-store trend lost those
    68 weeks (the E2E check of 28 Nov 2026). question_from keeps them apart, so a file still holds each wave once."""
    answer = lambda r: (normalise_text(r["item_label"]), normalise_text(r["option_label"] or r["item_label"]))   # noqa: E731  row and label: a grid's retailer counts
    asked = {r["survey_id"]: normalise_text(r["qtext"]) for r in rows}   # each wave's own wording of `qcode`
    own: dict = defaultdict(set)   # the question's wordings, each with the answers its own waves gave
    coded: dict = {}               # each answer as the question's own waves code it
    for r in rows:
        if r["dim"] == "total":
            own[normalise_text(r["qtext"])].add(answer(r))
            coded.setdefault(answer(r), (r["item_label"], r["option_code"]))
    picked: dict = {}   # survey_id -> (code, wording): the first code, in order, that asked one of its wordings
    for wording in own:
        for sid, code, raw in wordings.get(wording, ()):
            if asked.get(sid) != wording and code.lower() != qcode.lower():
                picked.setdefault(sid, (code, raw))
    if not picked:
        return [], []
    waves_of: dict = defaultdict(list)
    for sid, (code, _) in picked.items():
        waves_of[code].append(sid)
    # one round trip for exactly each code's waves (gender was asked under 28 codes): "code IN … AND wave IN …" read
    # every question those codes held in every wave, 27 s for one file
    pairs = sorted(waves_of.items())
    query = text(_OTHER_CODE_ROWS + " OR ".join(f"(qcode = :c{k} AND survey_id IN :w{k})" for k in range(len(pairs))))
    found: dict = defaultdict(list)
    for r in conn.execute(query.bindparams(*(bindparam(f"w{k}", expanding=True) for k in range(len(pairs)))),
                          {**{f"c{k}": code for k, (code, _) in enumerate(pairs)}, **{f"w{k}": sids for k, (_, sids) in enumerate(pairs)}}).mappings():
        found[r["survey_id"]].append(r)
    kept, codes = [], set()
    for sid, wave_rows in found.items():
        said = {answer(r) for r in wave_rows if r["dim"] == "total"}
        if said and len(said & own[normalise_text(picked[sid][1])]) >= SAME_ANSWERS * len(said):
            # the question's own codes for the answers it shares: Q31 coded "Very liberal" 5 where D7 codes it 1,
            # and kept apart the answer showed twice, each half empty
            for r in wave_rows:
                item, option = coded.get(answer(r), (r["item_label"], r["option_code"]))
                kept.append({**r, "qtext": picked[sid][1], "item_label": item, "option_code": option, "joined": sid in asked})
            codes.add(picked[sid][0])
    return kept, sorted(codes)


def question(family: str, study_type: str, qcode: str, wordings: dict | None = None, waves: list[dict] | None = None) -> dict:
    """One question across every wave of its family, for every cut at once: what Compare and Trends draw from, so
    picking waves or a cut on screen needs no further request. The ETL publishes one per question (etl/publish.py),
    passing the family's wordings and waves; it holds the waves that asked the same question under another code too,
    and names those codes in "codes" for the screens' source line. On the US weekly tracker an answer renamed over the years is
    one answer under today's name (config/weekly_topics.yml renamed_answers: Kroger gained "/Dillons/Fry's")."""
    wordings = family_wordings(family, study_type) if wordings is None else wordings
    with get_engine("app").connect() as conn:
        waves = family_waves(conn, family, study_type) if waves is None else waves
        rows = conn.execute(text(_QUESTION_ROWS).bindparams(bindparam("ids", expanding=True)),
                            {"ids": [w["survey_id"] for w in waves] or [-1], "q": qcode}).mappings().all()
        rows = worded(conn, rows, qcode)
        borrowed, codes = same_wording_rows(conn, wordings, qcode, rows)
    topics = weekly_topics.settings()
    names = (topics.get("renamed_answers") or {}) if (family, study_type) == (topics["family"], topics["study_type"]) else {}
    rows = [*rows, *borrowed]
    if names:   # renamed in place: worded() and same_wording_rows() made each row its own dict
        for r in rows:
            r["item_label"] = names.get(r["item_label"], r["item_label"])
            r["option_label"] = names.get(r["option_label"], r["option_label"])
    country = next((code for code, c in countries().items() if c.get("family") == family), "US")
    data = question_from(qcode, waves, rows, countries().get(country, {}).get("cuts", {}))
    # the waves taken from other codes, by survey: Ask CIP joins a wording across codes itself and reads only a file's own
    # (api/ask_index.py), or Q10_1 became the activities question it once was for four weeks (20 Nov 2026)
    return {**data, "codes": codes, "borrowed": sorted({r["survey_id"] for r in borrowed if not r["joined"]})} if codes else data


def renamed(newest_first: list[dict], version_at, label_of) -> dict:
    """{(survey, joined, item, code): the newest label} for a week that only reworded an answer or two of its question
    under the same codes ("Walmart", later "Walmart.com"), so question_from joins them. A week whose own label sits
    under another code in the newest week of its wording, or that reworded more than a third of its answers, numbered
    them its own way (5 Sep 2022's age bands, 12 May 2025's tariff scale): its labels stand. Called by question_from."""
    newest: dict = {}   # (version, item, code) -> the label the wording's newest week gave it
    for r in newest_first:
        newest.setdefault((version_at(r), r["item_label"], r["option_code"]), label_of(r))
    code_of = {(v, item, label): code for (v, item, code), label in newest.items()}
    weeks: dict = defaultdict(dict)   # (survey, joined, item) -> {code: its own label}, and the week's wording
    version: dict = {}
    for r in newest_first:
        week = (r["survey_id"], bool(r.get("joined")), r["item_label"])
        weeks[week][r["option_code"]] = label_of(r)
        version[week] = version_at(r)
    out = {}
    for week, own in weeks.items():
        v = version[week]
        changed = [c for c, label in own.items() if newest[(v, week[2], c)] != label]
        moved = any(code_of.get((v, week[2], label), c) != c for c, label in own.items())
        if changed and not moved and len(changed) <= max(1, len(own) // 3):
            out.update({(*week, c): newest[(v, week[2], c)] for c in changed})
    return out


def question_from(qcode: str, waves: list[dict], rows: list[dict], order: dict) -> dict:
    """Compact columns, small after gzip: waves [[survey_id, date, version]], each version's wording, answers
    [[item_label, code, label]], cuts [[dim, value]] in display order, then one entry per cell in w, c, a (indexes
    into those lists), n (people who chose it) and b (its base). A percentage is 100 * n / b.
    The `joined` rows (same_wording_rows: one of the file's wordings asked under another code in a wave that asked this
    code for another question) go apart, in "joined" with its own waves, w, c, a, n and b and the same answers and cuts:
    readers of a code's own waves (Ask CIP, the weekly report, the sector tables) still see each wave once, and Trends
    and Compare add them for each wording's whole history (frontend/src/question.ts withJoined)."""
    rows = [r for r in rows if r["dim_value"] != ""]          # no value for the cut: not a group
    own = [r for r in rows if not r.get("joined")]
    version = versions([r for r in own if r["dim"] == "total"])
    asked = {r["survey_id"] for r in own}
    wording = {r["survey_id"]: r["qtext"] for r in own}
    number: dict = {}
    texts: dict = {}
    out_waves = []
    for w in waves:                                          # oldest first: version 1 is the first wording
        if w["survey_id"] in asked:
            v = number.setdefault(version.get(w["survey_id"], -w["survey_id"]), len(number) + 1)
            texts[v] = wording[w["survey_id"]]
            out_waves.append([w["survey_id"], str(w["wave_date"])[:10], v])
    at = {w[0]: i for i, w in enumerate(out_waves)}
    version_of = {w[0]: w[2] for w in out_waves}
    # a joined wave takes its wording's version among the file's own waves; one that is the wave's own version adds nothing
    of_wording = {normalise_text(wording[w[0]]): w[2] for w in out_waves}
    joined_wording = {r["survey_id"]: normalise_text(r["qtext"]) for r in rows if r.get("joined")}
    joined_waves = [[w["survey_id"], str(w["wave_date"])[:10], of_wording[joined_wording[w["survey_id"]]]] for w in waves
                    if of_wording.get(joined_wording.get(w["survey_id"])) not in (None, version_of.get(w["survey_id"]))]
    joined_of = {w[0]: w[2] for w in joined_waves}
    joined = [r for r in rows if r.get("joined") and r["survey_id"] in joined_of]
    rows = own + joined
    version_at = lambda r: (joined_of if r.get("joined") else version_of)[r["survey_id"]]   # noqa: E731
    newest = {w["survey_id"]: -i for i, w in enumerate(waves)}
    newest_first = sorted(rows, key=lambda r: (newest[r["survey_id"]], bool(r.get("joined"))))
    # An answer is its own label: a week that numbered the same answers differently keeps each count on its answer
    # (the E2E check of 28 Nov 2026: 5 Sep 2022's age bands started at "18 - 29" where later weeks start at "Under 18",
    # and 12 May 2025 numbered the tariff scale Very positive 1 ... Very negative 6; 847 weeks in 48 files showed counts
    # under another answer's label). A week that only reworded an answer or two under the same codes ("Walmart", later
    # "Walmart.com") joins them under the newest wording: renamed(). A label a week gives two codes (AT3's "This one",
    # a pick-one-of-two exercise) keeps the code apart.
    label_of = lambda r: normalise_text(r["option_label"] or r["item_label"])   # noqa: E731
    newer = renamed(newest_first, version_at, label_of)
    twice = defaultdict(set)   # (survey, joined, item, label) -> the codes that week gave it
    for r in rows:
        twice[(r["survey_id"], bool(r.get("joined")), r["item_label"], label_of(r))].add(r["option_code"])
    def key(r):   # noqa: E306
        week = (r["survey_id"], bool(r.get("joined")), r["item_label"])
        label = newer.get((*week, r["option_code"]), label_of(r))
        return (r["item_label"], label, r["option_code"] if len(twice[(*week, label_of(r))]) > 1 else None)
    answers: dict = {}
    for r in newest_first:   # the latest wording of each answer
        answers.setdefault(key(r), (r["sort_order"], r["option_label"] or r["item_label"], r["option_code"]))
    keys = sorted(answers, key=lambda k: answers[k][0])
    answer = {k: i for i, k in enumerate(keys)}
    present = {(r["dim"], r["dim_value"]) for r in rows}
    rank = lambda d, v: (order.get(d, []).index(v) if v in order.get(d, []) else len(order.get(d, [])), v)   # noqa: E731
    cuts = [("total", "Total")] + sorted((c for c in present if c[0] != "total"),
                                         key=lambda c: (CUTS.index(c[0]) if c[0] in CUTS else 99, *rank(*c)))
    cut = {c: i for i, c in enumerate(cuts)}

    def columns(block: list[dict], place: dict) -> dict:   # one block's cells: w, c, a, n, b
        cells = sorted((place[r["survey_id"]], cut[(r["dim"], r["dim_value"])], answer[key(r)],
                        int(r["n"]), int(r["base_n"])) for r in block)
        return {**{name: [c[i] for c in cells] for i, name in enumerate(("w", "c", "a", "n", "b"))},
                "n": [c[3] if c[4] >= HIDDEN_BASE else None for c in cells]}   # under HIDDEN_BASE only the base is published
    out = {"qcode": qcode, "waves": out_waves, "versions": [texts[v] for v in sorted(texts)],
           "answers": [[k[0], answers[k][2], answers[k][1]] for k in keys], "cuts": [list(c) for c in cuts], **columns(own, at)}
    if joined_waves:
        out["joined"] = {"waves": joined_waves, **columns(joined, {w[0]: i for i, w in enumerate(joined_waves)})}
    return out


def with_joined(doc: dict) -> dict:
    """A question file with its "joined" weeks appended as further waves (frontend/src/question.ts withJoined does the
    same for Trends and Compare): each wording's whole history. api/mcp.py question_trend reads it; Ask CIP does not."""
    joined = doc.get("joined")
    if not joined:
        return doc
    shift = len(doc["waves"])
    return {**doc, "waves": doc["waves"] + joined["waves"], "w": doc["w"] + [i + shift for i in joined["w"]],
            **{k: doc[k] + joined[k] for k in ("c", "a", "n", "b")}}
