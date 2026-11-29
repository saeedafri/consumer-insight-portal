# Ask CIP with a small paid AI: roadmap and architecture (29 Nov 2026, amended after Gemini's review)

For: the user, the manager, and Gemini's review, before anything is built.
Budget set by the user: an OpenAI API key with $5 of credit. Testing must stay under $2, with a hard stop at $1.90.
Replaces the v10 Colab training plan, which the user halted on 29 Nov 2026.

**Amended the same day** after Gemini's review: 8 technical findings plus a note on subscriptions. Each was checked
against the code and data before being accepted. Section 10 lists what changed, what was accepted only in part, and
why.

---

## 1. The idea in one paragraph

A small, cheap OpenAI model **understands** the question: which survey question or questions, which answers, groups,
which surveys, and whether it is "among", "not", "both" or "top". It writes this as a short JSON **plan**. Ask's own code
then:

- **checks** the plan with fixed rules;
- **computes** the exact figures from the published files;
- **writes** the answer with its templates in the manager's layout.

The AI never sees respondent data or figures and never writes a number. Every plan is **saved** under the exact
question. Plans say "latest survey" or "last 4 surveys", not fixed dates, so a saved plan picks up new surveys by itself.

---

## 2. What "100% accurate" can and cannot mean here

No system is 100% right on questions people type freely, ChatGPT, Claude and Gemini included. Some questions are
vague ("shopping trends"), some have two right answers, and some test answer keys disagree with each other. What this
design does guarantee:

| Promise | How |
|---|---|
| Every figure is exact | computed by `api/ask_figures.py` and `api/ask_engine.py` from the published counts, never by the AI |
| A wrong pick is visible | every answer shows the survey question, its wording, the survey date and the base (n) |
| Unsure means asking, not guessing | if the AI offers two equally likely questions, or its plan fails the checks twice, Ask asks "Did you mean A or B?" |
| No wrong answer flashes on screen | a question going to the AI shows "Checking survey questions…" and then one checked answer |
| Wrong answers fall sharply | measured on every test set (section 6) before it goes live |

The target is near-zero confidently wrong answers, with the rest either right or asked back. Every number in section 6
is measured, not promised.

---

## 3. Architecture

```
 Analyst's question (portal Ask box, or Claude/ChatGPT through the MCP server)
        │
        ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ TIER 0  Saved answers, EXACT question only                $0 · ~1 ms        │
 │  · key = the question normalised (lower case, spaces and end punctuation   │
 │    trimmed) + market + AI model                                            │
 │  · sources: answers kept in memory (500), verified answers                 │
 │    (config/ask_verified.yml), saved AI plans (logs/ask-learned.json)       │
 │  · NO reuse by closeness of meaning: "Walmart shoppers who bought at       │
 │    Target" and "Target shoppers who bought at Walmart" are 0.996 close and  │
 │    have different answers (measured)                                       │
 │  · a saved plan whose survey question this person may not see is a miss    │
 └─────────────────────────────────────────────────────────────────────────────┘
        │ not found
        ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ CANDIDATES  built for the AI                              $0 · ~50-150 ms   │
 │  · single question: Ask's search (bge-small + 16,050 example asks +        │
 │    keywords), up to 12 candidates                                          │
 │  · compound question ("among", "both", "vs", groups): each part searched   │
 │    on its own and joined (ask_plan.candidates: every needed question was   │
 │    in its list for 123 of 126 hard and 29 of 29 held-out-2 questions)      │
 │  · each candidate: FULL wording (never cut); answer labels = every label   │
 │    sharing a word with the question + the first 25 (98 questions have more │
 │    than 25, one has 140); waves, first and last date, market, family, and  │
 │    its screener (who is asked it; computed at publish)                     │
 │  · a token budget of ~3,000 per call: if over, the lowest candidates go    │
 └─────────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ TIER 1  local answer                         OFF by default                 │
 │  · turned on only for a kind of question shown ≥ 99% right on questions    │
 │    it never saw; the reader caused 35 of the real set's 44 misses           │
 └─────────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ TIER 2  AI plan writer (OpenAI)                                             │
 │  · single question: gpt-5-nano, minimal reasoning        ~$0.0002-0.0003   │
 │  · compound plan: gpt-5-nano or gpt-5-mini, whichever P3's check on the    │
 │    30 held-out-2 questions shows right more often         up to ~$0.002    │
 │  · in: a fixed instruction block (~1,200 tokens, the same on every call, so │
 │    OpenAI caches it at 90% off) + question + candidates                    │
 │  · out: strict JSON (OpenAI Structured Outputs; every field present, empty │
 │    when unused, no free-form keys):                                        │
 │      pick / alt · ask · among · groups: [{name, condition}] · op (share,   │
 │      top, counts, chain, trend) · when · market · test                     │
 │      condition: {question, answers[], any, between[], not, either[],      │
 │      both[]}, nested at most 2 levels                                      │
 │      when: {kind: latest | last_n | all | year | dates | first_vs_latest,  │
 │      n, year, dates[]}: dates only when the question names them            │
 └─────────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ CHECK  fixed rules, no AI                                $0 · <1 ms         │
 │  · every question code is one of the candidates; every answer name exists  │
 │  · "when" resolves to surveys that exist and this person may see; market   │
 │  · "not / never / didn't / without" in the question ⇒ a not in the plan    │
 │  · a follow-up asked only of a subgroup is never read as a share of all    │
 │    adults unless the plan says so (screener check: stops Y022's            │
 │    "100% of 37")                                                           │
 │  · groups and surveys under 30 people kept off charts and cards (exists)   │
 │  fail ⇒ one retry with the reason; fail again or "alt" ⇒ "Did you mean?"   │
 └─────────────────────────────────────────────────────────────────────────────┘
        │
        ▼
 RUN, by the kind of plan (when is turned into survey ids now, never when saved):
  · one survey question, any period or standard group (gender, generation, income, region…)
      → api/ask_figures.py: one pre-built file holds every survey of the question, ~2 ms, as today
  · several questions for the same people (among, not, both, either, custom age bands, funnels)
      → api/ask_engine.py, given survey ids, so annual, ad hoc and China surveys work (today: US weekly tracker only);
        up to 26 surveys per plan (the respondent files are read one per survey; beyond 26, pooled or a narrower period)
        │
        ▼
 LAYOUT (api/ask_layout.py + Ask.tsx, exist): bold direct answer, three cards, chart, evidence,
 dig-deeper chips, Excel export. No AI tokens for wording.
        │
        ▼
 SAVE the plan with its "when" (logs/ask-learned.json; on Azure logs/ is /home/cip/logs, kept across deploys)
```

**When the AI is unavailable** (cap reached, key refused, network down, or no reply within 10 s overall, one retry
included), Ask answers as it does today, with its rules and its own reader. It marks that answer "quick answer" and the
admin health report says why. Ask never stops answering.

**MCP for analysts with company Claude or ChatGPT seats.** `api/mcp.py` already serves Ask's tools. A Claude Team owner
adds it once as a custom connector, and analysts then ask in Claude at no extra cost to us. Company seats only: there,
Claude reads the figures.

---

## 4. Cost

### 4.1 Per new question

Prices per million tokens:
- **gpt-5-nano:** $0.05 in, $0.005 cached in, $0.40 out.
- **gpt-5-mini:** $0.25 in, $2.00 out.

| Part | Tokens | gpt-5-nano | gpt-5-mini |
|---|---|---|---|
| Fixed instructions (cached after the first call) | ~1,200 | ~$0.000006 | ~$0.00003 |
| Question + candidates (median ~1,000, capped at ~3,000) | ~1,000-3,000 | ~$0.00005-0.00015 | ~$0.00025-0.00075 |
| Reply with minimal reasoning (single / compound) | ~300 / ~650 | ~$0.00012 / ~$0.00026 | ~$0.0006 / ~$0.0013 |
| **Total** | | **~$0.0002-0.0004** | **~$0.0009-0.002** |

**Expected mix:** about 80% single questions on gpt-5-nano and about 20% compound questions, on gpt-5-mini if it wins
P3's check. That is **about $0.25-0.60 per 1,000 new questions**. An exact repeat costs $0.

### 4.2 The $5 credit

| Use | Spend |
|---|---|
| Testing (section 5, P2 and P3), all test sets | planned ~$1.50, hard stop $1.90, enforced by a running spend file |
| Live use from the remaining ~$3 | ~5,000-12,000 new unique questions, depending on the compound share; repeats free |

**Before paying anything, check your subscriptions.** OpenAI's developer guide says ChatGPT Pro ($100-500 a month by tier)
and ChatGPT Business plans include monthly OpenAI API credits:

- **Who can claim:** the subscription must have been active for 7 days, and the same person and email must own both the
  subscription and the API account.
- **How:** ChatGPT Settings → Billing, or platform.openai.com Billing.
- **Not included:** ChatGPT Plus.

If your plan qualifies, testing and live use cost nothing extra.

Google AI Pro is reported to include $10 a month of Google Cloud credits that the Gemini API can use. This needs a $5
prepayment and is not confirmed on a current official page. Not needed for this plan.

### 4.3 Guards

- **A monthly cap:** `CIP_ASK_BUDGET_USD`, exists. Set it to $3; at the cap, Ask falls back to the free path.
- **Accurate spend:** spend counts cached tokens at their real price (OpenAI reports them in `cached_tokens`). Today
  `charge()` counts them at the full price, 10× too high.
- **A per-person daily limit on AI calls:** new, for example 200 a day.
- **A pause on refusal:** a 15-minute pause after OpenAI refuses the key; exists.
- **Unknown models are costed high,** so the cap stays a cap; exists.
- **Admin health report:** spend, AI calls, exact-repeat hits, retries and "Did you mean?" counts.

---

## 5. Roadmap

| Phase | What | Spend | Time (estimate) | Gate to go on |
|---|---|---|---|---|
| **P0 Honest scores** | The held-out scorer checks the headline figure for a single-figure question (Y009 was marked right with 68.3% in the headline). A test harness with a running $ cap across all runs, dry-run with a fake AI (no network). Re-score today's Ask honestly. | $0 | ~2 h | new honest baseline recorded |
| **P1 Plumbing** | gpt-5 request settings (no temperature, `max_completion_tokens`, `reasoning_effort`); `charge()` with cached tokens; the plan schema (section 3) and its translation into the engine's and figures' formats; exact-match saved plans (closeness reuse removed for AI-saved plans); the candidate builder (full wording, answer cap, token budget, compound union); the engine given survey ids; screener links computed at publish from the respondent files ($0, no AI); 10 s overall deadline; tests for each | $0 | ~1 day | all tests pass; the schema accepted by OpenAI's validator on a $0.01 probe |
| **P2 Single questions with AI** | All 9 test sets (868 questions) with gpt-5-nano reading every new question; one comparison run with gpt-4.1-nano or gpt-4o-mini | ≤ $0.60 | ~2 h | model chosen on right / asked back / wrong; latency measured |
| **P3 Compound plans with AI** | First a ≤ $0.05 check on the 30 held-out-2 questions: gpt-5-nano minimal, gpt-5-nano low, gpt-5-mini minimal. Then the winner on hard (132), held-out-1 (30), held-out-2 (30) and real (232). | ≤ $0.85 | ~1 day | held-out sets clearly up, no set worse, wrong answers down |
| **P4 Finish** | "Checking survey questions…" then one answer (no swap); "Did you mean?" when the AI gives two or the checks fail; per-person limit; health counters; What's new, CHANGELOG, API docs; full tests, type-check, browser check on a separate port (never :8000) at every width | $0 | ~½ day | review passed |
| **P5 Staging** | After your yes: patch to `cip-stg` (you commit); you add the key and `CIP_ASK_BUDGET_USD=3` to the Azure app settings; `/healthz` 200 after deploy | $0 | ~1 h | your approval |

**Total planned test spend: about $1.50; it cannot go over $1.90.** The v10 Colab training plan, the 0.5B model and
new pattern rules are stopped. Only clear bugs are fixed meanwhile.

---

## 6. How it is judged (every phase, the same way)

- **All 9 test sets:**
  - golden 161, fresh 50, researched 58, real 232, dev 115, no-answer 60;
  - hard 132, held-out-1 30, held-out-2 30.
- **Three counts per set:** right / asked back with the right one among the choices / wrong. McNemar's test against
  the honest P0 baseline.
- **Speed:** a new question's answer within ~1-2 s, including the call to OpenAI, behind "Checking survey questions…".
  An exact repeat takes ~1 ms.
- **Memory:** unchanged (no new local model). Measured in the 1-CPU, 4 GB container.
- **Spend:** dollars per run and per question, from OpenAI's token counts, cached tokens included.
- **Where we start** (today, before P0's honest re-score, so held-out-2 may fall):
  - golden 159, fresh 46, researched 44, real 188, dev 99, no-answer 56;
  - hard 69, held-out-1 18, held-out-2 14.

What earlier tests already showed (14 Nov 2026):
- The AI checking only the unsure questions took golden from 154 to 159.
- gpt-4.1 scored 155 against gpt-4o-mini's 151 on the whole set.

The compound questions have never been given to an AI plan writer. That is P3's measurement.

---

## 7. What leaves the company

- **Sent to OpenAI:** the analyst's question, and candidate survey questions' wording, answer labels, dates and
  markets.
- **Never sent:** respondent data, counts, percentages or figures.
- OpenAI's standard API does not train on API data by default, but keeps it for up to 30 days for abuse monitoring.
  Zero retention needs a separate agreement with OpenAI, or Azure OpenAI inside Coresight's Azure.
- Azure OpenAI is a small code change (its own address, `api-key` header and deployment name), not one line, and needs an
  Azure OpenAI resource approved.
- The key lives only in `.env` (local) and the Azure app settings, never in code or git.

---

## 8. Already built vs new

| Part | State |
|---|---|
| Search (bge-small + example asks + keywords), compound candidates (`ask_plan.candidates`), reader, rules | exist; reader and rules kept as the fallback |
| AI call with strict JSON, spend cap, refusal pause, provider switch | exists (`api/ask_model.py`) |
| Saved readings (exact) and saved plans | exist; closeness reuse removed for AI-saved plans |
| Figures for one question across all its surveys | exists (`api/ask_figures.py`) |
| Plan engine with among / not / either / both / between / top / chain / test | exists (`api/ask_engine.py`); new: survey ids beyond the US tracker |
| Manager's layout, Excel export, "Not what you meant?" | exist |
| MCP server | exists (`api/mcp.py`) |
| Plan schema safe for Structured Outputs, "when" resolved at run time, candidate builder, plan checks, screener links | **new (P1)** |
| gpt-5 settings, cached-token pricing, cached instruction block, 10 s deadline | **new (P1)** |
| One answer after "Checking survey questions…", per-person limit, health counters, honest held-out scorer | **new (P0, P4)** |

---

## 9. What the user provides

1. Check your ChatGPT plan first (Settings → Billing): Pro or Business may cover this with included API credits.
   Otherwise create an API key at platform.openai.com with the $5 credit.
2. Add the key to `.env` as `OPENAI_API_KEY`.
3. A yes to the spend: tests at most $1.90, then a $3 monthly cap live.
4. Later, for P5, the same key and cap in the Azure app settings.

---

## 10. Review log: Gemini's findings, checked (29 Nov 2026)

How each was checked: against the code (`api/ask_engine.py`, `api/ask_model.py`, `api/ask_index.py`), the published
data, and a local run of the bge-small search model. No network calls, no spend.

| # | Gemini's finding | Checked | Decision |
|---|---|---|---|
| 1 | Reusing a saved plan for a question ≥ 0.91 close in meaning gives silent wrong answers | **Confirmed.** Measured with bge-small: Walmart/Target swapped 0.996; "personal" Prime vs Prime 0.959 (53.0% vs 68.3%); share vs which beauty products 0.944; in store vs online 0.920. All four pass a "same names and groups" check. | **Accepted.** Exact normalised question only, for AI-saved plans and learned answers. Admin-verified answers also move to exact match (same risk). **Partly changed:** Gemini asked for one cache per user. Instead the key includes the market, and a saved plan is ignored for anyone who may not see its survey. Execution always re-checks access, so nothing leaks, and repeats across users stay free. |
| 2 | Saved plans with fixed dates never pick up new surveys | **Confirmed.** `ask_engine.run` takes literal dates (`plan["waves"]`). | **Accepted.** A "when" spec (latest, last N, all, a year, named dates, first vs latest) is turned into surveys at run time; fixed dates only when the question names them. |
| 3 | OpenAI's strict JSON mode rejects the engine's `by.groups` (free-form keys) | **Confirmed.** Structured Outputs needs every key declared, every field required, no extra keys; `groups` is a dict keyed by group name. | **Accepted.** Groups as a list of {name, condition}; nullable fields; conditions nested at most 2 levels; turned into the engine's format in Python. A $0.01 probe checks the schema in P1. |
| 4 | The engine only runs the US weekly tracker and caches 64 respondent files | **Confirmed.** `surveys()` keeps `study_type == "tracker"` of one country; `people_of` has `lru_cache(maxsize=64)`. | **Accepted.** Single-question plans (any period, standard groups) run through `ask_figures.py` as today; compound plans through the engine, given survey ids (annual, ad hoc, China), up to 26 surveys a plan. |
| 5 | Full answer lists can blow up the prompt; one search misses compound parts; one-wave archive crowds the list | **Confirmed** for size: median 6 answers, 95th percentile 21, 98 questions over 25, the largest 140 (SHOPPABLE_LIVESTREAM Q23) and 134 (FW5). Compound parts: `ask_plan.candidates` already searches part by part. | **Accepted:** full wording; answers capped (labels sharing a word with the question + first 25); ~3,000-token budget per call; part-by-part candidates for compound plans. **Deferred, measure first:** a new down-rank for one-wave archive questions. Search already adds a bonus for long-running, recent questions (`STANDING`), and the AI sees each candidate's waves and dates. If P2 shows archive questions pushing the right one out, it is added then. |
| 6 | Showing the local answer, then swapping in the AI's, erodes trust | **Valid** (a design point, not a bug). | **Accepted:** "Checking survey questions…" then one answer. **Changed:** Gemini asked for a 10-12 s timeout per call. With one retry that could mean a 24 s wait, so the deadline is 10 s overall, retry included, then the quick answer marked as such. |
| 7 | `charge()` ignores cached tokens; test nano minimal vs low vs gpt-5-mini on compound plans | **Confirmed:** `charge(name, tokens_in, tokens_out)` has no cached rate. | **Accepted both:** cached-token pricing in P1; a ≤ $0.05 three-way check on held-out-2 opens P3, and compound plans go to whichever wins. |
| 8 | Keep Tier 1 (local answer) off by default; privacy wording | **Valid.** The reader caused 35 of 44 real-set misses. OpenAI keeps API data up to 30 days for abuse monitoring. | **Accepted:** Tier 1 off unless proven ≥ 99% on unseen questions; section 7 reworded. **Corrected:** Azure OpenAI is a small change (own address, `api-key` header, deployment name), not "one line". |
| — | ChatGPT Pro, Google AI Pro and Claude Pro may include API credits | **ChatGPT Pro and Business: confirmed** by OpenAI's developer guide ($100-500 a month by Pro tier; Plus excluded; same owner and email; 7 days active). **Google AI Pro $10 a month:** reported, $5 prepayment, not confirmed on a current official page. **Claude Pro: none,** per Gemini; not checked further. | **Accepted:** check the ChatGPT plan before paying (sections 4.2, 9). |

Sources for the subscription check: [OpenAI, API credits for ChatGPT subscribers](https://developers.openai.com/api/docs/guides/chatgpt-api-credits);
[Google, developer tools for AI Pro and Ultra](https://blog.google/innovation-and-ai/technology/developers-tools/gdp-premium-ai-pro-ultra/);
[Google, claim Cloud credits in AI Studio](https://blog.google/innovation-and-ai/technology/developers-tools/google-cloud-credits-gdp-ai-studio/).

---

## 11. Results so far (29 Nov 2026, P0-P2 done, $0.27 of the $1.90 cap spent)

**Model choice.** One-question probes, about $0.0005 in all:
- gpt-5-nano at minimal reasoning misread a plain Costco grocery question twice (no pick, a region split).
- gpt-5-nano at low reasoning picked the right question, missed "Costco", and took 5.2 s.
- gpt-4.1-nano is not available on this key.
- gpt-4o-mini was fully right in 1.0 s for $0.0001.

P2 therefore ran gpt-4o-mini, the model Ask's instructions were tuned on. (Totals corrected on 29 Nov: first written 100 too low, as 598 and 604; the differences were right. These P2 runs also sent Ask's own sub-questions to the AI, a harness bug; the final, corrected comparison is in `08-progress-report-p0-p3-2026-11-29.md`.)

All 868 questions, against the reader alone with the P1 code (AI off: 698). Each route's change is shown as fixed / broken:

| Route | golden | fresh | researched | real | dev | no-answer | hard | held-out-1 | held-out-2 | Total | Fixed / broken |
|---|---|---|---|---|---|---|---|---|---|---|---|
| AI off (P1 code) | 159 | 46 | 45 | 191 | 99 | 56 | 70 | 18 | 14 | 698 | — |
| AI reads every question + guard | 153 | 45 | 44 | 199 | 102 | 53 | 69 | 18 | 14 | 697 | 37 / 38 |
| **AI on unsure questions + guard** | 155 | 46 | 45 | **201** | 101 | 53 | 71 | 18 | 14 | **704** | 33 / 27 (p 0.52) |

**What the measurements show:**
- Reading single questions with gpt-4o-mini helps real staff questions (+16 / −6). It fixes the reader errors the review
  found: "eating out less", financial optimism, TikTok Shop, and which categories people cut back on.
- Overall the gain is not statistically significant.
- Reading every question is no better than reading only the unsure ones, and adds ~2 s per new question.
- The guard, a new rule: when the reader finds no survey that asks a question and the AI picks one that lacks a word of
  it, the reader's answer stands. It cut the no-survey losses from 6 to 3.
- The held-out sets did not move. Their compound questions ("among", "not", groups) never reach this reading, so P3 is
  where the largest remaining failures are.
- Answer keys disagree between sets for some questions, so swings of 1-2 points mean little.

**Cost measured:** ~$0.0003 per AI reading. Reading only unsure questions costs about $0.12 per 1,000 new questions.

**Code default now:** the AI reads only unsure questions (`CIP_ASK_AI_EVERY` off), with gpt-4o-mini and the guard on.
