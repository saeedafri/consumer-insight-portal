"""Ask CIP v10's training data: every survey question Ask can answer, for the Colab writer that drafts analysts'
questions about it (scripts/colab/write_questions_v10.ipynb). The plan is in status/README.md, Ask CIP row, 28 Nov 2026:
an open model writes ~30 questions per survey question in many styles, our search checks each label, then a 0.5B model
and the reader are trained on them.

    .venv/bin/python scripts/ask_v10.py export-writer ~/Downloads/cip-colab   # writer-v10.json into that folder

Run by hand from the repo root; reads the published copy (built from staging's database), never the database itself.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from api.ask_index import Index  # noqa: E402

PUBLISHED = Path("/Volumes/cip-cs/published/current/api/v1")   # staging's data, published read-only (status/README.md)
ANSWERS_SHOWN = 8   # answers the writer sees per question: enough to name some, short enough to keep prompts small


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("export-writer")
    w.add_argument("folder", type=Path)
    w.add_argument("--published", type=Path, default=PUBLISHED)
    args = parser.parse_args()
    if args.command == "export-writer":
        export_writer(args.folder.expanduser(), args.published)
    return 0


if __name__ == "__main__":
    sys.exit(main())
