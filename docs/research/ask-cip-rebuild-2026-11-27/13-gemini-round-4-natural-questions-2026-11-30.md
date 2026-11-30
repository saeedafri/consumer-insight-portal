# Gemini's fourth review: 12 natural analyst questions, verified before building (30 Nov 2026)

For: the user and Gemini. Gemini ran 12 natural analyst phrasings against the round 3 code, including the user's own
4-turn clothing-sector chat, and reported 10 of 12 failing. It proposed five changes. **Each claim was reproduced and
checked against the code first.** Only what the evidence showed was needed was built.

**Ground rules:**
- Test scores, timings and dollars only. No survey results.
- Claude committed and pushed nothing. The live server on :8000 was not touched.
- No API key was touched.

---

## 1. What reproduced

The page answers with one request and the AI check, so the questions were run that way. They were also run with the AI
off.

| # | Question | AI check on (as the page asks) | AI off (reader only) | Cause |
|---|---|---|---|---|
| 1 | Can you tell me what was the clothing sector? | answered from one clothing question, not the Sector databank | same | the guide needed the word "databank" |
| 2 | What is the leading retailer in the clothing sector? | **right** (the weekly clothing retailer list) | one-wave B2B study | a sure reader on the AI-off path |
| 3 | …the top category of the things in that particular sector? | groceries (wrong) | "none" | the follow-up pointer was not resolved |
| 4 | …how much people are spending on this? | luxury (wrong) | luxury | same |
| 5 | What is the top category in beauty? | **right** (Beauty's categories) | Luxury LX2 | a sure reader on the AI-off path |
| 6 | How did Valentine's Day turn out compared to what people planned? | "none" | "none" | the event rule needed "expected" |
| 7 | How do we verify CIP numbers against Forsta? | "none" | "none" | the guide's exact-word gate |
| 8 | When do archived surveys get deleted? | "none" | "none" | same |
| 9 | How does weighting work in CIP? | "none" | "none" | same |
| 10 | How is significance calculated here? | a holiday survey question | a wrong question | same |
| 11 | What changed recently on the platform? | TikTok question | TikTok question | same |
| 12 | What's happening with geopolitics? | "none" | "none" | the tracker needed a verdict word |

**Verdict:** Gemini's count was right, 10 of 12 failing on the page's path. Its #2 and #5 fail only when the AI is off
(the monthly cap, or the daily allowance, used up). With the AI on, both were already right.

---

## 2. Each proposal, checked

| Gemini's proposal | Verdict | Why |
|---|---|---|
| 1. Semantic routing for portal, events, trackers and sectors | **Built** | 8 of the 12 (#1, #6–#12) fail on exact-word gates |
| 2. Rare-word guard for a sure reader (`lacking()`) | **Not built: its premise is false** | "beauty" is not missing from Luxury LX2: LX2 lists Beauty among its answers, so `lacking()` finds both words in both questions and the guard never fires for its own case. The reader reads "category in beauty" as beauty being a category, and the AI already resolves that. |
| 3a. Follow-up carry-over ($0) | **Built** | #3 and #4, the user's own chat |
| 3b. A tiny AI rewrite call for follow-ups | **Not built: not needed** | the $0 carry-over answers both |
| 3c. Pass `previous` after databank or portal answers | **Built** | the page skipped answers with no survey source |
| 4a. Sector databank card answers | **Covered by 1** | "leading retailer in the clothing sector" now gets the databank overview, which names the leading retailer, top category and median spend |
| 4b. Suppress one-wave B2B studies | **Not built** | they win only on the AI-off path; a blanket rule could hide studies analysts ask about |
| Portal candidates inside the AI's reading | **Not built** | changes every prompt, so every cached reading would be paid again, for no measured gain |

---

## 3. What was built

All of it is in the user's commits a42dd8b and 3a0b81d (30 Nov 2026). Claude committed nothing.

**Proposal 1, routing by meaning (also covers 4a, the Sector databank):**
- `api/ask_portal.py` `nearest()`: when no exact words match, Ask compares the question's meaning with each portal item
  and answers from the portal only when the question is closer to that item than to any survey question. About 3 ms.
- `api/ask_portal.py` `catalog()`, `catalog_vectors()`: the 61 items it compares against (31 topics, 6 methodology
  parts, 11 retail events, 13 databank sectors), built once in memory in under a second. Trackers are left out: one
  word such as "beauty" or "tariffs" pulled survey questions to the tracker.
- `config/portal_help.yml` `semantic_floor: 0.62`: how close a question must be. Measured on 882 test questions: none
  was taken from the surveys by mistake.
- `api/main.py` `ask_answer`, `warm_ask`: the portal step runs off the main loop, and the list is built at start, so no
  person waits for it.
- `api/assistant.py` `VERDICT_WORDS`, `ASKS_VERDICT` (used by `topic_of`): "happening", "update" and "news" now ask
  for a tracker's summary ("What's happening with geopolitics?").

**Proposal 3a, follow-up carry-over ($0):**
- `api/assistant.py` `carry_subject()`: puts the last question's subject in place of "that particular sector" or
  "spending on this". Called by `ask()` before `follow_on()`, and by `api/main.py` `ask_answer` to try the portal
  first. Kept narrow after review: "of those", "compare with that" and "this year" are not pointers.

**Proposal 3c, follow-ups after a portal answer:**
- `frontend/src/screens/Ask.tsx` `ask`: a portal or databank answer now counts as the last answer, so the next question
  is sent with it.

**Also built in the same change**, for two problems found while checking. First, the owner's own chats (section 4.2).
Second, the user's complaint that paying for the AI gave the same answers as not paying:
- `api/assistant.py` `CORRECTION` (read in `follow_on()`): "Not just 8 weeks, I said all surveys" is read as a
  correction of the last question.
- `api/ask_reader.py` `periods()`: "all past surveys", "since the beginning" and "from start" mean every wave.
- `api/assistant.py` `answer()`: an analyst name that belongs to a study over a year old no longer wins when the question
  names a period that study never covered ("Top food retailers, last 8 weeks").
- `api/assistant.py` `LEANS_ON` and `api/ask_model.py` `rewrite_follow_up()`: when the rules cannot read a correction,
  the AI writes it out as one full question. This happens only on the page's own request, costs about $0.00004, and
  the same pair is never paid for twice. Proposal 3b stays not built: Gemini's #3 and #4 need no AI. This rewrite is
  for corrections such as "not just 2022", which no rule reads.
- `api/ask_rescue.py` `rescue()`: when the rules refuse ("None of our surveys asks this"), the AI reads the question
  once against the 5 closest survey questions and restates it. Ask then answers the restated question with all its
  own checks, or keeps the refusal. About $0.00013 a call. The AI never writes a figure.
- `api/ask_figures.py` `middle()`: a weighted answer band with no people in it no longer crashes a "median spend"
  answer.
- Tests: `tests/test_ask_portal.py`, `tests/test_ask_followups.py`, `tests/test_ask_rescue.py`,
  `tests/test_assistant.py`.
- New and not yet committed: `scripts/ask_score.py` and `scripts/ask_natural.yml`, the one-command scorer (section 4.5).

---

## 4. Results

### 4.1 Gemini's 12, before and after

"Before" is section 1. "After, AI on" is a replay of the 12 as the page sends them. It used AI readings that were
already paid for, so it cost $0, and the 20 turns took 5 seconds. "After, AI off" comes from the new scorer, with the
AI blocked. #3 and #4 lean on the turns before them, so they were asked after #1 and #2, as in the user's chat.

| # | Question | Before (AI on) | After, AI on | After, AI off |
|---|---|---|---|---|
| 1 | …what was the clothing sector? | wrong question | **right**: the Sector databank's clothing card | right |
| 2 | Leading retailer in the clothing sector? | right | right: the clothing card, which names the leading retailer | right |
| 3 | …top category in that particular sector? | wrong | **right**: clothing categories | right |
| 4 | …how much people are spending on this? | wrong | **right**: clothing spending | right |
| 5 | Top category in beauty? | right | right: beauty's categories | wrong (Luxury LX2), as before |
| 6 | Valentine's Day vs what people planned? | refused | **right**: Expected vs actual, Valentine's Day | right |
| 7 | Verify CIP numbers against Forsta? | refused | **right**: the Forsta vs CIP check page | right |
| 8 | When do archived surveys get deleted? | refused | **right**: the Archive & deletion page | right |
| 9 | How does weighting work in CIP? | refused | **right**: Methodology | right |
| 10 | How is significance calculated here? | wrong question | **right**: Methodology | right |
| 11 | What changed recently on the platform? | wrong question | **right**: What's new | right |
| 12 | What's happening with geopolitics? | refused | **right**: the Middle East and gas prices tracker | right |
| | **Total right** | **2 of 12** (AI off: 0) | **12 of 12** | **11 of 12** |

#5 still needs the AI when the AI is off. That is expected: proposal 2 was not built (section 2).

### 4.2 The owner's own chats

Two chats from the owner's screenshots, with the Weighted switch on and the US market:
- Chat A, 4 turns: "Top food retailers, last 8 weeks" (asked twice), then "…in all past surveys", then "Not just 8
  weeks i said all surveys from start".
- Chat B, 2 turns: "Top food retailers in all Surveys ?", then "In all past surveys not just 2022".

**Before:** the screenshots showed a 2022 one-off study answering the first question, and a correction read as an
unrelated question. No replay was run on the old code, so that is all we know about "before".

**After:**

| Chat | AI on | AI off |
|---|---|---|
| A (4 turns) | 4 of 4: the weekly food retailer question; the repeat gives the same answer; the correction covers every wave | 4 of 4 |
| B (2 turns) | 2 of 2 | 1 of 2: "not just 2022" needs the AI to write the correction out |
| C, the clothing chat (Gemini's #1 to #4) | 4 of 4 | 4 of 4 |

### 4.3 Natural phrasing: the rules cap the score

The test used 136 natural turns: 30 questions, each typed four ways (plain, slang, long, loose period), plus 16
follow-up turns. Each turn was judged against what a right answer is about.

| Who answered | Right | Wrong | Old study | Refused |
|---|---|---|---|---|
| Today's rules alone (AI off) | 87 | 14 | 8 | 27 |
| Today's code with a perfect, free AI in the place where it asks the AI today | 89 | 13 | 6 | 28 |

**Even a perfect AI adds only 2 turns, and breaks none.** The reason is where the 49 failed turns fail:
- 24 never reach the AI. The rules refuse first, or a pick the rules are sure of skips the AI.
- 7 are period words that the AI is not allowed to change.
- 16 reach the AI, but the rules then veto its pick: a word in the question that no survey question uses.
- 2 have other causes.

**Claude driving the same survey tools fixed most of them.** On the 49 failed turns, Claude used the same tools as the
MCP connector (search questions, read results, trend, crosstab). It got **45 of 49** right with about 2.3 tool calls a
turn (5 at most). It also got 9 of 10 control turns right; those are turns today's path already gets right. Its 5
misses were gaps in the tools, not wrong readings:
- twice, the trend tool kept only the current wording's waves (197 of 268);
- twice, no tool showed the Methodology or What's new pages;
- once, it read 12 waves when every wave was asked for.

**A cheap model as the agent did worse.** A first prototype ran gpt-4o-mini as the agent (`api/ask_agent.py`) on 42
single questions:

| Set | Agent right | Today's path right |
|---|---|---|
| Real questions | 9 of 16 | 13 of 16 |
| Hard questions | 5 of 16 | 11 of 16 |
| Questions no survey asks | 10 of 10 | 9 of 10 |
| **All** | **24 of 42** | **33 of 42** |

A second version scored 8 of 15 against today's 11. Each answer cost about $0.65 to $0.74 per 1,000 answers. The median
answer took 5.2 seconds; the slowest 1 in 20 took 9 to 11 seconds. The $0.048 cap stopped it before 8 of its 50
questions were run. The conclusion: the agent design works with a strong model, and the cheap model is not good enough.

**Where today's AI spend goes.** All 868 test questions were traced offline. This cost $0: no AI was called, and the
cost was estimated at gpt-4o-mini prices.
- 40% of questions use no AI call.
- The other questions make 648 AI calls, about $0.22 if all were paid.
- 74% of that money goes on calls that leave the answer the same, or no better.
- The AI changed 185 answers: 47 became right, 32 became wrong, and 106 changed without a change in score.

### 4.4 The AI rescue, live check

- 3 slang questions refused by the rules ("which stores do ppl get food from", "how many ppl shop online", "how do ppl
  feel about where the economy is heading"): **all 3 answered**, from the survey question the AI restated. That took 4
  AI calls.
- 60 questions that no survey is meant to ask: 53 were refused by the rules. Afterwards, 2 of the 53 ended with an
  answer from a close survey question (travel abroad, daily public transport), and 51 stayed refused. The set counts
  those 2 as questions no survey asks, so they are close calls, not wins.

### 4.5 The new scorer's baseline

`scripts/ask_score.py` asks every labelled question set the way the Ask page asks it. For each answer it checks four
things: the survey question, the weeks, the group, and whether every figure in its sentences is shown in its own table,
chart or tiles. The AI is blocked, so a run costs $0. This baseline covered 964 turns at a median of 102 ms a turn.

| Set | Turns | Right | Wrong | Refused | Wrong, of those answered |
|---|---|---|---|---|---|
| natural (new: slang, loose periods, follow-ups, the owner's chats, Gemini's 12) | 156 | 106 | 23 | 27 | 17.8% |
| golden | 161 | 159 | 2 | 0 | 1.2% |
| fresh | 50 | 46 | 4 | 0 | 8.0% |
| researched | 58 | 45 | 13 | 0 | 22.4% |
| real | 232 | 191 | 35 | 6 | 15.5% |
| dev | 115 | 99 | 13 | 3 | 11.6% |
| hard | 132 | 88 | 31 | 13 | 26.1% |
| heldout | 30 | 22 | 7 | 1 | 24.1% |
| heldout2 | 30 | 17 | 10 | 3 | 37.0% |
| **all** | **964** | **773** | **138** | **53** | **15.1%** |

- **Confident but wrong:** 53 of the 522 answers given as sure (10.2%). This is the key number. It decides which kinds
  of question may keep an instant answer once the AI agent is in place.
- 174 answers state a figure that their own table, chart or tiles do not show. Ask's code works these out, often as a
  comparison with an earlier wave. An answer written by the AI must have none.
- A later run on the held-out follow-up chats (`scripts/ask_conversations.yml`, never tuned on) got 65 of 115 right
  with the AI off.

---

## 5. Reviews

A second reader reviewed the 30 Nov changes. It found **no blocking issues**, and 240 tests passed. It made four
non-blocking findings. They are being fixed now, and the numbers in this report come from before those fixes.

| Finding | What it could cause |
|---|---|
| A refusal was kept when the AI was skipped partway through a question | The same question asked later gets the refusal again, even with the AI back |
| `LEANS_ON` fires on "same-store" and "instead" | A new question using those words is treated as a correction of the last one and sent to the AI rewrite |
| The portal list kept an empty result when the search model was not ready | Answers by meaning stay off until the list changes (a publish or a restart) |
| The rescue retried a correct refusal ("did not ask this in the period you named") | A paid call that cannot help, and a rewording that could answer for the wrong weeks |

---

## 6. Spend

OpenAI calls on gpt-4o-mini, each run under its own cap:

| Run | AI calls | Dollars |
|---|---|---|
| Gemini's 12 rerun and probes (cap $0.01) | 17 | $0.0055 |
| Follow-up rewrite live check | 2 | $0.0001 |
| AI rescue live check (cap $0.015) | 72 | $0.0150 |
| Replay of the owner's chats and Gemini's 12 (cap $0.02 a run) | 1 | $0.00004 (the final run: $0) |
| gpt-4o-mini agent prototype (cap $0.048 for all its runs; the last call finished just over) | 240 | $0.0491 |
| **Total** | **332** | **$0.070** |

These cost $0:
- the 136-turn natural test (AI off, then a stand-in perfect AI);
- the 868-question cost trace (no network);
- the scorer baseline (AI blocked);
- the measurement of the portal's closeness floor;
- the prototype's dry run. Its $0.003 is an estimate from a scripted stand-in, not money spent.

Claude driving the survey tools used no OpenAI money. That work ran in Claude's own session.

---

## 7. Checks

| Check | Result |
|---|---|
| Full test suite, after the build (30 Nov, before the later agent work) | 948 passed in 68 s |
| The code review's own test run | 240 passed |
| Frontend type-check | no errors |
| Replay: the owner's chats and Gemini's 12, as the page sends them | 20 of 20 turns |
| Scorer, AI off | 773 of 964 right; 10.2% of sure answers wrong |
| Portal closeness floor (0.62) | no survey question among the 882 measured was taken by the portal |

**Not checked:**
- The full suite and the type-check after the four review fixes. Those fixes are still in progress.
- The Ask page in a browser. No browser check is recorded for this round's one-line change to `Ask.tsx`.
- The scorer with the AI on. The AI-on results here come only from the 20-turn replay and the live checks above.
- A check of 20 restated slang questions with a stand-in AI. It left no saved result, so it is not counted.
- The rescue on real traffic. It was checked only on the 3 + 60 questions in section 4.4.
- STG and the live server on :8000. Neither was touched, and Claude deployed nothing.

---

## What this led to

The rules, not the AI, cap Ask's score on natural questions. A perfect AI in the place where today's code asks it
added 2 of 136 turns. Claude, reading the whole question and driving the survey tools, got 45 of the 49 failed turns
right. So the user and the LLM council decided to make an AI agent the core of Ask (30 Nov 2026):
- One model reads the whole chat and drives the survey tools.
- Code fills in every figure. The AI never writes a number.
- Today's path stays as the fallback.

The cheap-model prototype shows that the choice of model matters, so models will be compared first. The tool gaps
found above are being closed: every wave in the trend tool, and a portal tool. The agent will be switched on only when
`scripts/ask_score.py` shows it beats today's path on every set, with no invented figures. Until then, the baseline in
section 4.5 is the bar it has to clear.
