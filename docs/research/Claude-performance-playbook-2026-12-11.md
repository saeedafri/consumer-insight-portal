# Performance playbook: speed, caching, RAM/CPU and search

A checklist for making a web product fast and light on a small server. It is written for any product built from the
same parts as CIP (a Python API, a MySQL database, a data-load step that builds files ahead of time, a React screen
layer, nginx in front), and most of it transfers to other stacks. Section 10 records how CIP itself measured up
on 11 Dec 2026 and what was fixed.

Built 10–11 Dec 2026 by Claude from the best videos and posts on these subjects (30 YouTube talks and tutorials read
through their transcripts, Reddit threads with their top comments, TikTok and Instagram explainers), then checked
against CIP's code by five read-only auditors and an end-to-end test run. The techniques are written in our own words;
numbers are the speakers' own demo figures, not independent benchmarks.

## How to use it on another product

1. **Read section 9 first** (where the sources disagree), so you do not apply the weaker side of an argument.
2. **Audit one layer at a time** with the checklists in sections 2–8: each line says what the technique is, why it helps,
   and how to spot it in a codebase (a grep-able sign or a setting). Give each layer its own reviewer, working read-only.
3. **Confirm before fixing.** A finding counts only once someone has read the line of code it names; anything that is
   only "plausible" (an estimate, not a reading) is recorded but not changed.
4. **One test per fix** that fails without it, then the full test suite, a production build and a look at every screen at
   1600, 1440, 1280, 1024 and 390 px wide.
5. **Measure before and after** (section 8). Never load-test the live server; use a copy on another port.

## 1. How the sources were found (repeatable)

The search ran through treg (https://treg.to), a paid tool catalog the agent calls from the command line, with its
`doomscroll` skill (installed at ~/.claude/skills/doomscroll). The whole run, searches and 30 transcripts, cost about
$0.10.

- **Search each platform in parallel** with a few keyword phrases worded the way people title posts, matched to the
  product's stack ("FastAPI performance optimization", "MySQL query optimization indexes", "React performance
  optimization", "API caching Redis explained", "Python reduce memory usage pandas", "nginx caching performance"):
  `treg call treg.youtube.search.videos --method POST --data '{"q":"..."}'`, and the same for
  `treg.tiktok.search.videos` and `treg.instagram.search.reels`; `crawl4ai.hackernews.search.stories` for Hacker News.
- **Reddit:** sitewide keyword search returns off-topic front-page posts; search inside the right subreddits instead
  (`scrapecreators.x.v1-reddit-subreddit-search`, e.g. r/FastAPI, r/reactjs, r/mysql, r/Python, sort top), then read the
  best threads' comments (`scrapecreators.x.v1-reddit-post-comments`).
- **Snapchat:** treg has no Snapchat tool (checked 10 Dec 2026), so Snapchat was not covered.
- **Merge and rank** with the skill's `doomscroll.py` (engagement within each platform, reach, freshness), then judge by
  hand: keep first-hand results with numbers, drop promotion and engagement bait.
- **Read the content, not the titles:** fetch transcripts (`scrapecreators.x.v1-youtube-video-transcript`, ~$0.002 each)
  and turn them into the checklist below.

Line format: **technique** — why it helps — how to check a codebase — sources (keys in the Sources list at the end).

## 2. API (FastAPI, uvicorn, nginx in front)

- **Never make a blocking call inside `async def`** — a single sync DB or HTTP call freezes the only event loop for every request. Demo: an `async def` route on sync psycopg2, a 200 ms query, at 100 req/s, gave p95 of about 39 s with timeouts. The same route on asyncpg with a pool gave p95 of about 210 ms and no timeouts. — grep `async def` route and dependency bodies for `requests.`, `time.sleep`, `pymysql`, `mysql.connector`, sync SQLAlchemy `Session`/`engine.connect`, `pd.read_sql`, `open(`. Run once with `PYTHONASYNCIODEBUG=1` to log slow callbacks. — [Block] [15BP] [Corey] [Workers] [EuroPy]
- **With a sync driver, declare routes as plain `def`** — FastAPI runs them in a threadpool, so the loop stays free. Mixing `def` and `async def` per route is fine. — The rule per route: `async def` with sync I/O is a bug; `def` with sync I/O is fine; `async def` with only awaited I/O is fine. — [Corey] [15BP]
- **Declare routes with no I/O at all as `async def`** — this skips the threadpool hop: about +50% in his demo, and +15% in the Q&A (his two figures disagree). — Look for `def` routes that only compute small values or return constants. — [EuroPy]
- **Know the threadpool limit (40 threads by default)** — the 41st concurrent sync request waits in a queue. — grep `current_default_thread_limiter` / `total_tokens`. *On 1 vCPU, raising it adds no CPU; only raise it if the threads are waiting on I/O.* — [EuroPy]
- **Don't build the response model and then return it** — when `response_model=` is set, FastAPI validates the object a second time: +20–25% on a validation-heavy app. — grep for `return SomeModel(` in routes that also declare `response_model=`. Return a dict, or the ORM row. — [EuroPy] [15BP]
- **Use Pydantic v2** — its Rust core gave +265% on his validation-heavy benchmark. — Check `pydantic>=2` in requirements. grep `class Config:`, `orm_mode`, `.dict()` for leftover v1 idioms. — [EuroPy]
- **Install uvloop and httptools** — uvicorn only uses them if they are present; about +10% each. — Look for `uvicorn[standard]` in requirements, or `--loop uvloop --http httptools`. — [EuroPy] [15BP]
- **Write pure ASGI middleware instead of `BaseHTTPMiddleware`** — the latter costs time on every request and has had a bug where a background task blocks the next request. — grep `@app.middleware("http")` and `BaseHTTPMiddleware`. — [EuroPy]
- **Turn off uvicorn's access log when nginx already logs requests** — about +15%. — Check `--no-access-log` or `access_log=False`. — [EuroPy]
- **Faster JSON response class** — orjson gave about +5%; with Pydantic v2 it matters little. — grep `default_response_class=ORJSONResponse`. — [EuroPy] [BBG]
- **Create one connection pool at startup (lifespan) and reuse it** — this skips the connect and handshake cost on every request. — grep `create_engine(`, `connect(`, `create_pool(` inside handlers. Look for a `lifespan=` with `pool_size` / `pool_recycle` and the pool stored on `app.state`. — [BBG] [15BP] [Block]
- **Always release DB sessions** — leaked connections pile up and slow the database. — A `yield` dependency with `try/finally: session.close()`, or `async with`. grep `Depends(get_db)`. — [Arjan] [15BP]
- **Kill N+1 queries** — fetch parents and children in one query, or in two (`WHERE id IN (...)`), instead of one query per row. Reddit's routine usually found a tiny ORM query fired about 40,000 times per page, not the big report everyone blamed. — grep for `execute(`, `.query(`, `read_sql(` inside `for` loops; in async SQLAlchemy check `selectinload` vs lazy relationships. Count queries per request. — [BBG] [Corey] [R-mysql]
- **Paginate, and send only the fields the client draws** — less to serialize, transfer and parse. One TikTok claims about 100 bytes per result instead of whole records gave 10x the throughput. — Look for list endpoints with no `limit`/cursor, `SELECT *` behind JSON, and `response_model` carrying unused fields. — [BBG] [SF-payload]
- **Compress large responses at nginx, not in Python** — brotli compresses better than gzip. EuroPy saw no gain on small bodies, so this is for large JSON only. — In nginx: `gzip on; gzip_types application/json ...; gzip_min_length`, or `brotli on`. In the app: `GZipMiddleware` spends CPU per request. — [BBG] [EuroPy]
- **Keep upstream keepalive from nginx to the app** — this avoids opening a new TCP connection to uvicorn on every request. — `upstream { keepalive 20; }`, `proxy_http_version 1.1;` and `proxy_set_header Connection "";` (keepalive count is the speaker's figure). — [Nginx]
- **Move CPU-heavy work off the request path** — the route only enqueues and returns (8 jobs queued in 0.03 s). `BackgroundTasks` is only for small fire-and-forget work: no retries, and it is lost on a crash. — grep heavy pandas or model calls inside routes, and `BackgroundTasks` doing long jobs. — [Workers] [15BP]
- **Pick the worker count by measuring, not by formula** — the (2×cores)+1 rule is only a starting point. Measured on a CPU-heavy job: 1 worker 13.33 s, 4 workers 9.91 s, so far from linear. *Each worker is a full copy of the app in RAM.* — Check `--workers` / `-w` in the service file. — [15BP] [Workers] **DISAGREE**: the formula [15BP] vs measured non-linear gains [Workers]. The measured side is stronger. *On 1 vCPU, 1–2 workers.*
- **Rate-limit per client and per endpoint** — one noisy client can't starve a small box. — grep `slowapi`, or `limit_req_zone` in nginx. — [Arjan]
- **Async logging (log through a queue)** — only worth it at very high throughput; logs can be lost on a crash. — grep `QueueHandler`. — [BBG]

## 3. Database (MySQL 8 / InnoDB)

- **Find the slow query before adding an index** — slow log with a low `long_query_time` (0.2, or 0 on a copy), then `pt-query-digest` grouped by query shape, or `sys.statement_analysis` ranked by total latency. Two kinds of bad query: called far too often (15,000 calls for one page) and far too slow (5 calls taking 4 h 29 min in total). — Check `slow_query_log=ON`, `long_query_time` and `performance_schema=ON` in my.cnf. — [Hist] [R-mysql]
- **EXPLAIN every hot query and read the red flags** — `type=ALL` (full scan; fine on small tables), `Using filesort`, `Using temporary`, and rows examined far above rows returned (for example two million rows read to return fifty). — Keep a list of hot queries alongside their EXPLAIN output. — [Explain] [Hist] [R-mysql] [CS50]
- **EXPLAIN ANALYZE (8.0.18+) to compare estimated and actual rows** — a gap of orders of magnitude means a bad plan; run `ANALYZE TABLE` first. *It really executes the statement, DML included.* — `EXPLAIN FORMAT=TREE` / `ANALYZE`. — [Explain] [Hist] [R-mysql]
- **Index the WHERE and JOIN columns** — CS50: 0.084 s to 0.01 s on 400k movies. Short-form: 4.2 s to 3 ms on 5M rows (about 1,400x); about 4 reads instead of 10M checks. — Compare WHERE/JOIN columns against `SHOW INDEX FROM t`. — [CS50] [IdxBP] [SF-idx] [SF-btree] [SF-scale]
- **Order composite indexes by the leftmost-prefix rule: equality columns first, then the ORDER BY column** — the sort then comes from the index (3 plan steps became 2). A filter on the second column alone can't use the index. — Read `key_len` to see how much of the index is used. Look for `Using filesort` on `WHERE a=? ORDER BY b`. — [Explain] [IdxBP] [Hist] [SF-rightidx]
- **Covering indexes for hot reads** — no table lookup at all. CS50 went from 0.197 s to 0.004 s; Reddit went from 900 ms to 12 ms by adding one column to an existing index. — Look for `Extra: Using index`. — [CS50] [IdxBP] [R-mysql]
- **Keep predicates sargable: no functions or arithmetic on indexed columns** — `DATE(ts)=x`, `MONTH(col)`, `2*val<3` all force scans (demos on 100k and about 300k rows). Rewrite as ranges (`ts >= d AND ts < d + INTERVAL 1 DAY`), or add a functional index `((MONTH(col)))`. *MySQL has no partial indexes, so use a functional or composite index instead.* — grep SQL for `WHERE DATE(`, `YEAR(`, `MONTH(`, `LOWER(`, `CAST(`, and math on columns. — [Explain] [Hist] [R-mysql] [CS50]
- **Match types and collations on joined or compared columns** — implicit conversion silently disables the index. — Look for int vs varchar joins, mixed collations in `SHOW CREATE TABLE`, and numbers compared with string columns. — [R-mysql] [Hist]
- **Select only the columns you need** — `SELECT *` defeats covering indexes and moves extra bytes. — grep `SELECT \*`, including in `read_sql`. — [IdxBP] [R-mysql]
- **Use keyset pagination instead of deep OFFSET** — `LIMIT 100000,20` reads 100,020 rows. Use `WHERE id > :last ORDER BY id LIMIT 20` instead. — grep `OFFSET`, `LIMIT \d+,`. — [R-mysql] (comment)
- **Split an OR across different columns into a UNION of two indexed queries** — such an OR often can't use either index well. — grep `WHERE .* OR ` across columns. — [R-mysql] (comment)
- **Use a small, increasing primary key; avoid random UUID keys** — InnoDB stores rows in PK order, so random keys cause page splits, and every secondary index carries the PK. If you need UUIDs, use `UUID_TO_BIN(u,1)`. — Look for `CHAR(36)` or varchar PKs. — [Hist]
- **Never leave a table without a primary key** — InnoDB falls back to a hidden global 6-byte row id, which causes mutex contention. — `SELECT ... FROM information_schema.tables` left-joined to the PK constraints. Fix: `ADD COLUMN id ... AUTO_INCREMENT PRIMARY KEY INVISIBLE FIRST`. — [Hist]
- **Don't over-index** — every index adds a write: one INSERT into a table with six indexes is seven writes. Drop unused and duplicate indexes (check server uptime before trusting the "unused" list). — `sys.schema_unused_indexes`, `sys.schema_redundant_indexes`. — [IdxBP] [CS50] [Hist] [SF-idx] [SF-rightidx]
- **Make an index INVISIBLE before dropping it** — rollback is instant if a monthly query needed it. — `ALTER TABLE t ALTER INDEX i INVISIBLE`. — [Hist]
- **Histograms where an index isn't worth it** — better row estimates for skewed, unindexed columns (a full table scan became an index scan in the demo). This is not a lookup structure. — `ANALYZE TABLE t UPDATE HISTOGRAM ON c WITH 256 BUCKETS`; `information_schema.column_statistics`. — [Hist]
- **Prefix index or hash column for long strings** — a 10-character prefix halved the index size, but a prefix index can't cover a query. — `KEY (name(10))`, or a virtual hash column. — [Hist]
- **Reclaim space after large deletes** — deleting rows doesn't shrink the file (SQLite: 158 MB to about 100 MB after VACUUM). *MySQL: `OPTIMIZE TABLE`, which rebuilds the table, so run it off-hours.* — Compare `information_schema.tables.data_free` with the table size. — [CS50]
- **Keep transactions short and make updates atomic** — locks are held briefly. Use `UPDATE ... WHERE balance >= x` or `SELECT ... FOR UPDATE` instead of check-then-write. — grep for read-then-write without a transaction, and long ETL transactions. — [CS50]
- **Check whether the server itself is saturated before tuning SQL** — no query fix saves a box that is CPU-bound, waiting on disk, or queued behind other queries. — `top`, `iostat`, `SHOW PROCESSLIST`. — [R-mysql]

## 4. Caching (browser, nginx, app)

- **Cache in layers, nearest copy first** — browser (0 ms), CDN (about 20 ms), app cache (about 50 ms), database (about 200 ms), so 1,000 reads can reach the DB as 3. A CDN cut a Virginia-to-Australia round trip from 300–350 ms to 20–40 ms. — Map each response type to the layer that caches it. — [CacheSys] [RESTCache] [SDCache] [SF-layers]
- **Send expiry headers so the browser reuses files** — repeat visits skip the network. — nginx `expires` / `add_header Cache-Control`. *Use long `max-age, immutable` only for hash-named build assets, and `no-cache` for index.html.* — [CacheSys] [WebPerf]
- **ETag or Last-Modified with 304 responses** — an unchanged resource costs only headers. nginx can revalidate its own expired entries the same way. — grep `ETag` / `If-None-Match`; nginx `etag on` (the default for static files) and `proxy_cache_revalidate on`. — [RESTCache] [Nginx]
- **Cache-aside with a TTL as the default app cache** — a miss took 200 ms and a hit 2 ms in the reel; the video example used a 300 s TTL. — grep for get, then DB query, then set around reads: `setex`, `lru_cache`, `cachetools.TTLCache`. — [RESTCache] [SDCache] [SF-100x] [SF-12]
- **Build the cache key from every parameter that changes the response** — a missing parameter serves the wrong data; cookies or extra headers in the key fragment the cache. — Check key builders and `proxy_cache_key` for every query argument. — [RESTCache] [Nginx]
- **In-process cache for small, hot lookup tables, with a size bound** — fastest option, but each worker has its own copy, which can drift. LRU is the default eviction. — grep `lru_cache(maxsize=None)`, and module-level dicts that grow forever. — [SDCache] [SF-12]
- **Request-scoped caching** — reuse data within one request with no shared cache. FastAPI already evaluates a dependency once per request. — Look for the same lookup repeated across dependencies in one request. — [SF-reqcache] [15BP]
- **Choose an invalidation rule on purpose** — delete-on-write, a short TTL, or accept eventual consistency. Write-through means slower writes; write-behind risks losing data. — For each cached item, ask who deletes it when the data changes. — [RESTCache] [SDCache] [SF-12]
- **Protect against stampedes** — when a hot key expires, every request hits the DB at once. Fixes: one request rebuilds while the rest wait (coalescing or a lock), probabilistic early refresh, or a background refresh before expiry (for example at about 55 s of a 60 s TTL). — nginx `proxy_cache_lock on`; in the app, single-flight or refresh-ahead. — [SDCache] [Nginx] [SF-stampede] **NUANCE**: the reel says start with coalescing and skip mutex locks. nginx's `proxy_cache_lock` is coalescing, so the sources agree in practice.
- **nginx `proxy_cache` for shared GET responses** — the backend is never touched on a hit; up to about 10x fewer backend servers (vendor anecdote). — Any `proxy_pass` with no `proxy_cache`; check `proxy_cache_path ... keys_zone= max_size= inactive=` and `proxy_cache_valid`. — [Nginx] [CacheSys]
- **Serve stale content while updating in the background** — users get an instant answer, and backend errors are hidden. — `proxy_cache_use_stale updating error timeout http_500 http_502 http_503 http_504;` together with `proxy_cache_background_update on;`. — [Nginx]
- **Micro-cache dynamic responses for about 1 s** — only pays off under high concurrency (about 90% gain on a WordPress test, vendor figure). — `proxy_cache_valid 200 1s`. — [Nginx]
- **`proxy_cache_min_uses N`** — one-off URLs don't fill the cache disk. — The directive in the location block. — [Nginx]
- **Never cache per-user responses** — nginx obeys `Set-Cookie` and `Cache-Control: private`; overriding that can leak one user's data to another. — grep `proxy_ignore_headers`; check that authenticated routes send `private`. — [Nginx]
- **Precompute expensive aggregates** — materialized views or prebuilt tables, so requests read results instead of computing them. — Look for heavy GROUP BY or aggregate queries run per request. — [CacheSys]
- **Let the OS page cache and RAM do the work** — recently read files stay in memory. tmpfs is the only way to hold nginx's cache in RAM. — Check free RAM vs data size; `proxy_cache_path` on tmpfs only if disk IO is proven slow. — [CacheSys] [Nginx]

## 5. Python / ETL memory and CPU (pandas)

- **Use Parquet instead of CSV for data you read back** — 18 ms vs 3.91 s (about 200x) on the same file; it also keeps dtypes and can read only some columns. — grep `read_csv`/`to_csv` on intermediate or hot-path files. — [PdFast]
- **Load only the columns you need** — 71 MB became 8 MB when 2 of 50 columns were loaded. — `read_csv(` without `usecols=`, `read_parquet(` without `columns=`, `read_sql("SELECT *`. — [PdLarge] [PdFast]
- **Category dtype for low-cardinality strings** — about 4 MB became about 70 KB; a 38.1 MB frame became about 31 MB from one column. It doesn't help when most values are unique. — `df.dtypes == object`, `df.memory_usage(deep=True)`. *Without `deep=True`, string columns look the same size as small ints.* — [PdMem] [PdLarge] [PdFast]
- **Downcast numbers** — int64 to int8 took 550,000 bytes to 68,000; the frame went 24.8 to 18 MB, then 14.3 MB with float32. Smaller dtypes also speed up groupby and shrink Parquet files. float16 visibly changed values, so check precision. — `dtype=` in readers; `pd.to_numeric(..., downcast=)`; leftover `int64`/`float64` columns. — [PdMem] [PdLarge] [PdFast]
- **Store yes/no strings as bool** — the demo frame ended at about 7 MB after all casts, roughly a quarter of where it started. — Look for object columns holding 2 distinct values. — [PdMem]
- **Sparse dtype for mostly-empty columns** — only the non-NA values are stored (68k rows, about 13k non-NA). — Columns with a high `isna().mean()`. — [PdLarge]
- **Vectorize instead of looping** — about 319x faster than `iterrows` on 10k rows, about 10x faster than a plain Python loop. — grep `iterrows`, `itertuples`, `apply(..., axis=1)`, `for ... in df`. — [PdFast]
- **`Series.map(dict)` instead of `apply(lambda)`** — skips one Python call per row; about 7x in the demo. — grep `.apply(lambda`. *With NumPy aggregates, use `np.nanmax`/`np.nansum`, because pandas skips NaN and plain NumPy doesn't.* — [PdFast]
- **Join on the index instead of repeated column merges** — usually faster. — Repeated `merge(on=` with the same key → `set_index` + `join`. — [PdFast]
- **Generators for single-pass data** — no big intermediate lists in memory. — Large list comprehensions iterated once. *The same idea applies to files: `read_csv(chunksize=)` / `read_sql(chunksize=)`.* — [Py6]
- **Built-ins over hand-written loops** — `sum`, `max`, `sorted` run in C. — Manual accumulate or sort loops. — [Py6]
- **multiprocessing only for CPU-bound, independent work** — sidesteps the GIL. *On 1 vCPU there is no gain, only extra RAM per process.* — grep `Pool(`, `ProcessPoolExecutor`. — [Py6]
- **Cython, Numba, PyPy, Dask or Modin as a last resort** — each has compatibility costs (Dask has no exact median; PyPy is weak with C extensions). Benchmark both before switching. — [PdFast] [Py6]

## 6. Search (MySQL)

- **FULLTEXT index with `MATCH() AGAINST()` instead of `LIKE '%x%'`** — a leading wildcard can't use a B-tree index; full-text search is indexed and ranked by relevance. — grep `LIKE '%`, `LIKE CONCAT('%'`, `.str.contains(` used for search. — [FT1] [FT8]
- **The MATCH column list must equal the FULLTEXT index's column list** — an index on (title, body) can't serve a search on body alone, so add separate indexes. — `SHOW INDEX ... WHERE Index_type='FULLTEXT'` vs the MATCH lists. — [FT1]
- **Boolean mode for required, excluded and prefix terms** — `+word -word pre*` gives precise filters and prefix search. — `IN BOOLEAN MODE`. — [FT8]
- **Natural-language mode drops stopwords and short tokens** — short words silently return nothing. *InnoDB: `innodb_ft_min_token_size` (default 3). The 50%-of-rows rule and the "needs MyISAM" claim in [FT1] are outdated MyISAM behaviour; InnoDB has had FULLTEXT since 5.6.* — Check `innodb_ft_min_token_size` and the stopword table. — [FT1] **DISAGREE**: [FT1] is dated; [FT8] matches current MySQL.
- **Use `WITH QUERY EXPANSION` sparingly** — it widens recall but runs a second pass and is slower. — grep `QUERY EXPANSION`. — [FT8]
- **Prefix search with `LIKE 'abc%'` can use a normal B-tree index** — the leading characters are fixed, so the predicate is sargable. — `LIKE 'x%'` on indexed columns. — [FT8] [R-mysql]

## 7. Frontend / React (Vite, TanStack Query/Router)

- **Memoize only proven hotspots, or let React Compiler do it** — one unstable object or array prop breaks the whole memo chain, and custom comparators (`JSON.stringify`) can cost more than the render they save. — Count `useMemo|useCallback|React.memo`; look for `babel-plugin-react-compiler` in the vite config; look for inline `={[` / `={{` props going to memoized children. — [WrongWay] [SlowApp] [R-react] [Profiler]
  - **DISAGREE: "memoize everything" vs "profile first" vs "React Compiler".** The stronger evidence supports profile first, with the compiler as the default memoizer.
    - [Profiler] fixed an 806 ms commit to about 25 ms by finding the slow code, not by memoizing.
    - [SlowApp] showed compiler "memo" badges stopping list cards from re-rendering.
    - [WrongWay] says the compiler is "not perfect" and architecture matters more.
    - In [R-react], the claim that "memo overhead exceeds the renders saved" was challenged in the comments for having no measurements. The top replies say the compiler's memoization is a net win.
    - No source gives a controlled benchmark.
- **Count expensive renders, not re-renders** — cheap re-renders are harmless. Hide commits under 5 ms and chase the tall bars. — Profiler: rank by self time vs total time (1.9 ms self vs 22.6 ms total showed slow children). — [Profiler] [WrongWay] **DISAGREE**: [SlowApp] targets the most-rendered components. [Profiler] has the stronger, measured evidence.
- **Keep state close to where it is used; don't put frequently changing context near the root** — fewer components re-render on each change. — `createContext` providers wrapping `App` whose value changes often; `useState` lifted far above its readers. — [R-react] [WrongWay]
- **Pass children from above (composition)** — children don't re-render when the parent's state changes, with no memo needed. — Wrapper components that hold state and render heavy siblings inline. — [R-react]
- **Don't call setState inside effects, and avoid chains of effects** — a `setState` in an effect makes React throw away a render and restart. Three dependent effects means three renders for one user action. Derive the value during render instead. — grep `useEffect(` bodies containing `set[A-Z]`. The React 19.2 trace marks these as "cascading update". — [Tracks] [R-react]
- **Never define components inside components** — they remount on every render, not just re-render. — Nested `function X(` / `const X = () =>` returning JSX inside another component. — [R-react]
- **Stable keys** — `Math.random()` keys remount every row on each render. — grep `key={Math.random`, and `key={i}` on lists that reorder. — [R-react]
- **Mark non-urgent updates as transitions** — input stays responsive while heavy views re-render; with lazy routes, the old screen stays visible instead of a fallback flash. — grep `startTransition`, `useTransition`, `useDeferredValue`. — [Tracks] [Split] [R-react]
- **`<Activity>` to pre-render hidden UI at idle priority (React 19.2)** — the next tab or form is ready before the user opens it. — grep `<Activity`. — [Tracks]
- **Route-level code splitting first, then rarely used heavy components** — the first load ships less JavaScript. Don't lazy-load tiny components. — grep `React.lazy`/`lazy(`, `import(`, and `<Suspense` around the router outlet. Confirm in the DevTools Sources tab that chunks load on demand. — [Split] [SlowApp] [WebPerf] [R-react] **NUANCE**: in [SlowApp], bundle work (minify, removing unused deps, splitting) moved LCP from 28 s to 21 s. Data fetching and image priority gave the larger wins after that.
- **Analyze the bundle and delete unused dependencies** — 1.71 MB to 936 KB from build-only changes, ending at 395 KB raw / 139 KB gzip / 121 KB brotli. — `rollup-plugin-visualizer` in vite.config, `npx depcheck`, `build.minify`/`cssMinify`. — [SlowApp]
- **Don't fetch data in `useEffect` after render; load it in the route** — this removes the request waterfall: resource load delay 17 s to 7 s, LCP 19 s to 12 s. — grep `useEffect(() => { fetch`; check for TanStack Router `loader` + `queryClient.ensureQueryData`. — [SlowApp] [RQCache]
- **Cancel abandoned fetches** — no wasted work or out-of-order state when the user navigates away. — `fetch(` inside effects with no `AbortController`/`signal`. *TanStack Query passes `signal` to `queryFn`.* — [SlowApp]
- **Configure the TanStack Query cache** — revisits show cached data instantly and refetch in the background. `gcTime` (formerly `cacheTime`) defaults to 5 min. *`staleTime` defaults to 0, so every mount refetches; set it to match how often the data really changes.* — grep `new QueryClient(` `defaultOptions`, `staleTime`, `gcTime`, `placeholderData`/`keepPreviousData` on tabs and pagination. — [RQCache] [TSTabs]
- **Preload routes on intent** — code and data start loading on hover. — TanStack Router `defaultPreload: 'intent'`, `prefetchQuery`. — [SlowApp]
- **Virtualize long lists** — only visible rows render. — Look for `.map(` over hundreds of rows, and `react-window` / `@tanstack/react-virtual`. — [SlowApp]
- **Prioritize the LCP element** — LCP is good at 2.5 s or under and bad above 4 s. Priority hints plus a CDN took LCP from 12 s to 9.3 s, and 1.27 s with a warm cache. — `fetchpriority="high"` on the hero image, `loading="lazy"` below the fold, `<link rel="preload">` for critical CSS and fonts, WebP/`srcset`, few font files. — [SlowApp] [WebPerf]
- **Reserve space for media to avoid layout shift (CLS)** — content doesn't jump when images or charts load. — `<img` without `width`/`height` or `aspect-ratio`; `<video preload="metadata">`. — [WebPerf] [SlowApp]
- **Cut main-thread JavaScript for responsiveness** — lazy-load code, and move heavy computation to a web worker. FID is good at 100 ms or under. *INP replaced FID; INP is good at 200 ms or under.* — `new Worker(`, and long tasks in a Performance trace. — [WebPerf]
- **Latest-ref pattern for callbacks used in effects** — the effect stops re-running every time the callback identity changes. — Effects listing a callback prop in their dependency array. — [WrongWay] [SF-latestref]
- **Hoist pure helpers out of component bodies** — they aren't recreated each render (minor; the compiler handles it). — Formatting functions defined inside components. — [SlowApp]

## 8. Measuring and monitoring

- **Measure, change, then measure again, against a target number** — the [PdFast] speaker says his own guesses about the bottleneck are wrong about half the time. — Look for a benchmark script or recorded baseline next to each optimization. — [BBG] [Monitor] [PdFast] [SlowApp] [SDCache] [R-react]
- **Load-test at a fixed request rate and read p95, not the average** — the average hid a 39 s p95 in [Block]. — Look for a `k6` script or `locustfile.py`. *Never run it against the live instance.* — [Block] [EuroPy]
- **RED metrics per endpoint: rate, errors, duration** — shows which endpoint is slow and alerts on it. — A Prometheus `/metrics` endpoint plus Grafana, or *at minimum `$request_time` and `$upstream_response_time` in the nginx `log_format`*. — [SF-RED]
- **External synthetic checks of each endpoint every minute** — splits each check into DNS, connect, TLS, first byte and download, and alerts on downtime. Region tests showed the API was slow from far-away users. — An uptime checker hitting `/healthz` and key APIs. — [Monitor]
- **Python profilers** — cProfile or `%prun` for CPU, py-spy for sampling a live process, Memray for memory. Use asyncio debug mode to find calls that block the event loop. — Look for profiling notes and commands in docs or scripts. — [PdFast] [EuroPy]
- **MySQL query ranking** — slow log + `pt-query-digest`, or `sys.statement_analysis`, then `EXPLAIN ANALYZE` (see Database). *Trace by request too, so you catch N+1 patterns that per-query timing hides.* — [Hist] [R-mysql]
- **Benchmark hygiene** — repeat until timings settle (cold vs warm cache), test on production-like data volumes (plans flip when statistics drift), and use a production frontend build, not the dev server. — [Explain] [R-mysql] [SlowApp]
- **Check host saturation first** — CPU, IO wait and queueing; a perfect query won't save a saturated server. — `top`, `vmstat`, `iostat`, `SHOW PROCESSLIST`. — [R-mysql]
- **Watch the nginx cache hit ratio** — a low hit ratio means wasted disk and wrong keys. — Log `$upstream_cache_status`; add an `X-Cache-Status` header while debugging. — [Nginx]
- **React DevTools Profiler, set up properly** — turn on "record why each component rendered", hide commits under 5–50 ms, use the ranked view, compare self vs total time. — [Profiler] [SlowApp]
- **Chrome Performance panel with React tracks and throttling** — Scheduler and Components tracks show the priority of each update and who scheduled it. Use 6x CPU slowdown and Slow 4G with the cache disabled. — [Tracks] [Profiler] [SlowApp]
- **Lighthouse, Unlighthouse and the Web Vitals extension** — Unlighthouse audits every page in parallel and can run in CI; the Web Vitals extension logs the LCP element and the nodes causing CLS. — `npx unlighthouse --site <url>`. — [WebPerf] [SlowApp]

## 9. Where the sources disagree

| Topic | Side A | Side B | Stronger evidence |
|---|---|---|---|
| React memoization | Memoize everything by hand (common advice; Instagram interview reels) | Profile first; React Compiler as the default memoizer [Profiler][WrongWay][SlowApp][R-react] | B. The only measured fix (806 ms to about 25 ms) came from removing slow code. Claims that memoization has measurable overhead had no numbers (R-react comments). |
| Re-render count vs render cost | Attack the most-rendered components [SlowApp] | Only expensive renders matter [Profiler][WrongWay] | B, measured. |
| `async def` everywhere | `async def` is faster: +50% / +15% [EuroPy] | `async def` with a sync driver is a disaster: p95 39 s [Block][Corey] | Both are true. The deciding factor is the driver: with sync MySQL, use `def`. |
| Worker count | (2×cores)+1 [15BP] | Measured gains far from linear [Workers] | B, measured. |
| Compression | Compress payloads [BBG] | No gain on small bodies [EuroPy] | Both: compress large JSON at nginx only. |
| FULLTEXT engine | Needs MyISAM [FT1] | InnoDB, current behaviour [FT8] | B. [FT1] is outdated. |
| Code splitting impact | A main lever [Split][WebPerf] | A modest gain next to data loading and LCP fixes [SlowApp] | B, measured in one case study. |
| Stampede fix | Lock on rebuild [Nginx][SDCache] | Coalesce first, skip mutexes [SF-stampede] | Same thing in nginx (`proxy_cache_lock`). |


## 10. CIP on 11 December 2026: what the audit found and what was done

Five read-only auditors (API, MySQL, caching and nginx, data loads' memory and CPU, React screens) checked CIP against
sections 2–8; every finding below was confirmed by reading the line it names. A sixth agent ran the whole test suite, the
production build, every read-only API route and every screen at five widths. Five writers then fixed the confirmed
findings on separate files, each fix with a test that fails without it; two independent reviews (correctness, and
unneeded code) followed, and their findings were fixed too. Result: 1,079 tests pass, type-check and build clean, the
changed screens checked in a browser. Nothing was committed or deployed; see status/README.md.

Already in place before the audit (no change needed): prebuilt files for every screen, served by nginx pre-gzipped;
per-route code splitting and a lazy chart library; data asked from the HTML; nginx answer cache with
`proxy_cache_lock`, stale-while-updating and the published version in the key; hashed assets cached a year and
`immutable`, HTML `no-cache`; TanStack Query `staleTime` 5 min, no refetch on focus; one gunicorn worker on the one
core; the C MySQL driver and autocommit reads; bulk loads through `LOAD DATA`; no pandas row loops on large data;
every request-path query on a primary key or covering index; gzip level 6 for published files.

### Fixed

| Area | Finding (technique) | Change | Effect |
|---|---|---|---|
| Frontend | Activities & retailers downloaded all three tabs to show one (send only what is drawn) | One file per tab (`api/v1/weekly/<topic>/<tab>`, `config/weekly_topics.yml together:` for In store vs online), new route, nginx location shared with the topic's | First view 307 → 112 KB gzipped; Spending 34 → 4.5 KB; Sentiment 62 → 31 KB |
| Frontend | Home did not ask for its data with the page (load data with the route, not after render) | `layout.tsx` early-asks glance and the newest US book; Home's code preloaded instead of the Library's | Data starts with the HTML |
| Frontend | Trends, Compare, Audiences waited for the book before asking for the question file (request waterfall) | Wave from the list, code from the address | One round trip less on a deep link |
| Frontend | Weighting toggle re-downloaded the book and showed a loading screen | Weighted book built from the cached one (`structuredClone`, then weigh) | No request, no spinner (checked in the browser) |
| Frontend | 403/404 retried once | Not retried | 800 ms sooner to "not included" |
| Frontend | Ask redrew every earlier chart per keystroke; Cross-tabs redrew all tables per mouse move; Library filter re-rendered 553 rows per key; Logs search fetched per key (memoise proven hotspots, colocate state, `useDeferredValue`, debounce) | Memoised chart options; hover state in its own `HoverCard`; deferred filter; 250 ms debounce | Smooth typing and hovering |
| Frontend | Trackers fetched a week already in the history file | Week read from the cached history | One round trip less per week change |
| Frontend | Public pages scrolled sideways at 1024 px (found by the end-to-end run) | Header gap and padding below 1100 px | 0 px overflow at 1600–375 (checked) |
| API | Board deck and Logs workbook skipped the one-export-at-a-time guard (move CPU-heavy work off the request path) | Shared `build_export`: rate limit, export slot, thread | A burst of decks can no longer slow every page |
| API | gunicorn kept idle connections 2 s, nginx reused them for 60 s (upstream keepalive) | `--keep-alive 75` | No more POSTs failing as 502 "busy" after a pause |
| API | No single-flight: many misses for the same key each built it (stampede protection) | `BUILDING` futures in `cached_payload`, shielded | One build per key |
| API | Filtered sessions unzipped and hashed a prebuilt file on every request | Cached per file and its modification time | Work once per file version |
| API | Old published versions pinned in memory by caches keyed on version or Ask index (bounded in-process caches) | `_parsed_book` 128 → 16; caches cleared when a new Ask index is built | Memory freed after each publish |
| API | Logs refresh re-read ~28 MB of log tails every minute | Skips files whose size and time did not change | ~0.2–0.6 s of CPU a minute saved |
| API | Ask history parsed 300 JSON records on the event loop (no blocking work in `async def`) | Parsed in the thread that reads them | Loop stays free |
| nginx | No `gzip_vary`; proxied answers carried two `Cache-Control` headers | `gzip_vary on`; `proxy_hide_header Cache-Control` | Correct for shared caches and CDNs |
| Data loads | Fieldwork rebuilt every survey every 30 min while a survey is in field | `fieldwork.publish(only=…)`; survey.xml parsed once | ~146 s → seconds per check, ~100 runs a week |
| Data loads | Consumer Health workbook rebuilt by every publish (~450 MB peak) | Reused when no US weekly week, history load or rules changed; rows as lists, not 73-key dicts | Non-US publishes skip it |
| Data loads | Publish re-checked every wave; Census weights worked out 4× per wave; family wave list read per question file; question rows copied 3× | Gate checks rebuilt waves only; per-publish memo (64 entries); family list once; rows renamed in place | Less CPU, less memory, identical files (hash-checked) |
| Data loads | Ask quality check held two question indexes; retailers held every week's bitsets; dashboard histories held every board | `del index`; generator; history written per folder | Lower peak memory |
| Data loads | Cache warm-up after publish drove ~6,000 API requests at full priority | Rests 3× each request's time (~25% of the core) | Users keep the core |
| Data loads | Start-up restore ran at the API's priority | `nice -n 10` | Users keep the core after a deploy |
| Data loads | `normalise_text` called ~400k times per wave build | `lru_cache(65536, typed=True)` | ~1 s CPU per wave |
| MySQL | The 5-table answer join ran 4× per wave load | Cube copies its first temp table; serving uses one `WITH … UNION ALL` statement (EXPLAIN on staging MySQL 8.0.46: the CTE is built once) | Half the join work |
| MySQL | Two load-time queries relied on MySQL's hidden foreign-key index | `AND a.survey_id = …` uses `ix_answer_cover` | Index-backed by design |
| MySQL | Unused indexes `ix_agg_concept`, `ix_srv_concept`; cohort deletes and `kind` lookups unindexed (don't over-index; index the WHERE) | Dropped two, added `ix_agg_cohort`, `ix_record_kind` in sql/*.sql and `shared/core/schema_upgrade.py` | Cheaper writes, no full scans |

### Not changed, and why

- **Needs someone to run it:** the index changes reach a database only through `python scripts/init_db.py` (no deploy
  step runs it); run it on staging after the deploy, outside a load. On Azure (IT): `slow_query_log=ON`,
  `long_query_time=1`, then rank queries with `sys.statement_analysis` (section 3). scripts/perf_check.py imports a
  folder that no longer exists: fix or delete it (left for the user to decide).
- **Plausible only, not measured:** a 25 s statement timeout for the API process (nginx gives up at 30 s, MySQL at 180 s);
  raising the thread pool from 40; rewriting the last `@app.middleware("http")` as pure ASGI; logging through a queue;
  an `(email, action, ts)` index for Ask history; dropping `cip_answer`'s unused `answer_id` key and its hidden
  foreign-key index (needs `SHOW INDEX` first); the weekly report, logic and public facts routes still read their file
  per request.
- **Not worth it now:** a publish version in data URLs (one parallel 304 per file already); React Router beside Next's
  router (~30 KB, only if routes are reworked); React Compiler (section 9: profile first). The biggest remaining cost
  from India is distance (~240 ms a round trip to Central US): an edge cache (Azure Front Door) is the fix, with IT.
- **Snapchat** was not searched: treg has no tool for it.

## Sources

Long-form videos:
- [EuroPy] FastAPI expert performance tips (EuroPython): https://www.youtube.com/watch?v=7jtzjovKQ8A
- [BBG] ByteByteGo, 7 ways to 10x your API: https://www.youtube.com/watch?v=zvWKqUiovAM
- [Arjan] ArjanCodes, FastAPI for production: https://www.youtube.com/watch?v=XlnmN4BfCxw
- [Corey] Corey Schafer, sync vs async in FastAPI: https://www.youtube.com/watch?v=2JPDt-Jp6fM
- [Block] Blocking the event loop: https://www.youtube.com/watch?v=Ill8NYbU_wI
- [15BP] 15 FastAPI best practices: https://www.youtube.com/watch?v=kmJz8w5ij8Y
- [Workers] Workers, async and queues: https://www.youtube.com/watch?v=rbbrRWx-0xY
- [Monitor] Optimize and monitor APIs in production: https://www.youtube.com/watch?v=Y8FsB2wryjQ (mostly a Site24x7 demo)
- [Explain] MySQL EXPLAIN: https://www.youtube.com/watch?v=TukZd6LjeBc
- [IdxBP] Indexing best practices: https://www.youtube.com/watch?v=BIlFTFrEFOI
- [Hist] MySQL indexes and histograms: https://www.youtube.com/watch?v=6YsTyLmWCrc
- [CS50] CS50 SQL, optimizing (SQLite): https://www.youtube.com/watch?v=qa5-mKVSQHQ
- [FT1] MySQL full-text index: https://www.youtube.com/watch?v=EKM7BYEObLA
- [FT8] Full-text search, 8 things: https://www.youtube.com/watch?v=iD52IXoirfE
- [CacheSys] Cache systems: https://www.youtube.com/watch?v=dGAgxozNWFE
- [RESTCache] REST API caching strategies: https://www.youtube.com/watch?v=TV-xsNjbx_g
- [Nginx] NGINX caching best practices: https://www.youtube.com/watch?v=iNH6APQzIog
- [SDCache] Caching in system design: https://www.youtube.com/watch?v=1NngTUYPdpI
- [PdMem] Speed up pandas, dtypes and memory: https://www.youtube.com/watch?v=u4_c2LDi4b8
- [PdFast] Faster pandas, less memory: https://www.youtube.com/watch?v=d9YfwxuaylI
- [PdLarge] Large datasets, memory tips: https://www.youtube.com/watch?v=HNE0qHJ9A9o
- [Py6] Python blazing fast, 6 secrets: https://www.youtube.com/watch?v=YsOYMrBNGq8
- [Tracks] React performance tracks (React 19.2): https://www.youtube.com/watch?v=CclO4tPoebs
- [Split] Code splitting in React: https://www.youtube.com/watch?v=JU6sl_yyZqs
- [SlowApp] Fix a slow React app, an end-to-end framework: https://www.youtube.com/watch?v=AZ9i3eoyrnE
- [Profiler] Maximize React performance, a Profiler walkthrough: https://www.youtube.com/watch?v=Qwb-Za6cBws
- [WrongWay] The wrong way to optimize React (useless useCallback): https://www.youtube.com/watch?v=iFtF2jZX3uA
- [RQCache] React Query cache: https://www.youtube.com/watch?v=2TX8ojaSwF0
- [TSTabs] TanStack Query, tabs without spinners: https://www.youtube.com/watch?v=SbmVGUdvRA8
- [WebPerf] Fireship, ultimate guide to web performance: https://www.youtube.com/watch?v=0fONene3OIA

Reddit:
- [R-mysql] r/mysql, "How I actually debug a slow MySQL query, start to finish" (31 points, with comments): https://www.reddit.com/r/mysql/comments/1wdbl6z/
- [R-react] r/reactjs, "Most React performance advice is stuck in 2023" (237 points, 65 comments): https://www.reddit.com/r/reactjs/comments/1tjbf4a/

Short-form:
- [SF-stampede] Instagram, cache stampede, four fixes (98.6k views): https://www.instagram.com/reel/DYANfXqCYO0
- [SF-layers] Instagram, caching layers (1.97M views): https://www.instagram.com/reel/DaxjElvNDoV
- [SF-100x] Instagram, cache hit vs miss (574.6k views): https://www.instagram.com/reel/Db7KkcUJq_K
- [SF-reqcache] Instagram (12.4k) and TikTok (1.6k), request-scoped cache: https://www.instagram.com/reel/Df7kXM1gqr_
- [SF-idx] Instagram, index 4.2 s to 3 ms (39k views): https://www.instagram.com/reel/Da2_xcJEd3v
- [SF-btree] KodeKloud on Instagram (575k) and TikTok (177k), B-tree reads: https://www.instagram.com/reel/DfH6H10gr0S
- [SF-scale] Instagram, scaling a DB bottleneck by bottleneck (52.5k views): https://www.instagram.com/reel/DfXgR3OsdMz
- [SF-rightidx] Instagram, the right compound index (1.7k views): https://www.instagram.com/reel/DcZElDiv_KP
- [SF-RED] TikTok, FastAPI plus Grafana RED dashboard (725 views): https://www.tiktok.com/@visualstudiolearn/video/7706999911044091154
- [SF-payload] TikTok, send about 100 bytes per result (211 views): https://www.tiktok.com/@cs_motion_90/video/7705242846529539341
- [SF-12] Instagram, 12 caching ideas (861 views): https://www.instagram.com/reel/DerbGoWk6CL
- [SF-latestref] Instagram, latest-ref pattern (7.5k views): https://www.instagram.com/reel/DP340lOjOll

### Not read

- BHwzDmr6d7s (SQL execution order): https://www.youtube.com/watch?v=BHwzDmr6d7s. No caption track on scrapecreators or crawl4ai.
- lYh6LrSIDvY (indexing for dumb developers): https://www.youtube.com/watch?v=lYh6LrSIDvY. No caption track on scrapecreators or crawl4ai.

Unread leads (seen only as subreddit search titles, bodies not fetched):
- r/reactjs, "Running React Compiler in production for 6 months" (198 points).
- r/reactjs, "TanStack Table V9 compatible with the React Compiler" (198 points).
- r/FastAPI, "Is FastAPI really fast?" (73 points, 51 comments).
- r/mysql, "From 1.5TB to 130GB in a week, cold data cleanup" (33 points).
- r/Python, "Everything you need to know about pandas 2.0" (439 points), which covers the pyarrow backend.

