"""Ask CIP v10's training data. The plan is in status/README.md, Ask CIP row (28-29 Nov 2026): an open model in Colab
writes ~29 analysts' questions per survey question (scripts/colab/write_questions_v10.ipynb), Ask's own search checks
each one's label here, and Ask's search and reader are retrained on them in Colab (scripts/colab/train_ask_v10.ipynb).

    .venv/bin/python scripts/ask_v10.py export-writer ~/Downloads/cip-colab    # writer-v10.json: the writer's input
    .venv/bin/python scripts/ask_v10.py build-training ~/Downloads/cip-colab   # questions-v10.json → train-v10.json

Run by hand from the repo root; reads the published copy (built from staging's database), never the database itself.
build-training runs every question through Ask as served (no AI: scripts/ask_v6.py without_api), WORKERS at a time.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from api.ask_index import Index  # noqa: E402

PUBLISHED = Path("/Volumes/cip-cs/published/current/api/v1")   # staging's data, published read-only (status/README.md)
ANSWERS_SHOWN = 8   # answers the writer sees per question: enough to name some, short enough to keep prompts small
NEAR_TEST = 0.92    # closeness (bge-small cosine) to a test question from which a written question is left out
HELD_SHARE = 1      # of 10 survey questions never trained on: the notebook's check on questions it has not seen
WORKERS = 6         # Ask processes at once (~1 GB each; a 10-core, 16 GB Mac)

STYLES = "plain|short|named|casual|period|group"
# The writer's lines come in many layouts ("1. [plain] q", "1. [Plain] q", "- PLAIN: q", "[short] 3. q", a "Plain:"
# heading over numbered lines, a "(plain)" at the end); the first run lost 3,188 of 3,193 to one fixed layout (29 Nov 2026)
HEADING = re.compile(rf"^\W*({STYLES})\s*(?:questions?)?\s*(?:\(\d+\))?\W*$", re.I)
TAGGED = re.compile(rf"^[\W\d]*?(?:\[\s*({STYLES})\s*\]|\(\s*({STYLES})\s*\)|({STYLES})\s*(?:questions?)?\s*(?:\(\d+\))?\s*:)"
                    r"\s*(?:\d+\s*[.)]\s*)?(.*)$", re.I)
LISTED = re.compile(r"^\s*(?:\d+\s*[.)]|[-•])\s*(.+)$")
TRAILING = re.compile(rf"\s*[\[(]({STYLES})[\])]\s*$", re.I)


def export_writer(folder: Path, published: Path) -> None:
    """writer-v10.json: per survey question (one per wording group, as Ask searches them) its wording, short name, aliases,
    some answers, survey family, market, when it was asked and which groups it can be cut by."""
    waves = json.loads(gzip.decompress((published / "waves.json.gz").read_bytes()))
    country = {w["survey_id"]: w.get("country") or "US" for w in waves}
    index = Index(published / "questions", waves)
    docs = [{"key": k, "text": d["text"], "name": d.get("name") or d.get("title") or "", "aliases": d.get("aliases", [])[:4],
             "answers": [a for a in d.get("labels", []) if a][:ANSWERS_SHOWN], "family": d["family"],
             "market": country.get(d["surveys"][-1], "US"), "first": d["first"], "last": d["last"], "waves": d["waves"],
             "area": d.get("area", ""), "cuts": sorted(set(d.get("cuts", ())) - {"total"})}
            for k, d in index.docs.items() if d.get("surveys")]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "writer-v10.json").write_text(json.dumps({"docs": docs}))
    print(f"{len(docs)} survey questions · {sum(d['market'] == 'CN' for d in docs)} China · written to {folder / 'writer-v10.json'}")


def read_questions(text: str) -> list[tuple[str | None, str]]:
    """(style, question) for each question line the writer wrote, whatever its layout; style None for an untagged line
    with no style heading above it."""
    found, heading = [], None
    for line in text.replace("*", "").replace("`", "").splitlines():
        if m := HEADING.match(line):
            heading = m[1].lower()
            continue
        if m := TAGGED.match(line):
            style, question = (m[1] or m[2] or m[3]).lower(), m[4]
        elif m := LISTED.match(line):
            style, question = heading, m[1]
        else:
            continue
        if end := TRAILING.search(question):
            style, question = end[1].lower(), question[:end.start()]
        question = question.strip(" \"'")
        if 3 <= len(question) <= 200:
            found.append((style, question))
    return list(dict.fromkeys(found))


def start_worker(scratch: str, published: str) -> None:
    """One Ask per process, as served without any AI, recording what its reader reads (scripts/ask_v6.py)."""
    import ask_v6
    global item
    ask_v6.without_api(None, Path(scratch), reader=True)
    index, visible, _ = ask_v6.load_index(Path(published))
    item = ask_v6.reader_recorder(index, visible)


def check_label(row: tuple[str, str | None, str | None]) -> dict:
    """What the reader reads for one written question, with its label: the candidate written for ("exact"), else one
    with the same wording from another survey ("twin": Ask then picks the survey); "miss" when the search did not find
    it (search training only), "rules" when Ask answered without its reader. None (no survey) labels as "none"."""
    question, key, text = row
    found = item(question)
    if found is None:
        return {"q": question, "key": key, "check": "rules"}
    label = (None if key is None else found["keys"].index(key) if key in found["keys"]
             else found["texts"].index(text) if text in found["texts"] else -1)
    check = "none" if key is None else "exact" if key in found["keys"] else "twin" if label != -1 else "miss"
    return {**found, "key": key, "label": label, "check": check}


def build_training(folder: Path, published: Path, workers: int) -> None:
    """train-v10.json from questions-v10.json (see the top of this file): every written question read, de-duplicated,
    kept away from the test sets, checked through Ask, split by survey question."""
    import ask_v6
    from api import ask_model, assistant
    written = json.loads((folder / "questions-v10.json").read_text())
    docs = {d["key"]: d for d in json.loads((folder / "writer-v10.json").read_text())["docs"]}
    owners = collections.defaultdict(set)
    styles = {}
    for key, text in written["raw"].items():
        for style, q in read_questions(text):
            owners[q.lower()].add(key)
            styles.setdefault((q.lower(), key), (q, style))
    pairs = [(q, key, style) for (low, key), (q, style) in styles.items() if len(owners[low]) == 1]   # one survey question only
    none = list(dict.fromkeys(q for text in written["none_raw"] for _, q in read_questions(text) if q.lower() not in owners))
    tests = ask_v6.kept_out_questions()
    asked = [q for q, _, _ in pairs] + none
    vectors, test_vectors = ask_model.embed(asked), ask_model.embed(sorted(tests))
    closest = (vectors @ test_vectors.T).max(axis=1)
    kept = {q for q, near in zip(asked, closest) if near < NEAR_TEST and q.lower() not in tests}
    pairs = [p for p in pairs if p[0] in kept]
    none = [q for q in none if q in kept]
    rows = [(q, key, docs[key]["text"]) for q, key, _ in pairs] + [(q, None, None) for q in none]
    scratch = folder / "v10-scratch"
    scratch.mkdir(exist_ok=True)
    with ProcessPoolExecutor(workers, initializer=start_worker, initargs=(str(scratch), str(published))) as pool:
        checked = list(pool.map(check_label, rows, chunksize=64))
    style_of = {(q, key): style for q, key, style in pairs}
    for c in checked:
        c["style"] = style_of.get((c["q"], c["key"]))
        c["split"] = "held" if zlib.crc32((c["key"] or c["q"]).encode()) % 10 < HELD_SHARE else "train"
    index = Index(published / "questions", json.loads(gzip.decompress((published / "waves.json.gz").read_bytes())))
    search = [(c["q"], index.embed_text[c["key"]]) for c in checked if c["key"] and c["split"] == "train" and c["key"] in index.embed_text]
    (folder / "train-v10.json").write_text(json.dumps({
        "items": [c for c in checked if c["check"] in ("exact", "twin", "none")], "search": search,
        "reader_sure": assistant.READER_SURE, "reads": "api/ask_model.py describe_candidate; read_pick's question is ask_reader.by_cut"}))
    counts = collections.Counter(c["check"] for c in checked)
    print(f"{len(styles)} written · {len(pairs)} on one survey question, away from the tests · {len(none)} no-survey · "
          f"through Ask: {dict(counts)} · {len(search)} search pairs · {sum(c['split'] == 'held' for c in checked)} held back "
          f"({len({c['key'] for c in checked if c['split'] == 'held'})} survey questions never trained on) · {len(docs)} survey questions in all")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("export-writer", "build-training"):
        command = sub.add_parser(name)
        command.add_argument("folder", type=Path)
        command.add_argument("--published", type=Path, default=PUBLISHED)
        command.add_argument("--workers", type=int, default=WORKERS)
    args = parser.parse_args()
    if args.command == "export-writer":
        export_writer(args.folder.expanduser(), args.published)
    else:
        build_training(args.folder.expanduser(), args.published, args.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
