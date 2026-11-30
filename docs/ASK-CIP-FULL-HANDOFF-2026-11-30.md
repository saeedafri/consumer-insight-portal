# Consumer Intelligence Platform and Ask CIP: full handoff (30 Nov 2026)

Written by Claude (the coding assistant) for the owner, who is taking the work over, and for whoever reviews it. It
covers:
- how CIP works end to end;
- how Ask CIP is built, shown with worked examples from our own survey data;
- how I did the work, step by step;
- everything done on Ask CIP from 27 to 30 Nov 2026, with every result and every dollar spent on the OpenAI key;
- every mistake I made, and what is left.

**How to read the numbers:**
- Every number comes from a measured run or a run of the code on the published data of 27 Nov 2026. Estimates are
  marked as estimates.
- The worked examples in section 3 were produced with the AI switched off, so they cost nothing and anyone can rerun
  them (section 12 says how).
- No API key appears in this document.

---

## Contents

0. The honest bottom line
1. How CIP works, end to end
2. How Ask CIP is built
3. Worked examples from our own data
4. How I did the work, end to end
5. What was done, by date
6. Results of every measured run
7. Every dollar on the OpenAI key
8. Mistakes I made
9. What is in the code now
10. Open problems, in order of value
11. Rules for whoever works on it
12. How a reviewer can check this document

---

## 0. The honest bottom line

1. **No user has seen the AI agent.** It is switched off on staging (`ask_agent: "off"` in `config/access.yml`).
   - Everyone using Ask today gets Ask's own path: rules, a small search model and a small reader model, plus
     gpt-4o-mini when the reader is unsure.
   - On our 271 test turns that path gets **168 right**. On the manager's 13 sample questions it gets **2**.
2. **About $2.88 was spent on the OpenAI key, almost all of it on test runs.**
   - about **$1.97** building and measuring the agent, which is off;
   - about **$0.91** building and measuring the AI steps in Ask's own path, which is live on staging.

   Each full run of the 271 test turns costs $0.25–0.35. The model answers the same question differently from run to
   run, so one run cannot show whether a small fix helped. That made progress cost more runs than planned.
3. **The agent's best results:**

   | Measure | Result |
   |---|---|
   | 271 turns, last full run before the pick path (run 6) | 217 (the agent ran 205 of the turns before the cap and got 162 of those; the run before got 146 on the same turns) |
   | Manager's 13 | 8, in two separate runs, but not the same 8 |
   | Figure answers that are wrong | 16.4%, against 28% for Ask's own path |
   | Target | about 95% right: not reached |

4. **My last change made things worse, and is committed.** In the "pick" path (`show_answer`) the agent only picks the
   survey question and Ask's own code writes the answer. On the 271 turns it got **196** (on the same 205 turns: **147**
   against 162), with **26.0%** of figure answers wrong. On the manager's 13 it got about **5**, against 8. It is
   committed in both repos (`a7b7577`, `d046823c`). It is harmless while the agent is off; **take it out before
   switching the agent on** (section 10, item 1).
5. **A bug of mine found while writing this document:** the agent's prior-week and last-year figures carry no date
   ([api/mcp.py:213](../api/mcp.py) reads the wrong field names). So an answer comparing this week with last week is
   reported as covering one week, and the scorer marks it wrong even when the figures are right. It is a one-line fix
   (section 3.9).

---

## 1. How CIP works, end to end

```mermaid
flowchart LR
    F[Forsta / Decipher<br/>one survey per weekly wave] -->|read-only API| E[ETL<br/>etl/forsta_etl.py, scripts/weekly_forsta.py]
    CN[China survey: Baidu QSS upload or SharePoint] --> E
    E --> DB[(MySQL cip_stg<br/>respondents, answers, cube, serving tables)]
    DB --> PUB[Publish<br/>etl/publish.py → published/current/api/v1/*.json.gz]
    PUB --> NG[nginx<br/>serves prebuilt files, cache, cookie check]
    PUB --> API[FastAPI api/main.py<br/>on-request results, Ask, MCP, admin]
    NG --> FE[Portal: Next.js static + React screens<br/>frontend/]
    API --> FE
    API --> MCP[MCP connector /mcp<br/>Claude, ChatGPT, the Ask agent]
```

### 1.1 Data in
- **Sources:**
  - **Forsta (Decipher)** holds every new survey; each weekly wave is its own survey. The ETL only reads from it:
    `etl/forsta_client.py` blocks any write.
  - **China's weekly survey** arrives as a Baidu QSS file: uploaded on the Ingest screen (`api/ingest.py`) or picked
    up from SharePoint (`etl/sharepoint_china.py`).
  - **History** (SurveyMonkey 2018–22, Qualtrics 2022–25) was loaded once from the old warehouse `dwh_stg`.
- **Entry points:** `scripts/weekly_forsta.py` (the unattended weekly run: discover, load what closed, verify,
  publish), `python -m etl.forsta_etl`, `python -m etl.publish`, `python -m etl.serving`.
- **One wave's load** (`etl/forsta_etl.py`):
  1. fetch the questionnaire and responses; personal fields are dropped, the panel id kept only as a keyed hash;
  2. write the answers and verify them against Forsta's own counts;
  3. rebuild profiles and question bases;
  4. link questions to shared concepts (`etl/harmonise.py`);
  5. build the cube (`etl/cube.py`: count and base for every answer × cut);
  6. build the search index and tracker lines;
  7. build the serving tables (`etl/serving.py`);
  8. mark the wave verified, then rebuild the calendar and the next week's and next year's comparisons.
- **Computed in the ETL:**
  - counts per answer and cut;
  - significance: a two-sided pooled two-proportion z-test against last week and the same week last year, with
    Benjamini–Hochberg at 5%;
  - optional Census weights by gender, age and region (`etl/weighting.py`, `config/weighting.yml`).
- **Schedule** (`deploy/etl-loop.sh`, inside the container):
  - main runs on Monday 12:00 UTC (the launch watch) and at 03:30 UTC Tuesday to Sunday;
  - a check every 30 minutes, a watchdog every hour, the China pass every 10 minutes;
  - one ETL lock, so runs never overlap.
- **Database:** MySQL `cip_stg` on Azure `csr-mysql8-flex-stg`. Three roles: `app` reads and publishes, `api_write`,
  and `etl`, the only one that writes survey data. Tables are in `sql/001`–`012`.

### 1.2 Publish (prebuilt files)
- **What it writes:** `etl/publish.py` writes every file the pages read to `published/.build-<version>/api/v1/`:
  - `waves.json.gz`;
  - per wave: `book`, `cuts/<qcode>`, `people` (one bit per respondent per answer, plus weights), `report`;
  - `questions/<family>/<study>/<qcode>`;
  - dashboards, weekly topics, sectors, retailers, glance, expectations and datasets.
- **Versions:** a build that passes `check()` becomes `current` by an atomic swap. The last 3 are kept, and
  `--rollback` steps back one.
- **Backup:** each publish is also saved as a tar.
- **Readers:** nginx first, the API as a fallback, and Ask CIP and the MCP tools (`api/ask_index.py` reads the
  question files; `api/ask_engine.py` reads `people`).

### 1.3 Serving
**`api/main.py`** (FastAPI under gunicorn/uvicorn), by route group:

| Group | Routes |
|---|---|
| Survey data | `/api/v1/waves…`, `/questions/…`, `/dashboards/…`, `/weekly/…`, `/sectors`, `/retailers`, `/glance`, `/expectations`, `/methodology` |
| Built on request, cached by nginx | `/waves/{id}/results`, `/crosstab`, `/search` |
| Ask | `POST /api/v1/ask`, `/ask/suggest`, `/ask/history` |
| Export | `/export/{kind}`, Consumer Health dataset |
| Team | views, alerts, audiences, boards with PowerPoint (`api/team.py`) |
| Sign-in | OIDC with PKCE; dev-login for local runs (`api/signin.py`) |
| Admin | logs, metrics, survey upload, Forsta and fieldwork, access, Ask quality, health, audit |
| Health | `/healthz` (process up), `/readyz` (published data present) |

**Access** (`shared/core/access.py`, `config/access.yml`):
- roles `super_admin`, `analyst`, `client`, `service`, and tiers `demo`, `core`, `professional`, `enterprise`;
- switchable features per role, client or person, set on the Access page;
- per-minute limits, and a daily AI allowance of 200.
- nginx checks the session cookie (`deploy/cip_auth.js`).
- **Note:** `unknown: {role: analyst, tier: enterprise}` gives full access to any email that signs in. The file says to
  change this before launch.

**nginx** (`deploy/nginx.conf`, `cip_locations.conf`):
- pre-gzipped files and a 512 MB proxy cache;
- browser ETags;
- a 32 MB in-process cache in the API.
- The rule: heavy work in the ETL; pages read prebuilt files in milliseconds.

### 1.4 MCP connector (`api/mcp.py`)
- Served at `/mcp`, authenticated with `cip_…` API keys that carry the person's own access, 120 requests a minute.
- **Tools:** `ask`, `search_questions`, `list_waves`, `question_results`, `question_trend`, `crosstab`, `portal_help`,
  `run_plan`.
- **Used by:** external assistants (Claude, ChatGPT) and, inside CIP, the Ask agent, which calls the same functions.

### 1.5 Frontend (`frontend/`)
- A Next.js static export:
  - the public site is in `frontend/app/(site)/`;
  - the portal at `/app` is a React Router app (`frontend/src/main.tsx`), with TanStack Query and ECharts.
- API calls go through `frontend/src/api.ts`.
- **31 screens** in `frontend/src/screens`:
  - Home, Ask, Search, Explorer, Trends, Compare, Crosstab, Changes, Channels, Weekly, Trackers;
  - Report, Overview, Library, Sectors, Retailers, Expectations, Audience, Boards, Account;
  - Methodology, Calculations, Schedule, Fieldwork, FieldworkSurvey, Forsta, Ingest, Logs, Access, ApiGuide, WhatsNew.

### 1.6 Deploy and environments
- **cip-test** is the development repo, on GitHub. Its CI (`.github/workflows/ci.yml`) runs pytest, pip-audit, tsc,
  the frontend checks, `next build`, and a Docker build that must answer `/healthz`. CI does not deploy.
- **cip-stg** is the Bitbucket repo `coresight_admin/cip-portal`, branch `stg-deploy`. Changes are copied in from
  cip-test, and the owner commits and pushes.
- **A push to `stg-deploy`** runs `bitbucket-pipelines.yml`:
  1. tests and the image build;
  2. a boot check;
  3. push to `csrdockerregistry.azurecr.io`;
  4. point the web app `csr-awa-cip-portal-stg` at the new image;
  5. wait for `/readyz`.
- **One container** (`deploy/Dockerfile`, `deploy/start.sh`): nginx, gunicorn (1 worker), and the ETL loop when
  `CIP_ETL=on`. Azure App Service, 1 vCPU, 4 GB.
- **The two repos differ in one file:** `api/ask_model.py`, the staging `TEMPORARY_KEY` line.
- **Security items already recorded in `status/README.md`:**
  - staging secret files were committed to the public GitHub repo (marked urgent);
  - an OpenAI key was pushed in cip-stg commit `2ef0528f`: to revoke.

### 1.7 Tests and docs
- **Tests:** 70 test files in `tests/`. `conftest.py` hides the `.env` credentials, blocks the network and uses SQLite.
  The full suite passes (1,008 tests).
- **`tests/test_docs.py`** keeps What's new equal to `docs/CHANGELOG.md`, and the API guide equal to `docs/API.md`.
- **Ask accuracy** is measured outside pytest, by `scripts/ask_score.py`.
- **Existing docs:**
  - `README.md`, `PRODUCT.md`, `DESIGN.md`;
  - `docs/ETL-Docs/` (Parts 1–6 and a plain-English guide);
  - `docs/API.md`;
  - `docs/business-guide/`;
  - `docs/research/`.

---

## 2. How Ask CIP is built

### 2.1 One question, start to finish

```mermaid
flowchart TD
    Q[Analyst types a question on the Ask page<br/>frontend/src/screens/Ask.tsx] --> R[POST /api/v1/ask<br/>api/main.py ask]
    R --> P{Portal question?<br/>api/ask_portal.py}
    P -->|methodology, What's new, databanks| PG[Portal guide answer + link]
    P -->|no| M{ask_agent switch<br/>config/access.yml or CIP_ASK_AGENT}
    M -->|off: staging today| PIPE
    M -->|shadow| PIPE
    M -->|shadow| SH[Agent answers in the background,<br/>one line to ask-shadow.jsonl, never shown]
    M -->|on| AG[AI agent<br/>api/ask_agent.py answer]
    AG -->|kept: api/main.py agent_kept| OUT[Answer on the page]
    AG -->|failed, over 20 s, refused| PIPE
    PIPE[Ask's own path<br/>api/assistant.py ask] --> OUT
```

### 2.2 Ask's own path (`api/assistant.py`): what every user gets today

| Stage | What it does | Code | AI cost |
|---|---|---|---|
| Rules and repeats | Fixed rules; an exact repeat is answered from memory | `api/assistant.py` `ask`, `answer` | $0 |
| Search | Nearest of 3,193 survey questions by meaning (bge-small), plus 16,050 example asks and keywords | `api/ask_index.py` `retrieve`, `config/ask_semantic.json` | $0 |
| Reader | A small trained model (MiniLM) picks one candidate and says whether it is sure | `api/ask_model.py` `read_pick`, `models/ask-reader` | $0 |
| Words → plan | Reads the period, group and kind of figure from the words | `api/ask_reader.py` | $0 |
| AI reading | Only when the reader is unsure: gpt-4o-mini picks a candidate (strict JSON) | `api/ask_model.py` `plan` | ~$0.0003 |
| AI plan writer | Questions joining things (among, either/both, vs): gpt-4o-mini writes a plan, code checks it | `api/ask_plan.py`, `api/ask_model.py` `write_plan` | ~$0.0005 |
| Figures | Counted from the published files, never by an AI | `api/ask_figures.py`, `api/ask_engine.py` | $0 |
| Layout | Sentence, cards, chart, table, follow-up chips | `api/ask_layout.py` | $0 |
| AI rescue | A refused question is read once by the AI against the closest questions | `api/ask_rescue.py` | ~$0.0003 |

Cost controls:
- **Monthly cap:** `CIP_ASK_BUDGET_USD`, $3 by default.
- **Daily allowance:** 200 AI readings per person.
- **Repeats are free.**
- **Spend meter:** `api/ask_model.py` `charge`, `spent`.

### 2.3 The AI agent (`api/ask_agent.py`, new on 30 Nov)

One model reads the chat (its last 8 messages) and calls the MCP connector's own tools step by step, as ChatGPT or Claude
do through the connector:
- `search_questions`, `question_results`, `question_trend`, `crosstab`, `list_waves`, `run_plan`, `portal_help`;
- `show_answer`, added last, see 2.4.

Each tool runs as the person asking, so the connector's access rules apply. The model is `gpt-5-mini`
(`ask_agent_model`), at "minimal" reasoning (`CIP_ASK_REASONING`). It has 3 rounds of tool calls, then one reply that
must answer.

**The number guard: the model never types a figure.**
- Every figure a tool returns carries a reference, such as `66.1% [F2]`. The model writes `[F2]`, a change `[F2-F4]` or
  a total `[F3+F2]`, and code puts the figure in (`render`).
- The answer is rejected and rewritten once (`problems_in`, `RETRY`) when it has any of these:
  - a typed figure that matches no figure read;
  - a reference no tool gave;
  - a survey_id or code no tool named;
  - "rose" beside two figures that fell;
  - a figure placed under another figure's group, answer or date (`mislabelled`);
  - "last year" or "prior week" with no figure from that period.
- A second miss is a refusal, and the page shows Ask's own answer instead.
- Section 3.6 runs each of these rules on real figures.

**Other rules in the loop:**

| Rule | Where | Why it exists |
|---|---|---|
| The first round must call a tool | `converse`, `tool_choice: "required"` | gpt-5-mini declined "no access" without looking: 16 of run 5's 25 lost turns |
| The last reply, with the tools off, is told to answer from what it read | `LAST_ROUND` | without it the model said "I can't access the survey data": 7 of the 13 in one run |
| A typed figure equal to exactly one figure read becomes its reference | `adopt` | correct answers were refused |
| Weighting follows the page's switch or the question's words, and only for accounts with the Weighted feature | `run_tool`, `WEIGHTED_WORDS` | the model picked weighting itself; words leaked weights |
| Memory: each answer returns its text plus the ids its tools read; the page sends it back | `memory`, `facts_in`, `api/main.py` `agent_messages`, `Ask.tsx` | follow-ups invented survey_ids |
| Every reply carries every field the page reads | `for_page`, `PAGE` | a clarification crashed the page |

### 2.4 The pick path (`show_answer`), added last; it makes things worse

When one survey question answers a question, the agent calls `show_answer(survey_id, qcode, question written in full)`.
Ask's own code then answers that written-out question from that survey question (`draw` → `assistant.ask`, no AI), with
its chart, cards and follow-ups (`understood: "agent pick"`).
- **The idea:** take the period and the layout away from the model.
- **The result:** the answers inherit Ask's own error rate, 26% of figure answers wrong (sections 3.8 and 6).

### 2.5 Switches

| Setting | Values | Where |
|---|---|---|
| `ask_agent` | `off` (staging today), `shadow`, `on` | `config/access.yml`, or app setting `CIP_ASK_AGENT` |
| `ask_agent_model` | `gpt-5-mini` (`gemini-*` goes to Google, `vendor/model` to NVIDIA, key `NVIDIA_API`) | `config/access.yml`, or `CIP_ASK_AGENT_MODEL` |
| `CIP_ASK_REASONING` | `minimal` (default), `low`, `medium` | environment |
| `CIP_ASK_BUDGET_USD` | monthly cap in dollars, default 3 | environment |
| `AGENT_SECONDS` | 20: past it, Ask's own answer is shown | `api/main.py` |

---

## 3. Worked examples from our own data

All from the published data of 27 Nov 2026, with the AI off. Scripts: section 12.

### 3.1 One weekly wave, from Forsta to the files

The wave of 23 Nov 2026, as `waves.json.gz` describes it:

| Field | Value |
|---|---|
| survey_id | 725 |
| Title | Shopping and Spending - inc Drugstore/Pharmacy + Holiday Tracker + Shrink + Tariffs + Inflation |
| Family, study | CSI-US, tracker (the weekly US survey) |
| Wave date | 2026-11-23 |
| Qualified respondents | 404 |
| Compared with | prior week survey_id 688 (16 Nov 2026); same week last year survey_id 450 |
| Rows built | 13,316 |
| Source | Forsta `selfserve/58f/261103` |

The publish step wrote, for this wave:
- `waves/725/book.json.gz`, 39,263 bytes: every question and answer, with counts, bases and significance flags;
- `people.json.gz`, 33,246 bytes: one bit per respondent per answer, plus weights;
- `report.json.gz`, 16,343 bytes.

Across all waves, 2,726 question files (`questions/<family>/<study>/<qcode>.json.gz`) hold each question's history.

### 3.2 One question through Ask's own path

**Question:** "Which retailers did consumers buy food from most in the past two weeks?"

1. **Rules.** It is not a repeat and not a portal question. `api/ask_reader.py` reads the plan: kind `top`, no period
   named (so the latest wave), no group, subject words "retailers buy food most two".
2. **Search** (`retrieve`), best first:
   - `CSI-US/tracker/Q4#1`: "Which, if any, of these retailers have you bought any FOOD products from in the past two
     weeks?" (the weekly tracker, asked in 268 waves since 28 Dec 2020);
   - five ad hoc studies of 2022 asking the same wording (`…/adhoc/Q6_1`).
3. **Reader.** It picks `Q4#1` but says it is not sure (`unsure: true`). With the AI on, gpt-4o-mini is asked to confirm
   the pick. With the AI off, the reader's pick stands.
4. **Figures** from wave 725, base 404 (`ask_figures.compute`):
   - Walmart: 267 of 404 = **66.1%**;
   - Amazon: 106 of 404 = 26.2%;
   - Target: 96 of 404 = 23.8%.
5. **Significance.** Against the prior week (16 Nov, 64.9%), Walmart's change is not significant, so the text says
   "about the same".
6. **Layout** (`api/ask_layout.py`, type T4):
   - **lead:** "In the latest survey (23 Nov 2026), Walmart was the most common answer: 66.1% of US adults bought food
     from Walmart in the past two weeks, ahead of Amazon (26.2%) and Target (23.8%).";
   - **cards:** Top answer 66.1% (Walmart); Second 26.2% (Amazon); Gap 39.9 pts ("A real gap");
   - **chart:** bars for the top 10 retailers;
   - **note:** people could choose more than one answer;
   - **follow-up chips:** By generation, By household income, By gender, Over time.

This one is right. The same path fails when the words are vague, a period is phrased loosely, or the question joins two
survey questions (section 6).

### 3.3 Periods and groups, as Ask's reader reads them

| Question | Plan read | Weeks answered | Lead |
|---|---|---|---|
| GLP-1 use since the start | `when: all` | 28 May 2024 – 16 Nov 2026, 20 waves | "In the latest survey (16 Nov 2026), 15.8% of US adults are using a GLP-1 drug like Ozempic. This is about the same as in May 2024 (15.3%), and the share has gone up and down between 9.8% and 20.4% during 2026." |
| Discretionary income outlook among women over the last 3 months | `when: last 3 months`, `cuts: gender = Female` | 31 Aug – 23 Nov 2026, 13 waves | "In the surveys of 31 Aug 2026 – 23 Nov 2026, more women in the US said worse (37.0%) than better (20.5%)." |
| Share who bought food from Walmart this week vs last week | `when: latest 1 and 2` | 16 Nov vs 23 Nov 2026 | "On 23 Nov 2026, 66.1% … about the same as on 16 Nov 2026 (64.9%)." |

Period wordings tested on Q4 (Walmart), CS1 (personal finances), CS2 (economy) and GP1 (GLP-1):

| Read correctly | Not read as a period |
|---|---|
| "in the latest week", "this week vs last week", "over the last 2 months", "over the last 3 months", "in the last 12 months", "over the last 12 months", "since the start", "since the beginning", "across all surveys", "in 2025", "among women", "by generation", "by household income" | "over the past 2 months", "in the past couple of months", "over the past year" (survey questions say "in the past 12 months", so this is deliberate); "since the survey began" (fails on Q4); "vs a year ago" (answers vs last week); "vs last year" (answers the 2025 average against the latest week) |

### 3.4 Weighting

"Share who bought food from Walmart in the latest week":

| Setting | Walmart | Prior week |
|---|---|---|
| Unweighted | 66.1% | 64.9% |
| Census-weighted (gender, age, region) | 65.4% | 64.6% |

The weighted answer carries the note "Census-weighted figures (gender, age, region): counts of people are weighted
estimates, and changes are tested on the unweighted figures."

Since 30 Nov, the words "Census-weighted" in a question switch weighting on only for accounts with the Weighted feature.
Before that, anyone could get weighted figures by typing the words.

### 3.5 The agent: what the model sees, what it writes, what the page shows

The real tool results for "Is Walmart gaining or losing food shoppers compared with last year?".

`search_questions {"query": "Walmart food"}` returns one line per hit:
```
Q4 | CSI-US tracker | 268 waves 2020-12-28 to 2026-11-23 | survey_id 725 | Which, if any, of these retailers have you bought any FOOD products from in the past two weeks?
Q4 | ONLINE_GROCERY annual | 1 waves 2023-04-19 to 2023-04-19 | survey_id 99 | Which retailers have you bought any groceries from online in the past 12 months? …
```

`question_results {"survey_id": 725, "qcode": "Q4"}` returns each figure with a reference:
```
q4, Shopping and Spending - inc Drugstore/Pharmacy + Holiday Tracker + Shrink + Tariffs + Inflation, 2026-11-23 (survey_id 725, unweighted): Which, if any, of these retailers have you bought any FOOD products from in the past two weeks?
Everyone: base n=404 [F1]
- Walmart: 66.1% [F2] (prior week 64.9% [F3], last year 63.8% [F4])
- Amazon: 26.2% [F5] (prior week 24.8% [F6], last year 20.2% [F7])
- Target: 23.8% [F8] (prior week 19.6% [F9], last year 23.2% [F10])
…
```

The model writes references, never numbers: `Walmart: [F2] (last year [F4]; change [F2-F4]).`

The page shows what code puts in: "Walmart: 66.1% (last year 63.8%; change +2.3 pts (Walmart))."

In the real low-reasoning run, the full answer was:

> Walmart: 66.1% (last year 63.8%; change +2.3 pts (Walmart)). Prior week: 64.9% (Walmart). Survey: CSI-US tracker,
> wave 2026-11-23, code Q4, survey_id 725, base n=404.

The repeated "(Walmart)" label is a known cosmetic fault (section 10).

### 3.6 The number guard on real figures

Each line is what the model might write, the reference list being the results above. `adopt` turns a typed figure into
its reference when it equals exactly one figure read.

| The model writes | What the guard finds | The page shows |
|---|---|---|
| `Walmart: [F2] (last year [F4]; change [F2-F4]).` | nothing wrong | Walmart: 66.1% (last year 63.8%; change +2.3 pts (Walmart)). |
| `Walmart is gaining vs last year: [F2] vs [F3].` | "last year" is named but no figure cited is from last year ([F3] is the prior week) | rewrite asked; refused if it fails again |
| `Amazon led at [F2].` | [F2] is Walmart · 23 Nov 2026, not Amazon | rewrite asked |
| `Walmart rose from [F2] to [F4] over the year.` | "rose" does not fit from [F2] to [F4] (66.1% then 63.8%) | rewrite asked |
| `Walmart was at 66.1% this week.` | adopted as [F2]: nothing wrong | Walmart was at 66.1% this week. |
| `Walmart was at 67.0% this week.` | typed figure "67.0%" (matches nothing read) | rewrite asked |
| `Walmart: [F2], survey_id 999.` | survey_id 999 is in no tool result | rewrite asked |

### 3.7 One held-out conversation across three runs (`conv/period/2`)

The labels (`scripts/ask_conversations.yml`):
```
- {q: "how many expect the economy to get better", expect: ["CSI-US/tracker/CS2#"]}
- {q: "vs last week?",                            expect: ["CSI-US/tracker/CS2#"], period: two}
- {q: "and over the past year",                   expect: ["CSI-US/tracker/CS2#"], period: year}
```

| Turn | Run 5 (agent) | Run 6 (agent) | Run 7 (pick path) |
|---|---|---|---|
| 1 "how many expect the economy to get better" | right: net better 27.5% | right | right (Ask's own text: worse 38.4% vs better 27.5%) |
| 2 "vs last week?" | wrong: 1 of 145 waves (the model also wrote an invalid reference form) | **figures right** (27.5% vs 27.7% the week before), **scored wrong**: 1 of 145 waves; this is the date bug, section 3.9 | wrong: Ask's own text answered the latest week only |
| 3 "and over the past year" | wrong: a reference `[F31+F?]` the guard cannot read | wrong: refused by the guard; Ask's own path answered with all 145 waves | wrong: the same |

"GLP-1 use since the beginning" (`glp1_use/period`):
- **run 5:** right, from all 20 waves;
- **run 6:** wrong, "Yes: 15.8%": the model read the whole range but cited only the latest week;
- **run 7:** wrong: Ask's own text compared the latest week with 19 Oct only.

### 3.8 The pick path: where it helps and where it hurts

| The agent's pick | Ask's own answer |
|---|---|
| GP1, "GLP-1 use since the start" | all 20 waves, line chart: right |
| Q4, "Walmart food shoppers compared with last year" | "66.1% … about the same as in the surveys of 6 Jan 2025 – 29 Dec 2025 (63.9%)": the 2025 average, not the same week last year |
| Manager's #3, the agent's own wording (not stored) | "96.8% of US adults bought food from Any (everyone but 'None of these')": wrong subject |
| Manager's #6 (spending pressure, Q6) | "Utilities had the most first places (3.5%)": wrong shape |
| Manager's #10 (lower-income finances, CS1) | led with households earning $100k+: wrong focus |

The harness did not store the exact question the agent wrote for #3, #6 and #10. Rerunning plausible wordings for #3
gives a sensible answer, so the fault lies in how the agent worded those questions and in how Ask's reader read them.

### 3.9 How the scorer grades, and the bug found while writing this

**The labels.** Each test turn is labelled with what a right answer is about. From `scripts/ask_natural.yml`:
```
- id: glp1_use/period
  turns:
    - {q: "GLP-1 use since the beginning", expect: ["CSI-US/tracker/GP1#", "CSI-US/tracker/AP10", "page:/trackers/glp"], period: all}
```

**The checks** (`check_natural` in `scripts/ask_score.py`):
1. The answer's survey question must match one `expect` entry, or its link one `page:` entry.
2. A named group (`group: women`) must appear in the answer.
3. The answer's weeks must fit the period label:
   - `all`: every wave;
   - `two`: two waves;
   - `year`: about a year of waves.
4. Every figure stated must be in the answer's own table, chart or tiles (reported separately).

**What it cannot check:**
- whether the answer is about the subject asked (the "Any" case);
- whether the text reads well.

**The bug found while writing this** (mine, open):
- **Where:** [api/mcp.py:213](../api/mcp.py) builds the prior-week and last-year dates with
  `book["wave"].get("prior")` and `.get("ly")`. The published books name these fields `prior_survey_id` and
  `ly_survey_id`.
- **Effect:** `prior_wave_date` and `last_year_wave_date` are always empty. The agent's prior-week figures then carry no
  date. Checked on real data: [F2] Walmart has dates `('2026-11-23',)`, [F3] prior week has `()`. So an answer citing
  both reports "23 Nov 2026, 1 wave".
- **Cost:** "vs last week" turns are scored wrong even when right ("latest_vs_previous" 1 of 4 in run 6), and the page
  shows one date where it compared two.
- **Fix:** read `prior_survey_id` and `ly_survey_id`, and add a test with a real book's field names. The unit test used
  a fake book with the wrong names, which is why it passed.

---

## 4. How I did the work, end to end

Every change followed the same loop. Where I skipped a step, it went wrong; section 8 lists those cases.

1. **Read first.** Read the code a change touches and every caller of the function (`grep`), and the existing
   decisions in comments. Example: the reader skips "past N months" on purpose; I found the comment before changing
   anything.
2. **Find the root cause on real data, free.** Run the code on the published data with the AI switched off
   (`ask_model.call` replaced by a function that raises). Examples:
   - the tool results in 3.5 showed the model had the Walmart figures when it said "I can't access the data";
   - section 3.9's date bug was found the same way.
3. **Change the smallest thing in the right place.** One guard in the shared function, not one per caller. Comments
   say why, with the measured number.
4. **A test that fails first, then passes.**
   - Each fix leaves a test in `tests/` (for example `test_a_period_named_must_be_a_figure_cited`,
     `test_a_picked_survey_question_is_answered_by_asks_own_code`).
   - The model is faked in tests (`tests/test_ask_agent.py` `model` fixture), so tests cost nothing and never call
     OpenAI.
5. **Full suite and type-check.** `pytest -q` from the repo root (1,008 passing) and `npx tsc --noEmit` in `frontend/`.
6. **Docs in the same change.** What's new and `docs/CHANGELOG.md` in the same words; `docs/API.md` and the API guide
   for tool or route changes.
7. **Measure with the AI only with your yes and a cap.**
   - A paid run uses its own spend file and a dollar cap (`--cap`). The cap stops the run when reached.
   - I asked before every paid run, with its estimated cost.
   - Results are compared turn by turn with earlier runs (`.rows.jsonl`), not only as totals.
8. **Record and sync.**
   - Every step went into `status/ask-cip-agent.md`, the running handoff.
   - Changed files were copied to cip-stg after checking each staging copy held nothing of its own. For
     `api/ask_model.py`, staging's `TEMPORARY_KEY` line was kept byte for byte, checked by hash and never printed.
   - You committed and pushed; I never did.
9. **Second opinions.**
   - A code-review workflow (19 findings, 5 confirmed and fixed).
   - ChatGPT's 26-point audit, checked claim by claim.
   - Gemini's four review rounds (documents 10–13 in `docs/research/ask-cip-rebuild-2026-11-27/`).

---

## 5. What was done, by date

| Date | Work | Outcome |
|---|---|---|
| 15–21 Nov | Platform and Ask reviews (Claude, Gemini); reader retraining plan | `docs/research/*.md` |
| 23 Nov | Open-model research | no model runs usefully on the 1 vCPU / 4 GB server |
| 27 Nov | Ask rebuild plan (`docs/research/ask-cip-rebuild-2026-11-27/PROMPT.md`, 01–05), mock-ups | approved plan (07) |
| 27–29 Nov | P0–P5: honest scores; gpt-4o-mini reads unsure questions; AI plan writer for joined questions; daily allowance; health counters; staging | 698 → 710 of 868 with AI on (not significant); joined questions 14 → 18 of 30; $0.48 (report 09) |
| 29–30 Nov | Gemini reviews, rounds 1–4, each finding checked against the code | accepted items fixed |
| 30 Nov | Colab training of the reader | does not fix concept mapping or follow-ups (report 09 §8) |
| 30 Nov | AI agent built; scorer and 271 labelled turns built | first run 172 of 271 vs Ask's own 168 |
| 30 Nov | Model bakeoff: gpt-5-mini, gpt-5-nano, Gemini Flash-Lite (free), NVIDIA models (free) | gpt-5-mini best; free tiers too slow or rate-limited |
| 30 Nov | ChatGPT's audit checked; its three issues fixed (page crash, memory, label binding) | `status/ask-cip-agent.md` |
| 30 Nov | Code-review workflow: 5 confirmed findings fixed | weighted leak, scorer deadline, label faults |
| 30 Nov | Manager's 13 tested repeatedly | Ask's own path 2; agent best 8 |
| 30 Nov | Root cause: the tools-off last reply → "I can't access the data" | fixed (`LAST_ROUND`) |
| 30 Nov | Period guard, rendering fixes, weighted-words fix | tests added |
| 30 Nov | Run 6 | 217 of 271 (162 of the 205 turns the agent ran) |
| 30 Nov | Pick path built and measured (run 7, manager's 13) | worse: 196 of 271; about 5 of 13 |
| 30 Nov | This document; the date bug found (3.9) | open |

---

## 6. Results of every measured run

### 6.1 The 271 labelled turns (156 natural + 115 held-out conversation turns)

| Run | Model | Right of 271 | Figure answers wrong | Cost | Median time |
|---|---|---|---|---|---|
| Ask's own path (AI off; rerun on 30 Nov for this document) | — | **168** | 28.0% | $0 | 0.08 s |
| Agent round 1 | gpt-5-mini | 172 | — | $0.29 | — |
| Agent round 1 | gpt-5-nano | 92 | — | $0.07 | — |
| Agent round 3 | gpt-5-mini | 191 | 16% | $0.32 | — |
| Rerun of round 3's misses | gpt-5-mini | estimate 213, never confirmed | 14% | $0.15 | — |
| Run 5 | gpt-5-mini | **195** | 18.9% | $0.32 | — |
| Run 6 | gpt-5-mini | **217** (the cap stopped the agent at turn 205) | 16.4% | $0.35 | 8.0 s |
| Run 6, turns 0–204 | gpt-5-mini | 162 of 205 (run 5: 146) | — | — | — |
| Run 7, pick path | gpt-5-mini | **196** (same 205 turns: 147) | **26.0%** | $0.25 | 4.1 s |
| Gemini 3.5 Flash-Lite free tier, conversations only | — | 72 of 115 | — | $0 | — |
| NVIDIA Nemotron 3.5 Super, conversations | — | 52 of 115 (stopped; ~65 s a turn) | — | $0 | — |

The same question often scores right in one run and wrong in the next: run 5 gained 29 turns over round 3 and lost 25.

Run 7 in detail:
- 196 answers came through the pick path; 149 of them right.
- 34 answers were written by the agent; 14 of them right.
- What the wrong answers got wrong: weeks 32, survey question 27, group 6.

### 6.2 The manager's 13 sample questions (`Ask CIP Sample Questions.docx`)

| Run | Right | Partly | Wrong | Cost |
|---|---|---|---|---|
| Ask's own path | 2 | 4 | 7 | $0 |
| Agent, first runs | 3–5 | 3 | 5–7 | ~$0.02 each |
| Agent, low reasoning, before the last-round fix | 4 | 2 | 7 ("I can't access the data") | $0.031 |
| Agent, low reasoning, after it | **8** | 4 | 1 | $0.042 |
| Agent, minimal reasoning, after it | **8** (a different 8) | 2 | 3 | $0.023 |
| Agent, pick path | about 5 | 3 | 5 | $0.013 |

Pick path, answer by answer:

| # | Question | Answer shown | Verdict |
|---|---|---|---|
| 1 | Consumer sentiment in November | CS2: worse 38.4% vs better 27.5% | partly (CS1 missing) |
| 2 | Top food retailers | agent too slow (31.6 s); Ask's own answer: Walmart 66.1%, Amazon 26.2%, Target 23.8% | right |
| 3 | Walmart gaining or losing vs last year | "96.8% bought food from Any" | wrong |
| 4 | Online or in-store | "80.9% purchased Any online" | wrong |
| 5 | Generation most likely at Costco | agent's own text: GenX 34.1% with a garbled label | wrong (Millennials 26.7% is right) |
| 6 | Spending pressure | "Utilities had the most first places (3.5%)" | wrong |
| 7 | GenAI use | D31 answer breakdown | right |
| 8 | Tariffs | TF1 impact 50.7% (TF5 expected) | partly |
| 9 | GLP-1 this year | latest vs 19 Oct only | partly |
| 10 | Lower-income finances | led with $100k+ households | wrong |
| 11 | What changed most | IN2 promotions 48.6% vs 40.9% | partly |
| 12 | Spend next year | HX2: 38.0% spend more, up 8.4 pts | right |
| 13 | Best-selling lipstick | no survey asks it; closest questions | right |

Where the manager's expected answers come from:
- **sentiment:** CS1 and CS2;
- **spending pressure:** Q6;
- **tariffs:** TF5 (42.6%), then TF6;
- **online vs in-store:** Q3 against Q2;
- **Costco:** Q4 by generation;
- **GenAI:** D31;
- **spend next year:** HX2 / NY2;
- **GLP-1:** GP1.

"What changed most" needs a biggest-movers summary that does not exist.

---

## 7. Every dollar on the OpenAI key (from our spend meters)

| Stretch | What | USD |
|---|---|---|
| 27–29 Nov | P0–P5: AI reading, plan writer, three-way model check (report 09 §4.2) | 0.473 |
| 29–30 Nov | Later AI-on runs in the same harness (Gemini review checks, natural-phrasing tests) | 0.407 |
| 29–30 Nov | Stand-in and probe runs, misc probes | 0.017 |
| 30 Nov | AI rescue check | 0.015 |
| 30 Nov | First agent prototype evaluation (42 questions + dry run) | 0.052 |
| 30 Nov | Scorer debug runs | 0.003 |
| 30 Nov | Bakeoff round 1: gpt-5-mini 0.289, gpt-5-nano 0.073 | 0.362 |
| 30 Nov | Round 3 | 0.324 |
| 30 Nov | Rerun of round 3's misses | 0.150 |
| 30 Nov | Run 5 | 0.317 |
| 30 Nov | Run 6 (0.345) plus its crashed first start (~0.003) | 0.348 |
| 30 Nov | Manager's 13, all runs, pick path included | 0.168 |
| 30 Nov | Run 7, pick path | 0.246 |
| **Total** | | **≈ 2.88** |
| — | Gemini free tier, NVIDIA free models | 0.00 |

**Split:**
- Ask's own path (first three rows and the AI rescue check): about $0.91;
- the agent (every other row): about $1.97.

Your dashboard showed $2.66 before run 7, which matches the meters at that time ($2.64).

**Per answer:** gpt-5-mini's list price is $0.25 per million input tokens and $2.00 per million output tokens. Measured
cost per agent answer:

| Run | Per answer |
|---|---|
| Run 5 | $0.0012 |
| Run 6 | $0.0017 |
| Run 7 (fewer rounds) | $0.0009 |

**Live cost, estimated:**
- at today's real volume (~135 questions a month): about **$0.25 a month**;
- 10,000 questions a month: about $15;
- the monthly cap and daily allowance hold it.

---

## 8. Mistakes I made

| # | Mistake | Cost or effect | State |
|---|---|---|---|
| 1 | My agent design gave the model 3 tool rounds, then a reply with the tools off and no instruction. The model then wrote "I can't access the survey data" with the figures read. It was there in every agent run until the evening of 30 Nov. | 16 of 25 lost turns in run 5; 7 of 13 in the first low-reasoning run ($0.031) | fixed (`LAST_ROUND`) |
| 2 | I measured single runs of a model that varies a lot between runs, and treated small differences as progress | money on noisy runs; the "213" estimate was never confirmed (the next run gave 195) | variance now stated with every result |
| 3 | Run 6's cap was too low for the higher cost per turn after my fixes | the agent stopped at turn 205; 66 turns not measured | reported as such |
| 4 | My period check read an empty figure slot; I started a paid run without a free crash check | run 6's first start crashed (~$0.003) | fixed with a test |
| 5 | I built the pick path assuming Ask's own code would answer written-out questions correctly, and checked only period wordings for free, not subjects | manager's 13 fell from 8 to about 5; the 271 from 162 to 147 on the same turns; figure answers wrong 16% → 26%; $0.26 to measure; committed in both repos before measurement | **open**: take it out |
| 6 | The prior-week and last-year dates read the wrong field names (`api/mcp.py:213`), and my test used a fake book with the same wrong names | "vs last week" answers report one week; scored wrong when right | **open**: one-line fix |
| 7 | I rewrote `config/ask_semantic.json` onto one line (a 44,000-line diff) | none: restored from backup | fixed |
| 8 | A review subagent I started copied `.env` into the scratch folder | deleted; reported to you at the time | closed |
| 9 | I tried a free NVIDIA model as a crash check | time: too slow to reach the code under test | — |
| 10 | Earlier (29 Nov, report 09 §7): a reply limit cut 14 replies, the harness sent sub-questions to the AI, totals were first written 100 too low | a few cents | fixed |
| 11 | The OpenAI key went into the `stg-deploy` history (at your request while IT was away) | security risk until revoked | **open**: revoke once IT sets `OPENAPI_KEY` |
| 12 | Colab training was offered as a path to fix concept mapping; it cannot (report 09 §8) | Colab time | — |
| 13 | I wrote survey figures ("Walmart 66.1% vs 63.8%", "TF5 42.6%" and others) into `status/ask-cip-agent.md` without checking that the cip-test GitHub repo is public. The repo's own reports quote no survey results. | 9 percentages now on the public repo | **open**: your call (edit the file, or make the repo private) |

---

## 9. What is in the code now

**Committed by you:** cip-test up to `a7b7577`; cip-stg up to `d046823c`, pushed to `stg-deploy`. Staging runs with the
agent off.

| File | What changed |
|---|---|
| `api/ask_agent.py` | new: the agent, its guards, rendering, memory, `show_answer` / `draw` |
| `scripts/ask_score.py` | new: the scorer |
| `scripts/ask_natural.yml`, `scripts/ask_conversations.yml` | new: 156 + 115 labelled turns |
| `api/main.py` | agent switch (off/shadow/on), model setting, history and memory, `agent_kept`, weights only with the feature |
| `api/mcp.py` | trend over every wave with a summary; weighting; prior-week and last-year dates (with the 3.9 bug); portal_help; run_plan; one-cut crosstab; paging |
| `api/assistant.py` | `weighted_periods`; weighting from words only with the feature; review fixes |
| `api/ask_model.py` | NVIDIA routing (key `NVIDIA_API`), gpt-5 reasoning setting, prices; `TEMPORARY_KEY` untouched |
| `api/ask_portal.py`, `api/ask_rescue.py`, `config/portal_help.yml` | review fixes |
| `config/access.yml` | `ask_agent: "off"`, `ask_agent_model: gpt-5-mini` |
| `config/ask_semantic.json` | business terms for CS1, CS2, Q6, Q2, Q3, TF5 |
| `frontend/src/screens/Ask.tsx`, `frontend/src/api.ts` | the page sends the agent's memory back; shows every line of an agent answer |
| `docs/CHANGELOG.md`, `WhatsNew.tsx`, `docs/API.md`, `ApiGuide.tsx` | 30 Nov entries |
| `tests/test_ask_agent.py`, `test_ask_agent_route.py`, `test_ask_score.py`, `test_mcp.py`, `test_assistant.py`, `test_access.py`, `conftest.py` | tests for all of the above |
| `status/ask-cip-agent.md` | the running log |
| `docs/ASK-CIP-FULL-HANDOFF-2026-11-30.md` | this document (not committed) |

**Outside the repos:**
- **Every run output and script behind this document** is in
  `/Users/mohdsaeedafri/All-Code-Base/cip-review-evidence-2026-11-30/`, beside the two repos, with a `README.md` index
  and a copy of this document. It holds real survey results, so it stays out of both repos.
- `outputs/ask-cip-proof-20261130/` in cip-test was left by the ChatGPT/Codex session, with scripts that read `.env`.
  Keep it out of commits.

**The cip-test GitHub repo is public** (`saeedafri/consumer-insight-portal`).
- This document quotes real survey figures (section 3). Do not commit it there as it is: share it directly, or make
  the repo private first.
- `status/ask-cip-agent.md`, already pushed, holds 9 survey percentages from my notes (mistake 13).

---

## 10. Open problems, in order of value

1. **Take the pick path out.**
   - Remove the `show_answer` entry from `TOOLS` in `api/ask_agent.py` and its rule from `SYSTEM`.
   - Delete `test_a_picked_survey_question_is_answered_by_asks_own_code`, then run the tests.
   - Or revert `a7b7577` / `d046823c`.
   - The agent then writes its own answers again (run 6: 162 of 205; manager's 13: 8).
2. **Fix the date bug** (3.9), so "vs last week" answers carry both weeks. It costs nothing to check on real data.
3. **Variance is the main loss, not missing data:** 11 of the manager's 13 are right in at least one run. A steadier
   model is the likeliest gain:
   - gpt-5 (full);
   - a Claude model (needs an Anthropic key);
   - gpt-5-mini at "low" reasoning (slower: 2 of 13 over 20 s).

   At ~135 questions a month any of these stays under a few dollars a month. Measure on the manager's 13 first ($0.02–0.05).
4. **Shadow mode on staging** (`CIP_ASK_AGENT=shadow`): collects real analysts' questions and compares the two paths
   without changing any answer. About $0.0015 a question.
5. **Gaps in Ask's own path:**
   - no "biggest movers" summary;
   - no week-vs-same-week-a-year-ago comparison;
   - written-out questions can lose their subject ("Any").
6. **Cosmetic:** an answer label repeated after a figure the sentence already names ("+2.3 pts (Walmart)"); long answer
   names repeated in lists.
7. **Security and confidentiality:**
   - revoke the key in the `stg-deploy` history;
   - remove the staging secret files from the public repo (`status/README.md`);
   - decide on the survey figures in `status/ask-cip-agent.md` on the public repo (mistake 13).

---

## 11. Rules for whoever works on it

- Never commit or push from an assistant (`CLAUDE.md`).
- Never read, print or replace API keys or `.env`. cip-stg's `api/ask_model.py` has a `TEMPORARY_KEY` line that must
  stay byte for byte.
- Run pytest from the repo root (`.venv/bin/python -m pytest -q`). Frontend check: `cd frontend && npx tsc --noEmit -p .`.
- Every change goes to What's new and `docs/CHANGELOG.md` in the same words. Route and tool changes also go to
  `docs/API.md` and `ApiGuide.tsx` (`tests/test_docs.py`).
- Agent runs read the published data on `/Volumes/cip-cs/published` (`CIP_PUBLISH_DIR`). The scorer waits for the search
  model's vectors to load.
- No paid run without a cap (`--cap`). Size the cap for about $0.0017 a turn plus a margin.

---

## 12. How a reviewer can check this document

**Free (AI off) commands, from the cip-test root:**

```
.venv/bin/python -m pytest -q                       # 1,008 tests
CIP_PUBLISH_DIR=/Volumes/cip-cs/published .venv/bin/python scripts/ask_score.py \
  --published /Volumes/cip-cs/published/current/api/v1 --sets conversations natural    # Ask's own path: 168 of 271
```

**Paid** (cap it; about $0.25–0.35 for the 271):

```
CIP_PUBLISH_DIR=/Volumes/cip-cs/published .venv/bin/python scripts/ask_score.py \
  --published /Volumes/cip-cs/published/current/api/v1 --sets conversations natural \
  --agent gpt-5-mini --cap 0.45 --out run.json
```

**The evidence folder:** `/Users/mohdsaeedafri/All-Code-Base/cip-review-evidence-2026-11-30/`. Its `README.md` maps
every file to a section of this document and says which scripts are free and which spend.
- `scripts/examples/examples.py`: 3.1–3.8, AI off (output in `runs/examples-output.txt`);
- `scripts/examples/scope_check.py`: the 3.9 bug, AI off;
- `scripts/manager/run.py`: the manager's 13 harness;
- `runs/score/bake5-confirm.*`, `bake6-lastround.*`, `bake7-pick.*`: runs 5, 6 and 7, one row per scored turn.

**What to check first:**
- the claims in section 0;
- the pick-path verdicts in 6.2, read against the manager's document;
- the date bug in 3.9, by reading `api/mcp.py` around line 213 and the keys of any `waves/<id>/book.json.gz`.

**Other documents:**
- `status/ask-cip-agent.md`: the step-by-step log;
- `docs/research/ask-cip-rebuild-2026-11-27/09-architecture-and-cost-report-2026-11-29.md`: Ask's own path in depth.
