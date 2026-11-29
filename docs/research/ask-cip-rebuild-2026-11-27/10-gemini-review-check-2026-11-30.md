# Gemini's review of report 09, checked point by point (30 Nov 2026)

For: the user and Gemini. Gemini reviewed `09-architecture-and-cost-report-2026-11-29.md` and the code, and proposed 13
changes in four parts. Each claim was checked against the code, and measured where a measurement could settle it. Each
one that held up was built, with a test that fails if it breaks.

**Ground rules:**
- Test scores, timings, memory and dollars only. No survey results.
- Nothing committed or pushed. The live server on :8000 was not touched.

---

## 1. Summary

[SUMMARY]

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
| 9c | Make the single-reading instruction longer than 1,024 tokens to unlock prompt caching | **Wrong on cost** | Caching discounts only the fixed opening. That instruction is ~200 tokens; making it 1,024 adds ~800 tokens to every call. Even at the cached half price, that costs more than it saves. | [NONE-EXAMPLES] |

### Part 4: accuracy

| # | Gemini's claim | Verdict | Evidence | Action |
|---|---|---|---|---|
| 10a | Follow-up questions asked of a subgroup cause Y001 and Y020 | **Diagnosis right, fix misplaced** | Both were answered from a follow-up asked of a subgroup ("of those asked"). But both are single-question answers, not plans, so the proposed check in `result_problems()` would never see them. | Not built: needs each candidate's share of respondents in the AI's line, which changes every prompt and must be measured on a fresh test set |
| 10b | Monotonicity check (both ≤ each part, either ≥ each part, funnel never rising) | **Wrong** | These cannot fail: the engine counts both/either/funnel from the same respondents' answers. | — |
| 10c | Duplicate-group check; a `base` field in the plan | **Not now** | No case of either in any test set. | — |
| 11a | Skip the rule overrides when the AI picked the question | [E1-VERDICT] | [E1-EVIDENCE] | [E1-ACTION] |
| 11b | Show "Did you mean A or B?" | **Already there** | The AI's second choice (`r`) is shown first as "did you mean", and a question too close to call returns `mode: choose` with the choices. | — |
| 12 | Run plans on annual, ad hoc and China surveys, not only the US weekly tracker | **Right, not now** | A real limit, listed in 09. No test question needs it, so the gain cannot be measured. | Next, with test questions for those surveys |
| 13a | Route more questions to the AI: the reader's lead < 3.0, the reader disagreeing with the search, or "not / like / personal" in the question | [E2-VERDICT] | [E2-EVIDENCE] | [E2-ACTION] |
| 13b | Compare gpt-4.1-mini for compound plans | [E3-VERDICT] | [E3-EVIDENCE] | [E3-ACTION] |
| 13c | A frozen, unseen set of 60 analyst questions with pinned dates | **Right** | Agreed. It has to come from analysts: answer keys I write myself would not be unseen. | Waiting for analysts |

### Verification gate

| Gate | Result |
|---|---|
| Full test suite, with a key in `.env` | [TESTS] |
| Frontend type-check | [TSC] |
| 1 vCPU / 4 GB Docker stress test | Not run: Docker is installed but its daemon is not running on this Mac. Covered instead by the in-process concurrency test (6a) and the memory measurement (8b). |
| Weekly publish simulation | The test in 9a: waves and months change, and readings and plans are reused at $0 |
| Browser check | [BROWSER] |

### Gemini's tip on bundled credits

- I cannot check the user's ChatGPT or Google accounts.
- As far as I know, ChatGPT seats are billed separately from the OpenAI API.
- Worth a look on each billing page before assuming any credit.

---

## 3. Results

[RESULTS]

---

## 4. Cost of this round

[COST]

---

## 5. Files changed (nothing committed)

[FILES]
