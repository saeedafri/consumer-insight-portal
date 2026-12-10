"""CIP client API. Reads only the ETL's serving tables (sql/005_serving.sql) and its own caches.

  /api/v1/waves/{id}/results   finished rows for any (question, cut): one primary-key range read, then
                               cached per worker until the serving data changes (polled once a minute)
  /api/v1/waves                the survey picker: every built wave, newest first
  /api/v1/waves/{id}/book      the whole wave in the dashboard's shape (Overview, Question explorer,
                               Cross-tab matrix): every question × the 7 banner columns
  /api/v1/search               questions across every survey and wave, from an in-memory catalogue
  /api/v1/waves/{id}/crosstab  one question by two cuts combined (e.g. generation × gender), optionally
                               pooled over the last 2–4 weekly waves: one GROUP BY on srv_answer, same cache
  /api/v1/questions/<family>/<study>/<qcode>   one question, every wave and cut, compact (Compare, Trends)
  /api/v1/dashboards/...       the sample dashboard's stored payloads (api/dashboards.py), from memory
  /api/v1/me, /methodology     who is signed in and what they may use; how the numbers are made (config/methodology.yml)
  /auth/...                    sign-in, sign-out and the session check (api/signin.py)

Every /api route needs a signed-in session, sees only the waves the person's tier and client may see
(shared/core/access.py), and answers errors as {"detail": text, "status": code}.

    gunicorn api.main:app -k uvicorn.workers.UvicornWorker -w 2 -b 0.0.0.0:8000
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional
from pathlib import Path

from collections import OrderedDict, defaultdict

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, text
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import NotModifiedResponse

from shared.core import access, api_keys, audit
from shared.core.database import apply_sql, get_engine
from shared.core.session import sign
from shared.data import payloads
from api import ask_agent, ask_log, ask_model, ask_portal, ask_v2, assistant, dashboards, exports, ingest, logs, mcp, metrics, signin, team
from api.ask_index import read_json
from api.search import SearchIndex
from api.signin import admin, user
from etl import launch_schedule, weekly_topics
from etl.publish import ROOT as PUBLISH_ROOT
from etl.serving import CUTS

log = logging.getLogger("cip.api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s | %(message)s")   # [PERF] lines show
WEB = Path(os.environ.get("CIP_WEB_DIR") or Path(__file__).resolve().parents[1] / "web" / "dist")
SECRET = os.environ.get("CIP_SESSION_SECRET", "").encode()
REFRESH_SECONDS = 60
METHODOLOGY = Path(__file__).resolve().parents[1] / "config" / "methodology.yml"


def build_id() -> str:
    """The code this process runs: CIP_BUILD from the image, else the checkout's commit (a dirty tree says so)."""
    if os.environ.get("CIP_BUILD"):
        return os.environ["CIP_BUILD"]
    import subprocess
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True, timeout=5,
                              cwd=Path(__file__).parent).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


BUILD = build_id()


@dataclass(frozen=True)
class Payload:
    etag: str
    body: bytes   # JSON
    gz: bytes     # the same JSON, gzipped by the build


STORE: dict[tuple[str, int], Payload] = {}
LATEST: dict[str, int] = {}
STAMP: tuple = ()
SCHEDULE: Payload | None = None          # the launch plan against the Forsta register, rebuilt every poll
SERVING: tuple = ()                      # (count, newest built_at) of srv_wave: the serving data's version
RESULTS: OrderedDict[tuple, Payload] = OrderedDict()   # (version, kind, args) → finished response, least recent first
RESULTS_LOCK = threading.Lock()                     # the refresh thread and async requests both invalidate this cache
CACHE_BYTES = int(os.environ.get("CIP_CACHE_MB", "256")) * 2**20   # per worker: the cache never grows past this
CACHED_BYTES = 0
CACHE_COUNTS = {"hits": 0, "misses": 0}   # RESULTS answered from memory vs built, since this process started (Logs page)
BUILDING: dict[tuple, asyncio.Future] = {}   # (version, key) → the build in progress: cached_payload's other askers wait for it
BUILD_SLOTS = asyncio.Semaphore(int(os.environ.get("CIP_BUILD_SLOTS", "8")))   # concurrent database builds per worker
BUILD_WAIT = float(os.environ.get("CIP_BUILD_WAIT", "3"))
# Ask questions computed at once per worker. 20 Nov 2026, 100 simultaneous users: 6 at once held 819 MB and page reads
# p95 417 ms; 2 at once 647 MB and 69 ms. On one vCPU more than two only wait for the core and each holds its own
# model working memory. A queued question waits up to ASK_WAIT seconds, then "busy, retry". A question waiting on
# OpenAI frees its slot meanwhile (ask_answer free_slot, api/ask_model.py call)
ASK_SLOTS = asyncio.Semaphore(int(os.environ.get("CIP_ASK_SLOTS", "2")))
ASK_WAIT = 8.0
# questions in hand per worker, those waiting on OpenAI included: each holds one of the thread pool's 40 threads, and
# uncapped, questions waiting to take their slot back could hold every thread a slot holder needs (review, 30 Nov 2026)
ASK_IN_FLIGHT = asyncio.Semaphore(20)
# one Excel/PowerPoint build at a time per worker: on the one vCPU, parallel exports raised everyone's p95 about 7x
# (Codex review, 20 Nov 2026); a second one queues briefly, then "busy, retry"
EXPORT_SLOTS = asyncio.Semaphore(1)
EXPORT_WAIT = 20.0
ASK_GENERATION_LOCK = threading.Lock()   # choose the active path after the preceding index build releases it
CATALOGUE: SearchIndex | None = None     # every reportable question of every built wave (api/search.py)
CATALOGUE_ROWS: tuple = ()               # what CATALOGUE was built from, to build a filtered one per scope
SCOPED: dict[str, SearchIndex] = {}      # scope (shared/core/access.scope) → the catalogue of the waves it may see
WAVES: tuple = ((), [])                  # (data version, every built wave described): the visibility rule's input
PUBLISHED_WAVES: tuple = (None, [])       # (resolved path, published wave descriptions): Ask stays on this generation
WAVES_LOCK = threading.Lock()            # one thread rebuilds the list; a burst after a deploy waits for it, not the pool
CACHE_RESULTS = os.environ.get("CIP_RESULT_CACHE", "1") != "0"   # 0 only to measure the database path
PUBLISHED = PUBLISH_ROOT / "current"     # the ETL's prebuilt responses (etl/publish.py): no database work on a view
PUBLISHED_VERSION = ""
READ_ROOT: ContextVar[Path | None] = ContextVar("published_read_root", default=None)


def load_published() -> None:
    """Read every published payload (one query) and swap the in-memory store in one assignment."""
    global STORE, LATEST, STAMP
    with get_engine("app").connect() as conn:
        rows = conn.execute(text(
            "SELECT p.dashboard_code, p.survey_id, d.etag, d.payload_json, d.payload_gz, s.wave_date"
            "  FROM cip_dash_published p JOIN cip_dash_payload d ON d.build_id = p.build_id"
            "  JOIN cip_survey s ON s.survey_id = p.survey_id")).all()
        stamp = tuple(conn.execute(text("SELECT COUNT(*), MAX(published_at) FROM cip_dash_published")).one())
    store, newest, config = {}, {}, dashboards.load_config()
    for code, survey_id, etag, body, gz, wave_date in rows:
        # with each list's heading as the config has it now: the API answers when nginx has no file (a filtered session)
        doc = dashboards.add_list_heads(body, code, config)
        store[(code, survey_id)] = to_payload(doc) if doc else Payload(f'"{etag}"', body.encode(), bytes(gz))
        if code not in newest or wave_date > newest[code][0]:
            newest[code] = (wave_date, survey_id)
    STORE, LATEST, STAMP = store, {c: s for c, (_, s) in newest.items()}, stamp
    log.info("Loaded %d dashboard payloads (%d KB gzipped)", len(store), sum(len(p.gz) for p in store.values()) // 1024)


def published_changed() -> bool:
    global SERVING, RESULTS, CACHED_BYTES, CATALOGUE, PUBLISHED_VERSION
    with get_engine("app").connect() as conn:
        serving = tuple(conn.execute(text("SELECT COUNT(*), MAX(built_at) FROM srv_wave")).one())
        boards = tuple(conn.execute(text("SELECT COUNT(*), MAX(published_at) FROM cip_dash_published")).one())
    if serving != SERVING:
        CATALOGUE = _load_catalogue()
        SCOPED.clear()
    version = os.path.realpath(PUBLISHED)
    with RESULTS_LOCK:
        if serving != SERVING or version != PUBLISHED_VERSION:
            SERVING, PUBLISHED_VERSION, RESULTS, CACHED_BYTES = serving, version, OrderedDict(), 0
    return boards != STAMP


@contextmanager
def read_generation(root: Path | None = None):
    """Pin related files to one resolved publication, including reads in the request's worker thread."""
    root = root or READ_ROOT.get() or Path(os.path.realpath(PUBLISHED))
    token = READ_ROOT.set(root)
    try:
        yield root
    finally:
        READ_ROOT.reset(token)


def published_path(*parts: str) -> Path | None:
    """Where the prebuilt api/v1/<parts>.json.gz lives, or None for a name that could leave the folder."""
    if any(not p or p.startswith(".") or ".." in p or "/" in p or "\\" in p for p in parts):
        return None
    path = (READ_ROOT.get() or PUBLISHED).joinpath("api", "v1", *parts)
    return path.with_name(path.name + ".json.gz")


def published_file(*parts: str) -> Payload | None:
    """The prebuilt response for api/v1/<parts>, or None when it was not published (a new wave before the next
    publish, a single-wave family's trend): the caller then builds it from the database."""
    path = published_path(*parts)
    if path is None:
        return None
    try:
        gz = path.read_bytes()
    except OSError:
        return None
    body = gzip.decompress(gz)
    return Payload(f'"{hashlib.sha256(body).hexdigest()[:16]}"', body, gz)


def _load_catalogue() -> SearchIndex:
    """Every reportable question of every built wave, one search document per code + wording, with its answer
    labels and the surveys that asked it: ≈ 3,000 documents, a few MB, rebuilt when the serving data changes."""
    global CATALOGUE_ROWS
    with get_engine("app").connect() as conn:
        rows = conn.execute(text(
            "SELECT q.survey_id, q.qcode, q.qtext, q.qtype, w.wave_date, w.survey_family, w.study_type, s.title FROM cip_question q"
            " JOIN srv_wave w ON w.survey_id = q.survey_id JOIN cip_survey s ON s.survey_id = q.survey_id"
            " WHERE q.is_technical = 0 AND q.is_virtual = 0 AND q.qtype IN ('single', 'multi', 'grid_single', 'grid_multi')"
            " ORDER BY w.wave_date")).mappings().all()
        labels = defaultdict(set)
        for sid, qc, lbl in conn.execute(text(
                "SELECT q.survey_id, q.qcode, o.value_label FROM cip_option o"
                " JOIN cip_question q ON q.question_id = o.question_id")):
            if lbl:
                labels[(sid, qc)].add(lbl)
        for sid, qc, lbl in conn.execute(text(
                "SELECT q.survey_id, q.qcode, i.item_label FROM cip_item i"
                " JOIN cip_question q ON q.question_id = i.question_id")):
            if lbl:
                labels[(sid, qc)].add(lbl)
        measure = {(sid, qc): (cid, name) for sid, qc, cid, name in conn.execute(text(   # the harmonised concept: a measure
            "SELECT m.survey_id, q.qcode, MIN(c.concept_id), MIN(COALESCE(c.concept_group, c.concept_name)) FROM cip_concept_map m"
            " JOIN cip_concept c ON c.concept_id = m.concept_id JOIN cip_question q ON q.question_id = m.question_id"
            " WHERE m.status = 'confirmed' AND m.concept_option_id IS NULL GROUP BY m.survey_id, q.qcode"))}
    CATALOGUE_ROWS = (rows, labels, measure)
    return _catalogue(rows, labels, measure)


def _catalogue(rows, labels, measure) -> SearchIndex:
    groups: dict = {}
    for r in rows:
        key = (r["qcode"].upper(), " ".join(r["qtext"].lower().split()))
        g = groups.setdefault(key, {"qcode": r["qcode"], "text": r["qtext"], "type": r["qtype"], "family": r["survey_family"],
                                    "first": str(r["wave_date"]), "waves": 0, "_answers": set(), "_titles": set()})
        g.update(last=str(r["wave_date"]), survey_id=r["survey_id"], title=r["title"], waves=g["waves"] + 1)
        g["_answers"] |= labels.get((r["survey_id"], r["qcode"]), set())
        g["_titles"].add(r["title"])
        if (r["survey_id"], r["qcode"]) in measure:
            g["measure_id"], g["measure"] = measure[(r["survey_id"], r["qcode"])]
    docs = [{**{k: v for k, v in g.items() if not k.startswith("_")},
             "answers": " · ".join(sorted(g["_answers"]))[:4000], "titles": " · ".join(sorted(g["_titles"]))[:2000]}
            for g in groups.values()]
    return SearchIndex(docs)


def _load_schedule() -> None:
    global SCHEDULE
    SCHEDULE = to_payload(launch_schedule.weeks())


async def _refresh_forever() -> None:
    while True:
        await asyncio.sleep(REFRESH_SECONDS)
        try:
            if await run_in_threadpool(published_changed):
                await run_in_threadpool(load_published)
            # Ask's index for a new published version, built here, not by the first question after a publish, which
            # waited 2-5 s with every other question behind it (review of 15 Nov 2026); unchanged, it returns at once
            await run_in_threadpool(warm_ask)
            await run_in_threadpool(_load_schedule)
            await run_in_threadpool(signin.load_revoked)
            await run_in_threadpool(metrics.read_log_lists)   # before read_traffic: the hours it saves use the machine samples
            await run_in_threadpool(metrics.read_traffic)   # every minute, so a busy log is counted before it rotates
            await run_in_threadpool(metrics.measure_storage)   # folder and database sizes, at most every 5 minutes
        except Exception:   # keep serving the last good payloads; the next poll retries
            log.exception("Dashboard refresh failed; still serving the previous payloads")


def report_caches() -> list[dict]:
    """The API's memory caches for the Logs page (api/metrics.py CACHE_REPORTERS): what each holds, its size, its hits."""
    asked = CACHE_COUNTS["hits"] + CACHE_COUNTS["misses"]
    search_mb = 0.0
    if CATALOGUE is not None:   # the search index is an in-memory SQLite database
        pages, size = (CATALOGUE.db.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "page_size"))
        search_mb = round(pages * size / 2**20, 1)
    return [
        {"name": "API answer cache (Python)", "where": "API memory",
         "meaning": f"Answers the API built once (cross-tabs, results, search), kept until the data changes; at most {CACHE_BYTES // 2**20} MB.",
         "answered": CACHE_COUNTS["hits"], "share_pct": round(100 * CACHE_COUNTS["hits"] / max(1, asked), 1),
         "size_mb": round(CACHED_BYTES / 2**20, 1), "entries": len(RESULTS),
         "detail": {"answered from memory": CACHE_COUNTS["hits"], "built (first asker)": CACHE_COUNTS["misses"]}},
        {"name": "Dashboard and wave store (Python)", "where": "API memory",
         "meaning": "Every published dashboard and the wave list, loaded at start and refreshed when the data changes.",
         "size_mb": round(sum(len(x.body) + len(x.gz) for x in STORE.values()) / 2**20, 1), "entries": len(STORE)},
        {"name": "Search index", "where": "API memory",
         "meaning": "Every question of every wave, for Search and Ask.", "size_mb": search_mb},
    ]


metrics.CACHE_REPORTERS.append(report_caches)


def check_settings() -> None:
    """Refuse to start rather than run unsafely: no signing key, a guessable one on a server, or the demo sign-in
    (anyone as anyone) in production."""
    if not SECRET:
        raise RuntimeError("CIP_SESSION_SECRET is not set")
    env = os.environ.get("APP_ENV", "").lower()
    if env in ("production", "staging") and len(SECRET) < 32:
        raise RuntimeError("CIP_SESSION_SECRET must be at least 32 random characters on a server")
    if env == "production" and signin.demo():
        raise RuntimeError("CIP_DEMO_LOGIN=1 lets anyone sign in as any email: never in production")


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_settings()
    await run_in_threadpool(load_published)
    await run_in_threadpool(published_changed)
    await run_in_threadpool(_load_schedule)
    audit.start()
    task = asyncio.get_running_loop().create_task(_refresh_forever())
    asyncio.get_running_loop().run_in_executor(None, metrics.measure_storage)   # the Logs page's storage table, at start
    # the first read of the request log (up to 64 MB) at start, in the background: on 7 Nov 2026 the first Logs visit
    # after a deploy did it and waited 5.4 s; the log lists first, as in the minute loop
    asyncio.get_running_loop().run_in_executor(None, lambda: (metrics.read_log_lists(), metrics.read_traffic()))
    asyncio.get_running_loop().run_in_executor(None, warm_ask)   # Ask CIP's index (~1 s), so no question waits for it
    try:
        yield
    finally:
        task.cancel()


# OpenAPI: the typed contract a future chatbot's tools are generated from (api/mcp.py); signed-in only
app = FastAPI(title="Coresight Consumer Intelligence Platform API", version="1", docs_url=None, redoc_url=None,
              openapi_url=None, lifespan=lifespan)


def failed(status: int, detail: str, headers: dict | None = None) -> JSONResponse:
    """Every error, one shape: {"detail": what went wrong, in words, "status": the HTTP code}."""
    return JSONResponse({"detail": detail, "status": status}, status_code=status, headers=headers)


@app.exception_handler(LookupError)
async def not_found(request: Request, exc: LookupError) -> Response:
    return failed(404, str(exc).strip("'"))


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    return failed(exc.status_code, str(exc.detail), getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def bad_request(request: Request, exc: RequestValidationError) -> Response:
    said = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', ())[1:]) or 'body'}: {e.get('msg', '')}" for e in exc.errors())
    return failed(422, said or "The request is not valid")


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception) -> Response:
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return failed(500, "Something went wrong on our side; it has been logged")


@app.get("/api/v1/openapi.json", include_in_schema=False)
async def openapi(who: dict = Depends(user)) -> dict:
    return app.openapi()


def all_waves(*, published_only: bool = False) -> list[dict]:
    """Describe published waves once per generation. Non-Ask screens can also list a newly built database wave."""
    global WAVES, PUBLISHED_WAVES
    with read_generation() as root:
        serving = SERVING
        version = (serving, root)
        cached = PUBLISHED_WAVES if published_only else WAVES
        if cached[0] == (root if published_only else version):
            return cached[1]
        with WAVES_LOCK:
            if PUBLISHED_WAVES[0] != root:
                listed = published_file("waves")
                published = json.loads(listed.body) if listed else []
                PUBLISHED_WAVES = (root, [payloads.describe(w) for w in published])
            if published_only:
                return PUBLISHED_WAVES[1]
            if WAVES[0] != version:
                waves = PUBLISHED_WAVES[1]
                if not waves or (serving and len(waves) < serving[0]):
                    waves = [payloads.describe(w) for w in payloads.waves(_boards())]
                WAVES = (version, waves)
            return WAVES[1]


async def visible(who: dict, survey_id: int) -> dict:
    """The wave, if this person may open it; else 404, so a hidden study is indistinguishable from a missing one."""
    wave = next((w for w in await run_in_threadpool(all_waves) if w["survey_id"] == survey_id), None)
    if wave is None or not access.sees(who, wave):
        raise HTTPException(404, "No such wave")
    return wave


def require_feature(who: dict, *features: str) -> None:
    """403 unless the person's menus include one of `features`: the same rule as their left menu (components/Shell.tsx),
    their API keys and the MCP connector (api/mcp.py), so no way in shows more than the screens do."""
    if not any(access.allows(who, feature) for feature in features):
        raise HTTPException(403, "Not included in your subscription")


def send_payload(request: Request, item: Payload) -> Response:
    headers = {"ETag": item.etag, "Cache-Control": "private, max-age=60", "Vary": "Accept-Encoding, Cookie"}
    if request.headers.get("if-none-match") == item.etag:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(item.gz, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(item.body, media_type="application/json", headers=headers)


@app.get("/api/v1/dashboards/{code}")
async def latest(code: str, request: Request, who: dict = Depends(user)) -> Response:
    return await wave(code, LATEST.get(code, -1), request, who)


def require_dashboard(who: dict, code: str) -> None:
    """403 unless the person may open this dashboard: a tracker's (the Trackers menu, and its panel on a wave's Overview)
    has a menu of its own; the others are the Overview's topic dashboards (15 Nov 2026)."""
    tracker = f"tracker_{code}"
    require_feature(who, tracker if tracker in access.rules()["features"] else "dashboards")
    if "*" not in who["products"] and code not in who["products"]:
        raise HTTPException(403, "Not included in your subscription")


@app.get("/api/v1/dashboards/{code}/history")   # before /{survey_id}, which would read "history" as a wave number
async def history(code: str, request: Request, who: dict = Depends(user)) -> Response:
    """Every week of a dashboard the person may see, keyed by survey id (the Trackers screen). nginx sends the published
    file (api/dashboards.py write_histories); this answers when it cannot: a filtered session, or no file yet."""
    require_dashboard(who, code)
    def build() -> Payload:   # kept per access scope until the next publish: up to 42 weeks to parse and gzip again
        seen = {w["survey_id"] for w in all_waves() if access.sees(who, w)}
        return to_payload({sid: json.loads(item.body) for (board, sid), item in STORE.items() if board == code and sid in seen})
    return send_payload(request, await cached_payload((SERVING, "history", access.scope(who), code), build))


@app.get("/api/v1/dashboards/{code}/{survey_id}")
async def wave(code: str, survey_id: int, request: Request, who: dict = Depends(user)) -> Response:
    require_dashboard(who, code)
    item = STORE.get((code, survey_id))
    if item is not None:
        await visible(who, survey_id)
    if item is None:
        raise HTTPException(404, "No published dashboard for that wave")
    return send_payload(request, item)


async def cached_payload(key: tuple, build, *args) -> Payload:
    """A finished response from this worker's cache, or built in a thread and kept until the serving data
    changes. Least recently used responses leave first once the cache reaches CACHE_BYTES. Askers of the same key
    while it is being built wait for that one build (BUILDING) instead of each building it."""
    global CACHED_BYTES, RESULTS, PUBLISHED_VERSION
    version = os.path.realpath(PUBLISHED)
    with RESULTS_LOCK:
        if version != PUBLISHED_VERSION:   # nginx uses the new path immediately, before our refresh poll
            RESULTS, CACHED_BYTES, PUBLISHED_VERSION = OrderedDict(), 0, version
        cache = RESULTS
        item = cache.get(key) if CACHE_RESULTS else None
        if item is not None:
            cache.move_to_end(key)
            CACHE_COUNTS["hits"] += 1
            return item
        CACHE_COUNTS["misses"] += 1
    flight = (version, key)
    if flight not in BUILDING:
        BUILDING[flight] = asyncio.ensure_future(build_and_keep(key, cache, version, build, args))
        BUILDING[flight].add_done_callback(lambda done: BUILDING.pop(flight, None))
    # shielded: an asker who leaves (a closed tab) does not cancel the build the others wait for
    return await asyncio.shield(BUILDING[flight])


async def build_and_keep(key: tuple, cache: OrderedDict, version: str, build, args: tuple) -> Payload:
    """cached_payload's miss: build in a thread under BUILD_SLOTS, then keep it, unless a publish came meanwhile."""
    global CACHED_BYTES
    try:
        await asyncio.wait_for(BUILD_SLOTS.acquire(), BUILD_WAIT)
    except asyncio.TimeoutError:
        raise HTTPException(503, "Busy: please retry in a few seconds", headers={"Retry-After": "3"})
    try:
        with read_generation(Path(version)):
            item = await run_in_threadpool(build, *args)
    finally:
        BUILD_SLOTS.release()
    size = len(item.body) + len(item.gz)
    with RESULTS_LOCK:
        if cache is not RESULTS or version != os.path.realpath(PUBLISHED):
            raise HTTPException(503, "Survey data was updated. Please retry.", headers={"Retry-After": "1"})
        if CACHE_RESULTS and size <= CACHE_BYTES and key not in cache:
            while CACHED_BYTES + size > CACHE_BYTES:
                _, old = cache.popitem(last=False)
                CACHED_BYTES -= len(old.body) + len(old.gz)
            cache[key] = item
            CACHED_BYTES += size
    return item


def to_payload(data) -> Payload:
    """A finished response: compact JSON (shared/data/payloads.encode), its ETag and its gzip."""
    body = payloads.encode(data)
    return Payload(f'"{hashlib.sha256(body).hexdigest()[:16]}"', body, gzip.compress(body, 6))


def _boards() -> dict:
    """Module dashboards published per wave (api/dashboards.py, config/dashboards.yml)."""
    boards = defaultdict(list)
    for code, survey_id in STORE:
        boards[survey_id].append(code)
    return boards


@app.get("/api/v1/waves/{survey_id}/results")
async def results(survey_id: int, request: Request, q: str, dim: str = "total", who: dict = Depends(user)) -> Response:
    """Finished rows for any questions × cuts of one wave, e.g. ?q=XM3,XM1&dim=total,generation."""
    require_feature(who, "explorer")   # as the MCP connector's question_results
    await visible(who, survey_id)
    qcodes, dims = tuple(sorted(set(q.split(",")))[:20]), tuple(sorted(set(dim.split(",")))[:8])
    return send_payload(request, await cached_payload((SERVING, survey_id, qcodes, dims), lambda: to_payload(payloads.results(survey_id, qcodes, dims))))


@app.get("/api/v1/schedule")
async def schedule(request: Request, who: dict = Depends(user)) -> Response:
    """The data team's launch plan, week by week, against what Forsta fielded (etl/launch_schedule.py)."""
    require_feature(who, "schedule")
    if SCHEDULE is None:
        raise HTTPException(503, "The schedule is loading", headers={"Retry-After": "3"})
    return send_payload(request, SCHEDULE)


@app.get("/api/v1/waves")
async def waves(request: Request, who: dict = Depends(user)) -> Response:
    """Every wave this person may open, newest first, each with its provenance (payloads.describe)."""
    return send_payload(request, await cached_payload((SERVING, "waves", access.scope(who)),
                                        lambda: to_payload([w for w in all_waves() if access.sees(who, w)])))


@app.get("/api/v1/waves/{survey_id}/book")
async def book(survey_id: int, request: Request, who: dict = Depends(user)) -> Response:
    """The whole wave for the four dashboard screens in one cached response (≈ 30 KB gzipped)."""
    await visible(who, survey_id)
    # weighted figures ("w") are a feature of their own: without it the book carried them anyway (security review, 15 Nov
    # 2026). Only "*" sessions, which have every feature, get the file from nginx (deploy/cip_auth.js); the rest come here
    weighted = access.allows(who, "weighted")
    def build() -> Payload:   # a book published before the provenance fields existed gets them here
        found = published_file("waves", str(survey_id), "book")
        data = json.loads(found.body) if found else payloads.book(survey_id)
        if not weighted:
            for row in (r for q in data["questions"] for g in q["groups"] for r in g["rows"]):
                row.pop("w", None)
        return to_payload({**data, "wave": payloads.describe(data["wave"])})
    return send_payload(request, await cached_payload((SERVING, "book", survey_id, weighted), build))


@app.get("/api/v1/waves/{survey_id}/report")
async def weekly_report(survey_id: int, request: Request, who: dict = Depends(user)) -> Response:
    """The weekly report of a tracker wave (US Consumer Survey Insights, or China Consumer Survey Insights), as the ETL published it
    (etl/weekly_report.py). nginx sends the file itself to most people (deploy/cip_locations.conf); this route serves a
    filtered session and a laptop without nginx. Nothing is computed here."""
    require_feature(who, "report")
    await visible(who, survey_id)
    found = published_file("waves", str(survey_id), "report")
    if found is None:
        raise HTTPException(404, "This wave has no weekly report (only the recent weekly tracker waves have one)")
    return send_payload(request, found)


@app.get("/api/v1/waves/{survey_id}/logic")
async def wave_logic(survey_id: int, request: Request, who: dict = Depends(user)) -> Response:
    """When each question of the wave was shown and its screen-out rules, from its survey.xml in Forsta (etl/fieldwork.py
    logic), for API and MCP users (the portal's Survey preview tab that showed it went on 29 Nov 2026). Forsta waves whose
    questionnaire is kept only; nothing is computed here."""
    require_feature(who, "survey")   # its own Access switch, "Question logic (API)"
    await visible(who, survey_id)
    found = published_file("waves", str(survey_id), "logic")
    if found is None:
        raise HTTPException(404, "No questionnaire logic for this wave (kept for Forsta surveys only)")
    return send_payload(request, found)


async def tracker_view(request: Request, who: dict, name: str, trim=None) -> Response:
    """A view across the weekly tracker's waves, as the ETL published it (api/v1/<name>.json.gz). nginx sends the file
    itself to most people (deploy/cip_locations.conf); this serves a filtered session and a laptop without nginx.
    Someone who may not open every tracker wave gets 403: the file mixes all of them. Nothing is computed here, except
    `trim`: a view whose parts follow menus keeps only this person's (the glance's survey blocks, a few KB)."""
    tracker = [w for w in await run_in_threadpool(all_waves) if w["study_type"] == "tracker"]
    # the databank's own menu decides, not the weekly trackers' (tracker_menus=False): its file mixes their waves (15 Nov 2026)
    if not all(access.sees(who, w, tracker_menus=False) for w in tracker):
        raise HTTPException(403, "Not included in your subscription: this view covers every weekly tracker survey")
    # a new container restores the published files in the background (~75 s, deploy/start.sh, 12 Nov 2026): the screens retry
    missing = HTTPException(503, "Being published: retry in a few seconds", headers={"Retry-After": "5"})
    if not trim:
        return await send_published(request, missing, *name.split("/"))
    build = lambda: to_payload(trim(json.loads(read_published(missing, *name.split("/")).body)))   # noqa: E731
    key = (SERVING, "trimmed", name, access.scope(who), published_stamp(missing, *name.split("/")))
    return send_payload(request, await cached_payload(key, build))


def read_published(missing: HTTPException, *parts: str) -> Payload:
    """published_file, or raise `missing` when it is not there: a missing file is never cached (send_published)."""
    found = published_file(*parts)
    if found is None:
        raise missing
    return found


def published_stamp(missing: HTTPException, *parts: str) -> int:
    """The published file's modification time, for the cache key: the Fieldwork check (every 30 min) and a deploy's
    restore rewrite files inside the live version, which changes neither its path nor SERVING (review of 11 Dec 2026)."""
    path = published_path(*parts)
    try:
        return path.stat().st_mtime_ns   # None (a name that could leave the folder) fails like a missing file
    except (OSError, AttributeError):
        raise missing


async def send_published(request: Request, missing: HTTPException, *parts: str) -> Response:
    """A published file as the response, unzipped and hashed once per version of the file in a thread (cached_payload),
    not on every request: tracker_view and the Fieldwork and Forsta routes."""
    key = ("file", *parts, published_stamp(missing, *parts))
    return send_payload(request, await cached_payload(key, read_published, missing, *parts))


@app.get("/api/v1/public/facts")
async def public_facts(request: Request) -> Response:
    """The public home page's live figures (etl/publish.py site_facts): counts and dates only, so no sign-in. nginx
    sends the file itself; this serves a laptop without nginx."""
    found = published_file("public", "facts")
    if found is None:
        raise HTTPException(404, "Not published yet")
    return send_payload(request, found)


@app.get("/api/v1/weekly/{topic}")
async def weekly_topic(topic: str, request: Request, who: dict = Depends(user)) -> Response:
    """A weekly topic screen's figures (etl/weekly_topics.py; frontend/src/screens/Weekly.tsx, Channels.tsx): activities,
    spending, sentiment or In store vs online (channels, channels_cn), each under its menu (config/weekly_topics.yml)."""
    if topic not in weekly_topics.settings()["topics"]:
        raise HTTPException(404, "No such topic")
    require_feature(who, weekly_topics.settings()["topics"][topic].get("feature", topic))   # channels_cn: channels' menu
    return await tracker_view(request, who, f"weekly/{topic}")


@app.get("/api/v1/weekly/{topic}/{tab}")
async def weekly_tab(topic: str, tab: str, request: Request, who: dict = Depends(user)) -> Response:
    """One tab of a weekly topic screen that shows a tab at a time (frontend/src/screens/Weekly.tsx): the topic's words
    and tab names with that tab's figures (`first`: the tab it opens on), under the topic's menu as weekly_topic."""
    topics = weekly_topics.settings()["topics"]
    if topic not in topics or tab not in weekly_topics.tab_keys(topics[topic]):
        raise HTTPException(404, "No such tab")
    require_feature(who, topics[topic].get("feature", topic))
    return await tracker_view(request, who, f"weekly/{topic}/{tab}")


@app.get("/api/v1/retailers")
async def retailers(request: Request, who: dict = Depends(user)) -> Response:
    """Retailer databank (etl/retailers.py): every retailer and sector, counts per week, for the weeks the screen adds up.
    The Sector databank's Sector and Compare sectors views read it too (moved there from the Retailer databank, 29 Nov 2026)."""
    require_feature(who, "retailers", "sectors")
    return await tracker_view(request, who, "retailers")


@app.get("/api/v1/glance")
async def glance(request: Request, who: dict = Depends(user)) -> Response:
    """Home's "This week at a glance" (etl/glance.py): six cards from the newest wave of each weekly survey (US, China).
    Home is everyone's; someone who may not open a survey's waves (config/access.yml family_menus, surveys) gets the
    file without its block (only "*" sessions get it from nginx)."""
    shown = {w["survey_id"] for w in await run_in_threadpool(all_waves) if access.sees(who, w)}
    return await tracker_view(request, who, "glance",
                              lambda data: {**data, "surveys": [s for s in data["surveys"] if s["survey_id"] in shown]})


@app.get("/api/v1/sectors")
async def sectors(request: Request, who: dict = Depends(user)) -> Response:
    """The Databank's sector tables (etl/sectors.py): purchase rate, retailers, brands and categories per sector wave."""
    require_feature(who, "sectors")
    return await tracker_view(request, who, "sectors")


@app.get("/api/v1/reports")
async def report_waves(request: Request, who: dict = Depends(user)) -> Response:
    """The survey ids of the waves with a weekly report (etl/weekly_report.py), for the left menu's link."""
    return await tracker_view(request, who, "reports")


@app.get("/api/v1/expectations")
async def expectations(request: Request, who: dict = Depends(user)) -> Response:
    """Retail events, expected vs actual (etl/expectations.py): answers before and after, median spend, market size."""
    require_feature(who, "expectations")
    return await tracker_view(request, who, "expectations")


@app.get("/api/v1/search")
async def search(request: Request, q: str = Query(..., min_length=2, max_length=100), limit: int = Query(40, ge=1, le=200),
                 offset: int = Query(0, ge=0, le=5000), who: dict = Depends(user)) -> Response:
    """Questions by words, code, answer label or survey title, typo- and synonym-tolerant (api/search.py).
    The response says what it understood: {"results": [...], "understood": {corrected, expanded, matched_by}}."""
    require_feature(who, "search")
    if not access.spend(who["email"], "search"):   # a misspelt query costs ~40 ms of the one CPU (security review, 15 Nov 2026)
        raise HTTPException(429, "Too many searches: wait a minute", headers={"Retry-After": "60"})
    def run() -> Payload:
        index = catalogue(who)
        found = index.search(q, limit, offset) if index else {"results": [], "total": 0, "understood": {}}
        if not found["results"]:
            log.info("search with no results: %r", q[:100])   # reviewed monthly to grow config/search_synonyms.yml
        return to_payload(found)
    return send_payload(request, await cached_payload((SERVING, "search", access.scope(who), " ".join(q.lower().split()), limit, offset), run))


def catalogue(who: dict) -> SearchIndex | None:
    """The search catalogue of the waves this person may see: the whole one for "*", else built once per scope."""
    scope = access.scope(who)
    if scope == access.EVERYTHING or not CATALOGUE_ROWS:
        return CATALOGUE
    if scope not in SCOPED:
        rows, labels, measure = CATALOGUE_ROWS
        SCOPED[scope] = _catalogue([r for r in rows if access.sees(who, r)], labels, measure)
    return SCOPED[scope]


@app.get("/api/v1/waves/{survey_id}/crosstab")
async def crosstab(survey_id: int, request: Request, q: str, by: str, weeks: int = Query(1, ge=1, le=4),
                   who: dict = Depends(user)) -> Response:
    """One question by two cuts, e.g. ?q=XM3&by=generation,gender&weeks=4 (this wave and the 3 before)."""
    require_feature(who, "crosstab")
    await visible(who, survey_id)
    cuts = tuple(by.split(","))
    if len(cuts) != 2 or len(set(cuts)) != 2 or not set(cuts) <= set(CUTS):
        raise HTTPException(422, f"by takes two different cuts from: {', '.join(CUTS)}")
    return send_payload(request, await cached_payload((SERVING, "crosstab", survey_id, q, cuts, weeks),
                                        crosstab_payload, survey_id, q, cuts, weeks))


def crosstab_payload(survey_id: int, qcode: str, cuts: tuple, weeks: int) -> Payload:
    """Use versioned published cut files; query live only when they are absent or incomplete."""
    waves = all_waves()   # parsed once per version, not on every cross-tab (half of each one's time)
    me = next((w for w in waves if w["survey_id"] == survey_id), None)
    pool = payloads.chain(
        {w["survey_id"]: w for w in waves if me and w["survey_family"] == me["survey_family"]},
        survey_id,
        weeks,
    )
    parts = {
        w["survey_id"]: json.loads(found.body)
        for w in pool
        if (found := published_file("waves", str(w["survey_id"]), "cuts", qcode))
    }
    if parts.get(survey_id, {}).get("counts"):
        return to_payload(payloads.crosstab_from(survey_id, qcode, cuts, pool, parts))
    # a published wave's cuts folder lists every question it has (etl/publish.py): one missing from it (an "other,
    # please specify" text) is not in the wave, so say so now instead of a 1–5 s database round trip to the same 404
    folder = (READ_ROOT.get() or PUBLISHED) / "api" / "v1" / "waves" / str(survey_id) / "cuts"
    if survey_id not in parts and folder.is_dir():
        # q1 or XM3 typed in another case (an API key, the MCP connector): the files are named as the wave spells the
        # code, and a case-sensitive disk would say 404 where /results answers; no two codes of a wave differ by case
        spelt = next((p.name.removesuffix(".json.gz") for p in folder.iterdir()
                      if p.name.lower() == f"{qcode.lower()}.json.gz" and p.name != f"{qcode}.json.gz"), None)
        if spelt:
            return crosstab_payload(survey_id, spelt, cuts, weeks)
        raise LookupError("That question is not in that wave")
    return to_payload(payloads.crosstab(survey_id, qcode, cuts, weeks))


@app.get("/api/v1/questions/{family}/{study_type}/{qcode}")
async def question(family: str, study_type: str, qcode: str, request: Request, who: dict = Depends(user)) -> Response:
    """One question across every wave of its family and every cut, in compact columns: Compare and Trends pick waves
    and cuts from it on screen. The ETL publishes one per question (a static read); others are built once and cached.
    Someone who may not see every wave of the family gets the file without those waves."""
    # the three screens that read a question across waves, and In store vs online, which reads four US weekly ones
    # (frontend/src/screens/Channels.tsx): without Trends it got 403 (24 Nov 2026)
    require_feature(who, "trends", "compare", "audiences", *(["channels"] if (family, study_type) == ("CSI-US", "tracker") else []))
    scope = access.scope(who)
    def build() -> Payload:
        found = published_file("questions", family, study_type, qcode)
        if found is None and not family.startswith(".") and ((READ_ROOT.get() or PUBLISHED) / "api" / "v1" / "questions" / family / study_type).is_dir():
            # publish writes every question of a published family that has figures; one missing (an "other, please
            # specify" text) has none: the same empty file the database gave after 1-5 s, now without the round trip
            found = to_payload(payloads.question_from(qcode, [], [], {}))
        found = found or to_payload(payloads.question(family, study_type, qcode))
        if scope == access.EVERYTHING:
            return found
        shown = {w["survey_id"] for w in all_waves() if access.sees(who, w)}
        return to_payload(only_waves(json.loads(found.body), shown))
    return send_payload(request, await cached_payload((SERVING, "question", scope, family, study_type, qcode), build))


def only_waves(doc: dict, shown: set) -> dict:
    """A question file (payloads.question_from) cut to some of its waves: their cells, re-indexed."""
    keep = [i for i, w in enumerate(doc["waves"]) if w[0] in shown]
    if not keep:
        raise HTTPException(404, "No such question")
    at = {old: new for new, old in enumerate(keep)}
    cells = [k for k, w in enumerate(doc["w"]) if w in at]
    out = {**doc, "waves": [doc["waves"][i] for i in keep], "w": [at[doc["w"][k]] for k in cells],
           **{name: [doc[name][k] for k in cells] for name in ("c", "a", "n", "b")}}
    out.pop("joined", None)   # its wording's waves under other codes (payloads.question_from): cut to the same waves
    if any(w[0] in shown for w in doc.get("joined", {}).get("waves", ())):
        out["joined"] = only_waves(doc["joined"], shown)
    return out


app.include_router(team.router, dependencies=[Depends(user)])   # saved views, alerts, audiences (api/team.py)
app.include_router(signin.router)                                 # /auth/* and the admin's session revocation
app.include_router(mcp.router)                                    # /mcp: the MCP connector, by API key (api/mcp.py)
app.include_router(logs.router)                                   # /api/v1/admin/logs: operational logs (api/logs.py)
app.include_router(metrics.router)                                # /api/v1/admin/metrics: the Logs page's dashboard (api/metrics.py)
app.include_router(ingest.router)                                 # /api/v1/admin/survey: upload & ingest (api/ingest.py)
app.include_router(ingest.hooks)                                  # /api/v1/admin/sharepoint/notify: SharePoint webhook (api/ingest.py)

def book_data(survey_id: int) -> Optional[dict]:
    """Read the parsed book for the active publication, independent of the result cache's refresh."""
    with read_generation() as root:
        return _parsed_book(survey_id, str(root))


# parsed once per published version: Ask CIP reads up to 12 books per question. Keyed by version, so 128 kept old
# publications' books in memory after each publish; 16 holds one question's books and lets the old ones go
@lru_cache(maxsize=16)
def _parsed_book(survey_id: int, version: str) -> Optional[dict]:
    found = published_file("waves", str(survey_id), "book")
    try:
        return json.loads(found.body) if found else payloads.book(survey_id)
    except LookupError:
        return None


def read_ask_index():
    """Build the question index and its visible wave input from the same pinned files."""
    with ASK_GENERATION_LOCK, read_generation(Path(os.path.realpath(PUBLISHED))) as root:
        waves = all_waves(published_only=True)
        if not waves:
            raise HTTPException(503, "Survey data is being published. Please retry.", headers={"Retry-After": "3"})
        return assistant.index_for(root / "api/v1/questions", str(root), waves), waves


def warm_ask() -> None:
    """Build Ask CIP's question index at start and after each publish (the minute loop), in the background
    (api/assistant.py index_for: nothing to do when the published version is the same)."""
    try:
        read_ask_index()
        ask_portal.catalog_vectors(tuple(text for _, _, text in ask_portal.catalog()))   # the portal guide's ~0.8 s, not a person's
    except Exception as exc:   # noqa: BLE001 — the first question builds it instead
        log.warning("Ask CIP index not built at start: %s", type(exc).__name__)


async def ask_index(who: dict):
    """Ask CIP's question index (built at start; again after a publish) and the surveys this person may see."""
    index, waves = await run_in_threadpool(read_ask_index)
    return index, {w["survey_id"] for w in waves if access.sees(who, w)}


AGENT_SECONDS = 20   # the AI agent's whole answer (~5 s measured, 30 Nov 2026, api/ask_agent.py); past it the pipeline answers
HISTORY_TURNS = 8   # the page's earlier turns read (Ask.tsx sends as many)
# letters kept of each field: an agent answer's memory is its text and the ids its tools read (api/ask_agent.py MEMORY),
# about 1,500 letters for four tool calls; cut past this, its ids are lost and the agent may not name them
TURN_FIELDS = {"question": 500, "asked_as": 500, "key": 500, "headline": 500, "memory": 4000}


def agent_mode() -> str:
    """off, shadow or on (ask_answer): CIP_ASK_AGENT, so staging can try it without a config deploy, else config/access.yml
    ask_agent; anything else is off. YAML reads a bare off/on as false/true, so those count too."""
    mode = os.environ.get("CIP_ASK_AGENT", "").strip().lower() or access.rules().get("ask_agent", "off")
    mode = {True: "on", False: "off"}.get(mode, mode)
    return mode if mode in ("off", "shadow", "on") else "off"


def agent_kept(found: dict | None) -> bool:
    """Whether the page shows the agent's answer (ask_answer), else the pipeline answers: an answer the agent wrote itself,
    not empty (the AI stopped mid-way) and not its "could not answer this reliably"; a portal_help reply is left to the
    portal guide's own path. scripts/ask_score.py applies the same rule, so the bakeoff scores what the page shows."""
    return bool(found and found.get("understood") == "agent" and found.get("answer") and found["answer"] != ask_agent.REFUSAL)


def agent_model() -> str | None:
    """The AI agent's model (run_agent): CIP_ASK_AGENT_MODEL, else config/access.yml ask_agent_model, else Ask's own model."""
    return os.environ.get("CIP_ASK_AGENT_MODEL", "").strip() or access.rules().get("ask_agent_model") or None


def read_history(value) -> list[dict]:
    """The page's earlier turns (POST /api/v1/ask "history"), newest last: at most HISTORY_TURNS, each {question, asked_as?,
    key?, headline?, memory?} as trimmed strings of at most TURN_FIELDS letters. It comes from the browser, so anything
    else is dropped, never refused. scripts/ask_score.py sends its turns through it too, so the bakeoff reads what the
    page sends."""
    turns = []
    for turn in value[-HISTORY_TURNS:] if isinstance(value, list) else []:
        if isinstance(turn, dict) and isinstance(turn.get("question"), str) and turn["question"].strip():
            turns.append({k: turn[k].strip()[:size] for k, size in TURN_FIELDS.items() if isinstance(turn.get(k), str) and turn[k].strip()})
    return turns


def agent_messages(history: list[dict], question: str) -> list[dict]:
    """The chat api/ask_agent.py answer reads, oldest first: each earlier turn as the person's words (and how Ask read
    them), then the reply: the agent's own memory when the agent answered it (its words and the ids its tools read),
    else Ask's headline with its survey question's code and family as the ids the agent may reuse; then the new
    question. scripts/ask_score.py builds the bakeoff's chat with it, so the bakeoff has the page's memory, no more."""
    chat = []
    for turn in history:
        read_as = f"\n(read as: {turn['asked_as']})" if turn.get("asked_as", turn["question"]) != turn["question"] else ""
        chat.append({"role": "user", "content": turn["question"] + read_as})
        key = turn.get("key", "")   # FAMILY/study/CODE#n (api/ask_index.py)
        facts = ask_agent.MEMORY + json.dumps([{"tool": "ask", "codes": [key.split("/")[-1].split("#")[0]], "families": [key.split("/")[0]]}]) if key else ""
        if turn.get("memory") or turn.get("headline") or facts:
            chat.append({"role": "assistant", "content": turn.get("memory") or turn.get("headline", "") + facts})
    return chat + [{"role": "user", "content": question}]


async def run_agent(who: dict, history: list[dict], question: str, weighted: bool = False, market: str | None = None) -> dict | None:
    """The AI agent's answer (api/ask_agent.py answer) to the page's question read with its earlier turns, with the page's
    Weighted switch and market, or None when the AI cannot run now: no key or the monthly cap (ask_model.ready), the
    person's daily AI allowance (an answer spends one), or every in-flight place taken (it never queues: the pipeline
    does). Raises the agent's errors, and TimeoutError past AGENT_SECONDS. It never takes an Ask compute slot, so none is
    held while the model answers: its work is the model's replies and the connector's tools, which take none through /mcp
    either; its in-flight place caps the threads it holds."""
    model = agent_model()
    if not ask_model.ready(model) or ASK_IN_FLIGHT.locked() or not access.spend_today(who["email"], "ask_ai"):
        return None
    await ASK_IN_FLIGHT.acquire()
    try:
        # ponytail: a timed-out agent's model call finishes in its own thread uncharged, so the monthly cap misses it; give
        # ask_model.call a deadline if the shadow log shows timeouts
        return await asyncio.wait_for(ask_agent.answer(agent_messages(history, question), who, model=model, weighted=weighted,
                                                       market=market), AGENT_SECONDS)
    finally:
        ASK_IN_FLIGHT.release()


async def shadow_agent(who: dict, history: list[dict], question: str, piped: dict, weighted: bool = False,
                       market: str | None = None) -> None:
    """Shadow mode, a background task of POST /api/v1/ask once the pipeline's answer is sent: the agent answers the same
    question and one JSON line goes to <ask_model.LOGS>/ask-shadow.jsonl beside the Ask log, the person as a keyed hash
    (as the audit log's ip_hash). Skipped when the AI cannot run now (run_agent None); the agent's failure is kept in the
    line as its error, never raised."""
    started, spent = time.monotonic(), ask_model.spent()["usd"]
    brief = lambda a: {"key": (a.get("sources") or [{}])[0].get("key"), "mode": a.get("mode"), "headline": (a.get("headline") or "")[:300]}   # noqa: E731
    try:
        found = await run_agent(who, history, question, weighted, market)
    except Exception as exc:   # noqa: BLE001 — a timeout or the agent's error, kept as such: the person has their answer
        found = {"error": type(exc).__name__}
    if found is None:
        return
    line = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "who": sign(who["email"])[:22], "question": question,
            "history": len(history), "pipeline": brief(piped),
            "agent": {**brief(found), "understood": found.get("understood"), "error": found.get("error")},
            "seconds": round(time.monotonic() - started, 2),
            # ponytail: when the agent does not say its own spend, the month's since it started, other calls meanwhile included
            "usd": found.get("usd", round(ask_model.spent()["usd"] - spent, 6))}
    await run_in_threadpool(ask_log.append, ask_model.LOGS / "ask-shadow.jsonl", json.dumps(line, default=str))


async def ask_answer(who: dict, question: str, quick: bool = False, check: bool = False, key: str | None = None,
                     previous: str | None = None, previous_key: str | None = None, weighted: bool = False, market: str | None = None,
                     history: list[dict] | None = None, later: BackgroundTasks | None = None, state: str | None = None,
                     patch: dict | None = None) -> dict:
    """Ask CIP for the page (POST /api/v1/ask) and the MCP connector's ask tool alike: Ask on the person's menu, their
    per-minute limit (config/access.yml limits.ask), and at most ASK_SLOTS questions computed at once per worker, so a
    burst queues briefly, then "busy", never slows the site. check: an API caller's second pass at a question it asked
    quick (api/assistant.py answer), counted in its own bucket; the page asks once, without quick (30 Nov 2026).
    history, later: the page's earlier turns (read_history) and its background tasks, for the AI agent (agent_mode): on,
    it answers after the portal guide, else the pipeline as before; shadow, the pipeline answers and the agent runs after
    (shadow_agent). The MCP connector passes neither, so it never uses the agent. state, patch: Ask V2's conversation id
    and a follow-up's typed change (api/ask_v2.py), used only when the ask_v2 switch is on; then V2 answers every question
    the portal guide does not, in the same compute slots, and the old path is not used for it."""
    require_feature(who, "ask")
    # a check spends from its own bucket (limits.ask_check): uncounted, a loop of checks could spend the month's AI cap,
    # shared by everyone, in a few hours (security review, 15 Nov 2026)
    if not access.spend(who["email"], "ask_check" if check else "ask"):
        raise HTTPException(429, "Too many questions: wait a minute", headers={"Retry-After": "60"})
    question = question[:500]   # as the MCP tool cuts it: the portal guide scans every topic's words (security review, 30 Nov 2026)
    # the portal itself, events, databanks: config and published files, no AI; by exact words, else by meaning (one
    # embedding, so off the event loop) against the index's survey questions; the index is read only for that, so a publish
    # never holds up an exact-word answer. Trackers go on to assistant.ask (topic_of) and hide_tracker below
    # a follow-up pointing back ("the top category in that particular sector") is probed with the last question's subject;
    # a survey question already chosen (a suggestion's key) is never the portal's
    probe = assistant.carry_subject(question, previous) if previous else None
    guide = None if key else await run_in_threadpool(ask_portal.answer, probe or question, who, lambda: read_ask_index()[0])
    if guide is not None:
        return {**guide, "asked_as": probe} if probe else guide
    # the day's AI calls used: Ask's own rules, and the quick answers' cache, so no answer made without the AI is kept for
    # everyone else who asks the same (review, 30 Nov 2026); api/ask_model.py reply_json spends the allowance
    if not quick and not access.spend_today(who["email"], "ask_ai", spend=False):
        quick = True
    # the agent reads a typed question with the page's Weighted switch and market (api/ask_agent.py answer); a chosen survey
    # question (key) and a quick answer stay with the pipeline
    v2 = ask_v2.mode() == "on" and key is None
    mode = agent_mode() if later is not None and key is None and not quick and not v2 else "off"
    if mode == "on":
        try:
            found = await run_agent(who, history or [], question, weighted, market)
        except Exception:   # noqa: BLE001 — the agent's error or AGENT_SECONDS passed: the pipeline answers
            log.warning("Ask agent failed; the pipeline answers", exc_info=True)
            found = None
        if agent_kept(found):
            return found
    try:
        await asyncio.wait_for(ASK_IN_FLIGHT.acquire(), ASK_WAIT)
        try:
            await asyncio.wait_for(ASK_SLOTS.acquire(), ASK_WAIT)
        except BaseException:   # a timeout, or the browser leaving mid-wait (cancelled): its place was kept for good (review, 30 Nov 2026)
            ASK_IN_FLIGHT.release()
            raise
    except asyncio.TimeoutError:
        raise HTTPException(503, "Ask CIP is busy: try again in a few seconds", headers={"Retry-After": "5"})
    loop = asyncio.get_running_loop()

    def free_slot():   # api/ask_model.py call, before it waits on OpenAI: the slot is another question's until it returns
        loop.call_soon_threadsafe(ASK_SLOTS.release)
        return lambda: asyncio.run_coroutine_threadsafe(ASK_SLOTS.acquire(), loop).result()

    def answer(index, shown):
        if v2:   # the typed plan path, read from the same pinned publication as the index (no AI call)
            return ask_v2.answer(question, index, Path(index.root).parent, shown, who, weighted, state, patch, market)
        ask_model.TURN.allow = lambda: access.spend_today(who["email"], "ask_ai")   # one of the day's AI calls; past it, Ask's own rules
        ask_model.TURN.wait = free_slot
        try:
            return assistant.ask(question, index, shown, access.scope(who), quick, key, previous, previous_key, weighted, market,
                                 weights_allowed=access.allows(who, "weighted"))
        finally:
            ask_model.TURN.allow = ask_model.TURN.wait = None
    try:
        index, shown = await ask_index(who)
        found = ask_portal.hide_tracker(await run_in_threadpool(answer, index, shown), who)
    finally:
        ASK_SLOTS.release()
        ASK_IN_FLIGHT.release()
    if mode == "shadow":
        later.add_task(shadow_agent, who, history or [], question, found, weighted, market)
    return found


@app.get("/api/v1/ask/suggest")
async def ask_suggest(q: str = Query(..., min_length=2, max_length=200), who: dict = Depends(user)) -> dict:
    """While someone types into Ask (the page waits for a pause): {corrected: the words put right, or null; suggestions:
    up to 6 survey questions whose analyst name holds the words typed, each with its key, so choosing one answers from
    that question}. From the index in memory: milliseconds, no model, no cost (assistant.suggest, 15 Nov 2026)."""
    require_feature(who, "ask")
    if not access.spend(who["email"], "ask_suggest"):
        raise HTTPException(429, "Too many suggestions: wait a minute", headers={"Retry-After": "60"})
    index, shown = await ask_index(who)
    return await run_in_threadpool(assistant.suggest, q, index, shown)


HISTORY_KEPT = 30   # questions the Ask page lists under "Your recent questions"


@app.get("/api/v1/ask/history")
async def ask_history(who: dict = Depends(user)) -> dict:
    """This person's own recent Ask CIP questions, newest first, each once, as they were read (a follow-up as its full
    question): {questions: [{question, asked_at}], suggestions: [{question, key}]}. Read from the access log every ask already
    writes (cip_access_log, indexed on email and time), so no second store; never anyone else's. The Ask page lists them to
    ask again; suggestions ("Suggested for you") are built from the newest 50 (api/ask_log.py suggest), no AI."""
    require_feature(who, "ask")

    def read() -> tuple[list, list]:   # in a thread, the JSON too: up to 300 details parsed would hold the event loop
        with get_engine("app").connect() as conn:
            rows = conn.execute(text("SELECT ts, target, detail FROM cip_access_log WHERE email = :e AND action = 'ask'"
                                     " ORDER BY ts DESC, log_id DESC LIMIT 300"), {"e": who["email"]}).all()
        seen, questions, details = set(), [], []
        for ts, target, detail in rows:
            try:   # a detail over audit's 20,000 characters is cut, so not JSON: that row keeps only its question
                detail = json.loads(detail) if detail else {}
            except ValueError:
                detail = {}
            details.append(detail)
            question = detail.get("asked_as") or target or ""
            if question and question.lower() not in seen and len(questions) < HISTORY_KEPT:
                seen.add(question.lower())
                questions.append({"question": question, "asked_at": ts.isoformat() if hasattr(ts, "isoformat") else str(ts)})
        return questions, details
    questions, details = await run_in_threadpool(read)
    try:
        index, shown = await ask_index(who)
    except HTTPException:   # the data being published: the history still answers, with no suggestions this once
        return {"questions": questions, "suggestions": []}
    return {"questions": questions, "suggestions": await run_in_threadpool(ask_log.suggest, details[:50], index, shown)}


@app.post("/api/v1/admin/ask/verified")
async def ask_verified(request: Request, who: dict = Depends(admin)) -> dict:
    """An admin marks an Ask CIP answer as verified (the answer's "verify" block): later questions like it, with
    the same names and groups, use this plan with no model (api/assistant.py save_verified)."""
    index, _ = await ask_index(who)
    try:
        saved = await run_in_threadpool(assistant.save_verified, await team.json_body(request), index)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    audit.record(request, "ask_verified", target=saved["saved"]["question"][:300], detail=saved["saved"])
    return saved


@app.post("/api/v1/ask")
async def ask(request: Request, later: BackgroundTasks, who: dict = Depends(user)) -> dict:
    """A question in plain words, answered from the published survey figures with a chart (api/assistant.py), no
    database. Only from the waves this person may see. {"quick": true}: by meaning and rules alone, in ~100 ms;
    {"check": true}: the same question read by the model, asked after a quick answer that says check; {"key": …}: a
    "Continue the analysis" question, answered from that survey question (if this person may see it); {"previous": …,
    "previous_key": …}: the question the latest answer was for and its source key, so "What about Gen Z?" is read with it;
    {"market": "US" | "CN" | "both"}: the page's market selector (a country the question names wins; Both asks back when
    either survey asks the question); {"correction": true}: the person picked another survey question for the answer
    ("Also close", "Pick a different survey question"), kept in their Ask log (api/ask_log.py); {"history": [{question,
    asked_as?, key?, headline?, memory?}, …]}: the page's earlier turns, newest last (memory: an agent answer's own, sent
    back as it came), read by the AI agent when config/access.yml ask_agent (or CIP_ASK_AGENT) is on or shadow
    (ask_answer); a malformed one is dropped (read_history). {"state": …, "patch": {…}}: Ask V2's conversation id and a
    follow-up chip's typed change, checked against the catalog and this person's access (api/ask_v2.py), when ask_v2 is on."""
    started = time.monotonic()
    body = await team.json_body(request)
    question = str(body.get("question") or "")
    text = lambda name: body.get(name) if isinstance(body.get(name), str) else None   # noqa: E731
    market = body.get("market") if body.get("market") in ("US", "CN", "both") else None
    answer = await ask_answer(who, question, quick=body.get("quick") is True, check=body.get("check") is True, key=text("key"),
                              previous=text("previous"), previous_key=text("previous_key"),
                              weighted=body.get("weighted") is True and access.allows(who, "weighted"),   # only for who has them (review, 30 Nov 2026)
                              market=market, history=read_history(body.get("history")), later=later,
                              state=text("state"), patch=body.get("patch") if isinstance(body.get("patch"), dict) else None)
    ask_log.record(request, who, question, answer, started, market=market, picked_key=text("key"), correction=body.get("correction") is True)
    return answer


EXPORT_TYPES = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


@app.post("/api/v1/export/{kind}")
async def export(kind: str, request: Request, who: dict = Depends(user)) -> Response:
    """The table a screen offers as CSV, as an Excel workbook or a PowerPoint slide (api/exports.py); a book of tables
    (`sheets`: a databank's every tab, a survey's every section) as one Excel workbook of tabs."""
    if kind not in EXPORT_TYPES:
        raise HTTPException(404, "Exports are xlsx or pptx")
    require_feature(who, "export")
    try:
        sent = await team.json_body(request)
        if "sheets" in sent and kind != "xlsx":
            raise ValueError("a workbook of tabs downloads as Excel")
        spec = exports.check_book(sent) if "sheets" in sent else exports.check(sent)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, str(exc))
    body = await build_export(who["email"], exports.build_xlsx if kind == "xlsx" else exports.build_pptx, spec)
    audit.record(request, "export", target=spec["name"], detail={"kind": kind, "rows": sum(len(t["rows"]) for t in spec.get("sheets") or [spec])})
    return Response(body, media_type=EXPORT_TYPES[kind], headers={"Content-Disposition": f'attachment; filename="{spec["name"]}.{kind}"'})


async def build_export(email: str, build, *args):
    """Count one export against the person's limit, then run `build` in a thread, one at a time per worker (EXPORT_SLOTS):
    export() here, the board deck (api/team.py serve_deck) and the Logs workbook (api/metrics.py serve_download)."""
    if not access.spend(email, "export"):
        raise HTTPException(429, "Too many exports: wait a minute", headers={"Retry-After": "60"})
    try:
        await asyncio.wait_for(EXPORT_SLOTS.acquire(), EXPORT_WAIT)
    except asyncio.TimeoutError:
        raise HTTPException(503, "Another download is being built: try again in a few seconds", headers={"Retry-After": "5"})
    try:
        return await run_in_threadpool(build, *args)
    finally:
        EXPORT_SLOTS.release()


@app.get("/api/v1/datasets/consumer-health")
@app.head("/api/v1/datasets/consumer-health", include_in_schema=False)   # the left menu asks first (Shell.tsx)
async def dataset(request: Request, who: dict = Depends(user)) -> Response:
    """The Consumer Health workbook as the last publish wrote it (etl/consumer_health.py): respondent rows, so only for
    those the super admin gives the "datasets" menu. Sent from disk; nothing is built on the request. A HEAD answers
    whether it is there without sending it, so a failed download never lands in the browser as consumer-health.json."""
    require_feature(who, "datasets")
    # the folder and name etl/consumer_health.py FOLDER and NAME write; that module is not imported here, as it loads
    # openpyxl (and numpy with it) into every API worker for one folder name
    found = sorted((PUBLISHED / "api/v1/datasets").glob("Consumer_Health_*.xlsx"))
    if not found:
        raise HTTPException(404, "The Consumer Health dataset has not been built yet")
    if request.method == "GET":
        audit.record(request, "download", target=found[-1].name)
    return FileResponse(found[-1], media_type=EXPORT_TYPES["xlsx"], filename=found[-1].name)


@app.get("/readyz")
@app.head("/readyz", include_in_schema=False)
async def readyz() -> JSONResponse:
    """Public: 200 once this instance can answer people (the published wave list is in place), 503 before. /healthz says
    200 as soon as the process runs, while a new container still restores its files (~75-90 s): a deployment slot's
    warm-up (WEBSITE_SWAP_WARMUP_PING_PATH) and a Front Door health probe ask this instead (review of 15 Nov 2026).
    The file itself, not all_waves(): that falls back to the database while the files are still missing."""
    ready = PUBLISHED.joinpath("api", "v1", "waves.json.gz").is_file()
    return JSONResponse({"ready": ready, "build": BUILD}, status_code=200 if ready else 503, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
@app.head("/healthz", include_in_schema=False)   # uptime checks send HEAD; a GET-only route sent it to the site's 404 page
async def healthz() -> dict:
    """Public: up or not, and which code. The detail is for admins (/api/v1/admin/health)."""
    return {"ok": True, "build": BUILD}


@app.get("/api/v1/admin/fieldwork")
async def fieldwork_record(request: Request, who: dict = Depends(admin)) -> Response:
    """Forsta's fieldwork record of every survey (etl/fieldwork.py): funnel, drop-outs by page, warnings and Forsta's
    archive and deletion schedule, as the ETL published it. Admins only; nothing is computed here."""
    return await send_published(request, HTTPException(404, "No fieldwork record yet: the next Forsta run collects it"), "admin", "fieldwork")


# the Forsta pages read one record: anyone given one of them on the Access page reads it (15 Nov 2026)
FORSTA_PAGES = signin.admin_page(*(f for f in access.rules()["features"] if f.startswith("forsta_")))
LOGS_PAGE = signin.admin_page("logs")   # the Logs page also reads the health and the Ask checks


@app.get("/api/v1/admin/forsta")
async def forsta_overview(request: Request, who: dict = Depends(FORSTA_PAGES)) -> Response:
    """The Forsta admin screens' company records and one line per survey (etl/fieldwork.py publish_forsta)."""
    return await send_published(request, HTTPException(404, "No Forsta record yet: the next Forsta run collects it"), "admin", "forsta")


@app.get("/api/v1/admin/forsta/{key}")
async def forsta_survey(key: str, request: Request, who: dict = Depends(FORSTA_PAGES)) -> Response:
    """One survey on the Forsta admin screens: banners, saved reports' tables, funnel by split, warnings, files."""
    return await send_published(request, HTTPException(404, "No Forsta record for this survey yet"), "admin", "forsta", key)


FORSTA_FILES = {"excel": ("saved_export", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                "pdf": ("saved_pdf", "pdf", "application/pdf"),
                "pptx": ("saved_pptx", "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation")}


@app.get("/api/v1/admin/forsta/{key}/export/{report}")
async def forsta_export(key: str, report: str, format: str = "excel", who: dict = Depends(FORSTA_PAGES)) -> Response:
    """A saved report as the file Forsta exported (Excel, PDF or PowerPoint: read-only POSTs, kept by the ETL in
    cip_forsta_record). Read from the database: an admin's rare download, not worth a file in every published version."""
    if not report.isalnum() or format not in FORSTA_FILES:
        raise HTTPException(404)
    kind, extension, media = FORSTA_FILES[format]
    def read() -> bytes | None:
        with get_engine("app").connect() as conn:
            return conn.execute(text("SELECT payload FROM cip_forsta_record WHERE forsta_path = :p AND kind = :k"),
                                {"p": key.replace(".", "/"), "k": f"{kind}:{report}"}).scalar()
    payload = await run_in_threadpool(read)
    if payload is None:
        raise HTTPException(404, f"Forsta has not exported this report as {format.upper()}")
    return Response(gzip.decompress(payload), media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{key}-{report}.{extension}"', "Cache-Control": "private, no-store"})


@app.get("/api/v1/fieldwork")
async def fieldwork_shared(request: Request, who: dict = Depends(user)) -> Response:
    """The Fieldwork screens for a role the super admin turned the "fieldwork" feature on for (the Access page): the
    same surveys without the deletion schedule or Forsta user emails (etl/fieldwork.py publish). Nothing computed here."""
    require_feature(who, "fieldwork")
    return await send_published(request, HTTPException(404, "No fieldwork record yet: the next Forsta run collects it"), "fieldwork")


ROLE_SAVE_FAILED = "The menus were not saved: the database did not accept it. Nothing changed; try again in a minute."


@app.get("/api/v1/keys")
async def my_keys(who: dict = Depends(user)) -> dict:
    """The signed-in person's API keys (the Account page): name, first characters and date, never the key."""
    require_feature(who, "api")
    return {"keys": await run_in_threadpool(api_keys.mine, who["email"])}


@app.post("/api/v1/keys")
async def make_key(request: Request, who: dict = Depends(user)) -> dict:
    """Make an API key for the signed-in person (the Account page). It acts as them, with their access as it is at each
    request, for the API and the MCP connector. Shown once, here; only its SHA-256 is kept. A key cannot make keys."""
    require_feature(who, "api")
    if who["sid"] == "api-key":
        raise HTTPException(403, "Sign in to the portal to make API keys")
    name = " ".join(str((await team.json_body(request)).get("name") or "").split())[:60]
    if not name:
        raise HTTPException(422, "Give the key a name, such as the tool it is for")
    if len(await run_in_threadpool(api_keys.mine, who["email"])) >= api_keys.MOST:
        raise HTTPException(409, f"You have {api_keys.MOST} keys: revoke one first")
    token = await run_in_threadpool(api_keys.new, who["email"], name)
    audit.record(request, "api_key_made", who=who, detail={"name": name, "shown": token[:8]})
    return {"key": token, "name": name}


@app.delete("/api/v1/keys/{shown}")
async def revoke_key(shown: str, request: Request, who: dict = Depends(user)) -> dict:
    """Revoke one of the signed-in person's own keys: it stops working at once."""
    require_feature(who, "api")
    if who["sid"] == "api-key":
        raise HTTPException(403, "Sign in to the portal to revoke API keys")
    if not await run_in_threadpool(api_keys.revoke, who["email"], shown):
        raise HTTPException(404, "No such key of yours")
    audit.record(request, "api_key_revoked", who=who, detail={"shown": shown})
    return {"revoked": shown}


def super_admin(who: dict = Depends(admin)) -> dict:
    """The Access page's routes: an admin who may also manage roles (config/access.yml manage_roles)."""
    if not access.can(who, "manage_roles"):
        raise HTTPException(403, "Only the super admin manages roles")
    return who


@app.get("/api/v1/admin/roles")
async def roles(person: str = "", who: dict = Depends(super_admin)) -> dict:
    """The Access screen: every switchable feature (its name), the left menu they make (`menu`: groups, menus and their
    own pages, config/access.yml), and the menus of each role, each client in config/access.yml, and each person given
    menus of their own (the super admin's choice in cip_role_access, else what they inherit: shared/core/access.py
    inherited), plus `person` (an email typed on the screen) with what they inherit now. The super admin is not
    listed: they always have everything."""
    rules = access.rules()
    labels = rules.get("feature_labels") or {}
    chosen = await run_in_threadpool(access.managed_features)
    targets = [(role, "role", role) for role, said in (rules.get("roles") or {}).items() if said.get("permissions") != access.EVERYTHING]
    targets += [(f"client:{cid}", "client", c.get("name") or cid) for cid, c in (rules.get("clients") or {}).items()]
    people = {key for key in chosen if key.startswith("person:")} | ({f"person:{person.strip().lower()}"} if person else set())
    targets += [(key, "person", key.removeprefix("person:")) for key in sorted(people)]
    return {"features": [{"key": f, "label": labels.get(f, f)} for f in rules["features"]], "menu": access.tree(),
            "roles": [{"role": key, "kind": kind, "label": label, "features": got, "chosen": key in chosen} for key, kind, label in targets
                      if (got := access.choice(chosen[key]) if key in chosen else access.inherited(key)) is not None]}


@app.put("/api/v1/admin/roles/{role}")
async def save_role(role: str, request: Request, who: dict = Depends(super_admin)) -> dict:
    """Save the menus of a role ("analyst"), a client ("client:acme") or one person ("person:ana@acme.com") from the
    Access screen (cip_role_access, created on the first save). A person's choice beats their client's, which beats
    their role's (access.menus). Applies at once to the portal, the API and the MCP connector (signin.stale_before).
    Recorded in the access log."""
    role = role.strip().lower()
    if access.inherited(role) is None:
        raise HTTPException(404, "No such role, client or person to manage")
    body = await team.json_body(request)
    known = access.rules()["features"]
    features = [f for f in known if f in (body.get("features") or [])]   # only real features, in the catalogue's order

    def store() -> None:
        engine = get_engine("api_write")
        if "cip_role_access" not in inspect(engine).get_table_names():
            apply_sql(Path(__file__).resolve().parents[1] / "sql" / "010_role_access.sql", engine)
        # with the menus offered now: one added later gives what the menu it grows from gives (access.grown)
        with engine.begin() as conn:
            conn.execute(text("REPLACE INTO cip_role_access (role, features, updated_by, updated_at) VALUES (:r, :f, :b, :t)"),
                         {"r": role, "f": json.dumps({"on": features, "offered": known}), "b": who["email"],
                          "t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())})
    try:
        await run_in_threadpool(store)
    except Exception as exc:   # noqa: BLE001
        log.warning("Role %s not saved: %s", role, exc)
        raise HTTPException(503, ROLE_SAVE_FAILED)
    return applied(request, who, role, features)


def applied(request: Request, who: dict, role: str, features: list[str] | None) -> dict:
    """After the Access screen saved or dropped menus: this worker re-reads them at once, nginx stops trusting older
    "sees everything" cookies now (signin.stale_before), and the change is recorded in the access log."""
    access.menus_changed()
    signin.share_revoked()
    audit.record(request, "role_change", who=who, target=role, detail={"features": features})
    return {"role": role, "features": features if features is not None else access.inherited(role)}


@app.delete("/api/v1/admin/roles/{role}")
async def forget_role(role: str, request: Request, who: dict = Depends(super_admin)) -> dict:
    """Drop a client's or a person's own menus (the Access screen's "Use the inherited menus"): they get their
    role's, or their client's, again at once."""
    role = role.strip().lower()
    def drop() -> None:   # kept as "null" with its time, not deleted: every worker then sees access changed (stale_before)
        with get_engine("api_write").begin() as conn:
            conn.execute(text("UPDATE cip_role_access SET features = 'null', updated_by = :b, updated_at = :t WHERE role = :r"),
                         {"r": role, "b": who["email"], "t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())})
    try:
        await run_in_threadpool(drop)
    except Exception as exc:   # noqa: BLE001
        log.warning("Role %s not dropped: %s", role, exc)
        raise HTTPException(503, ROLE_SAVE_FAILED)
    return applied(request, who, role, None)


@app.get("/api/v1/admin/ask/quality")
async def ask_quality(who: dict = Depends(LOGS_PAGE)) -> list:
    """Ask CIP's check of each survey, newest first (etl/ask_quality.py after_publish, after every publish): how
    many of the questions people may ask about it Ask got right, and how its verified answers did."""
    return read_json(ask_model.LOGS / "ask-quality.json") or []


@app.get("/api/v1/admin/health")
async def health(who: dict = Depends(LOGS_PAGE)) -> dict:
    pool_info = {}
    try:
        p = get_engine("app").pool
        pool_info = {"size": p.size(), "checkedin": p.checkedin(), "checkedout": p.checkedout(), "overflow": p.overflow(),
                     "status": p.status()}
    except Exception:   # noqa: BLE001 — SQLite has no pool sizes
        pass
    return {"build": BUILD, "dashboards": len(STORE), "published": str(STAMP[1]) if STAMP else None,
            "serving_waves": SERVING[0] if SERVING else 0, "serving_built": str(SERVING[1]) if SERVING else None,
            "cached_results": len(RESULTS), "cached_mb": round(CACHED_BYTES / 2**20, 1), "catalogue": len(CATALOGUE.docs) if CATALOGUE else 0,
            "pool": pool_info, "audit_queue": audit.PENDING.qsize(), "revoked_sessions": len(signin.REVOKED),
            "ask_model": {**ask_model.status(), "questions_with_vectors": len(assistant.INDEX["index"].vector_keys) if assistant.INDEX["index"] else 0}}


@app.get("/api/v1/me")
async def me(who: dict = Depends(user)) -> dict:
    """{email, name, role, tier, client, features[], permissions[]}: role is super_admin, analyst or client; client is
    the organisation's id in config/access.yml (null for Coresight staff); features are what the tier includes;
    permissions what the role may do (shared/core/access.py can()), so the screens show the admin pages only to it."""
    return {"email": who["email"], "name": access.display_name(who["email"]), "role": who["role"],
            "tier": who["tier"], "client": who["client"], "features": who["features"],
            "permissions": sorted(access.permissions_of(who["role"]))}


@lru_cache(maxsize=1)
def _methodology() -> Payload:
    import yaml
    return to_payload(yaml.safe_load(METHODOLOGY.read_text(encoding="utf-8")))


@app.get("/api/v1/methodology")
async def methodology(request: Request, who: dict = Depends(user)) -> Response:
    """config/methodology.yml as JSON: {population: {default, study_types, families, ids}, panel, qualification,
    fielding, weighting ("none"), weighting_text, data_quality: [text], small_cells, significance} (all text)."""
    return send_payload(request, _methodology())


@app.get("/api/v1/admin/audit")
def audit_log(email: str = "", action: str = "", limit: int = Query(200, ge=1, le=2000), before: int = Query(0, ge=0),
              who: dict = Depends(admin)) -> dict:
    """The access log, newest first: {rows: [{log_id, ts, email, client, role, action, survey_id, target, detail,
    user_agent}], next: the `before` for the next page, or null}. Filter by email and action. Admins only."""
    where = " AND ".join(c for c, on in (("email = :e", email), ("action = :a", action), ("log_id < :b", before)) if on) or "1 = 1"
    with get_engine("app").connect() as conn:
        rows = [dict(r) for r in conn.execute(text(
            "SELECT log_id, ts, email, client, role, action, survey_id, target, detail, user_agent FROM cip_access_log"
            f" WHERE {where} ORDER BY log_id DESC LIMIT :n"), {"e": email.lower(), "a": action, "b": before, "n": limit}).mappings()]
    for r in rows:
        r["detail"] = json.loads(r["detail"]) if r["detail"] else None
    return {"rows": rows, "next": rows[-1]["log_id"] if len(rows) == limit else None}


@lru_cache(maxsize=4)
def _script_hashes(stamp: int) -> str:
    """CSP hashes of every page's inline scripts (the theme-before-paint one; Next.js's own), for this build of WEB."""
    pages = "".join(page.read_text(encoding="utf-8") for page in WEB.rglob("*.html"))
    return " ".join(sorted({"'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
                            for body in re.findall(r'<script(?: id="\w+")?>(.*?)</script>', pages, re.S)}))


@lru_cache(maxsize=4)
def _policy(stamp: int) -> str:
    return ("default-src 'self'; script-src 'self' " + _script_hashes(stamp) + "; style-src 'self' 'unsafe-inline';"
            " img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none';"
            " frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


POLICY_CHECKED = [0.0, ""]   # when the build was last looked at, and its policy


def policy() -> str:
    """The CSP for the current build of WEB; the build is looked at once a second, not on every request."""
    now = time.monotonic()
    if now - POLICY_CHECKED[0] > 1:
        try:
            stamp = (WEB / "index.html").stat().st_mtime_ns
        except OSError:
            stamp = 0
        POLICY_CHECKED[:] = [now, _policy(stamp)]
    return POLICY_CHECKED[1]


MAX_BODY = int(access.rules().get("max_body_kb", 1024)) * 1024


@app.middleware("http")
async def every_request(request: Request, call_next):
    """One middleware, not four (each BaseHTTPMiddleware layer costs ~10 % of a small request): refuse oversized
    bodies, time and log API calls, add the headers nginx adds (deploy/cip_headers.conf) for when the API is the
    front door (the tunnel), and set browser caching."""
    if request.method in ("POST", "PUT", "PATCH"):   # a body over max_body_kb (config/access.yml) is refused unread
        size = request.headers.get("content-length")
        if size is None and request.headers.get("transfer-encoding"):
            return failed(411, "Send the body with a Content-Length")
        limit = ingest.MAX_BYTES * 2 if request.url.path.startswith(ingest.router.prefix) else MAX_BODY   # two files
        if size is not None and (not size.isdigit() or int(size) > limit):
            return failed(413, f"The request body is larger than {limit // 1024} KB")
    start = time.perf_counter()
    response = await call_next(request)
    if fresh := getattr(request.state, "cookie", None):   # signin.user(): access changed since sign-in, same session
        response.set_cookie(signin.COOKIE, fresh, httponly=True, samesite="lax", secure=signin.https(request),
                            max_age=signin.SESSION_HOURS * 3600)
    duration_ms = (time.perf_counter() - start) * 1000.0
    headers = response.headers
    headers["Server-Timing"] = f"total;dur={duration_ms:.2f}"
    path = request.url.path
    if path.startswith("/api/") and duration_ms > 200:   # every request's time is in nginx's log (the dashboard reads it):
        # a line per fast request too cost 2.5 % of the API's CPU and an unbuffered write each to /home (5 Nov 2026)
        log.warning("[PERF-SLOW] %s %s took %.1f ms (status %d)", request.method, path, duration_ms, response.status_code)
    # a 304 ("you already have it") carries no content type, yet the browser applies its policy to the page it kept:
    # a page's 304 must get the page policy, or a reload is blocked (seen with the local server; nginx serves pages on Azure)
    html = headers.get("content-type", "").startswith("text/html") or (
        response.status_code == 304 and not path.startswith(("/api/", "/auth/", "/_next/")))
    # only a page runs scripts: everything else gets the short API policy, not the pages' ~4 KB list of script hashes
    headers.setdefault("Content-Security-Policy", policy() if html else "default-src 'none'; frame-ancestors 'none'")
    headers["X-Frame-Options"] = "DENY"
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "same-origin"
    if signin.https(request):
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if path.startswith(("/assets/", "/_next/static/")) and response.status_code in (200, 206, 304):   # content-hashed files never change
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif html:   # index.html names this release's assets: always revalidate it
        headers["Cache-Control"] = "no-cache"
    return response


class SinglePageApp(StaticFiles):
    """WEB as files. A deep link into the app (/app/w/412/crosstab; /w/412/crosstab in the Vite build) gets the app's
    page and its router picks the screen; anything else unknown gets the 404 page when the build has one.
    A file the build also gzipped (frontend/package.json postbuild) goes out gzipped, as nginx's gzip_static does on
    Azure: a wave's first visit was 1,539 KB without it, 3x the bytes (8 Nov 2026), on this server's own links."""
    async def get_response(self, path: str, scope):
        """The file or page for a path (file_or_page), swapped for its gzipped copy when the browser accepts gzip."""
        response = await self.file_or_page(path, scope)
        packed = Path(f"{getattr(response, 'path', '')}.gz")
        request_headers = Headers(scope=scope)
        if response.status_code != 200 or not packed.is_file():
            return response
        if "gzip" not in request_headers.get("accept-encoding", ""):
            response.headers["Vary"] = "Accept-Encoding"   # a shared cache keeps the plain and gzipped copies apart
            return response
        response = FileResponse(packed, media_type=response.media_type, stat_result=os.stat(packed),
                                headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        return NotModifiedResponse(response.headers) if self.is_not_modified(response.headers, request_headers) else response

    async def file_or_page(self, path: str, scope):
        """The file at a path; else the app's page for an /app/ deep link, the site's page, or its 404 page."""
        try:
            response = await super().get_response(path, scope)   # a build with 404.html gets it here, as a 404
        except StarletteHTTPException as exc:   # StaticFiles raises Starlette's 404, not FastAPI's
            if exc.status_code != 404 or path.startswith(("api/", "auth/", "assets/")):
                raise
            return await super().get_response("index.html", scope)
        if response.status_code == 404 and path.startswith("app/") and not Path(path).suffix and (WEB / "app").is_dir():   # a missing script stays a 404
            return await super().get_response("app/index.html", scope)
        return response


if WEB.exists():
    app.mount("/", SinglePageApp(directory=WEB, html=True), name="web")
