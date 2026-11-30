# Ask CIP handoff score audit

Read-only reconstruction on 1 December from the original evaluation files named by `status/ask-cip-agent.md`. [The audit script](audit_handoff_runs.py) reads only named test-run outputs and prints aggregate data. [Its recorded output](handoff-run-aggregates.json) contains no prompts, answer text, respondent data, user identities, or keys. No provider was called. The committed source at `a7b7577` represents the handoff, while the checkout had review work in progress.

From the repository root, rerun with `python3 outputs/ask-cip-proof-20261130/dec01-review/audit_handoff_runs.py`. Pass `--scratch` if the original local scratch location moved. The published data mount and credentials are unnecessary for this reconstruction.

## What the original files show

| Run | Right / turns | Wrong / figure replies | Metered spend | Median |
|---|---:|---:|---:|---:|
| Pipeline, AI off | 168 / 271 | 58 / 207 | $0 | ~0.08 s reported in handoff |
| Round 1, GPT-5 Mini | 172 / 271 | 32 / 183 | $0.2888 | 5.850 s |
| Round 1, GPT-5 Nano | 92 / 271 | 42 / 116 | $0.0725 | 5.338 s |
| Round 3, GPT-5 Mini | 191 / 271 | 32 / 198 | $0.3242 | 6.006 s |
| Round 4, selected replay | 61 / 119 | 31 / 85 | $0.1499 | 6.213 s |
| Run 5 | 195 / 271 | 41 / 217 | $0.3169 | 5.948 s |
| Run 6, including cap fallback | 217 / 271 | 39 / 238 | $0.3452 | 7.964 s |
| Run 7, pick path | 196 / 271 | 63 / 242 | $0.2456 | 4.055 s |
| Gemini 3.5 Flash-Lite, conversations | 72 / 115 | 7 / 70 | $0 metered | 19.731 s |
| Gemini, interrupted full sweep | 8 / 271 | 2 / 5 | $0 metered | 0.001 s |
| Nemotron, partial results | 89 / 200 | 9 / 91 | $0 reported | No complete terminal summary |

- Round 4 replayed cases containing misses. On its 119 turns, round 3 had 39 right. The replay gained 25 turns and lost three. Replacing those rows yields 213/271 by imputation. Run 5 measured 195/271. It gained 29 and lost 25 against round 3. Round 2 has no completed GPT score artifact in the named scratch directory.
- Run 6's handoff-defined 205-turn prefix had 181 served agent replies with 148 scored right, 20 pipeline fallbacks with 10 right, and four portal replies, all right. The final 66 had 42 pipeline fallbacks and 24 portal replies, 55 right in total. The filed verdicts support **217/271 for the combined policy** and **162/205 for the prefix**, including fallback and portal replies. They do not say the agent model answered all 205 or identify the cause of each individual fallback.
- On the same 205 turns, run 7 scored 147/205. Compared with run 6 it gained 16 and lost 31. Over all 271, run 7 had 149/196 correct picks, 14/34 correct direct agent replies, 28/28 correct portal replies, and 5/13 correct pipeline fallbacks. The speed gain came with a 15-turn accuracy loss on the same prefix. Later turns are affected by run 6's cap, so full-run latency is not an equal uncapped comparison.
- Run 5 is the full comparison against the AI-off pipeline: 87/115 vs 65/115 for conversations, and 108/156 vs 103/156 for natural phrasing. Its 63 gains and 36 losses show most net improvement on conversations under this grader. Model change, routing changes, nondeterminism, grouped paraphrases, and shared prior answers limit what the runs establish.
- The handoff meter rows sum to $2.882, split $0.912 pipeline and $1.970 agent by its categorization. Original score logs verify the individual scores and model costs in the table. The manager ledger verifies $0.1682342 across 363 calls, not a per-variant invoice. The handoff dashboard figure and older pooled spend buckets have no independent provider invoice in the checked files. Run 6's $0.3452 log already exceeds the configured $0.345 cap by $0.0002, before accounting for the crashed start reported separately. None of the meter totals proves a strict upper bound on provider billing.

## Manager questions

The dated handoff's pick-path table lists four right, four partial, and five wrong, against its headline of about five right, three partial, and five wrong. The verified row #2 was right via a pipeline fallback, with 31.6 s observed by that harness. In the low-reasoning direct run, two replies took 20.6 and 21.6 s, beyond the page's 20 s agent timeout. The artifacts have outputs and timings, while the right/partial/wrong labels in the handoff are manual judgments. An equivalent timed and graded route replay was not logged.

The manager's unsupported-lipstick answer is a useful example. The pick-path run stated that the survey did not support lipstick-brand ranking and offered the closest survey data. This matches the manager document in meaning. It returned API mode `figures`, which the automated scorer would penalize on a similarly labeled `expect: none` case. Unsupported target and related evidence need distinct fields.

## Where the scorer diverges from the page

- `scripts/ask_score.py` now reconstructs bounded history with the same functions as the page, gives portal guidance first, applies the agent timeout and keep predicate, and records fallback. It still runs a synthetic staff account with every product and feature. It calls the agent directly, bypassing HTTP authorization, per-user rates, allowance, and concurrent slot acquisition. It runs fallbacks with `quick=True`, while `api/main.py` can run the AI-assisted pipeline if allowance or cap remains. The paid experiment does not compare with the actual AI-on staging baseline.
- `check_natural` can pass a matching first survey key, page link, broad period or mentioned group without verifying the target option, each exact date, wording version, amount unit, count, base, or weighting. Its `all` condition accepts 80% of waves. The number scan is reported separately and is not a verdict filter. In run 7 it flagged 92 replies, 77 scored right, and 79 derived from the legacy renderer. These are display-trace flags, not an invention count.
- Stored fallback rows contain the pipeline answer and suppress the attempted reply and reason. Model downtime, cap, validation rejection, and command timeout need separate outcomes. The Gemini and NVIDIA tests used incomplete streams and differing wait behavior and give diagnostic evidence only.
- At `a7b7577`, `api/mcp.py:213` read prior comparison IDs from `prior` and `ly`. A read-only check of the 23 November US tracker publication found `prior_survey_id` and `ly_survey_id`, with both linked waves present. Thus a real prior-week figure could have no date. At that revision `api/ask_agent.py` turned those dates into references and scope, and `scripts/ask_score.py` could reject the correct two-number response for covering one dated wave. The subsequent review worktree is distinct from this historical measurement.
- The handoff's `show_answer` called `draw`, then sent rewritten English through `assistant.ask` with a pinned key. That supplies charts on successful turns, while leaving target, operation, period, and group to the old parser. The recorded regression reflects that architecture and does not test a typed plan executed once with period and cohort bound before arithmetic.
