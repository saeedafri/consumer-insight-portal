"""Ask CIP's rescue: one AI reading for a question the rules refused, so a paid AI key helps exactly where the rules give up.

Who calls it: api/assistant.py ask, on the page's own ask (quick=False; the MCP connector's too), right after answer()
returns. answer() refuses on several paths before the AI is ever consulted: nothing close in meaning, a subject word no
survey question uses ("None of our surveys asks this…"), too few words matched ("No survey question matches this well
enough…"). With a key those answers were the same as without one (the user,
30 Nov 2026: "Even if I spend on the API I get the same result as without").

rescue() shows the AI the question and the closest survey questions; the AI picks one that asks the same thing in other
words and restates the question in its words ("where ppl buy makeup" → "Where do people buy beauty products?"), or
says none does. answer() is then asked the restated question once, and its answer replaces the refusal only when it has
figures. The AI never writes a figure, a truly unasked question stays refused (the AI is told so, and answer()'s own
checks run on the second ask), one rescue a question with no loop, and every reply is kept in api/ask_model.py's
readings, so a repeat costs nothing. When the AI cannot run (the monthly cap, a refused key, the person's daily
allowance spent, a failed call), rescue() says so and ask() does not keep the refusal, so it is not shown to everyone
until the next publish once the AI works again.
"""
from __future__ import annotations

import hashlib
import json
import re

from api import ask_model
from api.ask_index import stems

# the refusals the AI may rescue: no survey question found. Not the deliberate ones (a follow-up alone, the same people
# in two weeks, a cause, three groups at once) nor "did not ask this in the period you named": that one found its survey
# question, and the AI picked it again for a wasted call (review of 30 Nov 2026)
RESCUABLE = re.compile(r"^None of our surveys asks this|^No survey question matches")
# what the AI reads, sized for cost: ~700 tokens in and ~30 out, ~$0.00013 a call on gpt-4o-mini (6 candidates with 10
# whole answers each read ~850 tokens and wrote the long wording back, ~$0.00022; 30 Nov 2026)
CANDIDATES = 5   # survey questions: answer()'s closest (up to 4), then the nearest by meaning
ANSWERS = 6      # answers per candidate, those the question names first, each cut at 40 letters
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["question", "pick", "reason"],
          "properties": {"question": {"type": "string"}, "pick": {"type": ["integer", "null"]}, "reason": {"type": "string"}}}
SYSTEM = ("An analyst asked a question about Coresight's consumer surveys and no survey question was matched. Numbered below "
          "are the closest survey questions: (waves, months) name: wording | answers. If one asks what the analyst asks, in "
          "other words, with a typo, or as one of its answers, return pick: its number, and question: the analyst's question "
          "restated as a short standalone question on that survey question's subject, in its words, keeping any period or "
          "group the analyst named. If none asks it (only a related or broader topic, or another thing), return pick null and "
          "question \"\". reason: five words at most. Never write figures.")


def refused(found: dict) -> bool:
    """A refusal answer() gave for want of a survey question (RESCUABLE): never a choice, a portal answer or figures."""
    return found.get("mode") == "none" and found.get("understood") != "portal" and bool(RESCUABLE.search(str(found.get("answer", ""))))


def rescue(question: str, found: dict, index, visible: set[int], retry) -> dict | None:
    """found, or the answer to the question as the AI reads it when found is a refusal (refused) and the AI says a survey
    question asks it; None when found is a refusal the AI was needed for and could not read (api/assistant.py ask shows
    found then, but does not keep it). retry(text): answer() once more for the AI's wording (ask builds it)."""
    if not refused(found):
        return found
    plan = found.get("plan") or {}
    country = plan.get("country", "US")
    shown = {s for s in visible if index.country.get(s, "US") == country}   # answer() reads one country's waves
    subject = plan.get("about") if len(plan.get("about") or "") >= 3 else question
    keys = [s["key"] for s in found.get("suggestions", []) if s.get("key") in index.docs]
    keys += [c["key"] for c in index.retrieve(subject, plan, CANDIDATES, shown)]
    keys = list(dict.fromkeys(keys))[:CANDIDATES]
    if not keys:
        return found
    topic = set(stems(question))
    lines = [f"{n}. " + ask_model.describe_for_ai({**index.docs[k], "family": "", "answers": [label[:40] for label in sorted(
                 index.docs[k].get("labels", []), key=lambda label: -len(topic & set(stems(label))))[:ANSWERS]]})
             for n, k in enumerate(keys, 1)]
    prompt = question + "\n" + "\n".join(lines)
    # kept by model and prompt like ask_model.write_plan, waves and months aside so a weekly publish keeps it
    memo = hashlib.sha256(json.dumps([ask_model.model(), SYSTEM, SCHEMA, ask_model.strip_waves(prompt)], separators=(",", ":")).encode()).hexdigest()
    reading = ask_model.readings().get(memo)
    if reading is None:
        replied = ask_model.ready() and ask_model.reply_json(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], "rescue", SCHEMA, 400)
        if not replied:   # with no key the AI is off and the refusal final: kept, or AI-off servers work every repeat out again
            return None if ask_model.key_name() else found
        reading = replied[0]
        ask_model.keep_reading(memo, reading)
    pick = reading.get("pick")
    restated = " ".join((reading.get("question") or "").split())[:300]
    if not (isinstance(pick, int) and 1 <= pick <= len(keys)) or not restated:
        return found
    # the AI's wording, not its pick's key: answer()'s own checks run again (a subject word no survey question uses,
    # nothing close in meaning). Answered from the picked key, 5 of 34 questions no survey asks got a nearby question's
    # figures (home prices, the election, gold as an investment; 30 Nov 2026)
    again = retry(restated)
    if again.get("mode") != "figures":
        return found
    return {**again, "asked_as": restated, "notes": [f"Read by the AI as: “{restated}”."] + list(again.get("notes") or [])}
