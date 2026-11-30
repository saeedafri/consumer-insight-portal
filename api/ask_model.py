"""Ask CIP's model steps: find survey questions by meaning (a small model on our own CPU), and read what a
question asks for (OpenAI).

Who calls it: api/ask_index.py (vectors of every survey question and its analysts' asks, once per publish) and
api/assistant.py (one vector per new question; a plan when the page asks for the model's check). The model never sees or writes a figure: it picks one of the candidate survey questions api/ask_index.py
retrieved, the answers to focus on, the kind of answer, the grain and the cut. Dates the analyst names ("October
2026", "last 8 weeks") are read by rules (api/ask_reader.py); the arithmetic is api/ask_figures.py's.

  embed()   vectors for texts: BAAI's bge-small-en-v1.5 (int8 ONNX, 384 numbers, deploy/ask-model-download.py) run
            here, ~3 ms a question and no cost; it found the right survey question in the top 10 for 144 of 148
            golden questions, OpenAI's text-embedding-3-small for 135 at ~0.7 s a call (12 Nov 2026). Every survey
            question's vector is kept in VECTORS (logs/ask-vectors-<model>.npz) by the hash of its text, so a publish only
            embeds the questions that are new. Another model is a folder (CIP_ASK_EMBED_DIR) with its calibration.json:
            how it is read (pooling, prefixes) and its thresholds on its own scale (calibration; the v8 notebook exports one).
  read_pick() Ask's own reader (models/ask-reader, MiniLM L6 8-bit, 23 MB) picks one of the candidates, or "none of
            these", from a short line per candidate (describe_candidate): ~70 ms on one thread, no cost. It learnt the picks of Qwen3-32B
            (scripts/colab/train_search_model_v6.ipynb); with no AI it took the golden set from 139 to 152 of 161.
  plan()    gpt-4o-mini, or the model in CIP_ASK_MODEL (gpt-5-nano: $0.05 in, $0.40 out a million tokens), with a strict
            JSON schema over each candidate's full wording and up to AI_ANSWERS answers; about $0.0002-0.0005. Optional.
  rewrite_follow_up() a chat follow-up the rules cannot read, written out with the question before it; ~$0.00004.

Cost guard: the search and the reader cost nothing (local). api/assistant.py asks the AI only when the reader is unsure
(its calibration.json "sure"), and the Ask page only after showing the quick answer (the check); every reading is kept in
logs/ask-readings.json, so a question is never paid for twice; every call's price is added to logs/ask-spend.json for
the month, and past CIP_ASK_BUDGET_USD (default $3, temporarily; was $0.50) the
model is not called until the next month and the rules answer alone. Key: OPENAPI_KEY (or OPENAI_API_KEY), else NVIDIA's (NVIDIA_API_KEY, NVIDIA_URL); without either,
or on any error or a reply over CALL_SECONDS, the caller falls back to the rules; when OpenAI refuses the key (no credit,
too many calls, a wrong key) none is sent for PAUSE_SECONDS and the admin health report says why. Repeated questions
never reach here (api/assistant.py ANSWERS).
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

log = logging.getLogger("cip.ask")
# Under pytest, never the repository's logs/ and never a real AI call: a run started without tests/conftest.py wrote test
# data into the real logs/ask-learned.json and made two live OpenAI calls (30 Nov 2026). Every Ask file derives from LOGS
# (api/ask_index.py LEARNED, SEMANTIC_ADDED; api/assistant.py ask-verified.json; api/ask_log.py ask-users/), so they follow.
TESTING = "pytest" in sys.modules
LOGS = Path(tempfile.mkdtemp(prefix="cip-ask-logs-")) if TESTING else Path(__file__).resolve().parents[1] / "logs"
REAL_URLOPEN = urllib.request.urlopen   # call() refuses it under pytest; a test allows a call by faking urlopen
SPEND = LOGS / "ask-spend.json"
READINGS = LOGS / "ask-readings.json"   # every reading the model gave, by question and candidates: never paid for twice
EMBED_DIR = Path(os.environ.get("CIP_ASK_EMBED_DIR", Path(__file__).resolve().parents[1] / "models" / "bge-small-en-v1.5"))
# one cache per search model: vectors are kept by text, and a retrained model gives the same text another vector
# (a shared file would have mixed two models' vectors after a model change, 12 Nov 2026)
VECTORS = LOGS / f"ask-vectors-{EMBED_DIR.name}.npz"
EMBED_BATCH = 64   # texts run through the model at once, shortest first so little is padding
EMBED_TOKENS = 2048   # and at most ~this many tokens a batch: the model's working memory grows with batch × length², and
                      # ONNX Runtime keeps its peak; 64 long texts at once left ~400 MB behind (12 Nov 2026)
BULK = 200   # more new texts than this are encoded in a child process (embed_elsewhere): its memory goes when it exits
             # (a model change re-encodes ~18,000 texts: in the web process that took it from 500 MB to 1.1 GB, 12 Nov 2026)
NVIDIA_URL, NVIDIA_MODEL = "https://integrate.api.nvidia.com/v1", "nvidia/nemotron-3.5-lightning-30b-a3b"   # 0.6 s, thinking off (21 Nov 2026)
# Google's free tier, in OpenAI's request format: Flash-Lite read the Ask prompt right in 1-2 s; 3.8 Flash was "high
# demand" (503) on the day (23 Nov 2026). The free tier may use what is sent (the question, candidate wording and answer
# labels, never respondent data or figures) to improve Google's products
GEMINI_URL, GEMINI_MODEL = "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite"
# $ per million tokens: in, out, in already cached by OpenAI (a prompt that starts the same as a recent one; 90% off on
# gpt-5, 75% on gpt-4.1, 50% on gpt-4o). OpenAI's price list, checked 29 Nov 2026
PRICES = {"gpt-4o-mini": (0.15, 0.60, 0.075), "gpt-5-nano": (0.05, 0.40, 0.005), "gpt-5-mini": (0.25, 2.00, 0.025),
          "gpt-4.1-nano": (0.10, 0.40, 0.025), "gpt-4.1-mini": (0.40, 1.60, 0.10), NVIDIA_MODEL: (0.0, 0.0, 0.0), GEMINI_MODEL: (0.0, 0.0, 0.0),
          # api/ask_agent.py's bakeoff (route): Google's paid-tier price, cached tokens costed as uncached so the cap stays a cap
          "gemini-2.5-flash-lite": (0.10, 0.40, 0.10)}
CALL_SECONDS = 10   # the whole wait for a reading; gpt-5's reasoning adds a second or two over gpt-4o-mini's ~1 s
AI_ANSWERS = 25     # answers the AI reads per candidate, those the question names first: 98 questions have more, one 140
AI_CHARACTERS = 12000   # ~3,000 tokens of candidates a call at most; past it the lowest candidates are left out
# after OpenAI refuses the key (401 a wrong key, 429 no credit or too many calls) no call goes for 15 minutes: staging's
# account ran out of credit and every unsure question still waited on a call bound to fail (15 Nov 2026)
PAUSE_SECONDS = 900   # ponytail: a short rate limit (429) waits as long; read Retry-After if bursts ever matter
REFUSALS = {401: "a wrong or revoked key", 429: "no credit, or too many calls"}   # as the admin health report says them
REFUSED = {"until": 0.0, "code": None}   # ponytail: this process's own; each worker tries once a pause, a shared file if that matters
LOCK = threading.Lock()
# the question this thread answers, set by api/main.py ask_answer: allow() spends one of the person's daily AI calls
# (config/access.yml daily_limits.ask_ai; False once used up), wait() frees Ask's compute slot while OpenAI answers and
# returns what takes it back. Unset in scripts and the ETL: no allowance, no slot
TURN = threading.local()
CUTS = ["none", "gender", "generation", "age_band", "income_band", "census_region", "urbanicity"]
# the reply in short names (output tokens cost 4x input): q candidate number or null, a answer labels named, k kind,
# g grain, c cut, p period
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["q", "r", "a", "k", "g", "c", "p"],
          "properties": {"q": {"type": ["integer", "null"]}, "r": {"type": ["integer", "null"]},
                         "a": {"type": "array", "items": {"type": "string"}},
                         "k": {"type": "string", "enum": ["share", "count", "top", "trend", "compare"]},
                         "g": {"type": "string", "enum": ["auto", "wave", "biweek", "4week", "month", "quarter", "year"]},
                         "c": {"type": "string", "enum": CUTS},
                         "p": {"type": "string", "enum": ["named", "latest", "all", "previous", "first_vs_latest"]}}}
# every word here is paid for on every new question (~200 tokens); each rule is one the measured misses needed
SYSTEM = ("You map an analyst's question about Coresight's US consumer surveys to ONE numbered candidate survey question "
          "(q; null if none answers it, or if the question names a specific thing, such as an activity, product or reason, that "
          "no candidate's wording or answers include; a topic alone, such as 'tariffs', means its main question); r: a second "
          "candidate only if it is just as likely, else null. Prefer the weekly tracker and questions asked in many waves (w) and recently, "
          "unless a study, holiday or time is named; when candidates ask the same thing, the one with most waves. For how "
          "many or what share of people use, own, have or do X, pick the question asking whether people do X, not a "
          "follow-up asked only of those who do (how much, why, how often). A retailer or brand named (Amazon, Walmart) "
          "means its share among a retailer question's answers; an event question (Prime Day, Big Deal Days) only when "
          "the event is named. a: answer labels the user names, copied exactly, [] if none. k: count=how many people, "
          "top=which/most/best/rank, trend=over time, compare=versus, else share. c: a demographic named (Gen Z → "
          "generation, women → gender, by region → census_region), else none. p: named=dates or a span given, latest, "
          "previous=last week, first_vs_latest, else all. Never write numbers.")


KEY_NAMES = ("OPENAPI_KEY", "OPENAI_API_KEY", "OPEN_API_KEY", "OPENAI_KEY")   # the setting under any of its usual names
# with no OpenAI key, NVIDIA's API (OpenAI's request format) under the key the user keeps in .env, never in code
NVIDIA_NAMES = ("NVIDIA_API_KEY", "NVIDIA-API", "NVIDIA_API", "NVIDIA_KEY")
GEMINI_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY")   # Google AI Studio's key, chosen by CIP_ASK_PROVIDER=gemini
# TEMPORARY, staging test only (the user, 29 Nov 2026: IT cannot set the Azure app settings now). An OpenAI key pasted between
# the quotes wins over every environment variable, staging's old OPENAPI_KEY included. Remove it, and revoke the key at
# platform.openai.com, once IT sets OPENAPI_KEY: a key in code stays in the repository's history after it is deleted.
TEMPORARY_KEY = ""


def key_name() -> str | None:
    """The environment variable the key is read from (never its value), or None: shown on the admin health report."""
    # any case: an Azure app setting typed "open_api_key" is the same key (11 Nov 2026: staging's was not found)
    # NVIDIA's only when chosen (CIP_ASK_PROVIDER=nvidia): its best model on the user's key took the golden set from 158 to
    # 145 of 161 and the fresh set from 48 to 46 against no AI at all (21 Nov 2026), so it is never on by itself
    # Gemini's, when chosen, goes before OpenAI's: choosing it is choosing it over a paid key
    if TEMPORARY_KEY.strip():
        return "TEMPORARY_KEY (api/ask_model.py)"
    provider = os.environ.get("CIP_ASK_PROVIDER", "").lower()
    names = (GEMINI_NAMES if provider == "gemini" else ()) + KEY_NAMES + (NVIDIA_NAMES if provider == "nvidia" else ())
    return next((n for wanted in names for n in os.environ if n.upper() == wanted and os.environ[n].strip()), None)


def nvidia() -> bool:
    """Whether the AI is NVIDIA's: its key is set and OpenAI's is not (key_name prefers OpenAI's)."""
    return (key_name() or "").upper() in NVIDIA_NAMES


def gemini() -> bool:
    """Whether the AI is Google's Gemini (CIP_ASK_PROVIDER=gemini and its key set)."""
    return (key_name() or "").upper() in GEMINI_NAMES


def key() -> str:
    name = key_name()
    return TEMPORARY_KEY.strip() if name and name.startswith("TEMPORARY_KEY") else os.environ[name].strip() if name else ""


def status() -> dict:
    """For /api/v1/admin/health and the start-up log: is the model on, and why not."""
    now = spent()
    if ready():
        why = None
    elif not key_name():
        why = "no key: set OPENAPI_KEY"
    elif time.time() < REFUSED["until"]:
        why = (f"OpenAI refused the key (HTTP {REFUSED['code']}: {REFUSALS[REFUSED['code']]}); next try at "
               f"{time.strftime('%H:%M %Z', time.localtime(REFUSED['until']))}")
    else:
        why = "monthly cap reached"
    return {"on": why is None, "key_from": key_name(), "model": model(), "budget_usd": budget(), "spent_usd": round(now["usd"], 5),
            "calls": now["calls"], "why_off": why, "calls_since_start": dict(CALLS)}


def model() -> str:
    return os.environ.get("CIP_ASK_MODEL") or (NVIDIA_MODEL if nvidia() else GEMINI_MODEL if gemini() else "gpt-4o-mini")


def budget() -> float:
    # TEMPORARY default $3 (was $0.50) for the staging test, as the app setting cannot be set now (29 Nov 2026)
    return float(os.environ.get("CIP_ASK_BUDGET_USD", "3"))


def spent() -> dict:
    """{"month": "2026-11", "usd": 0.0123, "calls": 41}: this month's model spend (logs/ask-spend.json)."""
    month = time.strftime("%Y-%m")
    try:
        found = json.loads(SPEND.read_text())
        return found if found.get("month") == month else {"month": month, "usd": 0.0, "calls": 0}
    except (OSError, ValueError):
        return {"month": month, "usd": 0.0, "calls": 0}


def charge(name: str, tokens_in: int, tokens_out: int, cached: int = 0) -> float:
    """Add one call's price to the month's spend (cached: the tokens in that OpenAI had cached); the price, in dollars."""
    # an unknown model is costed high, so the cap stays a cap; NVIDIA's catalog ("vendor/model") is free on its key
    price_in, price_out, price_cached = PRICES.get(name, (0.0, 0.0, 0.0) if "/" in name else (1.0, 4.0, 1.0))
    usd = ((tokens_in - cached) * price_in + cached * price_cached + tokens_out * price_out) / 1e6
    with LOCK:
        now = spent()
        now.update(usd=round(now["usd"] + usd, 8), calls=now["calls"] + 1)
        try:
            LOGS.mkdir(exist_ok=True)
            SPEND.write_text(json.dumps(now))
        except OSError:
            log.warning("Ask model spend not saved")
    return usd


def route(name: str | None = None) -> tuple[str, str]:
    """The endpoint and key a request for model `name` goes to: today's provider's (key_name), or, for a gemini-* model that
    api/ask_agent.py's bakeoff names while today's provider is another, Google's OpenAI-format endpoint with GEMINI_API_KEY."""
    if name and name.startswith("gemini-") and not gemini():
        return GEMINI_URL, os.environ.get("GEMINI_API_KEY", "").strip()
    if name and "/" in name and not nvidia():   # an NVIDIA catalog model ("z-ai/glm-5.2") named for the bakeoff: its own key
        return NVIDIA_URL, next((os.environ[n].strip() for wanted in NVIDIA_NAMES for n in os.environ
                                 if n.upper() == wanted and os.environ[n].strip()), "")
    return NVIDIA_URL if nvidia() else GEMINI_URL if gemini() else "https://api.openai.com/v1", key()


def ready(name: str | None = None) -> bool:
    """A key for model `name` (route; None: today's model), this month's spend under the cap, and no refusal in the last
    PAUSE_SECONDS."""
    # the money cap is OpenAI's: NVIDIA's and today's free-tier Gemini calls cost nothing, and a month's OpenAI spend must
    # not switch them off; a gemini-* model named for the bakeoff is priced (PRICES), so the cap holds it too
    url, secret = route(name)
    return bool(secret) and (url == NVIDIA_URL or gemini() or spent()["usd"] < budget()) and time.time() >= REFUSED["until"]


def reply_settings(name: str, tokens: int) -> dict:
    """A request's reply settings for model `name`: gpt-5 models refuse temperature and max_tokens, and count their
    reasoning in the reply's tokens, so they get a budget large enough for their reasoning and the reply. Their reasoning
    effort is CIP_ASK_REASONING (minimal by default: low or medium think more, cost more and take longer)."""
    effort = os.environ.get("CIP_ASK_REASONING", "").strip() or "minimal"
    return ({"max_completion_tokens": (2000 if effort == "minimal" else 6000) + tokens, "reasoning_effort": effort}
            if name.startswith("gpt-5") else {"temperature": 0, "max_tokens": tokens})


def call(path: str, body: dict, seconds: float = CALL_SECONDS) -> dict:
    """One OpenAI request (plan here, etl/ask_semantic.py send); a refusal of the key pauses every caller (ready)."""
    if TESTING and urllib.request.urlopen is REAL_URLOPEN:   # a test's request must never reach a real, paid AI (see LOGS)
        raise RuntimeError("Ask model: no real AI call under pytest; fake urllib.request.urlopen or ask_model.call")
    url, secret = route(body.get("model"))
    if url == NVIDIA_URL and path == "chat/completions":   # its models think first: off, or a 160-token reply is cut before the answer
        body = {**body, "chat_template_kwargs": {"enable_thinking": False}}
    if gemini() and path == "chat/completions":   # Flash's thinking spent the 160 tokens and replied "Her" (23 Nov 2026);
        body = {**body, "reasoning_effort": "low"}  # "minimal" is refused by 3.8 Flash
    # a gemini-* model named for the bakeoff (route) gets the body as sent: 2.5 Flash-Lite thinks only when asked
    request = urllib.request.Request(f"{url}/{path}", data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"})
    # no CPU is used while OpenAI answers (1-14 s): holding the slot then left a third person "busy" (Gemini's review, 30 Nov 2026)
    wait = getattr(TURN, "wait", None)
    resume = wait() if wait else None
    try:
        with urllib.request.urlopen(request, timeout=seconds) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as exc:
        if exc.code in REFUSALS:
            REFUSED.update(until=time.time() + PAUSE_SECONDS, code=exc.code)
        raise
    finally:
        if resume:
            resume()


def read_calibration(folder: Path) -> dict:
    """A model's own thresholds (calibration.json beside it), {} when it has none. Each model scores on its own scale,
    so its thresholds are measured on the golden set when it is made (12 Nov 2026)."""
    try:
        return json.loads((folder / "calibration.json").read_text())
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=1)
def calibration() -> dict:
    """The search model's own settings and thresholds (calibration.json beside it): how it reads (pooling: cls, mean or
    last; query_prefix, doc_prefix; dims kept; length; pad_token) and its scale (near_floor, gate, verified_near,
    ask_weight, standing, area_boost). bge-small has none: every default is its own, so swapping in another model is a
    folder with its calibration (scripts/colab/train_search_model_v8.ipynb writes one)."""
    return read_calibration(EMBED_DIR)


def padded(words, settings: dict, length: int):
    """A model's tokenizer, cut at its length and padded with its own pad token ([PAD], id 0, for BERT; not ModernBERT's)."""
    pad = settings.get("pad_token", "[PAD]")
    words.enable_truncation(int(settings.get("length", length)))
    words.enable_padding(pad_id=words.token_to_id(pad) or 0, pad_token=pad)
    return words


@functools.lru_cache(maxsize=1)
def encoder():
    """The local search model (tokenizer, ONNX session, settings), loaded on first use (~150 MB of memory), or None when
    its files are missing: Ask then searches by words alone."""
    try:
        import onnxruntime
        import tokenizers
        settings = calibration()
        words = padded(tokenizers.Tokenizer.from_file(str(EMBED_DIR / "tokenizer.json")), settings, 512)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1   # one vCPU on Azure: never crowd the API
        return words, onnxruntime.InferenceSession(str(EMBED_DIR / "model_optimized.onnx"), options, providers=["CPUExecutionProvider"]), settings
    except Exception as exc:   # noqa: BLE001 — files missing or unreadable
        log.warning("Ask: no local search model in %s: %s", EMBED_DIR, type(exc).__name__)
        return None


def as_query(text: str) -> str:
    """A question (asked, an analyst's ask, a verified one) as the search model reads it: some models want a prefix on
    questions (calibration.json query_prefix; bge-small: none). api/assistant.py answer, api/ask_index.py."""
    return calibration().get("query_prefix", "") + text


def as_survey_question(text: str) -> str:
    """A survey question's text as the search model reads it (calibration.json doc_prefix; bge-small: none)."""
    return calibration().get("doc_prefix", "") + text


READER_DIR = Path(os.environ.get("CIP_ASK_READER_DIR", Path(__file__).resolve().parents[1] / "models" / "ask-reader"))


def describe_candidate(c: dict) -> str:
    """One candidate as Ask's own reader reads it: waves, years, business name, wording to 90 letters, six answers to 32
    (the reader learnt from exactly this line: change it and the reader must be retrained). api/assistant.py answer builds
    the candidates; read_pick reads them (the AI reads describe_for_ai's whole line since 29 Nov 2026)."""
    return (f"({c['waves']}w {c['first'][2:4]}-{c['last'][2:4]}) {c.get('name') or ''}: {c['text'][:90]} | "
            f"{'; '.join(a[:32] for a in c['answers'][:6])}")


def describe_for_ai(c: dict) -> str:
    """One candidate as the AI reads it: its whole wording (the reader's line cuts it at 90 letters, and 2,034 of 3,193
    wordings are longer, often before the question itself starts), its survey, waves, months and up to AI_ANSWERS answers
    (api/assistant.py lists the ones the question names first). plan() sends it."""
    return (f"({c['waves']}w {c['first'][:7]} to {c['last'][:7]}{', ' + c['family'] if c.get('family') else ''}) "
            f"{c.get('name') or ''}: {c['text']} | {'; '.join(c['answers'][:AI_ANSWERS])}")


WAVE_SPAN = re.compile(r"\(\d+w \d{4}-\d{2} to \d{4}-\d{2}")   # describe_for_ai's waves and months


def strip_waves(text: str) -> str:
    """A prompt without describe_for_ai's waves and months: what a reading or a plan is kept under, as each weekly publish
    changes them for every weekly question and the AI was paid to read every question again (Gemini's review, 30 Nov 2026).
    ponytail: a new weekly question read in its first weeks keeps that reading as its waves grow; key by bands of waves if that matters."""
    return WAVE_SPAN.sub("(", text)


@functools.lru_cache(maxsize=1)
def reader():
    """Ask's own reader (tokenizer, ONNX session, calibration): a small cross-encoder (MiniLM L6, 8-bit, 23 MB) that
    learnt Qwen3-32B's picks for 12,281 practice questions (scripts/colab/train_search_model_v6.ipynb), reading each
    candidate's line as the AI does. None when its files are absent: then the AI, else the nearest by meaning, picks."""
    try:
        import onnxruntime
        import tokenizers
        settings = read_calibration(READER_DIR)
        words = padded(tokenizers.Tokenizer.from_file(str(READER_DIR / "tokenizer.json")), settings, 192)   # as trained
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1   # one vCPU on Azure: never crowd the API
        session = onnxruntime.InferenceSession(str(READER_DIR / "model_optimized.onnx"), options, providers=["CPUExecutionProvider"])
        return words, session, settings
    except Exception:   # noqa: BLE001 — no reader: the AI, else meaning, picks
        return None


def read_pick(question: str, candidates: list[dict]) -> tuple[int | None, float] | None:
    """The reader's choice over numbered candidates: (its number, or None for "none of these"; its lead over the next
    choice in logits, "none of these" scoring 0 as trained), or None without the reader. ~70 ms for 12 on one thread."""
    model = reader()
    if model is None or not candidates:
        return None
    words, session, _ = model
    coded = words.encode_batch([(question, describe_candidate(c)) for c in candidates])
    feed = {"input_ids": np.array([c.ids for c in coded], np.int64), "attention_mask": np.array([c.attention_mask for c in coded], np.int64),
            "token_type_ids": np.array([c.type_ids for c in coded], np.int64)}
    inputs = {i.name for i in session.get_inputs()}   # ModernBERT-based readers take no token_type_ids
    try:
        choices = np.concatenate([[0.0], session.run(None, {k: v for k, v in feed.items() if k in inputs})[0].reshape(-1)])
    except Exception as exc:   # noqa: BLE001 — a reader that cannot run (another model's inputs): the AI, else meaning, picks
        log.warning("Ask reader failed: %s", type(exc).__name__)
        return None
    best, second = np.argsort(-choices)[:2]
    return (candidates[best - 1]["number"] if best else None), float(choices[best] - choices[second])


def embed(texts: list[str]) -> np.ndarray | None:
    """Unit vectors (len(texts) × the model's size, or its calibration "dims") from the local model, or None without it,
    pooled as the model was trained to be read (calibration "pooling": cls, bge's first token, the default; mean; or last,
    the last real token, as Qwen3's embedders are read)."""
    model = encoder()
    if not texts or model is None:
        return None
    words, session, settings = model
    inputs = {i.name for i in session.get_inputs()}
    pooling = settings.get("pooling", "cls")
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out = None
    start = 0
    while start < len(order):
        longest = len(texts[order[min(start + EMBED_BATCH, len(order)) - 1]]) // 4 + 2   # ~4 characters a token
        batch = order[start:start + max(1, min(EMBED_BATCH, EMBED_TOKENS // longest))]
        start += len(batch)
        coded = words.encode_batch([texts[i] for i in batch])
        ids = np.array([c.ids for c in coded], np.int64)
        mask = np.array([c.attention_mask for c in coded], np.int64)
        hidden = session.run(None, {k: v for k, v in {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}.items()
                                    if k in inputs})[0]
        pooled = (hidden if hidden.ndim == 2 else hidden[:, 0] if pooling == "cls"
                  else hidden[np.arange(len(batch)), mask.sum(1) - 1] if pooling == "last"
                  else (hidden * mask[..., None]).sum(1) / np.maximum(mask.sum(1, keepdims=True), 1))
        if out is None:   # Matryoshka models keep their first "dims" numbers nearly as good, in less memory
            out = np.zeros((len(texts), int(settings.get("dims") or pooled.shape[1])), np.float32)
        out[batch] = pooled[:, :out.shape[1]]
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def read_vectors() -> dict[str, np.ndarray]:
    """The saved vectors by text hash ({} when there are none yet)."""
    try:
        with np.load(VECTORS) as kept:
            return dict(zip(kept["hashes"], kept["vectors"]))   # half precision as saved: callers make the float32 tables they keep (~13 MB less at start)
    except (OSError, ValueError, KeyError):
        return {}


def embed_elsewhere(texts: list[str]) -> np.ndarray | None:
    """embed() in a child process at low priority (python -m api.ask_model): a few thousand texts cost this process
    nothing but the result (~1.5 KB a text), and the web answers by keywords meanwhile."""
    import subprocess
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        given, made = Path(folder) / "texts.json", Path(folder) / "vectors.npy"
        given.write_text(json.dumps(texts))
        done = subprocess.run(["nice", "-n", "10", sys.executable, "-m", "api.ask_model", str(given), str(made)],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        if done.returncode or not made.exists():
            log.warning("Ask model: encoding in a child process failed: %s", (done.stderr or "")[-300:])
            return None
        return np.load(made)


def question_vectors(texts: dict[str, str], prune: bool = False) -> dict[str, np.ndarray]:
    """key → vector for each text, reusing the saved vectors of texts already embedded (by text hash). prune: drop
    saved vectors of texts no longer asked for (only the full list of survey questions does, api/ask_index.py)."""
    digest = {k: hashlib.sha1(t.encode()).hexdigest()[:16] for k, t in texts.items()}
    with LOCK:
        saved = read_vectors()
    missing = [k for k in texts if digest[k] not in saved]
    # encoded outside the lock: an AI check waiting on it waited 7 minutes behind a full re-encode (12 Nov 2026)
    made = (embed_elsewhere if len(missing) > BULK else embed)([texts[k] for k in missing]) if missing else None
    with LOCK:
        if made is not None:
            saved = {**read_vectors(), **{digest[k]: v for k, v in zip(missing, made)}}   # another process may have added some
            kept = set(digest.values())
            saved = {h: v for h, v in saved.items() if not prune or h in kept}
            try:
                LOGS.mkdir(exist_ok=True)
                # written aside, then renamed in one step: the publish's Ask check (etl/ask_quality.py) and the API share it
                part = VECTORS.with_suffix(f".{os.getpid()}.part")
                with part.open("wb") as f:
                    np.savez(f, hashes=np.array(list(saved)), vectors=np.array(list(saved.values()), np.float16))   # half size, same ranking
                os.replace(part, VECTORS)
            except OSError:
                log.warning("Ask model: vectors not saved")
            log.info("Ask model: embedded %d new texts", len(missing))
    return {k: saved[digest[k]] for k in texts if digest[k] in saved}


CALLS: dict[str, int] = {}   # AI requests since this process started, by kind and outcome (status, the admin health report)


def reply_json(messages: list[dict], name: str, schema: dict, tokens: int) -> tuple[dict, float] | None:
    """The model's strict-JSON reply to messages and its price, or None on any failure (network, timeout, refusal, a reply
    cut short): the caller's rules answer then. plan() and write_plan() send through it."""
    model_name = model()
    # `tokens` (plan: 400; 80 cut off a reply naming several answers, 11 Nov; 160 cut 14 of 147 once the AI read 25
    # answers a candidate, 29 Nov). Only the tokens written are paid
    allow = getattr(TURN, "allow", None)   # only a call spends the day's allowance: repeats come from the readings, free
    if allow and not allow():
        return None
    try:
        reply = call("chat/completions", {"model": model_name, **reply_settings(model_name, tokens), "messages": messages,
                                          "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}})
        used = reply["usage"]
        cached = (used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        usd = charge(model_name, used["prompt_tokens"], used["completion_tokens"], cached)
        log.info("Ask model: %s, %d tokens in (%d cached), %d out, $%.6f", name, used["prompt_tokens"], cached, used["completion_tokens"], usd)
        found = json.loads(reply["choices"][0]["message"]["content"])
        CALLS[name] = CALLS.get(name, 0) + 1
        return found, usd
    except Exception as exc:   # noqa: BLE001 — network, timeout, refusal, bad JSON: the rules answer
        log.warning("Ask model: %s failed: %s %s", name, type(exc).__name__, getattr(exc, "code", ""))
        CALLS[f"{name} failed"] = CALLS.get(f"{name} failed", 0) + 1
        return None


def reading_key(name: str, prompt: str) -> str:
    """Identify the model input, its waves and months aside (strip_waves): question order, units and candidate evidence can change the plan."""
    return hashlib.sha256(json.dumps([name, SYSTEM, SCHEMA, strip_waves(prompt)], separators=(",", ":")).encode()).hexdigest()


def plan(question: str, candidates: list[dict]) -> dict | None:
    """The model's reading of a question over numbered candidates ({number, text, family, waves, first, last, answers}),
    checked: pick is a candidate or None, focus only that candidate's own answer labels. None when it cannot run."""
    if not candidates:
        return None
    lines = [f"{c['number']}. {describe_for_ai(c)}" for c in candidates]
    while len(lines) > 1 and sum(map(len, lines)) > AI_CHARACTERS:   # the nearest candidates come first
        lines.pop()
    candidates = candidates[:len(lines)]
    prompt = question + "\n" + "\n".join(lines)
    name = model()
    memo = reading_key(name, prompt)
    kept = readings()
    if memo in kept:
        return {**kept[memo], "usd": 0.0, "seconds": 0.0}
    if not ready():
        return None
    started = time.perf_counter()
    replied = reply_json([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}], "plan", SCHEMA, 400)
    if replied is None:
        return None
    found, usd = replied
    found = {"pick": found.get("q"), "alt": found.get("r"), "focus": found.get("a", []), "kind": found.get("k", "share"), "grain": found.get("g", "auto"),
             "cut": found.get("c", "none"), "period": found.get("p", "all")}
    numbers = {c["number"]: c for c in candidates}
    picked = numbers.get(found["pick"])
    labels = {a.lower(): a for a in (picked["answers"] if picked else [])}
    found["pick"] = picked["number"] if picked else None
    found["alt"] = found["alt"] if found["alt"] in numbers else None
    found["focus"] = [labels[f.lower()] for f in found["focus"] if f.lower() in labels]
    found["seconds"], found["usd"] = round(time.perf_counter() - started, 2), usd
    keep_reading(memo, {k: found[k] for k in ("pick", "alt", "focus", "kind", "grain", "cut", "period")})
    return found


def keep_reading(memo: str, value: dict) -> None:
    """Save one reading (READINGS) so the same model input is never paid for twice; plan() and write_plan()."""
    with LOCK:
        kept = {**readings(), memo: value}
        try:
            part = READINGS.with_suffix(f".{os.getpid()}.part")   # written whole: a kill mid-write left half a file
            part.write_text(json.dumps(dict(list(kept.items())[-20000:])))   # the newest 20,000 readings, ~3 MB
            os.replace(part, READINGS)
        except OSError:
            log.warning("Ask model: reading not saved")


# The plan writer (api/ask_plan.py ai_plan, step P3 of docs/research/ask-cip-rebuild-2026-11-27/07-ai-roadmap-architecture.md):
# a question that joins survey questions, groups or weeks becomes a plan api/ask_engine.py runs over each week's
# respondents. The format is safe for OpenAI's strict JSON (no free-form keys: groups are a list, every field present).
# Fixed text first, so OpenAI caches it (over 1,024 tokens) and later calls pay less for it
PART = {"type": "object", "additionalProperties": False, "required": ["ref", "answers", "any", "low", "high"],
        "properties": {"ref": {"type": "string"}, "answers": {"type": "array", "items": {"type": "string"}}, "any": {"type": "boolean"},
                       "low": {"type": ["integer", "null"]}, "high": {"type": ["integer", "null"]}}}
CONDITION = {"type": "object", "additionalProperties": False, "required": ["not", "join", "parts"],
             "properties": {"not": {"type": "boolean"}, "join": {"type": "string", "enum": ["one", "both", "either"]},
                            "parts": {"type": "array", "items": PART}}}
NAMED = lambda name: {"type": "object", "additionalProperties": False, "required": [name, "cond"],   # noqa: E731
                      "properties": {name: {"type": "string"}, "cond": CONDITION}}
PLAN_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["compound", "op", "top", "ask", "among", "groups", "steps", "when", "last_n", "per", "test", "say_among", "say_ask"],
               "properties": {"compound": {"type": "boolean"}, "op": {"type": "string", "enum": ["share", "top", "counts", "chain"]},
                              "top": {"type": ["integer", "null"]}, "ask": {"anyOf": [CONDITION, {"type": "null"}]},
                              "among": {"anyOf": [CONDITION, {"type": "null"}]}, "groups": {"type": "array", "items": NAMED("name")},
                              "steps": {"type": "array", "items": NAMED("say")}, "when": {"type": "string", "enum": ["named", "latest", "last_n"]},
                              "last_n": {"type": ["integer", "null"]}, "per": {"type": "string", "enum": ["wave", "pooled"]},
                              "test": {"type": "boolean"}, "say_among": {"type": "string"}, "say_ask": {"type": "string"}}}
_ONE = lambda ref, answers, any_=False, low=None, high=None: {"ref": ref, "answers": answers, "any": any_, "low": low, "high": high}   # noqa: E731
PLAN_EXAMPLES = [
    ("Among Walmart food shoppers on 16 Nov, what share did NOT also buy food at Target?",
     "1. [q4] Food retailers bought from: Which retailers have you bought food from? | Walmart; Target; Costco; Kroger",
     {"compound": True, "op": "share", "top": None, "ask": {"not": True, "join": "one", "parts": [_ONE("1", ["Target"])]},
      "among": {"not": False, "join": "one", "parts": [_ONE("1", ["Walmart"])]}, "groups": [], "steps": [], "when": "named",
      "last_n": None, "per": "wave", "test": False, "say_among": "Walmart food shoppers", "say_ask": "did not buy food at Target"}),
    ("Did more 18-34s than 55-and-overs buy anything online in the past two weeks, latest survey?",
     "1. [q3] Categories bought online: Which of these have you bought online in the past two weeks? | Groceries; Clothing; None of these",
     {"compound": True, "op": "share", "top": None, "ask": {"not": False, "join": "one", "parts": [_ONE("1", [], True)]}, "among": None,
      "groups": [{"name": "18-34", "cond": {"not": False, "join": "one", "parts": [_ONE("D2", [], False, 18, 34)]}},
                 {"name": "55 and over", "cond": {"not": False, "join": "one", "parts": [_ONE("D2", [], False, 55, 120)]}}],
      "steps": [], "when": "latest", "last_n": None, "per": "wave", "test": False, "say_among": "", "say_ask": "bought anything online"})]
PLAN_SYSTEM = (
    "You turn an analyst's question about Coresight's weekly US consumer survey into a plan that code runs over each week's "
    "respondents. Never write numbers or figures.\n"
    "The user lists numbered candidate survey questions ([code] name: wording | answers) and the demographic questions by code. "
    "In a condition each part's ref is a candidate number (\"3\") or a demographic code (\"D2\").\n"
    "compound: false when the question is about one survey question alone, even by gender, generation, income band, region or a "
    "period: it is answered elsewhere. True when people must be counted across conditions: a share among a group defined by "
    "another answer; two or more groups compared (age ranges such as 18-34, under 30, 55 and over; political leanings; income "
    "ranges; people who did and did not do something); not; both or also; either or; a funnel; a top list or breakdown within a "
    "group; a group's share in each of several weeks; a significance test between two weeks.\n"
    "A condition is one part, or several joined by both or either; not=true counts those who did NOT meet it. A part: ref; "
    "answers copied exactly from that question's answers; any=true for anyone who chose any answer (\"bought anything\", "
    "\"used any\") and only when no answer is named; for D2, age in years, give low and high (55 and over: 55 and 120; under 30: "
    "18 and 29) and no answers. A yes/no question's part is answers [\"Yes\"]. A retailer, brand or answer the question names "
    "(\"Walmart's share\", \"Target\") is that answer of the question that lists it.\n"
    "ask: what is counted. op share: the share meeting it. op top or counts: one question whose answers are ranked or listed "
    "(its part with answers [] and any false); top: how many for op top, else null. among: the group the share is taken within "
    "(\"among X\", \"of those who X\", \"X who also\"), else null. groups: whenever groups of people are compared (\"X vs Y\", "
    "\"more X than Y\", \"are X more likely than others to\", people who did and did not), each group a condition named as the "
    "person said it (did not: not=true), and never inside ask or among; else []. steps: a funnel's steps in order (op chain, ask "
    "null), each said in the person's words, else [].\n"
    "What is counted is never the group itself. A question asked only of people who did something (\"which dollar stores\", "
    "\"how much did you spend\") never gives the share of all adults who did it: for that share use the question asking whether "
    "they did it. Prefer the weekly questions asked in many weeks.\n"
    "when: named if the question names dates or weeks; last_n (with last_n) for each of the last N weeks or surveys; latest "
    "otherwise. per: pooled only if the question says pooled or combined; a share in each of several weeks, or a test between "
    "two weeks, is per wave. test: true if it asks whether a difference is significant.\n"
    "say_among and say_ask: the group and the thing counted in the person's own words.\n"
    + "".join(f"\nExample question: {q}\n{lines}\nPlan: {json.dumps(plan, separators=(',', ':'))}\n" for q, lines, plan in PLAN_EXAMPLES))


def write_plan(prompt: str, fix: str = "") -> dict | None:
    """The model's plan (PLAN_SCHEMA) for a question over its listed candidates, or None when it cannot run; fix: what
    was wrong with its last plan, for one second try. api/ask_plan.py ai_plan builds the prompt, translates the plan into
    api/ask_engine.py's format and checks it. Kept like plan()'s readings: the same input is never paid for twice."""
    messages = [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": prompt}]
    if fix:
        messages.append({"role": "user", "content": fix})
    # the messages as before 30 Nov 2026, waves and months aside: the same shape, so a test run can still reuse plans kept then
    memo = hashlib.sha256(json.dumps([model(), [{**m, "content": strip_waves(m["content"])} for m in messages], PLAN_SCHEMA], separators=(",", ":")).encode()).hexdigest()
    if memo in (kept := readings()):
        return kept[memo]
    if not ready():
        return None
    replied = reply_json(messages, "compound_plan", PLAN_SCHEMA, 900)
    if replied is None:
        return None
    keep_reading(memo, replied[0])
    return replied[0]


# A chat follow-up the rules cannot read ("Not what I meant, the online ones"), written out with the question before it
# as one question that stands alone: ~150 tokens in, ~30 out, about $0.00004 on gpt-4o-mini
FOLLOW_UP_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["question", "follow_up"],
                    "properties": {"question": {"type": "string"}, "follow_up": {"type": "boolean"}}}
FOLLOW_UP_SYSTEM = ("An analyst asks about consumer surveys in a chat. Given their previous question and new message: follow_up "
                    "true if the message only makes sense with the previous question (it corrects, narrows or points back at it); "
                    "then question is the previous question rewritten with that change, as one complete survey question in the "
                    "analyst's words. A period, group or thing they say NOT is dropped: keep only what they want instead. "
                    "follow_up false if the message is a new question; then question is the message unchanged.")


def rewrite_follow_up(previous: str, message: str) -> str | None:
    """The message written out with the previous question as one question that stands alone, or None when it is a new
    question or the AI cannot run. api/assistant.py ask(), on the page's request (not quick), when its rules could not
    read the follow-up. Kept like plan()'s readings: the same pair is never paid for twice."""
    messages = [{"role": "system", "content": FOLLOW_UP_SYSTEM}, {"role": "user", "content": f"Previous question: {previous}\nNew message: {message}"}]
    memo = hashlib.sha256(json.dumps([model(), messages, FOLLOW_UP_SCHEMA], separators=(",", ":")).encode()).hexdigest()
    if (found := readings().get(memo)) is None:
        if not ready() or (replied := reply_json(messages, "follow_up", FOLLOW_UP_SCHEMA, 200)) is None:
            return None
        found = replied[0]
        keep_reading(memo, found)
    return found["question"] if found.get("follow_up") and found.get("question", "").strip() else None


READ = {"file": None, "stamp": None, "kept": {}}   # logs/ask-readings.json as last parsed


def readings() -> dict:
    """The kept readings (READINGS), parsed again only when the file changed: up to ~3 MB was parsed twice on every AI
    call (review of 15 Nov 2026). Another worker's new reading changes the file, so it is seen at its next call."""
    try:
        stamp = READINGS.stat().st_mtime_ns
    except OSError:
        return {}
    if (READ["file"], READ["stamp"]) != (READINGS, stamp):
        try:
            kept = json.loads(READINGS.read_text())
            if not isinstance(kept, dict):
                return {}
            READ.update(file=READINGS, stamp=stamp, kept=kept)
        except (OSError, ValueError):
            return {}
    return READ["kept"]


if __name__ == "__main__":   # embed_elsewhere's child: texts (JSON list) in, vectors (.npy) out
    import sys
    np.save(sys.argv[2], embed(json.loads(Path(sys.argv[1]).read_text())))
