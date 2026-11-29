# Gemini's review of report 09, checked point by point (30 Nov 2026)

For: the user and Gemini. Gemini reviewed `09-architecture-and-cost-report-2026-11-29.md` and the code, and proposed 13
changes in four parts. Each claim was checked against the code, and measured where a measurement could settle it. Each
one that held up was built, with a test that fails if it breaks.

**Ground rules:**
- Test scores, timings, memory and dollars only. No survey results.
- Nothing committed or pushed. The live server on :8000 was not touched.

---

## 1. Summary

**Of Gemini's 13 proposals (25 separate claims):**

| Outcome | Claims |
|---|---|
| Right, and built | 1, 3a, 5, 6a, 7, 9a |
| Measured and rejected | 8b ONNX arena off: +100-240 MB of RAM. 8c float16: search 20× slower. 11a skip rule overrides: 707 vs 710. 13a more routing to the AI: 703 vs 710. 13b gpt-4.1-mini plans: 712 vs 710, not significant, 2.7× the cost per plan. |
| Wrong, shown by the code | 3b, 3c, 4, 7b, 9c (cost), 10b |
| Already there | 9b, 11b |
| True, but not now | 2 (the user's choice, Monday), 6b, 6c, 8a, 8d, 10a (the fix), 10c, 12, 13c (waiting for analysts) |

**A second-reader review of the built changes found more, now fixed:**
- **Thread cap:** a cap of 20 questions in hand per worker. Without it, questions waiting to take their slot back could hold every thread.
- **Allowance:** checked before answering. A person past it gets the quick answer and its own cache, so no answer made without the AI is kept for everyone else.
- **Pooled split:** a pooled plan with a standard split no longer goes back to the single path.
- **Tests:** the provider keys, and any key written in code, are blanked in every test.

**Accuracy:**
- AI on: 710 of 868 (81.8%), unchanged. AI off: 698.
- None of the measured accuracy proposals raised the score, so the 90%+ Gemini predicted is not reached.
- Y016 is now answered pooled over the newest four surveys. Its answer key pins the four weeks ending 16 Nov, written before the 23 Nov survey. On the key's own weeks, the engine matches all 29 held-out-2 keys.

**What changed for people using Ask:**
- One request per question.
- No "busy" refusal while someone else's question waits on the AI.
- The allowance counts only real AI calls.
- The AI's saved readings survive the weekly publish.

**Money:** $0.34 this round. That brings all work on the key to about $0.82 of the $5.

---

## 2. Every claim, checked

**Verdicts:**
- **Right:** the claim held and the change was built.
- **Partly right:** some of it held; the part that held was built.
- **Wrong:** the code or a measurement shows otherwise.
- **Not now:** true, but not worth building yet, or the user decided otherwise.

### Part 1: correctness

| # | Gemini's claim | Verdict | Evidence | Action |
|---|---|---|---|---|
| 1 | `test_a_question_too_close_to_call_asks_which_was_meant` fails when an OpenAI key is in `.env` | **Right** | Reproduced. The cause: the AI budget default was raised to $3 for staging, so the local key switched the AI on inside tests. | All OpenAI key names are blanked for every test (`tests/conftest.py`), not only for this one test |
| 2 | Remove `TEMPORARY_KEY` now | **Not now** | The user asked for it until IT sets the Azure setting on Monday. In cip-test it is empty. | Removed on Monday, and the key revoked |
| 3a | `needs_plan()` throws away paid pooled plans (Y016) | **Right** | "Over the last four surveys pooled…" got a valid AI plan, which was then dropped; the single-question path answered from every survey since 2019. | Pooled plans over 2+ weeks now run (`api/ask_plan.py` `needs_plan`), with a test |
| 3b | It also drops multi-week plans ("each of the last", Y023, Y030) | **Wrong** | `needs_plan` already runs a group across several weeks. Y023 and Y030 fail for other reasons: an all-100% result, and a stale answer key. | — |
| 3c | `plan_weeks` should follow `when`, and the prompt should list the 8 newest dates "so the AI never guesses dates" | **Wrong** | The AI never writes a date. `when` is relative (named, latest, last N), and code turns it into survey dates (`from_ai` → `plan_weeks`). | — |
| 4 | Reuse by `normalised(subject)` leaks answers, including private client studies | **Wrong** | The reuse picks only which survey question to use. The question's own names and groups must match (`same_names`, `same_groups`), and figures are computed fresh. Reuse is dropped when the person cannot see that survey (`visible.isdisjoint`, `api/assistant.py`). | — |
| 5 | The daily allowance is spent by free answers | **Right** | `spend_today` ran before any cache was checked, so a repeat from the saved readings cost one of the 200. | Only a paid OpenAI call spends it now (`api/ask_model.py` `reply_json`), with a test |

### Part 2: speed, memory, many users

| # | Gemini's claim | Verdict | Evidence | Action |
|---|---|---|---|---|
| 6a | `ASK_SLOTS = 2` is held through the 1-14 s OpenAI wait, so a third person gets HTTP 503 while the CPU is idle | **Right** | Reproduced in a test: with one slot and a 0.5 s fake OpenAI wait, the second question got 503. | The slot is freed while OpenAI answers and taken back after (`api/main.py` `free_slot`, `api/ask_model.py` `call`). The same test now answers both. |
| 6b | Check the answer cache before taking a slot | **Not now** | After 6a a slot is held only for CPU work (median ~0.09 s, 95th percentile ~0.3 s, measured), so a cached repeat waits at most that. | — |
| 6c | In-flight de-duplication (20 people asking the same question at once) | **Not now** | Identical questions at the same moment are rare. The readings cache already makes the second one free. | — |
| 7 | The page sends two requests per AI-checked question and runs the local models twice | **Right** | The page asked `quick: true`, hid that answer, then asked again with `check: true`. | One request (`frontend/src/screens/Ask.tsx`). The look is unchanged: the question, then "Checking survey questions…", then one answer. |
| 7b | The page throws away corrected answers (`Ask.tsx:347`) | **Wrong** | It kept the quick answer when the check came back without an AI reading, which is the same answer. The code is gone now anyway. | — |
| 8a | Move readings, plans, spend and limits to SQLite | **Not now** | The readings file is capped at 20,000 entries (~3 MB) and is 156 KB today. The per-worker spend and limits are marked as known limits in the code. | Revisit when the file nears its cap or staging runs several workers |
| 8b | Turn off ONNX Runtime's memory arena to keep RAM flat | **Wrong** | Measured on 300 real questions, run twice each way: arena on peaked at 527-532 MB; arena off at 645-705 MB and still growing. Speed was the same (median 87 ms). | — |
| 8c | Keep the question vectors in float16 to save ~13 MB | **Wrong trade** | NumPy has no fast float16 matrix product: one search took 8.4 ms instead of 0.4 ms. Converting per query makes a 25 MB copy every time. | — |
| 8d | Pre-load the 15 most-asked count files at start | **Not now** | No measurement shows file decompression slowing answers. | — |

### Part 3: OpenAI cost

| # | Gemini's claim | Verdict | Evidence | Action |
|---|---|---|---|---|
| 9a | The weekly publish wipes the AI's saved readings: the cache key holds each candidate's wave count and months | **Right** | `describe_for_ai` writes "(268w 2020-03 to 2026-11 …)". Each publish changes it for every weekly question, so every reading and plan with one among its candidates was paid for again. | Readings and plans are kept by their line without the waves and months (`api/ask_model.py` `lasting`), with a test |
| 9b | Save compound plans so a re-run after a publish costs $0 | **Already there** | Plans are saved in the same readings file, with relative weeks. With 9a they now survive the publish. | — |
| 9c | Make the single-reading instruction longer than 1,024 tokens to unlock prompt caching | **Wrong on cost** | Caching discounts only the fixed opening. That instruction is ~200 tokens; making it 1,024 adds ~800 tokens to every call. Even at the cached half price, that costs more than it saves. | Not built, as its reason was cost. Two "none" examples might still help the 3 no-answer losses; testing them means re-reading every question (~$0.15). |

### Part 4: accuracy

| # | Gemini's claim | Verdict | Evidence | Action |
|---|---|---|---|---|
| 10a | Follow-up questions asked of a subgroup cause Y001 and Y020 | **Diagnosis right, fix misplaced** | Both were answered from a follow-up asked of a subgroup ("of those asked"). But both are single-question answers, not plans, so the proposed check in `result_problems()` would never see them. | Not built: needs each candidate's share of respondents in the AI's line, which changes every prompt and must be measured on a fresh test set |
| 10b | Monotonicity check (both ≤ each part, either ≥ each part, funnel never rising) | **Wrong** | These cannot fail: the engine counts both/either/funnel from the same respondents' answers. | — |
| 10c | Duplicate-group check; a `base` field in the plan | **Not now** | No case of either in any test set. | — |
| 11a | Skip the rule overrides when the AI picked the question | **Wrong (measured)** | All 868 questions, from cached readings ($0): 707 vs 710, 4 fixed and 7 broken. Without the overrides, the AI's picks lost trends ("Online grocery buying trend", "Dining out trend by quarter") and the weekly retailer list for "Temu or Shein" (4 questions). The overrides exist for exactly these. | Overrides kept |
| 11b | Show "Did you mean A or B?" | **Already there** | The AI's second choice (`r`) is shown first as "did you mean", and a question too close to call returns `mode: choose` with the choices. | — |
| 12 | Run plans on annual, ad hoc and China surveys, not only the US weekly tracker | **Right, not now** | A real limit, listed in 09. No test question needs it, so the gain cannot be measured. | Next, with test questions for those surveys |
| 13a | Route more questions to the AI: the reader's lead < 3.0, the reader disagreeing with the search, or "not / like / personal" in the question | **Wrong (measured)** | 703 vs 710: 4 fixed, 11 broken (McNemar p 0.12), $0.0013. The same pattern as sending every question to the AI in P2: the AI overrules a right reader ("Are people worried about losing their job?", store pickup, saving money). | Routing unchanged: the AI reads a question only when the reader is unsure (lead under 2.0) or the question joins things |
| 13b | Compare gpt-4.1-mini for compound plans | **Measured: not better enough** | gpt-4o-mini readings with gpt-4.1-mini plans: 712 vs 710, 8 fixed and 6 broken (p 0.79). By set: hard +3, held-out-1 +1, real +1, golden −1, held-out-2 −2. A plan cost $0.0014 against $0.0005 (2.7×); the run cost $0.34. | gpt-4o-mini kept. Re-test on the fresh unseen set, given hard's +3. |
| 13c | A frozen, unseen set of 60 analyst questions with pinned dates | **Right** | Agreed. It has to come from analysts: answer keys I write myself would not be unseen. | Waiting for analysts |

### Verification gate

| Gate | Result |
|---|---|
| Full test suite, with a key in `.env` | cip-test: 837 passed. cip-stg: 813 passed, 22 skipped. |
| Frontend type-check | Clean |
| 1 vCPU / 4 GB Docker stress test | Not run: Docker is installed but its daemon is not running on this Mac. Covered instead by the in-process concurrency test (6a) and the memory measurement (8b). |
| Weekly publish simulation | The test in 9a: waves and months change, and readings and plans are reused at $0 |
| Browser check | Local server on port 8024 (never :8000), signed in as the super admin, 22:11 and 22:20 IST. Two compound questions, one POST each (3.0 s, and 8.8 s just after a cold start), with the AI's plan made inside that request. The question, then "Checking survey questions…", showed while waiting. No horizontal overflow at 375 or 1600 px, no new console errors. 3 AI calls, $0.0013. |

### Gemini's tip on bundled credits

- I cannot check the user's ChatGPT or Google accounts.
- As far as I know, ChatGPT seats are billed separately from the OpenAI API.
- Worth a look on each billing page before assuming any credit.

---

## 3. Results

All 868 test questions. "AI on" is the code as it now stands. The other three columns are Gemini's proposals, each run on its own.

| Set | AI off | AI on | Skip overrides (11a) | More routing (13a) | gpt-4.1-mini plans (13b) |
|---|---|---|---|---|---|
| golden (161) | 159 | 155 | 154 | 154 | 154 |
| fresh (50) | 46 | 46 | 46 | 45 | 46 |
| researched (58) | 45 | 45 | 45 | 43 | 45 |
| real (232) | 191 | 200 | 197 | 197 | 201 |
| dev (115) | 99 | 101 | 100 | 101 | 101 |
| no-answer (60) | 56 | 53 | 53 | 53 | 53 |
| hard (132) | 70 | 72 | 73 | 72 | 75 |
| held-out-1 (30) | 18 | 20 | 20 | 20 | 21 |
| held-out-2 (30) | 14 | 18 | 19 | 18 | 16 |
| **All 868** | **698** | **710** | 707 | 703 | 712 |
| Against "AI on" | AI on fixes 43, breaks 31; p 0.20 | — | 4 / 7, p 0.55 | 4 / 11, p 0.12 | 8 / 6, p 0.79 |

**Speed and memory:**
- **Instant path:** unchanged. On 300 real questions with the AI off: median 87 ms, peak ~530 MB in one process.
- **Slot change:** at most two questions still compute at once. A question waiting on OpenAI runs no model, and holds only its own small data.
- **Not measured:** this was not measured under many users, because Docker was not running.

---

## 4. Cost of this round

| Item | Calls | USD |
|---|---|---|
| gpt-4.1-mini plans on all 868 (13b) | 242 | 0.3408 |
| New readings in the routing run (13a) | 4 | 0.0013 |
| gpt-4.1-mini availability probe | 1 | 0.00002 |
| Browser check (local server) | 3 | 0.0013 |
| The other runs (AI off, 11a, the current code): cached readings | 0 | 0 |
| **This round** | **250** | **≈ 0.343** |
| **All work on the key so far** (reports 08, 09 and this) | | **≈ 0.82 of $5** |

Staging's own spend since the push is on its own meter. It is not included here.

---

## 5. Files changed (nothing committed)

| File | What |
|---|---|
| `api/ask_model.py` | `TURN`: `allow()` before each AI call, and the slot freed around the OpenAI wait. `strip_waves`: readings and plans kept without waves and months. |
| `api/main.py` | `free_slot`. `TURN` set up per question. `ASK_IN_FLIGHT` (20). The allowance checked before answering. |
| `api/ask_plan.py` | Pooled plans run (`needs_plan`), and are never sent back to the single path (`single_question`). |
| `shared/core/access.py`, `config/access.yml` | `spend_today(..., spend=False)` to check without spending; comments. |
| `frontend/src/screens/Ask.tsx` | One request per question; the same look while waiting. |
| `tests/conftest.py`, `tests/test_access.py`, `tests/test_assistant.py` | AI keys and any key in code blanked for tests; a test for each change. |
| `docs/API.md`, `frontend/src/screens/ApiGuide.tsx`, `docs/CHANGELOG.md`, `frontend/src/screens/WhatsNew.tsx`, `frontend/src/news.ts` | The ask route, and four 30 Nov entries, the same words in each pair. |
| `status/README.md` | The Ask CIP row |

**Repositories:**
- **cip-test:** the user's commit `8378454` (22:24) holds most of it. Still uncommitted: the `TEMPORARY_KEY` line in `tests/conftest.py`, this report's final text, and the status file.
- **cip-stg:** the same change is applied, uncommitted.
- **A key in a cip-stg test:** `tests/test_assistant.py` had a real-looking OpenAI key in place of its test value `sk-old-no-credit`. It is in pushed commit `2ef0528f`. The test value is restored in the working copy. The key must be revoked; deleting it does not remove it from the history.
