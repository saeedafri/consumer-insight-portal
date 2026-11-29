# Ask CIP: what we tried, where we failed, where we stand (report of 29 Nov 2026)

For: the manager. Covers 12–29 Nov 2026. Written while the v10 question writer runs on Colab.
Sources: `status/README.md` (Ask CIP rows), `docs/research/ask-cip-model-training.md`, this folder (`PROMPT.md`,
`01`–`05`), the scoring runs kept during the work. Every number below comes from those files or a measured run;
estimates are marked as estimates.

---

## 1. Summary

- **What Ask CIP is.** Ask CIP is the box in the Consumer Intelligence Platform where an analyst types a question in their own words. Ask then:
  - finds the survey question that answers it;
  - reads the right period, group and market;
  - shows the figures, a chart and a plain answer.
  
  It runs on the 4 GB, 1-CPU staging server, with no paid AI per question (the user's decision, 27–28 Nov 2026, on cost grounds).
- **Where it stands today.** Ask answers:
  - 159 of 161 hand-written test questions (golden);
  - 188 of 232 real staff questions (81%);
  - 56 of 60 questions that no survey answers (it correctly says "not in the surveys").
  
  It is weak on hard and unseen sets: 69 of 132 hard questions, and 18 and 13–14 of 30 on the two held-out sets.
- **What worked:**
  - the rule and data fixes: nicknames, spelling, periods, groups, China market, joining the same question across years;
  - the screen rebuilt in the manager's layout, synced to staging (`cip-stg`) on 28 Nov 2026.
- **What has not worked yet:** retraining the models.
  - Nine rounds of model training on Colab (v1 to v9) each improved a practice score, but none beat today's model inside Ask on questions it had never seen, so none was installed after v6.
  - v6, the reader in use today, is the one round that did ship (14 Nov 2026).
- **The biggest mistakes:**
  - **29 Nov 2026:** a Colab run (several hours of T4 time) was lost. The notebook read the model's output in one fixed layout, the model wrote others, and the raw text was not saved.
  - **28 Nov 2026:** an A100 was recommended when the user's GPU is an L4.
  - **28 Nov 2026:** a training run was done on the Mac, against the user's rule.
  - **Repeatedly:** notebooks were shared without a test that would have caught their failure.
  
  Section 5 lists every mistake.
- **Now:** v10 runs. An open model (Qwen2.5-14B, free, on the user's L4) writes about 29 analyst-style questions for each of the 3,193 survey questions, about 93,000 in all. These are used to:
  1. check each question against Ask's own search (Mac, no cost);
  2. add them as extra example questions to Ask's search (no training);
  3. retrain the reader (Colab, about 30–60 minutes).
  
  Nothing replaces today's model unless it scores better on questions it never trained on.
- **100% is not reachable**, by Ask or by ChatGPT, Claude or Gemini. When 80 misses were read by hand (12 Nov 2026), only 45% were clear errors. 27.5% were equally right answers, and 27.5% had no single right answer. Section 8 gives the honest target.

---

## 2. The goals

| Goal | Set by | Status |
|---|---|---|
| Answer any analyst question about the surveys as well as ChatGPT, Claude or Gemini | the user, 28 Nov 2026 | not met; v10 is the current attempt |
| No paid AI call per question (cost at scale) | the user, 27–28 Nov 2026 | met: Ask answers with its own models and rules; the paid AI check is now optional |
| Fit the staging server: 4 GB memory, 1 CPU, extra memory ≤ 1 GB | the user | met today: peak ~500 MB (measured 28 Nov 2026) |
| Very low latency | the user | partly: typical new question 233–250 ms; the slowest 5% take 526–724 ms (gate: 500 ms), measured in a 1-CPU 4 GB container |
| The manager's answer layout (bold direct answer, three cards, chart by question type, evidence, dig deeper, Excel export) | the manager's `ask-cip-in-platform-v4.html` and meeting notes | met and synced to staging 28 Nov 2026 |
| Training only on Colab, never on the Mac; notebooks that work on any GPU and keep a copy in `Downloads/cip-colab` | the user | broken once (28 Nov, v9 on the Mac); now a standing rule |

---

## 3. Timeline: what we tried, and what came of it

### 3.1 12–15 Nov 2026: first model rounds (v1–v8)

| Date | Round | What | Result | Used? |
|---|---|---|---|---|
| 12 Nov | rule fixes | nicknames per survey question, reading fixes, per-survey workflow | final exam 84%; "Verified" answers 99.3% right | yes |
| 12 Nov | v1 (Colab) | search model trained on practice questions | unseen wording +8 points; final exam 134 vs 138 | no |
| 12 Nov | "Which did you mean?" safety check | ask back when unsure | 97.6% of answers given were right | yes |
| 12 Nov | v2 (Colab) | twins treated as one question, frequent ones weighted | unseen +9 points; right topic, wrong kind | no |
| 13 Nov | v3 (Colab) | 36,570 practice questions written by Qwen2.5-7B; teacher check passed (58.3% → 70.2%) | inside Ask: 134 vs 136; safety check 88.2% vs 97.6% | no |
| 13 Nov | two-model vote; "meaning beats nickname" rule | | vote: no gain; rule +1 final exam, −128 big exam | undone |
| 13 Nov | live test on staging | | 52% right at once, 91% after the AI check; AI called for 80% of questions; memory 500 MB → 1.1 GB; one question waited 7 minutes | causes fixed the same day |
| 13 Nov | v4 (Colab), reranker | | +44 ms, +93 MB, no gain (learnt only the order of candidates) | no |
| 13 Nov | v5 (Colab, L4 then A100 ~80 min, ~15–20 units) | everything the analysis asked for in one notebook | prepared v6's teacher | — |
| 14 Nov | **v6** (Colab A100, ~2½–3 h a run, 3 runs) | Ask's own reader learns Qwen3-32B's picks (12,281 practice questions) | golden 152–154 with no AI (teacher 154) | **yes: today's reader** |
| 14 Nov | v6 third run | | all 746 teacher replies unreadable; no change | no (wasted run) |
| 14 Nov | v7 (Colab L4, ~1–1½ h) | better labels, checked in the build session | golden 154 either way; different misses | no |
| 15 Nov | v8 (Colab A100, ~2–2½ h, 2 runs) | 12 bigger search models (to 596M) and readers (to 278M) | none better inside Ask; a bigger reader took ~1.1 s | no |

**What this phase taught (written down 15 Nov 2026):**
- The misses left are names, spellings and rules, not model size.
- Retrieval loses only 3–9%.
- Bigger models and better labels did not move the score.
- What helped: verified answers, and the AI checking only the unsure questions.

### 3.2 20–21 Nov 2026: reviews

- Platform and Ask reviews were written by Claude and by Gemini (`docs/research/CIP-platform-and-Ask-review-2026-11-20.md` and siblings), plus a reader-retraining plan (21 Nov).
- New sets were built from real staff questions: fresh (50), researched (58), real (232), hard (132), held-out-1 and held-out-2 (30 each).

### 3.3 27–29 Nov 2026: the rebuild (PROMPT.md, phases M to 5)

| Phase | Date | What | Result |
|---|---|---|---|
| M | 27 Nov | mock-ups in the manager's layout; 13 sample answers, 84 figures from the published files | checked by the user, all correct |
| 0 | 27 Nov | baseline on staging's data (copied read-only, 558 waves in 48 min) | golden 159/161, real 181/232, hard 67/132, held-out-2 15/30; a crash found (two named answers with no shared period) |
| 1 | 27 Nov | the same question joined over the years | **found a real bug:** 172 joins chained different questions (Q10's footwear, online, department-store and beauty questions made one "beauty" trend); now 41 joins, 0 chained; real 184/232 |
| 2 | 27–28 Nov | answer layouts T1–T20 (trend, ranking, groups, grids, "among", "both"), market selector US / China / Both, Excel export with a chart | done, tested; several review rounds applied |
| 3 | 28 Nov | one plain phrase per survey question (Colab writer + reviewer) | 1,909 wordings have a phrase; two corrected by hand |
| 4 | 28 Nov | choice rules ("how much spend" takes dollar bands, "vs last year" kept as a period…) | 7 fixed, 2 broken; McNemar p 0.18: **no measurable change** |
| 4 part 2 (v9) | 28 Nov | reader retrained: first with big-model teachers, then on test-file answers | **failed**: details in 3.4 |
| 5 | 28 Nov | speed, memory and accuracy gates | memory, repeats, no-answer pass; **slowest 5% over 500 ms, wrong answers 75 → 75, paid AI check on 39% (gate 5%)** fail |
| screen | 28 Nov | Ask screen matched to the manager's v4 HTML; backend then screen synced to cip-stg | done (cip-stg 772 tests passed); committed by the user |
| v10 | 28–29 Nov | own model on ~93,000 written questions | in progress: 3.5 |

### 3.4 v9 (28 Nov 2026): why it failed

1. **Big-model teachers were worse than today's reader.** Qwen2.5-14B on an L4 was right on 144 of 287 known questions, against today's reader's 222. It also leant on choice 1. Qwen2.5-32B on an A100 was right on 93 of the 149 it was sure of, against today's reader's 112. The notebook's check stopped both runs before any training.
2. **Without a teacher, it trained on the test file's answers** for 204 real and dev questions (about 90 topics), counted 3 times each, plus today's picks on 3,464 analyst asks. Two runs, one on the Mac and one on Colab, behaved the same:
   - topics it trained on improved: real 132 → 155 of 176;
   - topics it never saw got worse: real held-back 56 → 49–51 of 56, golden 159 → 157, no-answer 56 → 54–55.

   It memorised its topics instead of learning the skill. Not installed.
3. **Lesson:** a few hundred labels over 90 topics cannot teach a general skill. That is why v10 writes questions for every one of the 3,193 survey questions.

### 3.5 v10 (28–29 Nov 2026): the current attempt

| Step | Where | State |
|---|---|---|
| 1. Export the 3,193 survey questions (wording, name, answers, survey, market, dates, groups) | Mac | done: `writer-v10.json` |
| 1. Write ~29 questions each in six styles (plain, keywords, an answer by name, casual with a typo, a period, a group), plus ~400 questions no survey answers | Colab, free Qwen | **run 1 lost (section 5.1); run 2 running on an L4 with Qwen2.5-14B; first 32 checked OK (29 lines each, right format); ~3 h estimated** |
| 2. Read every line (any layout), drop duplicates and anything within 0.92 of a test question, run each through Ask, keep the label only if Ask's search finds that survey question | Mac | built, tested on the 95 questions run 1 kept: 64 found, 29 missed, 2 answered by rules, 4 no-survey |
| 2b. Add the written questions to Ask's search as extra example questions | Mac, no training | to score when the data arrives |
| 3. Retrain the reader (same size, 23 MB) on them; 1 survey question in 10 never trained on, to check it learnt the skill | Colab, ~30–60 min (estimate) | built, dry-run with a tiny stand-in model, including a disconnect and resume |
| 4. Score inside Ask on every test set, speed and memory in the 1-CPU 4 GB container | Mac | after step 3 |

---

## 4. Current status in numbers

Latest full scoring (Phase 4/5, 28 Nov 2026, staging's data, no paid AI):

| Test set | What it is | Right | Note |
|---|---|---|---|
| golden | 161 hand-written questions | 159 | tuned on for weeks: flatters Ask |
| fresh | 50 real questions, never tuned on | 46 | |
| researched | 58 researched questions | 44 | |
| real | 232 real staff questions (110 topics) | 188 (81%) | +7 since Phase 0 |
| dev | 115 browser questions | 99 | |
| no-answer | 60 questions no survey answers | 56 | |
| hard | 132 hard questions (joins, groups, weeks) | 69 (52%) | |
| held-out-1 | 30 unseen | 18 (60%) | |
| held-out-2 | 30 unseen | 13–14 (43–47%) | the most honest set |
| generated bench | 2,000 generated questions | ~44% | loose, named and typo wordings |

**Speed and memory** (measured in docker with 1 CPU, 4 GB, no network, 542 questions):

| | Today's staging code | Rebuilt code |
|---|---|---|
| New question, median | 233–250 ms | 233–250 ms |
| New question, slowest 5% | 526–578 ms | 552–724 ms |
| Repeated question | 0 ms (cache) | 0 ms (cache) |
| Peak memory | 494–517 MB | 508–516 MB |

**Where the remaining misses come from:**
- **The reader's choice.** On the real set, 35 of 44 misses were the reader picking the wrong survey question from a list that held the right one.
- **Loose wording not found.** On the generated bench, the right survey question reaches the reader's first 5 for only 41% of loose wordings, 38% named, 31% with typos. Once it is there, the reader picks it about 87% of the time.
- **Answer keys and judgement calls.** Some test answers disagree with each other (for example "grocery online last week"), and some questions have two right answers.

---

## 5. Every mistake and error, in detail

### 5.1 Colab runs lost or wasted

| # | Date | What happened | Cause | Cost | Fixed by |
|---|---|---|---|---|---|
| 1 | 29 Nov | **v10 writer run 1 came back almost empty:** 95 questions for 5 of 3,193 survey questions. Its 480 "no survey answers this" questions were mostly ones a survey can answer. | (a) The notebook read only lines shaped exactly `1. [plain] question`; Qwen wrote `**[Plain]**`, `- PLAIN:`, `[short] 3. …` and others. (b) The raw text was not saved, so nothing could be re-read. (c) The test before sharing used a stand-in model that wrote exactly the expected layout, so it could not fail. (d) Colab gave a T4, so the smaller 7B model ran. (e) The no-survey prompt had no examples. | Several T4 hours (start time not recorded; file arrived 14:27) | Notebook keeps the raw text; lines read on the Mac in any layout (`tests/test_ask_v10.py`, 7 layouts); stops after the first 32 if output is short; worked example in the prompt; no-survey prompt with examples; dry run with messy layouts and a model that writes too little. Run 2 passed the early check. |
| 2 | 28 Nov | v9 teacher, Qwen2.5-14B on an L4, stopped at its check | the 14B was worse than today's reader (144 vs 222 of 287) | one L4 run | check worked as designed; but the approach was unproven before units were spent |
| 3 | 28 Nov | v9 teacher, Qwen2.5-32B on an A100 40 GB, stopped at its check | the 32B was worse too (93 vs 112) | one A100 run | big-model teachers dropped |
| 4 | 28 Nov | v9 trained on test-file answers (Colab run 21:01) | memorised topics, worse on unseen (3.4) | one GPU run (short) | not installed; v10 uses questions for every survey question |
| 5 | 14 Nov | v6 third run | all 746 teacher replies unreadable (the thinking check) | one A100 run (~2½–3 h) | no further run |
| 6 | 13–15 Nov | v1, v2, v3, v4, v7, v8 | trained, scored, no gain inside Ask | about a dozen GPU runs | lessons in 3.1 |
| 7 | 28 Nov | vLLM crashed at engine start on Colab's Python 3.13 | library incompatibility | minutes | switched to transformers + 4-bit |

### 5.2 Instructions not followed

| # | Date | What | Effect |
|---|---|---|---|
| 1 | 28 Nov | Recommended an A100 although the user works on an L4, and A100s are rarely available | wrong guidance; notebook redone with 6 GPU choices; saved as a standing rule |
| 2 | 28 Nov | Results not saved to `Downloads/cip-colab` as asked; the teacher check stopping looked like failure to the user | frustration, extra runs; notebooks now save to Drive and download a copy |
| 3 | 28 Nov | Trained v9 on the Mac (4 epochs, ~27 min) although training belongs on Colab only | broke the user's rule; corrected in memory as "training only on Colab" |
| 4 | 29 Nov | Shared the v10 writer after a test that could not fail (5.1 #1) | units lost, despite repeated warnings to be careful with notebooks; new standing rule: raw output kept, early stop, realistic stand-ins |

### 5.3 Code bugs found and fixed (smaller)

| Date | Bug | Fix |
|---|---|---|
| 13 Nov | Staging deploy: map-of-meaning file renamed, so 18,394 vectors re-drawn on one CPU for 7 min; memory to 1.1 GB; an AI lock held meanwhile | rebuild in a separate process (+341 MB not +1,086 MB); lock held only while reading/writing |
| 13 Nov | AI asked for 80% of questions (each unsure question asked again) | every AI decision kept and reused |
| 13 Nov | Learned answers saved by a code 115 questions share | saved by the question's own key |
| 13 Nov | "Meaning beats shared nickname" rule: +1 golden, −128 big exam | undone |
| 27 Nov | Same-question joining chained 172 different questions (one "beauty" trend made of four questions) | joins need the same meaning words and answers |
| 27 Nov | Crash: two named answers sharing no period (`assistant.py` brief) | found in Phase 0 |
| 28 Nov | v9 local run used the first accepted line, not today's accepted pick, as the label | fixed, rerun |
| 28 Nov | Speed harness: 542 questions overflow the 500-answer cache, so "repeat" times were wrong | each question asked twice in a row |
| 28 Nov | Container mounts empty in colima (same-path mounts) | mounted at /code, /pub |
| 28 Nov | Ask headline's key figure not red (CSS overridden) | more specific selector |
| 28 Nov | cip-stg docs test needed the release date | set to 28 Nov |
| 28 Nov | v10 writer would rewrite the no-survey questions on every resume | written once |
| 22 Nov–27 Nov | Hard sets dropped from 80 to 67 | checked: not the q/Q file-name collision; cause not pinned down |

### 5.4 Decisions that cost time (not errors)

- **27 Nov:** an AI writer for every answer was built, then removed the same day once the user ruled out per-question AI.
- **28 Nov:** a proposal to test the paid AI on the unsure questions only, capped at $1, was declined in favour of our own model.
- **Gemini and NVIDIA services** may keep data, so no Coresight figures are sent to them. This limits which free tools can be used.

---

## 6. Resources used

### 6.1 Colab GPU runs (from the logs; durations where recorded)

| Round | GPU | Runs | Duration (recorded) | Outcome |
|---|---|---|---|---|
| v1, v2 (12 Nov) | — | 2 | not recorded | not used |
| v3 (13 Nov) | — | 1 + Qwen writing | not recorded | not used |
| v4 (13 Nov) | — | 1 | not recorded | not used |
| v5 (13 Nov) | L4, then A100 | 2 | A100 ~80 min (~15–20 units) | teacher for v6 |
| v6 (14 Nov) | A100 | 3 | ~2½–3 h each | 2nd run installed |
| v7 (14 Nov) | L4 | 1 | ~1–1½ h | not used |
| v8 (15 Nov) | A100 | 2 | ~2–2½ h | not used |
| Phase 3 phrases (27–28 Nov) | — | 1+ | not recorded | merged |
| v9 teachers (28 Nov) | L4, A100 40 GB | 2 | stopped at check | not used |
| v9 training (28 Nov) | Colab GPU | 1 | short | not used |
| v10 writer run 1 (29 Nov) | T4 | 1 | several hours | **lost** |
| v10 writer run 2 (29 Nov) | L4 | 1 (running) | ~3 h estimated | in progress |

Colab charges compute units per hour, by GPU: T4 cheapest, L4 middle, A100 several times an L4. The exact units spent are shown in the user's Colab account (Resources panel). They were not recorded here.

### 6.2 Other

- **Mac:**
  - scoring runs (~1 h per full baseline);
  - the v9 local training (~27 min; it should have run on Colab);
  - the staging data copy (48 min).
- **Paid AI (OpenAI):** only small test comparisons, each capped at $1 (14 Nov). None is in use for v10.
- **Calendar time on Ask CIP:** 12–15 Nov (model rounds), 20–21 Nov (reviews), 27–29 Nov (rebuild).

---

## 7. Deep analysis: what we missed

1. **We trained before we had an honest test.**
   - The golden set (161) has been tuned on for weeks; 159 right says little.
   - Practice scores improved in v1, v2, v3, v7 and v8, but Ask's own score did not move. Practice questions were easier and more regular than real ones.
   - The sets that show real progress are small: 30 + 30 held-out and 232 real, so a change of 2–7 questions is not statistically meaningful (McNemar p 0.07–0.18).
   - **What we need:** a frozen, larger set of real unseen questions, scored the same way every time.
2. **Too few real questions.**
   - The access log has 66,867 asks, but 64,463 are load tests: there are only 570 distinct real asks, from 6 people.
   - Every training round therefore leaned on questions written by a model. Model-written questions are cleaner and more alike than people's, which is why the rounds kept looking good in practice and flat in Ask.
   - v10 is the same idea at much larger scale and variety (six styles, typos, groups, periods, every survey question). **The risk that it repeats the pattern is real.** Step 3's held-back survey questions and the test sets will show it.
3. **We sometimes fixed the wrong layer.**
   - The 13 Nov review found the AI picked right and our own rules overruled it.
   - Phase 4 found that a confident first search hit standing over the reader loses (+17, −60).
   - More training does not fix a rule that overrides a right pick.
4. **Notebooks were shared without tests that could fail.**
   - Dry runs used stand-ins that behaved exactly as the code expected.
   - Early-stop checks came only on 28 Nov, and raw output was saved only from 29 Nov.
   - Both are now standing rules.
5. **Answer keys are not perfect.**
   - When 80 misses were read by hand, only 45% were clear errors.
   - Some keys disagree with each other. Until an analyst reviews them, "wrong" includes some right answers.
6. **The slowest 5% of answers are over 500 ms in both old and new code.** This is a separate engineering task from accuracy, and it has not been started.
7. **The paid AI check still triggers on 39% of questions** (gate 5%). With no AI per question allowed, those questions are answered by the rules and reader alone. The check is either removed or tightened once the new reader is in.

---

## 8. The plan from here

| # | Step | Where | Time (estimate) | Gate to go on |
|---|---|---|---|---|
| 1 | v10 writer finishes; `questions-v10.json` to `Downloads/cip-colab` | Colab (running) | ~3 h | lines read on the Mac for 95%+ of survey questions |
| 2 | Step 2: read, de-duplicate, keep away from tests, check each label through Ask | Mac | ~1 h | enough labelled questions per survey question |
| 3 | Add the written questions as extra example asks; score inside Ask on every set | Mac, no Colab | ~1 h | right on more unseen questions (fresh, real, hard, held-outs, bench) with no set worse; memory within 1 GB extra |
| 4 | Retrain the reader (`train_ask_v10.ipynb`) | Colab, any GPU | ~30–60 min | better than today's reader on survey questions it never trained on |
| 5 | Score the new reader inside Ask, speed and memory in the 1-CPU 4 GB container | Mac | ~1–2 h | same gates; installed only if it passes |
| 6 | If loose wording is still the gap: a 0.5B model (Qwen2.5-0.5B, ~400 MB in 8-bit) reading question + candidates into pick, market, group, period | Colab + server | days | only after 3–5 are measured |
| 7 | Separate: bring the slowest 5% under 500 ms; freeze a larger real-question test set; analyst review of disputed answer keys | Mac / analysts | — | — |

**The honest target:** measured, steady gains on questions Ask has never seen, not "100%". A realistic aim is real staff questions from 81% now to around 90%, and the held-out sets well above 50%, with no paid AI per question. ChatGPT, Claude and Gemini would also miss the judgement calls and the vague questions. For those, Ask shows the closest choices and asks which one was meant, which is the right behaviour.

**Do we need a vector database?** No. Ask already searches by meaning: every survey question and example ask is stored as a vector in memory. About 3,200 survey questions plus their asks search in milliseconds. A vector database would add memory and moving parts on a 4 GB server without changing which answer is picked.
