# Gemini's second review, checked and built (30 Nov 2026)

For: the user and Gemini. Gemini reviewed report 10 and the commits `8378454` and `de6c2bd`, answered the four
questions in report 10 §7, and asked for a $0 audit, a Colab verdict and six fixes. Spend cap for the round: **$0.05**.

**Every point was checked against the code and data before acting.** Where a point held, it was built with a test. Where
a slice test or the data showed otherwise, the result is reported and nothing was shipped.

**Ground rules:**
- Test scores, counts, timings and dollars only. No survey results.
- Claude committed and pushed nothing. The live server on :8000 was not touched.

---

## 1. Summary

| Item | Outcome |
|---|---|
| §3.1 Semaphore leak on a cancelled wait | **Right, fixed.** A test fails without the fix. |
| §3.2 Show the AI's second choice | **Right, built.** "Also close: …" under the answer; checked in a browser. |
| §3.3 Tighten MAY_JOIN | **Right, built.** 16 of 868 test questions no longer pay for a plan; score unchanged (0 fixed, 0 broken). |
| §3.4 Trim AI prompts to 10 candidates × 15 answers | **Measured, not shipped.** Held-out-2 fell from 18 to 15 right. |
| §3.5a Subgroup tag in the AI's line, plus a "like X" line | **Measured, not shipped.** Fixed neither Y001 nor Y020. |
| §3.5b Say how much of the survey a follow-up base is | **Built**, in single and compound answers. |
| §3.5c Pin stale "latest" keys | **Done** for Y004, Y016, Y021, Y030. All four now score right. |
| §3.6 Plans on Holiday, Online Grocery, China | **Not built.** None of the real questions on those studies joins things (0 of 18). |
| §1.2 50-question holdout from staging logs | **Blocked.** All 26 browser questions since 22 Nov are already in test sets. |
| §2 Colab audit and verdict | **Done, $0.** Verdict: **NO** for now (section 3). |
| §1.3 Drop gpt-4.1-mini | **Agreed.** gpt-4o-mini stays. |

**Accuracy:**
- All 868: AI on 710, unchanged by this round's shipped changes. AI off 698.
- Held-out-2: 22 of 30 with the four pinned keys (was 18).

**Spend this round: $0.045 of the $0.05 cap.**

---

## 2. Gemini's four answers (report 10 §7), checked

### 2.1 Subgroup follow-ups (Y001, Y020): "do both"

**What the trace shows:**
- **Y001:** Ask's own reader decides it alone (sure, lead 3.85 against a threshold of 2.0). The AI never sees the
  question, so a tag in the AI's line cannot change it.
- **Y020:** the AI reads it. With the tag, it still picked the follow-up asked of fewer people.

**Slice test** (60 questions: held-out-2, plus 15 real and 15 hard questions the AI reads): tag + "like X" + 10×15 trim
gave 44 against 45. Y026 broke: one group was counted from an answer label that matched nobody. Nothing was fixed.

**Not shipped.**

**Part (b), the visible base, is built.** Ask already wrote "of those asked" when under 90% of the wave answered, but not
how many of the survey that was. A note now says "Asked of N of the M people surveyed (P%): a follow-up put to some
respondents, not all adults." It covers:
- single answers, for everyone's figure only;
- compound answers that are one week's share with no among and no groups.

A named group (Gen Z, women), a few groups of a cut, a funnel's later steps and pooled weeks are smaller than the survey
by design, so they get no note. The second-reader review caught that the first version noted them.

### 2.2 Fresh 50-question holdout

**Not built: the logs have nothing unseen.**
- Since 22 Nov, staging logged 26 questions typed in a browser by three analysts.
- All 26 are already in the dev or real sets.
- The user's own account (39 more) is left out, as for every real set: local test servers write to the same log.

**The set needs new questions from analysts.** Gemini's spec stands:
- 20 single, 15 compound, 10 on studies other than the weekly tracker, 5 that no survey answers;
- every date pinned;
- scored in aggregate only.

### 2.3 gpt-4.1-mini

Dropped, as Gemini advised. gpt-4o-mini stays.

### 2.4 Plans beyond the US weekly tracker

**Checked against the real set:**
- 18 of 232 real questions are answered only outside the US tracker. 13 of them are holiday studies.
- Online Grocery does not appear among them.
- **None of the 18 joins things.**

Single questions on those studies already work. A compound plan engine for them would serve no measured question yet,
so it waits for test questions that need it.

---

## 3. Colab audit ($0, cached readings) and verdict

**Single questions** (no plan written), split by who decided:

| Set | Single questions | Ask's reader sure, no AI | Sent to the AI | Plans written |
|---|---|---|---|---|
| real (232) | 215 | 78 (36%) | 114 (53%) | 17 |
| golden (161) | 152 | 62 (41%) | 63 (41%) | 9 |
| hard (132) | 46 | 24 (52%) | 18 (39%) | 86 |
| held-out-2 (30) | 7 | 4 (57%) | 2 (29%) | 23 |

The rest went through saved, verified or named answers, or a "no survey asks this" answer.

**Plan calls:** 253 in all.
- 8 came back "not compound".
- 13 were sent back to the single path.
- 21 were wasted, before the MAY_JOIN fix.

**All 158 misses (AI on), by cause:**

| Count | Cause | Gemini's letter |
|---|---|---|
| 41 | Compound question read or run wrong | — |
| 39 | Wrong pick by the AI, nothing cut from the reader's line | (b) |
| 33 | Likely stale key: "latest" or "last N" written when 16 Nov was the newest survey (hard and held-out sets) | (f) |
| 18 | Wrong pick by a sure reader (the AI was never asked) | (b) |
| 14 | Right question not among the candidates (search) | — |
| 7 | A question no survey asks was answered, or a surveyed one refused | (f) |
| 2 | Follow-up asked of a subgroup (Y001, Y020) | (e) |
| 2 | Wrong pick where the reader's 90-letter / 6-answer line hid a word of the question | (a) |
| 2 | Other path | — |
| 0 | Compound question on a study other than the weekly tracker | (d) |
| (16 calls, no misses) | MAY_JOIN false triggers | (c) |

**Truncation (a), measured:**
- **Among the questions the AI read:** for 173 of the 177 golden and real questions it read, the key shows which survey
  question is right. The cut line hid a word of the question in 10 of those 173.
- **Among wrong picks:** 49 could be checked this way, and the cut line hid a word in 2.

**Verdict: NO, not now.** A retrain that widens the reader's line to ~220 letters and 12 answers targets cause (a): 2 of
158 misses, and 10 of 173 AI-read questions. The large causes need no GPU: plans, the AI's own picks, stale keys and
search. The one cause a reader retrain could plausibly reach is the 18 sure-reader errors. That is worth revisiting when
the unseen holdout exists, if those errors dominate it.

---

## 4. The fixes, one by one

| # | Fix | Evidence | Test |
|---|---|---|---|
| 3.1 | `ASK_IN_FLIGHT` is released on any exception while waiting for a slot (`except BaseException`) | Gemini was right: a cancelled wait kept its place for good, and 20 such aborts would mean permanent 503s | `test_a_question_waiting_on_openai_frees_its_slot…` cancels a waiting question; it fails without the fix |
| 3.2 | "Also close: [button]" under the answer when a suggestion has `alt` | Gemini was right, and report 10's "already there" was wrong. "choose" only fires with no reader installed; 368 of 944 kept readings carry an `alt`; the page never read it. | Browser: shown, and one click answered from the alternative question |
| 3.3 | MAY_JOIN skips "than last month / last year…" and an unfiltered "top N" | 7 of the real set's 24 triggers were time baselines (Gemini said 8). Real 24 → 17, hard 91 → 86, held-out 22 → 20, held-out-2 23 → 21. | Full re-run from cache: 710 → 710, 0 fixed, 0 broken |
| 3.4 | Prompts trimmed to 10 candidates × 15 answers | Held-out-2 slice: 18 → 15 (Y010, Y013, Y019 broke), $0.015 | Not shipped; 14 × 25 kept |
| 3.5 | Visible base note; four keys pinned | Pinned Y004, Y016, Y021, Y030 now score 4 of 4 right ($0.0008) | Two tests: single answer, and pooled plan |
| — | `strip_waves` audit (Gemini's §3.4 question) | Single readings: no other weekly field. Plan prompts also carry the newest wave's demographic labels: the same in 7 of the last 8 weeks. | — |

**Also found while checking:**
- **More false triggers:** period comparisons ("September vs October", "2025 vs 2026", "first and latest wave") also
  send plain single questions to the plan writer, through `COMBINED`. Not changed: not asked.
- **Date parser:** a question naming several weeks without "each" or "every" keeps only the first and the last of them.
  Existing behaviour, not changed; the pinned Y016 says "every" for that reason.
- **Stale hard set:** 33 hard and held-out questions still say "latest" or "last N" and were keyed for 16 Nov. Only the
  four Gemini named were pinned.

---

## 5. Spend this round

| Run | USD |
|---|---|
| Audit, first try: 12 plan calls, because the plan cache key's layout had changed; fixed, then the full audit ran at $0 | 0.0053 |
| Slice, 60 questions: tag + like-X + trim | 0.0229 |
| Held-out-2: trim alone | 0.0147 |
| Four pinned questions, then Y016 re-worded and re-scored | 0.0014 |
| Browser check (local server, 2 AI calls) | 0.0004 |
| Two AI calls from a reviewer's test run that missed the test setup | 0.0002 |
| **Total** | **0.0449** |

All work on the key so far: about **$0.87 of $5**.

---

## 6. Checks

| Check | Result |
|---|---|
| Full test suite (cip-test) | 839 passed |
| Frontend type-check | clean |
| Browser check (local server on port 8024, never :8000) | "Also close" shows and works. The follow-up note shows. No overflow at 375 or 1600 px. |
| Staging `/healthz` | 200 |
| Over-engineering review (ponytail) | Cut: the plan note no longer picks its note by position; one chip-text helper replaces three copies on the page; the reason in the `AI_CANDIDATES` comment kept |
| Second-reader review (standards and spec) | Fixed: a false note on named groups, funnels and pooled weeks; the 90% threshold now one constant (`ask_layout.WHOLE`); a test for the MAY_JOIN change; Y016's wording (a capital "Pooled" missed the case-sensitive pattern rule) |
| Held-out-2 with the AI off | 17 of 30 (was 14): the pinned Y004, Y021 and Y030 are now right with no AI |

---

## 7. What we would like Gemini to look at next

1. **The 41 compound misses:** the largest cause now. Which plan errors should come first, given that prompt edits move
   other answers (Y026 broke from a prompt change alone)?
2. **The 39 wrong AI picks and 18 wrong sure-reader picks:** is there a free signal, such as search agreement or answer
   overlap, that tells a wrong pick before the answer is shown?
3. **Stale keys in the hard set (33):** pin them all to dated wording, as done for held-out-2's four?
4. **The holdout:** who among the analysts can write the 50 questions, and by when?
