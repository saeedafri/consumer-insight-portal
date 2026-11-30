# Ask CIP agent core: live handoff (30 Nov 2026)

For any agent taking over (usage limit, crash, new session): read this, then `status/README.md`. Every running job, fix,
result and next step of the Ask CIP agent work is here, with the commands to check or restart it. Update this file when
a job starts, finishes or fails. Newest change at the top of each section.

**Hard rules** (CLAUDE.md and the owner): never commit, push, merge or tag; never stop or restart :8000 or cloudflared;
never read, edit, print or replace API keys or `.env` (the NVIDIA key is named `NVIDIA_API`); no paid AI spend beyond what
is written below without the owner's yes; never write into the repo's `logs/`; run pytest only from the repo root.
Scratch: `/private/tmp/claude-501/-Users-mohdsaeedafri--claude-spares-spare-OLMvCD/87425fbd-02a8-4f45-9bdb-aea37d1a3606/scratchpad/r5/`
(called `r5/` below).

## The goal and the gate

Make one AI model the core of Ask CIP: it reads the whole conversation, drives the survey tools (api/mcp.py), and code
fills in every figure (api/ask_agent.py). Today's pipeline (api/assistant.py) stays as the fallback. It is switched on
(`ask_agent` in config/access.yml, or `CIP_ASK_AGENT`) only when `scripts/ask_score.py` shows it beats today's path on
every set, at about 95% on natural phrasing and held-out conversations, with no invented or mislabelled figure.

## Running now (updated 30 Nov ~11:20 IST)

| Job | How to check | Output | If it died |
|---|---|---|---|
| Rerun of the 73 cases gpt-5-mini missed in round 3 (119 turns, paid, cap $0.16), with the fixes below | `ps aux \| grep ask_score.py` | `r5/score/bake4-rerun.{txt,json,rows.jsonl}` | rerun: same command with `--ids $(cat r5/score/rerun-ids.txt) --cap 0.16` |
| Workflow review-agent-fixes (essential: guards the fixes) | `/workflows`, run `wf_6d833e98-d6c` | its journal | resume with Workflow `{scriptPath, resumeFromRunId: "wf_6d833e98-d6c"}` |

Stopped on purpose (30 Nov): ChatGPT-claim workflow after its 26 checks; root-cause workflow in its last checks (its
remaining stages only checked findings about the old pipeline: tokens, not fixes); Nemotron 3 Ultra (~65 s a turn) and
Nemotron 3.5 Super (~34 s a turn; held-out conversations 52/115 with 61 refused): free, but too slow and too weak.

## Round 3 result (fixed code, 27 Nov publication)

| Path | Held-out conversations (115) | Natural (156) | Wrong figure replies | Cost |
|---|---|---|---|---|
| Today's pipeline | 65 | 103 | 58 of 207 (28%) | $0 |
| Agent, gpt-5-mini | **87** | 104 | 32 of 198 (16%) | $0.32 |
| Agent, Nemotron 3.5 Super (free) | 52 | 37 of first 85 | — | $0 |

gpt-5-mini's misses, by cause: asked back 39 (today's pipeline answered 27 of them right; some said "no access to the
data" without calling a tool), wrong weeks 14 (period phrases; "vs last week" from one result counted as one wave because
the prior week had no date), wrong question 14 (look-alike questions), refused 9 (typed numbers, a change between a share
and a base).

Fixes for those, tested (54 affected tests pass): answer-not-ask defaults and period guidance in SYSTEM; a reply with no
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
and smoke tests, round 3 capped at $0.35. Approved: $1 for the bakeoff (owner, 30 Nov). NVIDIA and Gemini free: $0.
Nothing else spends the key; the agent is off.

## Next, in order

1. Read the three bake3 outputs; compare with today's pipeline per set; list each agent failure by cause from the JSON
   (`said`, `rejected`, `tools`). Fix root causes, rerun the free models first.
2. Apply what the review-agent-fixes workflow confirms; rerun the full suite and the type-check.
3. Report the verify-chatgpt-audit verdicts (explain any C10–C12 verdict read after the fix) and the root-cause synthesis.
4. Known gaps not yet fixed: the agent asks back too often (gpt-5-mini 46 times); agent answers draw no chart; Gemini
   thought signatures; the 20 s route timeout against NVIDIA's 12–17 s turns; follow-ups across a pipeline-answered turn
   carry only the code and family.
5. Before switching the agent on anywhere: give it the bakeoff winner as its model (a setting such as `ask_agent_model`
   in config/access.yml; today run_agent passes none, so it would use ask_model.model(), gpt-4o-mini by default).
6. Update status/README.md; on the owner's yes, copy the changed files to cip-stg (never commit); the owner deploys.
