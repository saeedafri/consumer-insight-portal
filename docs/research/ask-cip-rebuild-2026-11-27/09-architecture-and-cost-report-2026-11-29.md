# Ask CIP with a small paid AI: architecture, build and cost report (29 Nov 2026)

For: Gemini's review, and the manager. It covers how the AI step in Ask CIP is built, how each part was implemented
and measured, what it cost in dollars on the OpenAI key, what still goes wrong, and whether Google Colab can help
improve it. It follows `07-ai-roadmap-architecture.md` (the approved plan) and `08-progress-report-p0-p3-2026-11-29.md`
(the step-by-step log).

**Ground rules for reading it:**
- Every number comes from a measured run, kept in the build session's scratch folder (`aitest/`, `baseline13/` to
  `baseline16/`). Estimates are marked as estimates.
- The report holds test scores, timings and dollars only. It quotes no survey results.
- No API key appears in this report.

**What we would like Gemini to check:** section 9 lists the specific questions.

---

## 1. Summary

**Status (29 Nov 2026, 21:18 IST):**

| Step | State |
|---|---|
| P0 honest scores | done |
| P1 plumbing | done |
| P2 AI on single questions | done |
| P3 AI writes plans for compound questions, three-way model check | done |
| Improvement round | done |
| P4 screen, per-person daily limit, health counters, docs | done, checked in a browser |
| P5 staging | code pushed to `stg-deploy` by the user (commits `44ba350a`, `2ef0528f`); staging `/healthz` returns 200; a live AI check on staging is next |

**Money:**
- **$0.48 spent on the OpenAI key** for all tests: $0.473 over 1,319 calls in the test harness, plus $0.002 over
  4 calls in the browser check. The cap set for tests was $1.90.
- **Estimated live cost: about $0.15-0.50 per 1,000 new questions.** A repeated question costs $0. A hard monthly cap
  ($3) and a per-person daily allowance (200 AI readings) stop it from running away.

**Result, all 868 test questions, current code:**

| | AI off | AI on (gpt-4o-mini) | Change |
|---|---|---|---|
| All 868 | 698 (80.4%) | **710 (81.8%)** | +12: 43 fixed, 31 broken; McNemar p 0.20, not significant |
| held-out-2 (30, compound questions) | 14 | **18** | +4, none broken |
| real staff questions (232) | 191 | **200** | +9 |

**In one paragraph:** the AI clearly helps compound questions ("among X, what share did NOT also do Y", "18-34s vs
55-and-overs", "either A or B"), which the old pattern rules could not read. On single questions it fixes some reader
errors and makes a few new ones, so it only reads the questions Ask's own reader is unsure of. gpt-4o-mini beat
gpt-5-nano and gpt-5-mini on our tests while costing less. The overall gain is real but small and not yet
statistically significant. The goal of 90-95% is not reached; section 6 lists the remaining misses by cause.

---

## 2. Architecture as built

### 2.1 Where it runs

| Item | Detail |
|---|---|
| Server | Azure App Service, 1 vCPU, 4 GB RAM (staging). |
| Local models | bge-small-en-v1.5 search model (~130 MB) and Ask's own trained reader (`models/ask-reader`, MiniLM, 23 MB). Both run on the CPU. |
| Paid AI | OpenAI `gpt-4o-mini` over HTTPS. This is the only network call Ask makes. It adds no RAM or CPU load on the server. |
| Figures | Always computed by our own code from the published survey files (`api/ask_figures.py`, `api/ask_engine.py`). The AI never writes a number. |

### 2.2 Request flow

```mermaid
flowchart TD
    Q[Analyst question] --> R[Fixed rules and the exact-repeat check]
    R -->|exact same question asked before| C1[Saved answer, $0]
    R --> S[Search: bge-small over 3,193 survey questions + 16,050 example asks + keywords]
    S --> RD[Reader: MiniLM picks a candidate and says how sure it is]
    RD -->|sure| F[Exact figures from published files]
    RD -->|unsure, page's check only| AI1[AI reading: gpt-4o-mini picks 1 of the candidates, strict JSON]
    Q -->|joining word: among, vs, than, not, either, both, 55-and-over, top N, each of the last| AI2[AI plan writer: gpt-4o-mini writes a plan, strict JSON]
    AI2 --> CHK[Fixed checks on the plan and on its result]
    CHK -->|fails| RETRY[One retry with the reason]
    RETRY -->|fails again| PAT[Old pattern rules write the plan]
    CHK -->|passes| ENG[Engine counts respondents week by week]
    PAT --> ENG
    AI1 --> G[Guard: AI pick must contain the question's subject word when the reader said none]
    G --> F
    F --> L[Templates lay out the answer: sentence, chart, table]
    ENG --> L
```

**Two answers per question on the page:**
- **The instant answer** (`quick=True`) never calls the AI. It returns in ~0.2-0.3 s.
- **The page's check** (`quick=False`) runs when the reader is unsure or the question joins things. The page shows
  "Checking survey questions…" and then one answer. If the check takes over 15 s, the instant answer is shown with a
  note saying so.

### 2.3 Components

| Stage | What it does | Code | Cost | Time (measured) |
|---|---|---|---|---|
| Rules | Fixed rules and the exact repeat of an earlier question | `api/assistant.py` (`normalised`, `ask`) | $0 | all five free stages together: the instant answer, median ~0.2-0.3 s |
| Search | Finds the nearest survey questions | `api/ask_index.py`, `api/ask_model.py` `embed` | $0 | (in the above) |
| Reader | Picks one candidate and says how sure | `api/ask_model.py` `read_pick` | $0 | (in the above) |
| AI reading (single questions) | Picks a candidate, the answers named, the kind of figure, the demographic, the period | `api/ask_model.py` `plan` | ~$0.0003 | ~1 s alone; median ~2.1 s for the whole answer |
| AI plan (compound questions) | Writes who is counted, among whom, which groups, which weeks | `api/ask_model.py` `write_plan`; `api/ask_plan.py` `ai_plan`, `from_ai` | ~$0.0005 | median ~3.2 s for the whole answer |
| Checks | Rejects plans that are malformed or give impossible results | `api/ask_plan.py` `from_ai`, `single_question`, `result_problems` | $0 | (in the above) |
| Engine | Counts respondents with bitsets, per week | `api/ask_engine.py` | $0 | (in the above) |
| Templates | Sentence, chart, table | `api/ask_layout.py` | $0 | (in the above) |

### 2.4 The two AI jobs

**Job 1: reading a single question** (`api/ask_model.py:441` `plan`)
- **Input:** a short instruction (~200 tokens, `SYSTEM`), the question, and up to ~14 candidates. Each candidate has
  its full wording, family, months asked and up to 25 answer labels (`describe_for_ai`), cut to 12,000 characters
  (~3,000 tokens) at most.
- **Output, strict JSON** (`SCHEMA`):

  | Field | Meaning |
  |---|---|
  | `q` | the candidate number, or null if none answers it |
  | `r` | a second candidate only if equally likely |
  | `a` | answer labels the user named, copied exactly |
  | `k` | share / count / top / trend / compare |
  | `g` | time grain |
  | `c` | demographic cut |
  | `p` | period |

- **Settings:** temperature 0, max 400 output tokens. Structured Outputs (`strict: true`), so the reply always parses.
- **After the reply:** the pick must be one of the listed candidates. Answer labels are kept only if they exist in that
  candidate.

**Job 2: writing a plan for a compound question** (`api/ask_model.py:552` `write_plan`, built by `api/ask_plan.py:434`
`ai_plan`)
- **When:** the question matches `MAY_JOIN` (`api/ask_plan.py:425`): among, vs, than, not, either, both, "and over",
  "-and-overs", Republicans/Democrats, top N, each of the last, who also, pooled, combined. The page's check only.
- **Input:**
  - `PLAN_SYSTEM`: ~1,000 tokens of rules plus two worked examples.
  - The seven demographic questions (gender, age, relationship, ethnicity, income, area, politics) placed first.
  - 14 candidates.

  The fixed opening is over 1,024 tokens, so OpenAI's automatic prompt caching bills it at half price on repeat calls.
- **Output, strict JSON** (`PLAN_SCHEMA`):

  | Field | Meaning |
  |---|---|
  | `compound` | false sends it back to the single-question path |
  | `op` | share / top / counts / chain (funnel) |
  | `ask` | what is counted: a condition |
  | `among` | the base group: a condition |
  | `groups` | compared groups, each `{name, cond}` |
  | `steps` | funnel steps, each `{say, cond}` |
  | `when`, `last_n`, `per` | which weeks; per week or pooled |
  | `test` | significance test wanted |
  | `say_among`, `say_ask` | the person's own words, used in the answer sentence |

  A condition is `{not, join: one/both/either, parts: [{ref, answers, any, low, high}]}`. Strict mode allows no
  dynamic keys, so groups are a list rather than a map.
- **Settings:** temperature 0, max 900 output tokens.
- **Translation** (`from_ai`): candidate numbers become each week's own question codes. Answer labels are matched to
  that week's labels. Relative weeks (latest, last N) become survey dates.

### 2.5 Checks on the AI's output (all free, all in code)

**Before running a plan** (`from_ai`):
1. Every ref and answer label exists.
2. An age condition has a range.
3. Compared groups come in twos or more.
4. "not / never / without" in the question needs a `not` in the plan.
5. A `not` the question never says is rejected (allowed with else, others, non-, except).
6. A named answer is never counted as "any answer". Possessives are read ("Walmart's" = Walmart).
7. Written funnel steps make a funnel.
8. Named answers win over "any".

**Routing back** (`single_question`): a plan that is really one question goes back to the single path:
- two answers of one question ("Walmart vs Target shoppers");
- a standard split drawn as made-up bands ("by generation").

**After running** (`result_problems`), on AI plans and pattern plans alike:
- no figures;
- an empty group;
- every share 100% (a group's share among itself);
- every share 0%.

**On failure:** one retry, sending the reasons back to the AI. If that also fails, the old regex pattern plan (`fill`)
answers.

**The single-question guard** (`api/assistant.py`): when the reader found no survey that asks the question and the AI
picks a candidate lacking the question's subject word, the reader's "no survey asks this" stands.

### 2.6 Cost controls, in order

| # | Control | Where | Effect |
|---|---|---|---|
| 1 | The instant answer never calls the AI | `quick=True` path | most page loads cost $0 |
| 2 | AI only for unsure single questions and joined questions | `api/assistant.py` around line 1702; `MAY_JOIN` | a sure reader is never second-guessed |
| 3 | Exact-repeat reuse of a saved answer | `normalised` in `api/assistant.py` | a repeated question costs $0. Only the same question: near-identical questions (cosine 0.92-0.996) had different right answers |
| 4 | Readings cache: the same model input is never paid twice | `logs/ask-readings.json`; `reading_key`, `write_plan` memo | repeats across people cost $0 |
| 5 | OpenAI prompt caching | fixed system text first, over 1,024 tokens | cached input billed at $0.075 per million tokens instead of $0.15 |
| 6 | Per-person daily allowance: 200 AI readings | `config/access.yml` `daily_limits.ask_ai`; `shared/core/access.py:234`; `api/main.py:776` | past it, Ask's own rules answer; the super admin is not limited |
| 7 | Per-minute limit: 10 checks a minute per person | `config/access.yml` `limits.ask_check` (existing) | stops scripted floods |
| 8 | Hard monthly cap | `CIP_ASK_BUDGET_USD` (default $3, temporary); `ready()` | past it, no call is sent until next month |
| 9 | Pause on refusal | `REFUSED`, 15 min after a 401 or 429 | a bad or empty key does not spam OpenAI |

**Price accounting** (`charge`, `api/ask_model.py:174`):

```
cost = ((tokens_in - cached) × input_price + cached × cached_price + tokens_out × output_price) / 1,000,000
```

It uses OpenAI's reported `prompt_tokens`, `completion_tokens` and `cached_tokens` for each call. An unknown model is
priced high ($1 / $4 per million) so the cap stays a cap.

### 2.7 When the AI fails

- **Network error, timeout (10 s), refusal or bad reply:** `reply_json` returns None, the call is counted as failed,
  and Ask's own rules answer. No error reaches the user.
- **Key missing, cap reached or paused:** `ready()` is false. No call is sent, and Ask works as it did before the AI.
- **Health:** the admin health report's `ask_model` block shows whether the AI is on, why it is off, this month's
  spend, and `calls_since_start` by kind (reading, compound plan, failed).

### 2.8 Staging configuration (temporary)

- IT cannot set the Azure app settings until Monday. At the user's request, `api/ask_model.py` has a `TEMPORARY_KEY`
  that wins over every environment variable, and the budget default is $3.
- The user pasted the key in `cip-stg` only. It is not in `cip-test`.
- **Undo on Monday:** empty `TEMPORARY_KEY`, set the default back to $0.50 (or keep $3 through the setting), and revoke
  this key at platform.openai.com. **The key stays in the repository's history after it is deleted, so revoking it is
  required, not optional.**

---

## 3. How it was implemented, step by step

Details, causes and per-question changes are in `08` section 3. In short:

| Step | What was built | How it was checked | Spend |
|---|---|---|---|
| **P0** honest scores | The held-out scorer counted a question right when the asked figure appeared anywhere, even only in the table. Now a single asked figure must be in the sentence (`scripts/ask_hard.py`, with a test). | AI-off baseline re-scored: hard 69, held-out-1 18, held-out-2 13 | $0 |
| **P1** plumbing | Full wording and 25 answers per candidate for the AI (the reader's line cuts wording at 90 characters; 2,034 of 3,193 wordings are longer). gpt-5 request settings. Cached tokens priced right (they were counted at full price). Exact-only reuse. One shared strict-JSON call (`reply_json`). | AI off: equal or better on every set (real 191 vs 188) | $0 |
| **P2** AI on single questions | Probes of 4 models on one question. Five routes scored on all 9 sets. The guard. | Route table in `08` section 3; chosen: unsure-only + guard, 704 of 868 | $0.27 |
| **P3** AI plans for compound questions | `PLAN_SCHEMA`, `PLAN_SYSTEM`, `write_plan`, `ai_plan`, `from_ai`, `result_problems`, retry and fallback | Held-out-2 rounds 14 → 16 → 18. Three-way check gpt-4o-mini / gpt-5-nano (low) / gpt-5-mini. Full re-score 707 | $0.20 |
| **Improvement round** | Extra-not check, `single_question`, pooled/combined reach the plan writer, result checks on pattern plans too | Full re-score: 710 AI on, 698 AI off | $0.007 |
| **P4** screen and limits | "Checking survey questions…" with one answer. The page accepts AI plans (it discarded them). Joined questions ask for the check. No "US or China?" ask-back on plans. Daily allowance. Health counters. API docs, What's new, CHANGELOG. | Browser check on a local server (port 8024, super admin): 3 compound questions matched their answer keys; no overflow at 1600, 1024 and 375 px; no console errors | $0.002 |
| **P5** staging | Patch applied to `cip-stg` (it matched exactly). Temporary key. Tests: cip-stg 809 passed, 22 skipped; Ask tests 120 passed after the key change. | `/healthz` 200 after the push | $0 so far |

**Test harness** (`aitest/run_ai.py`, scratch folder):
- Scores every set with the same scripts as the AI-off baseline (`miss_split.py`, `scripts/ask_hard.py`).
- Asks the top-level question as the page's check does (`quick=False`). Ask's own sub-questions keep their setting.
- One shared spend file with a hard stop.
- A cache of readings per model, so a repeated run costs $0.
- `--fake`: a stand-in AI with no network, to check the plumbing at $0.

**Test sets:**

| Set | Questions | Where from |
|---|---|---|
| golden | 161 | |
| fresh | 50 | |
| researched | 58 | |
| real | 232 | real staff questions |
| dev | 115 | |
| no-answer | 60 | questions no survey answers |
| hard | 132 | |
| held-out-1 | 30 | |
| held-out-2 | 30 | compound questions, written before P3 |
| **All** | **868** | |

**Significance:** McNemar's test on questions fixed vs broken between AI off and AI on.

**Code checks:** cip-test 834 tests pass; the frontend type-check is clean.

---

## 4. What it cost in dollars

### 4.1 Prices used (OpenAI list prices, US dollars per million tokens)

| Model | Input | Cached input | Output | Used for |
|---|---|---|---|---|
| **gpt-4o-mini** | 0.15 | 0.075 | 0.60 | **chosen, both jobs** |
| gpt-5-nano | 0.05 | 0.005 | 0.40 | probes, three-way check |
| gpt-5-mini | 0.25 | 0.025 | 2.00 | three-way check |
| gpt-4.1-nano | 0.10 | 0.025 | 0.40 | not available on this key |
| gpt-4.1-mini | 0.40 | 0.10 | 1.60 | not tested |

gpt-5 models also bill their hidden reasoning as output tokens. That is why the cheaper per-token gpt-5-nano cost more
per question than gpt-4o-mini in the three-way check (4.2).

### 4.2 Spend by test run (measured by our meter, from each run's `summary.json`)

| Run | Model | What | Calls | USD |
|---|---|---|---|---|
| p2-4o-mini-every-rest | gpt-4o-mini | AI reads every question, 7 sets | 639 | 0.1889 |
| p2-4o-mini-unsure | gpt-4o-mini | AI reads unsure questions only, 9 sets (mostly cached) | 3 | 0.0009 |
| p2-unsure-guard | gpt-4o-mini | + guard, 9 sets | 0 (all cached) | 0.0000 |
| p2-every-guard | gpt-4o-mini | every + guard, 9 sets | 0 (all cached) | 0.0000 |
| p3-4o-mini-h2 | gpt-4o-mini | plan writer, first pass, held-out-2 | 36 | 0.0161 |
| p3b-gpt-4o-mini-h2 | gpt-4o-mini | three-way check | 35 | 0.0161 |
| p3b-gpt-5-nanolow-h2 | gpt-5-nano (low) | three-way check | 56 | 0.0245 |
| p3b-gpt-5-mini-h2 | gpt-5-mini | three-way check | 50 | 0.0334 |
| p3-final | gpt-4o-mini | full score, 9 sets | 142 | 0.0694 |
| p3-improve1 | gpt-4o-mini | improvement round, 9 sets | 15 | 0.0071 |
| **Runs with a summary** | | | **976** | **0.3565** |
| Runs stopped before a summary | gpt-4o-mini | first P2 run (crashed after 2 sets, 14 replies cut at 160 tokens); first P3 full run (stopped on the harness bug, `08` #12); the probes (~$0.0005) | 343 | 0.1166 |
| **Test harness total** (`aitest/spend.json`) | | | **1,319** | **0.4731** |
| Browser check (P4, local server) | gpt-4o-mini | 3 compound questions + 1 retry | 4 | 0.0021 |
| **All work in this stretch** | | | **1,323** | **≈ 0.475** |
| Stand-in runs (`--fake`) | none | no network | — | $0 real |

**By phase:**

| Phase | USD |
|---|---|
| P2 | ≈ 0.27 |
| P3 | ≈ 0.20 |
| Improvement round | 0.007 |
| P4 | 0.002 |
| P5 | $0 so far |

**Three-way check, the same 30 compound questions:**

| Model | Score | Cost for the set | Per call | Median wait |
|---|---|---|---|---|
| gpt-4o-mini | 16 | $0.016 | $0.00046 | 3.2 s |
| gpt-5-nano (low) | 15 | $0.025 | $0.00044 (more retries) | 9.8 s |
| gpt-5-mini | 15 | $0.033 | $0.00067 | 4.1 s |

### 4.3 Cost per call (measured averages)

| Call | Average | Derived from |
|---|---|---|
| Single reading | **$0.0003** | 639 calls for $0.189 |
| Compound plan | **$0.0005** | three-way and final runs; includes retries |
| Repeat of any earlier input | **$0** | readings cache |

**Token sizes (estimate from these prices):**
- a single reading is ~1,500-2,000 tokens in and ~40 out;
- a plan is ~2,500 tokens in (~1,100 of them cached) and ~150-250 out.

### 4.4 What live use will cost (estimate)

**Assumptions:**
- At most one reading per new question, and a plan plus a possible retry for a joined one.
- Measured routing sends only unsure or joined questions to the AI.
- Exact repeats are free.

| New questions a month | Estimated cost | Within the $3 cap? |
|---|---|---|
| 1,000 | $0.15-0.50 | yes |
| 5,000 | $0.75-2.50 | yes |
| 10,000 | $1.50-5.00 | maybe; past $3 the AI pauses until next month and Ask's own rules answer |

**Worst case for one person:** 200 readings a day × ~$0.001 = ~$0.20 a day.

**Credit left on the $5 key:** about $4.5. That is $5 less this work's $0.48 and any staging use since the push. It does
not cover earlier use of the same key, if there was any; see 4.5.

### 4.5 What our meter does not cover

- **OpenAI's usage page is the authority** (platform.openai.com → Usage). Our meter adds up OpenAI's own token counts
  at list prices, so it should match within rounding. We have not compared the two.
- **The local development server's meter shows $0.58 over 4,249 calls for November.** All but the $0.002 browser check
  predates this work (earlier November tests). The meter counts calls to the free NVIDIA and Gemini models at $0, so
  not all of those calls were OpenAI calls. Whether that spend was on the same key shows only on OpenAI's usage page.
- **Staging keeps its own meter** (`logs/ask-spend.json` on the server). It starts at $0 and is shown in the admin
  health report.

### 4.6 Other resources

| Item | Amount |
|---|---|
| Colab in this stretch | none (halted by the user before P0) |
| Server RAM/CPU added by the AI | none measurable: one HTTPS call; the readings cache is ~400 bytes a reading (1,194 readings = 480 KB) |
| Time | P0 began ~17:35 IST; P3 scored 19:14; improvement round 19:45; P4 browser check 19:30-19:46; P5 patch ~19:57 |
| Live server :8000 | untouched |

---

## 5. Results in detail

| Set | AI off | AI on | Change |
|---|---|---|---|
| golden (161) | 159 | 155 | −4 |
| fresh (50) | 46 | 46 | 0 |
| researched (58) | 45 | 45 | 0 |
| real staff questions (232) | 191 | 200 | +9 |
| dev (115) | 99 | 101 | +2 |
| no-answer (60) | 56 | 53 | −3 |
| hard (132) | 70 | 72 | +2 |
| held-out-1 (30) | 18 | 20 | +2 |
| held-out-2 (30) | 14 | 18 | +4, none broken |
| **All 868** | **698** | **710** | **+12** |

**Speed:**

| Kind of answer | Time |
|---|---|
| Instant answer | unchanged, median ~0.2-0.3 s |
| New compound question with the AI check | median ~3 s, slowest ~14 s (includes a retry) |
| Repeated question | ~0.5 s |

**Where the gain and loss come from:**
- **Gains:** compound questions the pattern rules misread ("55-and-overs", "either … or", "did NOT also", strong
  Republicans vs strong Democrats). Real staff questions where the reader picked the wrong survey question (eating out,
  personal finances, TikTok Shop, categories cut back).
- **Losses:** the AI overrules the reader on judgement calls in golden ("top holiday retailers", "retail subscription
  programs"). It answers a few questions no survey covers from a nearby question (rent, trust in AI-written reviews).

---

## 6. What still goes wrong

| Kind | Examples | Likely fix | Spend to try |
|---|---|---|---|
| Judgement calls in answer keys | golden "top holiday retailers", "what do people buy on TikTok" | analyst review of the keys; some are not clear errors | $0 |
| Questions no survey covers | rent each month, trust in AI-written reviews | a stricter "none" rule; a simple word rule also refused right answers, so it was not kept | cents |
| Week-by-week and pooled plans | held-out-2 Y015, Y016, Y023 | clearer plan instructions and a check on `per` | cents |
| Stale answer keys | Y004, Y021, Y030 say "latest" and were written when 16 Nov was the newest survey; it is now 23 Nov | pin keys to fixed dates | $0 |
| Other held-out-2 | an example read as a filter (Y001), own vs household (Y009), funnel (Y013), spending breakdown (Y018), follow-up base (Y020), both (Y024), two-week test (Y027), a period not asked (Y028) | one at a time, by cause | cents each |
| Engine scope | compound plans run on the US weekly tracker only; annual and ad hoc studies use the old path | give the engine those surveys' ids | $0 |

**Measurement caveat:** held-out-2 was read question by question during this work, so it no longer counts as unseen.
The next honest score needs 30-60 new real staff questions with fixed survey dates that nobody has tuned on.

---

## 7. Mistakes and errors in this stretch

The full table, with causes and fixes, is in `08` section 5 (17 items). The ones that cost money or trust:

| # | What happened | Cost | Fixed by |
|---|---|---|---|
| 1 | The roadmap named gpt-5-nano before a probe; at minimal reasoning it misread a plain question | $0.0005 | model chosen on measured probes |
| 2 | 14 of 147 replies cut off in the first P2 run (160-token limit) | ~$0.004, run stopped | limit 400 |
| 3 | The harness sent Ask's own sub-questions to the AI | a few cents; P2 numbers approximate | top-level question only; all re-scored |
| 4 | Totals first written 100 too low (604/598 for 704/698) | none | corrected in 07, 08 and the status file |
| 5 | An early draft credited the AI with a fix made by exact-only reuse (Y022) | none | traced run by run |
| 6 | The page threw away AI-written plans, and compound questions never asked for the check | none (found in P4) | fixed in P4 |
| 7 | With market "Both", every compound answer was replaced by a "US or China?" ask-back (pre-existing for pattern plans too) | none (found in the browser check) | fixed in P4 |
| 8 | **The OpenAI key is in the `stg-deploy` history** (temporary, at the user's request, as IT is away) | security risk until revoked | revoke on Monday after IT sets `OPENAPI_KEY` |

**Known limits, marked in the code:**
- The spend file uses a thread lock, not a cross-process lock. Two workers writing at the same moment can each miss
  the other's last call.
- The daily allowance and the refusal pause are kept per worker, in memory. With N workers, a person can get up to
  N × 200.
- Both are acceptable at today's scale and cost. A shared store is the upgrade if it matters.

---

## 8. Can Colab help improve it?

**Short answer: yes, in one place: retraining Ask's own small reader. It cannot help by running the AI, and cost is no
longer a reason to use it.**

### 8.1 What Colab cannot do here

- **Serve answers.** Colab is a notebook session, not a server: it stops when idle and has no fixed address. Answers
  must come from the Azure server.
- **Replace gpt-4o-mini with an open model on our server.** A 0.5-1.5B model fine-tuned in Colab would run on 1 vCPU at
  roughly 5-15 tokens a second (estimate). A ~200-token plan would take 15-40 s and use 0.5-1.5 GB of the 4 GB RAM. The
  AI costs ~$0.0005 a plan, so there is nothing worth saving.
- **Write training data with a free open model, as in v10.** The v10 run with Qwen on Colab failed on output layout and
  quality. Earlier big-model teachers (Qwen2.5-14B, 32B) scored worse than today's reader (`06` section 5.1).

### 8.2 Where Colab can help

| Option | What | Colab | OpenAI spend (estimate) | Expected gain | Risk |
|---|---|---|---|---|---|
| **A. Distil gpt-4o-mini into Ask's reader** | gpt-4o-mini reads new questions (written ones, or the real staff log), and its picks become labels. Train the 23 MB reader on them in Colab (L4, ~30-60 min). | 1 L4 run | $0.30-1.20 for 1,000-4,000 readings, half price with OpenAI's Batch API (results within 24 h) | more questions answered right instantly, fewer AI calls, faster pages | P2 showed the AI reading every question is worse on golden (152 vs 159), so labels need filtering: keep only those where the AI and a checked rule agree, or where the reader was unsure |
| **B. gpt-4o-mini writes the training questions v10 wanted** | ~10-29 analyst-style questions for each of the 3,193 survey questions. Strict JSON, so v10's layout failure cannot happen. Then retrain in Colab. | 1 L4 run | about $0.45 (10 per question) to $1.20 (29 per question) with the Batch API | the v6 recipe (the reader learning a strong teacher's picks) gave today's reader; this repeats it with a better teacher | v1-v9 improved practice scores without moving Ask's own score; needs an unseen test first |
| C. Fine-tune the search model on hard negatives | | 1 run | $0 | small: the needed question was already in a part's top 10 for 124 of 126 compound plans | low value now |
| D. A reranker | | — | — | v4 tried it: +44 ms, +93 MB, no gain | not recommended |

### 8.3 Recommendation on Colab

1. **First, a fresh unseen test set** (30-60 real staff questions with fixed dates, analyst-checked keys). Without it,
   no training can be judged. That was the main lesson from v1-v9: practice scores rose while Ask's own score did not.
2. **Then option B, then A,** in one notebook that:
   - keeps raw output;
   - stops after the first batch if anything is wrong;
   - was dry-run on the Mac with messy stand-ins.

   Batch API spend is capped at $1.50 and needs the user's yes before it starts. The new reader is installed only if it
   beats today's on the unseen set with no set worse.
3. **Expected result (estimate, not measured):** a few more questions right on the instant path, and a lower share of
   questions needing the AI. It will not by itself close the gap to 90-95%. Section 6's causes are mostly answer keys,
   plan instructions and scope, which need no GPU.

---

## 9. Questions for Gemini's review

1. **Model choice:** gpt-4o-mini beat gpt-5-nano (low) and gpt-5-mini on 30 compound questions (16 vs 15 vs 15). Is
   a 30-question three-way check enough? Is there a model at a similar price worth testing, for example gpt-4.1-mini or
   Gemini Flash-Lite through its OpenAI-compatible endpoint?
2. **Routing:** AI reads only unsure single questions, because reading every question scored lower (693 vs 698). Would
   another signal (the reader's margin between its top two picks, or how far apart the search scores are) route better?
3. **Plan format:** is the condition format (`not`, `join`, `parts`) expressive enough? Week-by-week and pooled plans
   are still wrong (Y015, Y016, Y023).
4. **Checks:** what other free check after running would catch misreads? For example, a group's base below 30, or a
   share outside the range of its parts.
5. **Single-question losses:** the AI loses 4 golden and 3 no-answer questions. Is there a better guard than "the
   reader's none stands when the AI's pick lacks the subject word"?
6. **Caching:** exact-repeat reuse only, because near-identical questions had different right answers. Is there a safe
   middle ground, such as reuse when the normalised question and the picked survey question both match?
7. **Cost projection:** do the assumptions in 4.4 look right for a team of analysts?
8. **Colab:** is option B then A (section 8) the right order, and is filtering the AI's labels before training enough
   to avoid teaching the reader the AI's judgement-call errors?
9. **Significance:** +12 of 868 has p 0.20. What size of fresh test set would show a real difference of this size?

---

## 10. Plan from here

| Step | What | Spend | Gate |
|---|---|---|---|
| Now | Check the AI is on in staging (health report), ask a few questions including compound ones | cents | the user's word that the deploy finished |
| Monday | IT sets `OPENAPI_KEY` and `CIP_ASK_BUDGET_USD`; empty `TEMPORARY_KEY`; revoke this key | $0 | IT |
| Next | Fresh unseen test set (30-60 real staff questions, fixed dates); analyst review of disputed and stale keys | $0 | analyst time |
| Then | Plan-writer fixes for week-by-week and pooled plans; engine survey ids beyond the US tracker | cents | measured on the fresh set |
| Optional | Colab options B and A (section 8) | ≤ $1.50 OpenAI + 1-2 L4 runs | the user's yes; beats today's reader on the unseen set |

---

## 11. Files changed

| File | What |
|---|---|
| `api/ask_model.py` | full wording for the AI; prices with cached tokens; `reply_json`; readings cache; the plan writer (`PLAN_SCHEMA`, `PLAN_SYSTEM`, `write_plan`); health counters; `TEMPORARY_KEY` and the $3 default (staging only, to undo) |
| `api/ask_plan.py` | `plan_weeks`; `ai_plan`, `from_ai`, `single_question`, `result_problems`; the AI plan first on the page's check, then the pattern plan, both checked |
| `api/assistant.py` | AI only for unsure questions (`AI_EVERY` switch); exact-only reuse; the reader's-none guard; "latest" in the old-study guard; joined questions ask for the check |
| `api/main.py`, `shared/core/access.py`, `config/access.yml` | the daily AI allowance |
| `frontend/src/screens/Ask.tsx` | one answer after "Checking survey questions…"; AI plans accepted; the instant answer after 15 s with a note |
| `scripts/ask_hard.py` | honest scoring |
| `tests/test_assistant.py`, `tests/test_ask_hard.py`, `tests/test_access.py`, `tests/test_ask_v10.py` | a test for each change (cip-test: 834 pass) |
| `docs/API.md`, `frontend/src/screens/ApiGuide.tsx`, `docs/CHANGELOG.md`, `frontend/src/screens/WhatsNew.tsx`, `status/README.md` | docs, same words in each pair |
