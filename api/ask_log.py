"""Ask CIP's per-person log, and the questions suggested from it.

record(): every answered question, from the Ask page (api/main.py ask, POST /api/v1/ask) and the MCP connector's ask
tool (api/mcp.py ask) alike, written once here to two places:
  cip_access_log   the audit row (shared/core/audit.py record): action "ask", the question as target, the answer's
                   fields below as detail; /api/v1/ask/history reads it back.
  <ask_model.LOGS>/ask-users/<email>.jsonl   the same with who and when, one line a question (~1-1.5 KB), one file a
                   person, append-only and never read whole by the API: a person's own asks for a notebook or grep.
A failure is logged and dropped: logging never fails or slows an answer.

suggest(): "Suggested for you" on the Ask page (api/main.py ask_history): from a person's own recent asks, no AI, no cost.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from api import ask_model
from shared.core import access, audit

log = logging.getLogger("cip.ask")
SUMMARY_CHARS = 500   # of the answer's text: enough to see what was said, the line stays ~1-1.5 KB
SUGGESTED = 5
# one writer thread: lines from questions answered at once never interleave, and no answer waits on the disk (/home on
# Azure is a network share). ponytail: per process; two workers append whole lines (one write each, under 4 KB)
WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cip-ask-log")


def file_for(email: str):
    """The person's own file: anything but letters, digits and @._- becomes _, no leading dot, so "../x@y.com" stays
    inside ask-users/."""
    name = re.sub(r"[^a-z0-9@._+-]", "_", email.lower()).lstrip(".")[:120] or "unknown"
    return ask_model.LOGS / "ask-users" / f"{name}.jsonl"


def append(path, line: str) -> None:
    """Add one line to a person's file (the writer thread, record); a disk error is logged, never raised."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as exc:
        log.warning("Ask log line not written: %s", exc)


def record(request, who: dict, question: str, answer: dict, started: float, via: str = "page", market: str | None = None,
           picked_key: str | None = None, correction: bool = False) -> None:
    """Log one answered question. request: the page's (its address and browser go in the audit row), None from MCP.
    correction: the person clicked "Also close" or "Pick a different survey question" (the page sends it)."""
    try:
        detail = {"via": via, "asked_as": (answer.get("asked_as") or "")[:300] or None, "market": market,
                  "mode": answer.get("mode"), "understood": answer.get("understood"), "headline": (answer.get("headline") or "")[:300],
                  "answer_summary": str(answer.get("answer") or "")[:SUMMARY_CHARS],
                  "sources": [{k: s.get(k) for k in ("key", "qcode", "family", "link")} for s in answer.get("sources", [])[:5]],
                  "alt_offered": any(s.get("alt") for s in answer.get("suggestions", [])), "picked_key": (picked_key or "")[:200] or None,
                  "was_correction": correction, "latency_ms": round((time.monotonic() - started) * 1000)}
        audit.record(request, "ask", who=who, target=question[:300], detail=detail)
        email = who.get("email", "unknown")
        line = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "user_name": access.display_name(email),
                "email": email, "role": who.get("role"), "question": question[:500], **detail}
        WRITER.submit(append, file_for(email), json.dumps(line, default=str))
    except Exception:   # noqa: BLE001 — a log line never costs an answer
        log.warning("Ask log not written", exc_info=True)


def suggest(details: list[dict], index, visible: set[int]) -> list[dict]:
    """Up to SUGGESTED {question, key} from a person's own asks (their detail, newest first): the newest wave of the two
    survey questions they asked most, then questions near those they have never asked. Only questions in the surveys they
    may see (index.allowed); nothing when they have asked nothing yet."""
    seen = index.allowed(visible)
    asked = Counter(s["key"] for d in details for s in (d.get("sources") or [])[:1]
                    if isinstance(s, dict) and s.get("key") in index.docs and (seen is None or s["key"] in seen))
    top = [key for key, _ in asked.most_common(2)]
    name = lambda key: (index.docs[key].get("name") or index.docs[key]["text"][:90]).strip().rstrip("?.")   # noqa: E731
    found = [{"question": f"{name(key)} in the latest wave", "key": key} for key in top]
    shown = {name(key).lower() for key in top}   # one chip a name: twin studies share one (four "Retailers bought nonfood…", 30 Nov)
    for key in top:
        for hit in index.find(name(key), None, 6, visible):
            if len(found) < SUGGESTED and hit["key"] not in asked and name(hit["key"]).lower() not in shown:
                shown.add(name(hit["key"]).lower())
                found.append({"question": name(hit["key"]), "key": hit["key"]})
    return found
