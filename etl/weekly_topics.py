"""The weekly topic screens' figures, computed by the ETL so the screens only draw (the manager's roadmap of 27 Nov 2026):
Activities & retailers, Spending pressure and Consumer sentiment & outlook (frontend/src/screens/Weekly.tsx), and In store
vs online (frontend/src/screens/Channels.tsx: channels for the US, channels_cn for China, one file per market so a US
visitor never downloads China's figures).

Who calls it: etl/publish.py write_views, after the per-question files are written, at every publish and after a
restore. It reads only those files (api/v1/questions/<family>/tracker/<code>.json.gz: every week and group with exact
counts, no database; the US tracker unless a topic names its family) and writes one file per topic,
api/v1/weekly/<topic>.json.gz, and for a screen that shows one tab at a time a file per tab too,
api/v1/weekly/<topic>/<tab>.json.gz (tab_keys), which nginx sends (deploy/cip_locations.conf) and the API serves as a
fallback (api/main.py weekly_topic, weekly_tab). A file's `joined` part counts too: its wording asked under another
code in weeks this code asked another question (shared/data/payloads.same_wording_rows; in-store buying on 1 Jul 2024
is only there).

Each tab is one question under its codes, a week counted only when asked with the tab's wording. Its answers are every
answer given (a multiple-answer question), `sums` of a scale's answers, or each row of a grid added up by `rows`. A
figure is people: n of the b asked, in that week and group; a net's n is people on the plus side less those on the
minus side, so it can be negative, and the screen divides by b. A single-answer question stores no count for an answer
nobody gave, so a sum counts it 0 once the group answered that week; a multiple-answer question stores its zeros, so a
missing count there is an answer not offered that week. Which topics, codes, wordings and words: config/weekly_topics.yml.
"""
from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[1] / "config"


@lru_cache(maxsize=1)
def settings() -> dict:
    """config/weekly_topics.yml."""
    return yaml.safe_load((CONFIG / "weekly_topics.yml").read_text(encoding="utf-8"))


def name_answer(item: str, label: str) -> str:
    """An answer as the screens name it: its label, or "row: label" for a grid's row (Utilities: Notable increase), as
    api/ask_figures.py names them."""
    return f"{item}: {label}" if item and item != label else item or label


def count_people(files: list[dict], wording: str) -> tuple[dict, dict, dict, list]:
    """The question files' cells over the weeks asked with `wording`: people[(survey_id, cut, answer)], asked[(survey_id,
    cut)], the weeks {survey_id: date} and every group the files list, in their order (Gender before Generation, Gen Z
    first). Two files holding one week (a code's file and the one it borrowed the week
    from) hold the same counts."""
    pattern = re.compile(wording, re.I)
    people, asked, weeks = {}, {}, {}
    groups = list(dict.fromkeys(tuple(cut) for file in files for cut in file["cuts"]))
    for file in files:
        for part in filter(None, (file, file.get("joined"))):   # the joined part: same answers, cuts and wordings, own weeks
            kept = [bool(pattern.search(file["versions"][w[2] - 1] or "")) for w in part["waves"]]
            for i, w in enumerate(part["waves"]):
                if kept[i]:
                    weeks[w[0]] = w[1]
            for w, c, a, n, b in zip(part["w"], part["c"], part["a"], part["n"], part["b"]):
                if kept[w] and n is not None and b:
                    item, _, label = file["answers"][a]
                    group = (part["waves"][w][0], tuple(file["cuts"][c]))
                    people[(*group, name_answer(item, label))] = n
                    asked[group] = b
    return people, asked, weeks, groups


def define_answers(tab: dict, answers: list[str]) -> list[tuple[str, list[str], list[str], list[str]]]:
    """Each answer of the tab as (name, the answers it counts, those it takes off, the answers that show its group was
    asked it): a multiple-answer question's own answers less the non-answers, a scale's sums, or a grid's rows."""
    def match(pattern: str | None, among: list[str]) -> list[str]:   # the answers a sum's or row's words pick
        return [a for a in among if pattern and re.search(pattern, a, re.I)]
    if "sums" in tab:
        return [(s["name"], match(s["plus"], answers), match(s.get("minus"), answers), answers) for s in tab["sums"]]
    if "rows" in tab:
        rows = dict.fromkeys(a.rsplit(": ", 1)[0] for a in answers if ": " in a)
        found = []
        for row in rows:
            own = [a for a in answers if a.startswith(f"{row}: ")]
            scale = [a[len(row) + 2:] for a in own]
            found.append((row, [f"{row}: {s}" for s in match(tab["rows"]["plus"], scale)],
                          [f"{row}: {s}" for s in match(tab["rows"].get("minus"), scale)], own))
        return found
    skip = re.compile(settings()["leave_out"], re.I)
    return [(a, [a], [], [a]) for a in answers if not skip.search(a.strip())]


def build_tab(tab: dict, files: list[dict]) -> dict:
    """One tab as the screen draws it: its words, its answers (nets named), the weeks newest first, the groups, and per
    week and group the people asked and each answer's people (None: not asked of that group that week)."""
    people, asked, weeks, groups = count_people(files, tab["wording"])
    answers = list(dict.fromkeys(answer for *_, answer in people))
    shown = define_answers(tab, answers)
    leave = settings().get("leave_out_groups") or {}
    answered = {cut for _, cut in asked}
    cuts = [cut for cut in groups if cut in answered and not (cut[0] in leave and re.search(leave[cut[0]], cut[1], re.I))]
    order = sorted(weeks, key=lambda survey: weeks[survey], reverse=True)
    week_at, cut_at = {s: i for i, s in enumerate(order)}, {c: i for i, c in enumerate(cuts)}
    groups = []
    for (survey, cut), base in asked.items():
        if cut not in cut_at:
            continue
        def figure(plus, minus, own):   # people on the plus side less the minus side; None: not asked, or no answer to count
            if not plus or not any((survey, cut, a) in people for a in own):
                return None
            return sum(people.get((survey, cut, a), 0) for a in plus) - sum(people.get((survey, cut, a), 0) for a in minus)
        groups.append([week_at[survey], cut_at[cut], base, [figure(*part[1:]) for part in shown]])
    groups.sort(key=lambda g: (g[0], g[1]))
    return {**{k: tab[k] for k in ("name", "answer", "all", "each", "asked")},
            "answers": [name for name, *_ in shown], "nets": [name for name, _, minus, _ in shown if minus],
            "scale": "sums" in tab,   # a scale keeps its order; other answers are ranked on screen
            "weeks": [[s, weeks[s]] for s in order], "cuts": [list(c) for c in cuts], "groups": groups}


def build(read_files) -> dict:
    """Every topic of config/weekly_topics.yml, from `read_files` ((family, code) -> its published question files)."""
    def files(topic: dict, tab: dict) -> list[dict]:
        return [f for code in tab["codes"] for f in read_files(topic.get("family", settings()["family"]), code)]
    return {key: {"title": topic["title"], "lede": topic["lede"], "tabs": [build_tab(tab, files(topic, tab)) for tab in topic["tabs"]]}
            for key, topic in settings()["topics"].items()}


def tab_keys(topic: dict) -> list[str]:
    """A topic's per-tab files (api/v1/weekly/<topic>/<key>.json.gz): `first`, the tab the screen opens on, then each tab
    by its name in lower case with spaces and marks as _ ("Food retailers": food_retailers; frontend/src/api.ts
    useWeeklyTab and app/app/layout.tsx make it the same way; ASCII-only, as JavaScript's \\W and nginx's \\w are). None for a topic whose tabs are drawn together."""
    if topic.get("together"):
        return []
    return ["first", *(re.sub(r"\W+", "_", tab["name"].lower(), flags=re.ASCII) for tab in topic["tabs"])]


def publish(out: Path, write) -> int:
    """Called by etl/publish.py write_views: api/v1/weekly/<topic>.json.gz for every topic, and its per-tab files
    (tab_keys), from the question files of the version being built (no database). Returns the bytes written."""
    @lru_cache(maxsize=None)
    def read_files(family: str, code: str) -> tuple[dict, ...]:   # each file read once, though tabs share it (Q6: three)
        folder = out / "api/v1/questions" / family / settings()["study_type"]
        name = f"{code.lower()}.json.gz"   # every spelling of a code: the server's disk tells q1 from Q1, a Mac's does not
        return tuple(json.loads(gzip.decompress(p.read_bytes())) for p in (folder.iterdir() if folder.is_dir() else [])
                     if p.name.lower() == name)
    size = 0
    for key, topic in build(read_files).items():
        size += write(out / "api/v1/weekly" / key, topic)
        # a screen showing one tab at a time opens on one tab's file: Activities alone, 112 of its topic's 307 KB gzipped (28 Nov)
        names = [tab["name"] for tab in topic["tabs"]]
        for name, tab in zip(tab_keys(settings()["topics"][key]), [topic["tabs"][0], *topic["tabs"]]):
            size += write(out / "api/v1/weekly" / key / name, {"title": topic["title"], "lede": topic["lede"], "tabs": names, "tab": tab})
    return size
