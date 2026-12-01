# Ask CIP agent core: live handoff (30 Nov 2026)

For any agent taking over (usage limit, crash, new session): read this, then `status/README.md`. Every running job, fix,
result and next step of the Ask CIP agent work is here, with the commands to check or restart it. Update this file when
a job starts, finishes or fails. Newest change at the top of each section.

**Hard rules** (CLAUDE.md and the owner): never commit, push, merge or tag; never stop or restart :8000 or cloudflared;
never read, edit, print or replace API keys or `.env` (the NVIDIA key is named `NVIDIA_API`); no paid AI spend beyond what
is written below without the owner's yes; never write into the repo's `logs/`; run pytest only from the repo root.
Scratch: `/private/tmp/claude-501/-Users-mohdsaeedafri--claude-spares-spare-OLMvCD/87425fbd-02a8-4f45-9bdb-aea37d1a3606/scratchpad/r5/`
(called `r5/` below).

**1 Dec: Ask CIP V2 (Claude).** Owner's master spec; work and evidence (it holds survey figures, so outside both repos): /Users/mohdsaeedafri/All-Code-Base/cip-ask-v2-evidence/ (PROGRESS.md, checkpoint.json, ROOT_CAUSE_AUDIT.md, ARCHITECTURE_DECISIONS.md). Phase A done, AI off and $0: retrieval lists every needed question for 12 of 12 scorable sample questions; answers fail later (the reader's one-question pick, period words anchored to today, no multi-question, net-by-category or biggest-movers operations, layout). Building V2 behind a switch that stays off: config/ask_v2.yml, api/ask_v2*.py. End of 1 Dec: built and wired (off), tests pass, every sample question behaves as the client document asks; an independent held-out set shows it far below the release gate; resume from PROGRESS.md in the evidence folder. Later 1 Dec: a private export of the current working tree (code, schemas, redacted diff, hashes, development-failure traces, synthetic fixtures, a proposed train/dev label set) is in exports/ in the evidence folder; rebuild with scripts/build_export.py there.

**30 Nov, late: the owner takes over.** Full handoff: `docs/ASK-CIP-FULL-HANDOFF-2026-11-30.md` (architecture, every
result and dollar, mistakes, next steps). The pick path (`show_answer`) scored about 5 of the manager's 13 against 8 without
it; run 7 (271 turns, pick path) finished: 196 of 271, 26.0% of figure replies wrong, 147 on run 6's 205 agent turns (run 6: 162), $0.246. Every run output and script is now in /Users/mohdsaeedafri/All-Code-Base/cip-review-evidence-2026-11-30/ (outside both repos: it holds survey results, and the cip-test GitHub repo is public). Found while writing the handoff: api/mcp.py:213 reads book wave keys `prior`/`ly`, but books name them `prior_survey_id`/`ly_survey_id`, so prior-week and last-year figures carry no date (open).

## The goal and the gate

Make one AI model the core of Ask CIP: it reads the whole conversation, drives the survey tools (api/mcp.py), and code
fills in every figure (api/ask_agent.py). Today's pipeline (api/assistant.py) stays as the fallback. It is switched on
(`ask_agent` in config/access.yml, or `CIP_ASK_AGENT`) only when `scripts/ask_score.py` shows it beats today's path on
every set, at about 95% on natural phrasing and held-out conversations, with no invented or mislabelled figure.

## Manager's 13 sample questions (Ask CIP Sample Questions.docx, 30 Nov 2026; harness r5/manager/run.py)

| Run | Right | Partly | Wrong / no answer | Cost |
|---|---|---|---|---|
| Today's pipeline | 2 (#2 food retailers, #13 lipstick refusal) | 4 | 7 | $0 |
| Agent, gpt-5-mini, before the fixes below | about 3 | 3 | 7 | $0.02 |
| Agent after them (runs differ: the same question right in one run, wrong in the next) | about 5 (#2, #3 "gaining 66.1% vs 63.8%", #5 "Millennials 26.7%", #7, #13) | 3 | 5 | $0.02 a run |
| Agent, `CIP_ASK_REASONING=low`, before the last-round fix | 4 | 2 | 7 said "I can't access the survey data… shall I fetch it?" after reading it | $0.031 |
| Agent, minimal reasoning, after the last-round fix (30 Nov; 4–13 s, none over 20 s) | 8 (#2, #4 five categories online vs in-store, #5, #6, #7, #8 TF5 42.6% as the manager, #10 CS1 under $25k, #13) | 2 (#1 CS2 only; #11 Q6 movers) | 3 (#3 "vs last year" with a Dec 2020 figure; #9 asked back; #12 fell back to Ask's own path) | $0.023 |
| Agent, low reasoning, after the last-round fix (30 Nov) | 8 (#2, #3, #5, #6 utilities 56.5%, #7, #9, #12 HX2 37.9% vs 25.6%, #13) | 4 (#1 CS2 only; #4 groceries only and 20.6 s; #8 TF1 not TF5/TF6; #10 right data, garbled text) | 1 (#11) | $0.042 |

Sources the manager's answers use: sentiment CS1 (personal finances) + CS2 (economy); spending pressure Q6 (expenses
changed by category); tariffs TF5 (changed behaviour, 42.6%) then TF6 (how); online vs in-store Q3 vs Q2; Costco Q4 by
generation; GenAI D31; spend next year HX2/NY2 (event expectations); GLP-1 GP1 monthly.

Fixed (full suite 1,004 passed; synced to cip-stg, owner commits): business terms added to config/ask_semantic.json for
CS1, CS2, Q6, Q2, Q3, TF5 (general wording, not the manager's sentences, so the 13 stay a fair check); totals of two answers
[F3+F2] computed by code (nets); any other bracket form refused, never shown ("[F11+F1]" reached the page); a figure the
model types that is exactly one figure it read becomes that reference and is checked like one (it was refused); a figure
typed beside its own reference counted once; the source is the entry the tools read (Q6 was recorded as DS1); the
reasoning effort of gpt-5 models is CIP_ASK_REASONING (minimal by default).

Root cause found 30 Nov: the agent has 3 tool rounds; the reply after them has the tools off (`tool_choice: none`)
and, untold, gpt-5-mini wrote "I can't access the survey data" with the figures already read (Walmart 66.1% vs 63.8%).
Fixed: that reply is told to answer from what was read (api/ask_agent.py LAST_ROUND; test in test_ask_agent.py). Low
reasoning: median ~16 s, 2 of 13 over the page's 20 s, ~$0.0032 a question (minimal ~$0.0015). Rendering faults seen in
the rerun (results r5/manager/results-agent-low.json): "--11.1 pts" and a figure repeated (#10), "n=404n=404" (#11) are
fixed in api/ask_agent.py render (typed sign before a change dropped, back-to-back references parted by a comma, the
same figure twice in a sentence shown once; test in test_ask_agent.py), not yet rerun on the 13 (this run's $0.10 cap has
$0.026 left). The two runs get 8 right each but not the same 8: 11 of 13 are right in one run or the other, so run-to-run variance,
not missing data, is now the main loss. Fixed after the minimal run: a period named ("last year", "prior week") must be
a cited figure of it, its comparison column or a wave that far before (api/ask_agent.py problems_in; test
test_a_period_named_must_be_a_figure_cited); full suite 1,007 passed; synced to cip-stg. The $0.10 approved for these
runs is used ($0.155 of the $0.158 cap in r5/manager/spend.json): any further paid run needs the owner's yes.
Still open: long answer labels repeated after each figure (#4, #6); #1 calls a current figure "prior week".
Full suite 1,006 passed, type-check clean; cip-stg 951 passed, 53 skipped (synced: api/ask_agent.py,
tests/test_ask_agent.py, docs/CHANGELOG.md, frontend/src/screens/WhatsNew.tsx, this file).

Open, by cause: gpt-5-mini at minimal reasoning is erratic in multi-step lookups (says it has no figures after searching;
right one run, wrong the next) — next test: CIP_ASK_REASONING=low on the 13, then the 271; the five-part layout the
manager specifies (cards, chart, follow-up chips) exists only for Ask's own answers — the agent's answers would need to be
rendered through it (the agent picks the question, period and group; Ask's own code writes the answer); "what changed
most" needs a biggest-movers summary; "will consumers spend more next year" needs the forecast explanation with event
choices.

## Synced to cip-stg (30 Nov ~13:00 IST, working tree only, nothing committed)

Latest (30 Nov, late): 9 more files copied after the review fixes below: api/ask_agent.py, api/assistant.py, api/main.py,
tests/test_ask_agent.py, tests/test_assistant.py, tests/test_access.py, tests/test_ask_agent_route.py, docs/CHANGELOG.md,
frontend/src/screens/WhatsNew.tsx, plus this file. Each cip-stg copy was first checked to equal cip-test's HEAD or an
earlier sync (no staging-only lines). api/ask_model.py is unchanged since the last sync and equals cip-test apart from
the staging key line. cip-stg: 950 passed, 53 skipped. Not committed: the owner commits and pushes.

30 files copied from cip-test (the Ask CIP code, config, page, tests, docs, scorer and labels); api/ask_model.py took
cip-test's code with cip-stg's own TEMPORARY_KEY line kept byte for byte (checked by hash, never printed). Before copying,
every cip-stg file was checked to be an older cip-test version (scratchpad r5/sync_check.py); the only staging-only line
was that key. cip-stg: full suite 947 passed, 53 skipped (the search model is not in cip-stg), frontend type-check clean.
The agent is off there (`ask_agent: "off"`); staging answers with Ask's own path plus today's fixes. To try the agent on
staging without a redeploy: app setting `CIP_ASK_AGENT=shadow` (compare silently) or `on`; `CIP_ASK_AGENT_MODEL` picks
another model; the monthly cap is `CIP_ASK_BUDGET_USD` ($3 default). The owner commits and pushes (branch stg-deploy).
Not synced on purpose: cip-staging.env / cip_staging.env (secrets), research notes, the ChatGPT outputs/ folder.

## Running now (updated 30 Nov ~13:30 IST)

Nothing. The review workflow `wf_6d833e98-d6c` finished: 19 verdicts, 5 confirmed real, all 5 fixed (table below).

## Built 30 Nov (not yet measured with the AI): the agent picks, Ask's own code writes

When one survey question answers a question, the agent calls `show_answer(survey_id, qcode, question in full)` and Ask's
own path answers that question from that survey question (api/ask_agent.py draw → api/assistant.py ask, quick, no AI):
its figures, period, chart, cards and follow-ups, `understood: "agent pick"`, `asked_as` the written-out question ("Read
as: …" on the page). No figures there, or a survey the person cannot see: the agent is told and writes the answer itself.
api/main.py agent_kept keeps "agent pick". The agent's rule teaches the period words Ask's reader reads, checked free on
real data (r5/manager/words_check.py, since_check.py, phrase_check.py): "in the latest week", "this week vs last week",
"over the last N months", "over the last 12 months", "since the start" ("since the survey began" fails on Q4), "in 2025",
"among women", "by generation", "by household income". The reader does not read "past N months" or "past year" on purpose
(survey wordings say "in the past 12 months"), and has no week-vs-same-week-a-year-ago: the agent writes those itself.
Free check of draw on the lost period turns (r5/manager/draw_check.py): GLP-1 since the start 20 waves with a line chart,
economic outlook 145 waves, tariffs TF5 42.6% (the manager's figure), Costco by generation. Test:
test_a_picked_survey_question_is_answered_by_asks_own_code. Full suite 1,008 passed (one unidentified test failed once in
a slow 3 m 40 s run, then passed twice), type-check clean, synced to cip-stg. Next: measure it (paid, owner's yes).

## Run 6: today's fixes on the 271 turns (owner approved; gpt-5-mini minimal; $0.345 cap reached at turn 205)

Output r5/score/bake6-lastround.txt / .json / .rows.jsonl. A first start crashed on turn 2 (the period check read an
empty figure slot; fixed, test extended, ~$0.003 spent); the restart ran with cap $0.345 so both stay inside $0.35.

| | Turns | Right | Notes |
|---|---|---|---|
| All 271 as scored | 271 | 217 (bake5 195; pipeline alone 168) | wrong of figure replies 16.4% (bake5 18.9%, pipeline 28%); confident-but-wrong 13.1% |
| Turns the agent ran (0–204) | 205 | 162 (bake5 on the same turns 146) | gained 34, lost 18; "no access" replies 0; 20 refused by the guards and answered by Ask's own path (bake5 1) |
| After the cap (205–270, Ask's own path) | 66 | 55 (bake5's agent 49) | not an agent result |

Cost rose to ~$0.0017 a turn (bake5 ~$0.0012): more turns now answer instead of refusing, and the guards' rewrites.
Main loss left: period questions ("since the beginning", "over the past year") where the agent read question_trend's
whole range but cited only the latest figure ("GLP-1 use since the beginning" → "Yes: 15.8%"), 10 turns. Not a
missing tool: the model chooses what to cite. Root fix proposed: the agent picks question, period and group; Ask's own
code writes the answer from them (the five-part layout, the period's chart), so coverage no longer rests on the model.

## Confirmation run (owner approved; gpt-5-mini, all 271 turns scored as the page shows them; $0.32)

| Path | Held-out conversations (115) | Natural (156) | All 271 | Wrong figure replies |
|---|---|---|---|---|
| Today's pipeline | 65 | 103 | 168 | 28% |
| Agent, gpt-5-mini | **87** | **108** | **195** | 41 of 217 (19%) |

Output `r5/score/bake5-confirm.json`. The agent gets 63 turns right that the pipeline gets wrong, the pipeline 36 the agent
gets wrong. Against round 3 it gained 29 turns and lost 25: gpt-5-mini varies a lot between runs, so single runs cannot
measure small fixes (the merged estimate of 213 assumed earlier right turns stayed right). 16 of the 25 lost turns were the
model declining without a tool call ("no access to the survey data", "No survey asks that exact phrasing").
Fixed after it (full suite 1,002 passed; synced to cip-stg): the first round must call a tool (`tool_choice: "required"`,
api/ask_agent.py converse; the NUDGE second chance removed), and SYSTEM says never decline because the wording differs.
Not yet measured: a run with that fix (~$0.32 for all 271 turns; total test spend so far ~$1.21, past the $1 approval).

## Fixed after the review's first findings (30 Nov; full suite 1,005 passed, type-check clean)

| Finding | Fix | Where |
|---|---|---|
| "Census-weighted" in the question's words gave weighted figures to people without the weighted feature, on the page and through MCP (pre-existing) | the words switch weighting on only with the feature (`weights_allowed`, part of the answer cache key); the agent reads the words the same way | api/assistant.py answer, ask; api/main.py ask_answer; api/ask_agent.py answer; tests in test_assistant.py, test_ask_agent.py, test_ask_agent_route.py |
| Correct sentences refused because the previous figure's labels were read as this one's; list headings and prior-week figures shown as current | label check reads only the words leading into each figure, minus the previous figure's labels; the page shows "(all adults)", "(prior week)", "(last year)" and the group beside a figure the sentence does not name | api/ask_agent.py mislabelled, spoken, render |
| Blocker: the Ask page showed only the first line of an agent answer; markdown showed as ** | every line shown (the rest as a list under the headline; a no-figure answer keeps its line breaks); the agent writes plain text | frontend/src/screens/Ask.tsx Reply; api/ask_agent.py plain, SYSTEM |
| The bakeoff credited refusals, portal replies and slow answers the page throws away, skipped the portal guide, and replayed other history after them | the scorer answers as the page: portal guide, agent within AGENT_SECONDS, Ask's own path when api/main.py agent_kept says no; rows say `fallback` | scripts/ask_score.py agent_turn and loop; api/main.py agent_kept |
| The agent was told to say Census-weighted even when figures came back unweighted | each tool result says its weighting; the instruction says never call unweighted ones weighted; the note is set from the results | api/ask_agent.py WEIGHTED, show_results, show_trend |
| China trends weighted; a weighted trend's change disagreed with its first and latest | weighted trends on US waves only; a weighted change is the shares' difference | api/mcp.py question_trend, trend_summary |
| Weighted figures went to accounts without the weighted feature (pre-existing) | weighted only with the feature | api/main.py ask (route) |
| Group words inside an answer's name refused correct sentences; a group's figure could show as everyone's; the scorer's group check read the agent's whole table | answer names taken out before group words are read; a group's figure always shows its group unless named; the agent reports the groups it cited (plan.groups) and the scorer checks those | api/ask_agent.py without, mislabelled, render, shaped; scripts/ask_score.py check_natural |
| Browser-sent memory with malformed facts could crash after the spend | only well-formed facts count | api/ask_agent.py facts_in |

## Latest result: round 3 with the 73 missed cases rerun on today's fixes (gpt-5-mini, 27 Nov publication)

| Path | Held-out conversations (115) | Natural (156) | All 271 | Wrong figure replies |
|---|---|---|---|---|
| Today's pipeline | 65 | 103 | 168 | 58 of 207 (28%) |
| Agent, gpt-5-mini | **95** | **118** | **213** | 31 of 218 (14%) |

Rerun: `r5/score/bake4-rerun.json` (119 turns, $0.15). Not yet checked: the cases round 3 got fully right were not rerun on
the new code, so one full run (~$0.33) must confirm nothing regressed; it would take the bakeoff past the owner's $1.

## Round 3 result, before the rerun fixes (fixed code, 27 Nov publication)

| Path | Held-out conversations (115) | Natural (156) | Wrong figure replies | Cost |
|---|---|---|---|---|
| Today's pipeline | 65 | 103 | 58 of 207 (28%) | $0 |
| Agent, gpt-5-mini | **87** | 104 | 32 of 198 (16%) | $0.32 |
| Agent, Nemotron 3.5 Super (free) | 52 | 37 of first 85 | — | $0 |

gpt-5-mini's misses, by cause: asked back 39 (today's pipeline answered 27 of them right; some said "no access to the
data" without calling a tool), wrong weeks 14 (period phrases; "vs last week" from one result counted as one wave because
the prior week had no date), wrong question 14 (look-alike questions), refused 9 (typed numbers, a change between a share
and a base).

Model setting added: `ask_agent_model: gpt-5-mini` in config/access.yml (or CIP_ASK_AGENT_MODEL), read by api/main.py agent_model and passed by run_agent (it used Ask's default, gpt-4o-mini). Fixes for those, tested (54 affected tests pass): answer-not-ask defaults and period guidance in SYSTEM; a reply with no
tool call is sent back once to use the tools (NUDGE); question_results returns its prior week's and last year's wave
dates (api/mcp.py) and the agent cites them with those dates; scorer `--ids` reruns chosen cases.

Bakeoff command (from the repo root; the scorer waits for the tools' meaning vectors, as the server has them):

```
CIP_PUBLISH_DIR=/Volumes/cip-cs/published .venv/bin/python scripts/ask_score.py --published /Volumes/cip-cs/published/current/api/v1 \
  --sets conversations natural --agent gpt-5-mini --cap 0.35 --out r5/score/bake3-gpt-5-mini.json
```

NVIDIA models: `--agent nvidia/nemotron-3.5-super-vl-120b-a12b` or `nvidia/nemotron-3-ultra-550b-a55b`, `--cap 0.01 --pause 2`,
add `golden` to `--sets`. Today's pipeline, free: drop `--agent`. Each row of the JSON has the verdict, problems, what the
answer said, what the guard rejected and the tools called.

## Fixed (tested; full suite 998 passed and type-check clean after the round-3 fixes; the guard fixes after it: 200 affected tests pass)

| Fix | Where | Test |
|---|---|---|
| Guard variants found by checking ChatGPT's claim C12: a list carries its group, a group the turn never read is still a group, the prior week or last year is its own period, only a Total figure counts as everyone's (a plan's change has no group) | api/ask_agent.py GROUPS, PERIODS, labels_of, mislabelled, cite group=None | test_a_figure_under_another… (variants) |
| Each scored turn is saved as it is scored (`<out>.rows.jsonl`), so a dead run keeps its turns | scripts/ask_score.py | — |
| The agent's one retry may call a tool: a follow-up citing the last turn's figures can fetch them (it was refused) | api/ask_agent.py answer/converse, RETRY, SYSTEM | tests/test_ask_agent.py test_a_rewrite_fetches_the_figures… |
| Weighting follows the page's switch or the question's words, never the model's own choice | ask_agent.py run_tool, WEIGHTED_WORDS | test_weighted_is_forced…, test_a_question_asking_for_weighted… |
| Search uses Ask's own retrieval (meaning + analysts' asks + keywords), so "top food retailers" finds Q4 | api/mcp.py search_questions | tests/test_mcp.py (keyword fallback without vectors) |
| Scorer: waits for the tools' vectors; reads a chart from an answer's table; agent cuts as a list; rows keep said/rejected/tools | scripts/ask_score.py | tests/test_ask_score.py |
| ChatGPT issue 1: every agent reply has every field the page reads (a clarification crashed Ask.tsx) | ask_agent.py for_page, PAGE, source_of | test_every_reply_of_any_mode… |
| ChatGPT issue 2: the page sends the agent's memory back; the route and the scorer build the chat with the same functions; weighted and China questions go to the agent | frontend/src/screens/Ask.tsx, frontend/src/api.ts, api/main.py read_history/agent_messages/run_agent/ask_answer, scripts/ask_score.py agent_turn | tests/test_ask_agent_route.py test_on_the_agent_reads_its_own_memory… |
| ChatGPT issue 3: a figure under another figure's group, answer or date is refused; an unnamed share shows its own label; the scorer checks a named group's value | ask_agent.py labels_of/mislabelled/render (groups recorded at read time), scripts/ask_score.py check_natural, `group` in scripts/ask_natural.yml and scripts/ask_conversations.yml | test_a_figure_under_another…, test_a_share_no_words_name…, test_a_named_group_must_be… |
| question_trend takes Census weights (Ask's own weighted_periods, now shared with answer()) | api/mcp.py, api/assistant.py weighted_periods | test_question_trend_weighted… |
| NVIDIA catalog models routed with the `NVIDIA_API` key, free; tests blank that key | api/ask_model.py route/charge/NVIDIA_NAMES, tests/conftest.py | test_a_bakeoff_model_goes… |
| Review findings in today's pipeline (refusal cached when the AI was down, LEANS_ON, catalog vectors, rescue period branch) | api/assistant.py, api/ask_portal.py, api/ask_rescue.py | tests listed in docs/CHANGELOG.md 30 Nov |
| Docs: What's new = CHANGELOG (4 entries, 30 Nov); API.md = ApiGuide.tsx (tools, history memory, weights) | docs/, frontend/src/screens/ | tests/test_docs.py |

Pre-fix copies of the changed files: `r5/prefix/`. All changes are uncommitted; the owner commits.

## Results so far (AI off unless named; 27 Nov publication)

| Path | Natural (156) | Held-out conversations (115) | Golden (161) | All 1,079 | Note |
|---|---|---|---|---|---|
| Today's pipeline | 103 | 65 | 159 | 835 | 18.0% of figure replies wrong; re-scored after every change, unchanged |
| Agent gpt-5-mini, before the three fixes | 94 | 78 | — | — | asked back 46 times; $0.29; memory then unlike the page's |
| Agent gpt-5-nano, before the fixes | 50 | 42 | — | — | rejected |
| Gemini 3.5 Flash-Lite free tier, conversations | — | 72 | — | — | 36 refused (rate limits; Google's thought signatures not sent back) |
| NVIDIA smoke, 8 held-out turns | Nemotron 3.5 Super 7/8, Nemotron 3 Ultra 7/8, Mistral Large 4 5/8, GLM-5.3 Flash 3/8, Kimi 0/8 | | | | 12–40 s a turn |

Research verdicts (r5 agents, 30 Nov): free tiers are for evaluation, not production (NVIDIA's trial terms; Gemini free
uses data; Groq/Cerebras/Mistral limits); GitHub Models is retired; a paid strong model costs about $0.20–$9 a month at
~135 questions a month.

## ChatGPT's audit, checked (26 checks, 30 Nov)

C1–C9 true or partly true (numbers exact; some citations a few lines off or the wrong document); our own re-score gives
835/1,079 and 173 wrong of 960 figure replies against its 834 and 175. C10–C12 true of the code it audited, fixed since
(C12's remaining variants fixed above). C13: the switch is off in cip-test only (uncommitted; staging has no agent code;
staging's AI is gpt-4o-mini through the in-code key unless CIP_ASK_MODEL is set). The same ChatGPT/Codex session later
made ~10 Gemini calls with the owner's GEMINI_API_KEY (~$0.006 at list price, likely $0 on the free tier) and left an
untracked folder `outputs/ask-cip-proof-20261130/` (30 files, scripts that read `.env`) in cip-test: untouched, not to be
committed by accident; the owner decides.

## Spend (OpenAI key)

Owner's dashboard: about $1.34 for the month when last asked. This work: ~$0.07 earlier rounds, ~$0.39 bakeoff rounds 1–2
and smoke tests, round 3 $0.32, rerun $0.15 (~$0.86 of the $1 approved). Approved: $1 for the bakeoff (owner, 30 Nov). NVIDIA and Gemini free: $0.
Later on 30 Nov, each approved by the owner: confirmation run $0.32; manager's 13 runs $0.097 (of $0.10); run 6 $0.348
(of $0.35). Nothing else spends the key; the agent is off.

## Next, in order

1. Read the three bake3 outputs; compare with today's pipeline per set; list each agent failure by cause from the JSON
   (`said`, `rejected`, `tools`). Fix root causes, rerun the free models first.
2. Done 30 Nov: the review's 5 confirmed findings are fixed; full suite 1,005 passed, type-check clean, synced to cip-stg.
3. Report the verify-chatgpt-audit verdicts (explain any C10–C12 verdict read after the fix) and the root-cause synthesis.
4. Known gaps not yet fixed: the agent asks back too often (gpt-5-mini 46 times); agent answers draw no chart; Gemini
   thought signatures; the 20 s route timeout against NVIDIA's 12–17 s turns; follow-ups across a pipeline-answered turn
   carry only the code and family.
5. Done: the agent's model is `ask_agent_model` (gpt-5-mini). Still open before switch-on: a browser check of the Ask page
   with the agent on (port 8024, never 8000), agent answers without charts, the 95% bar.
6. Update status/README.md; on the owner's yes, copy the changed files to cip-stg (never commit); the owner deploys.
