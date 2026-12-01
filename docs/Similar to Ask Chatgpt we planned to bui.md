Similar to Ask Chatgpt we planned to build our own Ask CIP , But it failed miserably man Please I need your help how to achive this and also we have already have our own surveys Data lots  of data and we just wanted Answers from thse only no web search but still why are we not able to achive that evern after training alot in collab please help use if how can we actuallY build this Ask CIP with less Lantancy and less RAM and best performance and Zero misses and no matter what analyst ask from any survey we can answer thiseman Please tell me how to achive this man Please My claude worked on it but he failed miserbaly please see what Approached he followed and where are we wrong because we spent so much dollars as well and still failed, Please We are a small Company we dont want to spent much Money but wehave collab Notebook so we can traing our model best orif there is any Low weights LLM model we can use that we can use but we want best resukts man&#x20;

because we just have 4 GB ram CPU one core and 500 GB hard disk man Please guide use proeprly first Understand what Claude did and find ouythe real ROot cause why we failed miselrably man Why ROOT cause first and Then tell me how can we actualY  achive Aks ChatGPT level with less cost and bestbtraining please&#x20;



I'll make the handoff much more detailed, with worked examples built from our own data, all generated with the AI switched off (no spend). First I'll see which fields one of Ask's real answers carries at each stage.



Each answer now includes every stage's output, so I can trace a question's full journey from real data. Next I'll write a script to collect those examples with the AI turned off.



Run 7 has finished. Reading its result:



The pick path scored worse than Run 5 and Run 6 on the 271 questions, with a 26% wrong-answer rate and a 4.1 s median time. I'm now collecting the scorer's labels and checks so the doc can show how answers are graded.



The scorer's rules are clear. Last, one real held-out conversation with follow-ups, traced across runs 5, 6 and 7:



One held-out turn seems mis-scored: "vs last week?" got the right figures (27.5% this week, 27.7% the week before) but was marked "1 of 145 weeks". I'm checking whether the agent reports only one week when it cites two.



The bug is mine: the prior-week figure has no date, so the agent reports one week instead of two and "vs last week?" turns get marked wrong. I'm locating the exact line for the doc next.



Root cause is in api/mcp.py line 213: it reads "prior" and "ly" fields, but published books use prior_survey_id and ly_survey_id, so prior-week and last-year figures come through undated. I'm recording this as an open item in the doc and checking the price table for the exact per-answer cost next.



I have everything. Rewriting the handoff in full: real worked examples, how I worked end to end, run 7's final numbers, the new bug, and a note on how a reviewer can check each claim.



Before sending, I'm checking the one claim in section 12 I haven't rerun today: that Ask's own path still scores 168 of 271. The run is free, with the AI off.



Confirmed today: 168 of 271, with 28.0% of figure answers wrong. The median time is 77 ms, so I'm correcting the table's "\~0.2 s".



Full handoff, revised for review: CIP end to end, worked examples from our own data, how the work was done, every run and dollar ($2.88), mistakes, open problems, and how a reviewer can check each claim.



The revised handoff is ready for review: docs/ASK-CIP-FULL-HANDOFF-2026-11-30.md, 791 lines. The worked examples come from our own data and were produced with the AI off, so they cost nothing.



**Worked examples (section 3):**

- **One weekly wave from Forsta to files:** survey 725 (23 Nov 2026, 404 respondents), what was built and the files published.
- **One question through Ask's own path:** "Which retailers did consumers buy food from most…" at every stage. The search candidates, the reader's pick and that it was unsure, the plan, Walmart 267 of 404 = 66.1%, the significance test against last week, the cards, chart and follow-up chips.
- **Periods and groups:** three real questions, plus a table of which period wordings Ask's reader understands and which it doesn't.
- **Weighting:** Walmart 66.1% unweighted, 65.4% Census-weighted.
- **The agent step by step:** the real tool output the model reads (each figure tagged, such as `66.1% [F2]`), what the model writes, and what the page shows.
- **The number guard:** seven real sentences, each showing what the guard catches and why.
- **One held-out conversation across three runs,** turn by turn.
- **The pick path:** where it helped and where it went wrong.
- **How the scorer grades,** with a real labelled question.

**Section 4** describes how I worked: read the code, find the root cause on real data for free, make the smallest fix, test, run the full suite, update the docs, do a paid run only with your yes and a cap, then record it and sync to cip-stg.



**Run 7 finished; the pick path is worse:**

|                       | Run 6 (agent writes) | Run 7 (pick path) |
| --------------------- | -------------------- | ----------------- |
| Right of 271          | 217                  | 196               |
| On the same 205 turns | 162                  | 147               |
| Figure answers wrong  | 16.4%                | 26.0%             |
| Cost                  | $0.35                | $0.25             |

Handing answers to Ask's own code brought back Ask's own error rate (28%). The doc says to take the pick path out before the agent is ever switched on.



**Total spend:** $2.88, itemised in the doc.



**A bug of mine found while writing:** the agent's prior-week and last-year figures carry no date. api/mcp.py:213 reads the field names `prior` and `ly`, but published books call them `prior_survey_id` and `ly_survey_id`. So "vs last week" answers are reported as covering one week and get scored wrong even when the figures are right. It's a one-line fix; I documented it and didn't change the code, since you're taking over.



I reran Ask's own path today to confirm the doc's baseline: still 168 of 271 right.



The run outputs and the scripts behind the examples are only in a temporary folder that a reboot can clear, so the reviewer can't rerun them yet. The doc file itself isn't committed.



chatgtp replied

# **Ask CIP — Root Cause Analysis and Architecture Rebuild**

I have read Claude's complete handoff document, including the existing CIP architecture, survey ingestion pipeline, Colab training, search and reader models, AI agent, evaluation results, all seven experimental runs, and the actual examples where Ask CIP failed.

I understand what you are trying to build. You are not looking for another ordinary chatbot or a chatbot that searches through documents. You want to build a **Consumer Intelligence Analyst that understands your entire survey database**, similar to how ChatGPT understands a user's question, but with answers coming exclusively from your proprietary survey data.

Your requirements are clear:

- No external web searches when answering analysts.
- Support historical, current and newly added surveys.
- Understand natural-language questions, even when analysts do not use the exact survey terminology.
- Understand follow-up questions and conversational context.
- Perform comparisons, demographic breakdowns, trends, cross-tabulations and statistical analysis.
- Never invent survey figures or misrepresent data.
- Very low latency and minimal operating costs.
- Run within **1 CPU core, 4 GB RAM and 500 GB storage**.
- Use Google Colab for offline model training wherever it provides genuine value.

The encouraging part is that **you do not need to rebuild the entire Consumer Intelligence Platform, nor do you need to train your own ChatGPT-sized model.**

Your existing survey data infrastructure is already a strong foundation. The major problems are in the layer that translates an analyst's question into the correct analytical operation, executes it, verifies it and presents the result.

I would not spend more money on model training or another round of prompt engineering until those architectural problems are addressed.

# **Part 1: Why Ask CIP failed**

## **1. What the results actually tell us**

Claude's reported experiments reveal some important patterns.

## **Correct answers across 271 test turns**

Existing Ask CIP — AI off

62.0%

168 of 271

GPT-5-nano agent

33.9%

92 of 271

GPT-5-mini — initial agent

63.5%

172 of 271

Run 5

72.0%

195 of 271

Run 6 — agent + fallback

80.1%

217 of 271

Run 7 — pick path

72.3%

196 of 271

Run 6 reached its spending cap after 205 agent-handled turns. Its overall result includes the fallback path and is not a clean measurement of the agent alone.

Existing Ask CIP

# **77 ms**

Median response time, AI off

Existing Ask CIP

# **15.4%**

Fully correct on manager's 13 questions

Run 6 agent system

# **16.4%**

Reported wrong-figure-answer rate

Run 7 pick path

# **26.0%**

Reported wrong-figure-answer rate

Source: Claude's handoff, Sections 0 and 6.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md

ASK-CIP-FULL-HANDOFF-2026-11-30.md



These results establish three important things:

1. **Your existing system is already very fast.** Speed is not the primary problem with its non-AI path.
2. **A more powerful LLM improves some results but does not eliminate the fundamental errors.**
3. **The existing search, planning and answer-generation components cannot be assumed to be reliable simply because the underlying survey calculations are deterministic.**

The most concerning result is the manager's 13 questions. These represent the kind of questions your actual analysts want answered, and the existing system answered only two fully correctly.

That is more important for your product than having 1,008 passing software unit tests.

## **2. The actual root causes**

I disagree with one of the main conclusions in Claude's handoff: that model variability is the main remaining problem and that moving to a more powerful LLM is the likeliest solution.

The evidence points to something deeper. I found the following architectural problems.

| Root cause                                                                        | Severity | Can more LLM training fix it? |
| --------------------------------------------------------------------------------- | -------- | ----------------------------- |
| Incomplete understanding of survey concepts                                       | Critical | Partially                     |
| Selecting a survey question without understanding the complete analytical request | Critical | Partially                     |
| Missing analytical operations                                                     | Critical | No                            |
| Incorrect time-period interpretation                                              | Critical | Partially                     |
| Weak conversational memory                                                        | Critical | No, not by itself             |
| Incorrect subject and demographic selection                                       | Critical | Partially                     |
| Unreliable answer validation                                                      | Critical | No                            |
| Incomplete evaluation methodology                                                 | Critical | No                            |
| Excessive dependency on LLM decisions                                             | High     | No                            |
| Missing or incorrect data metadata                                                | High     | No                            |

### **Root cause 1: You are training a question-matching model, but you need an analytical reasoning system**

Your current architecture essentially works like this:

**Analyst's question**

**BGE-small semantic search**

3,193 survey questions and 16,050 example questions

**MiniLM reader**

Select the most relevant candidate

**Rules and optional LLM**

Determine periods, groups and analytical intent

**Calculate figures and generate answer**

The problem is that **finding the correct survey question is only one part of answering an analyst.**

Consider a real example from your handoff:

> How was consumer sentiment in November?

Claude's expected mapping requires two survey questions:

| Code | Concept                    |
| ---- | -------------------------- |
| CS1  | Personal financial outlook |
| CS2  | Economic outlook           |

The existing reader primarily selects one candidate. Even if you trained it to select CS2 with 100% accuracy, the answer could still be incomplete because CS1 is also relevant.

Now consider:

> Are consumers shopping more online or in stores?

This requires Q3 and Q2, according to the handoff, plus a valid comparison of their results.

A reader trained simply to select the closest survey question cannot reliably solve such a request.

**You are optimizing question selection when your actual objective is analytical task completion.**

### **Root cause 2: You have survey data, but not a sufficiently complete semantic layer**

Your ETL already harmonizes questions and builds a data cube. That is excellent. However, the Ask layer does not appear to expose a sufficiently comprehensive representation of what those concepts mean and how they can be analyzed.

For example:

| Analyst's language   | Required interpretation                                                   |
| -------------------- | ------------------------------------------------------------------------- |
| Consumer confidence  | Potentially personal finances and economic outlook                        |
| Spending pressure    | Relevant financial or spending constraints                                |
| Grocery shoppers     | Food purchasing behavior                                                  |
| Wealthier consumers  | Appropriate household-income segments                                     |
| Younger consumers    | Relevant age or generation definitions                                    |
| Shopping preferences | Purchasing behavior, channel or retailer preference, depending on context |

Training thousands of paraphrases can improve matching, but paraphrases alone do not establish:

- Which concepts belong together.
- Which survey questions can be compared.
- Which definitions changed over time.
- Which metrics require multiple source questions.
- Which demographic groups are available.
- Whether the requested information actually exists.

The existing `etl/harmonise.py` and `config/ask_semantic.json` should become the foundation of a much more complete semantic catalog, rather than continually adding individual phrase exceptions.

### **Root cause 3: The system confuses survey reference periods with analytical periods**

This is one of the clearest failures documented in Claude's report.

Consider these questions:

| Analyst asks                                 | Correct interpretation                                       |
| -------------------------------------------- | ------------------------------------------------------------ |
| Who bought food in the past two weeks?       | The two-week purchasing window in the survey question        |
| Show food purchases over the past two months | Historical results across survey waves                       |
| Compare with last week                       | Current and preceding applicable survey wave                 |
| Compare with a year ago                      | Comparable survey wave one year earlier                      |
| Compare with last year overall               | Previous calendar year's aggregate, using an approved method |
| Since the survey began                       | Entire available history for that concept                    |

These are fundamentally different operations.

Claude's handoff confirms that some phrases such as "over the past 2 months" are not recognized, and "vs last year" can return a calendar-year average instead of a year-over-year comparison.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md



You need two separate fields in the query architecture:

`measurement_window` — What time period the survey respondent was asked about.

`analysis_period` — Which survey dates the analyst wants to analyze.

These must never be treated as interchangeable.

Training another reader without fixing this distinction will continue to produce incorrect answers.

### **Root cause 4: The underlying analytical engine does not support everything analysts ask**

The clearest example is the manager's question:

> What changed most?

Claude explicitly states that a biggest-movers summary does not exist.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md



Think about what happens when you send this question to an LLM.

The model may perfectly understand the question. It may search the correct survey. It may retrieve correct numbers. But it has no reliable operation to evaluate every comparable metric and identify the largest changes.

The same applies to missing or incomplete operations involving multiple survey questions, cross-wave comparisons, demographic ranking and complex respondent-level intersections.

An LLM cannot reliably compensate for missing backend capabilities.

**The model must understand what the analyst wants. Your analytical engine must know how to perform it.**

These are two separate engineering problems.

### **Root cause 5: Claude's Run 7 introduced a fundamental design regression**

Run 7 worked approximately like this:

Original analyst question

LLM selects survey question

LLM rewrites the original question

**Existing Ask CIP interprets the rewritten question again**

Second interpretation can lose subject, period, intent or demographic information

Final answer

This explains why an analyst asking about Walmart's year-over-year performance received an answer about consumers buying food from "Any" retailer.

It also explains why a question about lower-income consumers produced an answer focused on households earning $100,000 or more.

Claude improved the first interpretation stage but then passed the request into the old, unreliable interpretation stage.

The measured outcome was predictable:

| Metric                        | Run 6     | Run 7       |
| ----------------------------- | --------- | ----------- |
| Correct on the same 205 turns | 162       | 147         |
| Wrong-figure-answer rate      | 16.4%     | 26.0%       |
| Median latency                | 8 seconds | 4.1 seconds |

ASK-CIP-FULL-HANDOFF-2026-11-30.md

ASK-CIP-FULL-HANDOFF-2026-11-30.md

The correct solution is not to abandon deterministic answering. It is to make the LLM pass a **structured analytical plan** directly to the calculation engine, without having another component reinterpret the original question.

### **Root cause 6: Conversational memory is not analytical memory**

The current agent reads the previous eight messages and receives survey IDs from earlier answers.

That is insufficient.

Imagine this conversation:

How many consumers purchased food from Walmart?

66.1% in the November 23 survey.

What about Amazon?

Among women?

And last year?

Compare both retailers.

At the final turn, the system must understand which retailers, population, metric and comparison period were established in the preceding conversation.

Instead of expecting the model to reconstruct all this from chat messages every time, store the validated analytical context as structured state on the server.

Each follow-up should modify only the fields that the analyst changes.

That will improve accuracy, reduce input tokens and make follow-ups significantly more efficient.

### **Root cause 7: The number guard validates references, not the entire meaning of the answer**

Claude's figure-reference approach is a good idea. I would retain the principle.

But suppose the database contains:

- Walmart overall: 66.1%.
- Walmart among women: a different percentage.
- Walmart in the previous week: 64.9%.

If the analyst asks about women and the model retrieves the overall result, the figure 66.1% is genuine. It exists in the survey. It can pass a numerical validation.

Yet the answer is still wrong.

A valid answer must match the correct:

| Dimension   | Validation required                              |
| ----------- | ------------------------------------------------ |
| Survey      | Correct dataset and study                        |
| Concept     | Correct analytical metric                        |
| Entity      | Correct retailer, brand or response              |
| Population  | Correct demographic and eligibility              |
| Period      | Correct survey date or date range                |
| Weighting   | Correct weighted or unweighted methodology       |
| Calculation | Correct numerator and denominator                |
| Unit        | Percentage, percentage points, count or currency |

The validation system must establish that the answer addresses the **original analytical request**, not merely that the reported number exists somewhere in the retrieved data.

### **Root cause 8: Your accuracy benchmark is not measuring complete analytical correctness**

Claude documents that the scorer checks survey codes, group presence, wave coverage and whether figures appear in the answer's own results.

It explicitly cannot check whether the answer is actually about the requested subject.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md



That means there can be:

- Incorrect answers that receive a passing score.
- Correct answers that receive a failing score.
- Partially correct answers classified as fully correct.
- Improvements in reported scores without corresponding improvements in analyst experience.

The `prior_survey_id` and `ly_survey_id` bug is a genuine example. The unit test even used fabricated data containing the same incorrect field names as the implementation.

Therefore, the reported 80.1% result from Run 6 should not be treated as proof of 80.1% complete analytical accuracy.

Your measurement system must be rebuilt before you can confidently measure improvements in your AI system.

# **Part 2: What I recommend building instead**

## **3. Ask CIP V2 — A Survey Intelligence Engine**

I would build a **hybrid semantic query engine**, not a general-purpose chatbot and not an unrestricted autonomous AI agent.

The fundamental principle is:

**AI understands the question. Software performs the analysis. The database supplies the facts. A validation engine verifies the answer.**

Proposed architecture. No web search, external knowledge base or LLM-generated survey figures.

This gives you much tighter control over accuracy, resource consumption and cost.

## **4. What to retain and what to replace**

Please do not allow another coding assistant to start rebuilding everything from scratch.

| Existing component               | My decision                                            |
| -------------------------------- | ------------------------------------------------------ |
| Forsta ETL                       | Retain                                                 |
| Historical survey ingestion      | Retain                                                 |
| MySQL database                   | Retain                                                 |
| Survey cube                      | Retain                                                 |
| Respondent bitmaps               | Retain                                                 |
| Prebuilt compressed JSON files   | Retain                                                 |
| Census weighting calculations    | Retain and validate                                    |
| BGE-small search model           | Retain initially; benchmark improvements               |
| MiniLM reader                    | Rework into a candidate reranker and intent classifier |
| Existing semantic mapping        | Expand substantially                                   |
| Existing natural-language reader | Replace with a structured planner                      |
| Existing calculation engine      | Reuse validated primitives and expand capabilities     |
| Free-running multi-round agent   | Remove from the default request path                   |
| Run 7 `show_answer` path         | Disable                                                |
| Number guard                     | Retain as secondary protection; strengthen validation  |
| MCP connector                    | Retain for external integrations                       |
| Existing scoring system          | Redesign                                               |
| Next.js frontend and FastAPI     | Retain                                                 |

Your published files and respondent bitmaps are particularly valuable because they let you perform most analysis without scanning a large database or loading all the survey responses into memory.

# **Part 3: How to build each component**

## **5. Build a Universal Survey Semantic Catalog**

This is the most important component I would introduce.

Every survey question must be converted into a machine-understandable analytical definition during publishing.

For example, your Walmart food-shopping question could have a semantic record like this.

```
{
  "concept_id": "food_retailer_penetration",
  "family": "CSI-US",
  "study": "tracker",
  "question_code": "Q4",
  "topic": "Consumer shopping behavior",
  "metric": "respondent_share",
  "geography": "US",
  "measurement_window": "previous_14_days",
  "response_type": "multiple_choice",
  "unit": "percent",
  "entities": [
    "Walmart",
    "Amazon",
    "Target"
  ],
  "aliases": [
    "grocery shopping",
    "food shopping",
    "food retailer penetration",
    "where consumers buy groceries"
  ],
  "supported_operations": [
    "latest_value",
    "trend",
    "week_over_week",
    "year_over_year",
    "demographic_breakdown",
    "ranking",
    "crosstab"
  ],
  "available_from": "2020-12-28",
  "latest_survey_id": 725
}
```

This is a proposed schema, not a representation of your current database. Production records should also include exact source mappings, concept versions, base definitions, available answers, access permissions, comparability rules, weighting availability and supported demographic cuts.

### **Make this dynamic — not hard-coded for 3,193 questions**

The catalog should be generated primarily from existing survey metadata through the ETL and publishing process.

**New survey arrives**

Forsta, historical import or China survey

**Extract metadata**

Question text, answers, dates, respondent bases and survey type

**Map concepts**

Recognize existing concepts or register new ones

**Validate compatibility**

Question wording, response options, methodology and population

**Publish and index**

New survey becomes discoverable without retraining the model

You should not have to train your model every Monday when a new weekly survey arrives.

The survey's data and metadata change. The model's job of understanding human language does not necessarily change.

New or uncertain concept mappings can go into a small analyst-review queue instead of being silently merged with unrelated historical questions.

## **6. Replace vector-only thinking with hybrid retrieval**

Your current index size is actually quite manageable:

- 3,193 survey-question candidates.
- 16,050 example questions.
- 2,726 published question-history files.

Those numbers do not justify an expensive vector database cluster.

I recommend combining five retrieval signals:

| Retrieval mechanism   | Purpose                                     |
| --------------------- | ------------------------------------------- |
| Exact entity matching | Walmart, Costco, GLP-1, GenAI               |
| Keyword/BM25 search   | Match uncommon domain terminology           |
| Semantic embeddings   | Understand paraphrases and synonyms         |
| Metadata filtering    | Geography, study, dates, demographics       |
| Candidate reranking   | Distinguish closely related survey concepts |

For a query such as:

> Are Americans becoming more worried about their finances?

The engine should find personal finance, consumer sentiment, economic outlook and related spending-pressure concepts, before determining which ones are actually necessary to answer.

### **Recommended lightweight technology**

| Component                   | Technology                          |
| --------------------------- | ----------------------------------- |
| Full-text search            | SQLite FTS5 with BM25               |
| Vector similarity           | NumPy exact cosine similarity       |
| Embeddings                  | Existing BGE-small                  |
| Reranker                    | Quantized MiniLM                    |
| Entity and alias dictionary | SQLite or compact Python dictionary |
| Metadata storage            | SQLite, generated during publishing |
| Large data                  | Existing published files and MySQL  |

SQLite FTS5 already supports full-text search, prefix indexes and BM25 ranking.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.sqlite.org\&sz=32)

sqlite.org



BGE-small-en-v1.5 produces 384-dimensional embeddings.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://huggingface.co\&sz=32)

Hugging Face



At that dimensionality, the raw float32 vector storage is approximately:

**3,193 survey-question embeddings**

Excluding metadata and runtime overhead

## **4.9 MB**

**16,050 example-question embeddings**

## **24.7 MB**

**Combined vector storage**

# **29.6 MB**

You do not need Pinecone, Elasticsearch, a separate Redis server, Kubernetes or another expensive infrastructure layer for this scale.

If the catalog contains Chinese-language metadata, benchmark multilingual embeddings or maintain verified English search aliases for those surveys. The existing English BGE model should not automatically be assumed to handle every language equally well.

## **7. Introduce a proper Query Planning Language**

This is where I would fundamentally change Ask CIP.

Currently, natural-language interpretation happens in multiple places. Instead, convert the question into a single validated JSON plan.

For example:

> Is Walmart gaining or losing food shoppers compared with a year ago?

The proposed planner should produce:

```
{
  "intent": "compare",
  "metrics": [
    {
      "concept_id": "food_retailer_penetration",
      "entity": "walmart"
    }
  ],
  "population": {
    "geography": "US",
    "filters": []
  },
  "period": {
    "primary": "latest_available",
    "comparison": "same_wave_previous_year"
  },
  "calculation": [
    "value",
    "comparison_value",
    "percentage_point_change"
  ],
  "weighting": "unweighted",
  "include_significance": true,
  "include_sources": true
}
```

The analytical engine executes this plan directly.

It must **never rewrite it into English and send it back to the old natural-language reader.**

Use Pydantic to enforce the plan's structure, allowed operations and required fields.

The compiler should then verify that every concept, entity, demographic group and comparison period exists in the authorized catalog.

### **Why this is dramatically better**

| Current approach                         | Proposed approach                            |
| ---------------------------------------- | -------------------------------------------- |
| Predict a survey question                | Understand the entire request                |
| Mostly one selected question             | Multiple concepts when necessary             |
| Period inferred from loose text          | Explicit period object                       |
| Demographics inferred repeatedly         | Validated demographic filters                |
| Model may choose incorrect data tools    | Compiler selects approved operations         |
| LLM attempts to write a correct answer   | Code produces verified analytical results    |
| Previous chat messages carry context     | Structured analytical state                  |
| Errors can silently fall back to old Ask | Errors are identified and handled explicitly |

## **8. Build reusable analytical operators**

You should not create a separate function for every possible question an analyst might ask.

Instead, develop a small set of composable operations. These can be combined to handle thousands of question types.

| Operator            | Example analyst question                              |
| ------------------- | ----------------------------------------------------- |
| `VALUE`             | What percentage uses GenAI?                           |
| `COUNT`             | How many respondents selected Walmart?                |
| `RANK`              | Which retailers are most popular?                     |
| `TREND`             | How has GLP-1 use changed since 2024?                 |
| `COMPARE`           | How does Amazon compare with Walmart?                 |
| `WOW`               | What changed from last week?                          |
| `YOY`               | How does this compare with a year ago?                |
| `AGGREGATE`         | What was consumer sentiment during November?          |
| `BREAKDOWN`         | Show results by generation.                           |
| `FILTER`            | Among households earning under $50K.                  |
| `CROSSTAB`          | Among Walmart shoppers, how many also shop at Costco? |
| `UNION`             | Consumers shopping at either Walmart or Amazon.       |
| `INTERSECTION`      | Consumers shopping at both retailers.                 |
| `BIGGEST_MOVERS`    | What changed most this week?                          |
| `SIGNIFICANCE`      | Is the increase statistically significant?            |
| `MULTI_METRIC`      | Summarize consumer sentiment and financial outlook.   |
| `SURVEY_DISCOVERY`  | What surveys have we conducted about tariffs?         |
| `DATA_AVAILABILITY` | Do we have data on lipstick sales?                    |

These operations work on your survey catalog and approved metric definitions, rather than specific hard-coded analyst questions.

Your existing `api/ask_engine.py`, `api/ask_figures.py` and `api/ask_plan.py` should be inspected to identify which of these operations are already implemented correctly and which are missing.

### **Statistical rules must be part of the engine**

For example, an aggregate across multiple survey waves is not necessarily a simple average of their percentages. The correct aggregation depends on sample sizes, survey design, weighting and the approved methodology.

Similarly, you cannot determine how many people selected either Walmart or Amazon by simply adding their percentages, because the same respondent might have selected both.

Your existing respondent bitmaps can support valid respondent-level unions and intersections within compatible survey populations.

Cross-survey comparisons may be possible, but respondent-level joins between independent survey samples must not be invented.

The LLM should not be making any of these statistical decisions itself.

## **9. Store analytical conversation state**

For follow-up questions, store something like this on the server:

```
{
  "conversation_id": "session_001",
  "concept": "food_retailer_penetration",
  "entities": ["walmart"],
  "geography": "US",
  "filters": [],
  "period": "latest_available",
  "comparison": null,
  "weighting": "unweighted",
  "data_version": "published_version_id"
}
```

When an analyst says "What about Amazon?", change only the entity.

When they say "Among women?", change only the demographic filter.

When they say "Compared with last year?", change only the comparison period, resolving ambiguity if necessary.

### **Interactive example: How analytical memory should work**

How many consumers bought food from Walmart?

What about Amazon?

Among women?

Compared with a year ago?

Compare both retailers.

Resolved analytical state

Entity

Walmart

Population

All eligible respondents

Period

Latest applicable wave

Comparison

None

Operation

VALUE

The benefit is that the model no longer needs to repeatedly reconstruct the entire conversation.

The state should also retain previously referenced entities and metrics, so words such as "both", "the first one", "the other group" or "same period" can be resolved correctly.

Persist verified state on the server, recheck access rights for each turn, and do not trust survey IDs or previous analytical plans supplied by the browser without validation.

## **10. Answer generation without hallucinated numbers**

Here is how Ask CIP V2 would answer the Walmart example using the actual figures reported in your handoff.

Ask CIP · Example response

**Is Walmart gaining or losing food shoppers compared with a year ago?**

Walmart's share of US survey respondents who reported buying food from the retailer was **66.1%**, compared with **63.8%** in the comparable survey a year earlier, an increase of **2.3 percentage points**.

Latest survey

# **66.1%**

Year earlier

# **63.8%**

Change

# **+2.3 pp**

Year earlier

**63.8%**

Latest survey

**66.1%**

Source: CSI-US weekly tracker, November 23, 2026. Survey 725, Q4. Current-wave base: 404. Unweighted results. Comparable prior-year survey: 450.Statistical significance of the year-over-year change was not established in the supplied example.

By generation

Compare retailers

Historical trend

The figures come from your handoff, not an external source.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md

ASK-CIP-FULL-HANDOFF-2026-11-30.md



The sentence, cards, chart and source citation should all be generated from the same verified result object.

You can use deterministic templates to produce this output without calling any generative LLM.

For more complex questions, an optional LLM may help organize or summarize verified findings, but it should never be permitted to independently change values, select a different result set or claim causation or statistical significance that the engine has not established.

# **Part 4: Which AI models should you actually use?**

## **11. Do not train a large LLM on your survey data**

There are four fundamentally different jobs that AI can perform in Ask CIP.

| AI task                           | Training required? | Recommended approach            |
| --------------------------------- | ------------------ | ------------------------------- |
| Understand similar meanings       | Optional           | Embedding model                 |
| Select relevant survey concepts   | Yes, potentially   | Small reranking model           |
| Understand analytical intent      | Yes                | Lightweight classifier          |
| Generate complex analytical plans | Optional           | Small LLM or structured planner |
| Remember survey percentages       | **No**             | Retrieve current data           |
| Calculate survey results          | **No**             | Analytical engine               |
| Generate charts and tables        | **No**             | Software                        |

Training a model to memorize survey results is particularly unsuitable for CIP because your data changes every week.

You want the model to learn that "financial worries", "personal financial outlook" and "concerns about household finances" may be related concepts.

You do not want the model to memorize that 66.1% of consumers purchased food from Walmart.

## **12. Recommended model stack for your hardware**

**BGE-small-en-v1.5**

Recommended for semantic retrieval

Compact embedding model. Retain your existing implementation initially and benchmark an INT8 ONNX version.

**MiniLM**

Recommended for candidate reranking

Fine-tune on closely related but analytically distinct survey questions.

**Logistic regression / small classifier**

Recommended for intent classification

Identify trends, comparisons, rankings, demographic requests and follow-up operations. Start with a cheap baseline before training another transformer.

**Qwen3-0.6B**

Optional experiment only

Test as a constrained JSON planner using 4-bit quantization and a short context. Do not use it as the main survey analyst.

**GPT-5-mini or another approved API model**

Optional fallback for difficult questions

One bounded structured-planning request, not an unrestricted multi-round agent.

Qwen3-0.6B supports non-thinking mode, and llama.cpp supports grammar-constrained JSON generation. These capabilities make it a reasonable experimental candidate for a lightweight planner, but neither guarantees that it will understand complex survey questions correctly.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://huggingface.co\&sz=32)

Hugging Face+1



### **Model comparison for Ask CIP**

| Approach            | RAM requirement                 | CPU pressure  | Recommendation  |
| ------------------- | ------------------------------- | ------------- | --------------- |
| TF-IDF + classifier | Very low                        | Very low      | Start here      |
| BGE-small INT8      | Low                             | Low           | Yes             |
| MiniLM INT8         | Low                             | Low–moderate  | Yes             |
| Qwen3-0.6B Q4       | Moderate                        | Moderate–high | Experiment      |
| 1–2B parameter LLM  | Moderate–high                   | High          | Benchmark only  |
| 3B parameter LLM    | High                            | High          | Avoid initially |
| 7–8B parameter LLM  | Excessive for shared deployment | Very high     | No              |
| External API        | Minimal local overhead          | Low           | Optional        |

These are relative assessments, not measured benchmarks on your Azure server.

A quantized model fitting into memory does not mean it can generate answers quickly on a single CPU core. You also have nginx, FastAPI, ETL processes, caches and concurrent users consuming resources.

**My first choice would be to deploy Ask CIP V2 without any local generative LLM.** Introduce one only if testing establishes that it materially improves the planning accuracy within your resource budget.

# **Part 5: How to use Google Colab properly**

## **13. What went wrong with your previous training**

The handoff states that the Colab reader training did not resolve concept mapping or follow-up handling.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md



That is understandable because these are not exclusively model-training problems.

Training the reader to find the correct question does not teach the backend how to perform year-over-year comparisons, rank demographic groups or remember conversational context.

I would divide your Colab training into separate projects.

## **14. Training project A — Semantic retrieval**

**Objective:** Ensure that all survey concepts needed to answer a question appear among the retrieved candidates.

Create training data in this format:

```
{
  "query": "Where are Americans buying groceries?",
  "positive_concepts": [
    "food_retailer_penetration"
  ],
  "hard_negative_concepts": [
    "online_grocery_annual",
    "nonfood_retailer_penetration",
    "grocery_spending_expectations"
  ]
}
```

A hard negative is a survey question that sounds very similar but answers something different.

This is considerably more valuable than training thousands of obvious paraphrases.

For example:

| Analyst's question         | Correct concept                 | Difficult negative           |
| -------------------------- | ------------------------------- | ---------------------------- |
| Buying food at Walmart     | Food retailer penetration       | Nonfood shopping at Walmart  |
| Current GLP-1 usage        | Current usage                   | Future intention to use      |
| Personal financial outlook | CS1                             | CS2 economic outlook         |
| Tariff impact on behavior  | Relevant tariff behavior metric | General awareness of tariffs |
| Shopping online            | Online channel metric           | In-store shopping metric     |

Use your existing 16,050 example questions as a starting point, but inspect their quality before generating more.

Test baseline retrieval accuracy first. Fine-tune BGE only if retrieval recall is insufficient.

## **15. Training project B — Candidate reranking**

Train MiniLM to distinguish questions that have similar wording but different analytical meanings.

The training input should include more than the question text:

```
Analyst question:
Which retailers did consumers buy food from?

Candidate:
Question text: Which retailers have you bought FOOD
products from in the past two weeks?

Study: CSI-US weekly tracker
Metric: Retailer penetration
Geography: US
Available history: 2020–present
Reference period: 14 days

Label: Relevant
```

Train using candidate pairs or ranked candidate sets. Support multiple relevant concepts instead of forcing every analyst question to have exactly one correct candidate.

## **16. Training project C — Intent and query-plan understanding**

The training labels should describe the analytical request.

```
{
  "question": "How has GLP-1 usage changed since the survey began?",
  "expected_intent": "trend",
  "expected_concept": "glp1_current_usage",
  "period": "all_available",
  "filters": [],
  "comparison": null,
  "requires_multiple_waves": true
}
```

Another training example:

```
{
  "question": "Which generation shops at Costco the most?",
  "expected_intent": "group_ranking",
  "expected_concept": "food_retailer_penetration",
  "entity": "costco",
  "group_by": "generation",
  "rank_by": "within_group_penetration"
}
```

These examples are proposed label formats. The final concept IDs and definitions must come from your real catalog.

Start with deterministic parsing and a small classifier. If necessary, fine-tune an encoder with separate prediction heads for intent, time expressions, comparison types and demographic terms.

## **17. Training project D — Conversational follow-ups**

This is a separate dataset that your earlier reader training apparently did not solve.

Train on examples containing the previous validated plan and the requested modification.

```
{
  "previous_plan": {
    "concept": "food_retailer_penetration",
    "entity": "walmart",
    "population": "all",
    "period": "latest_available"
  },
  "follow_up": "and among millennials?",
  "expected_changes": {
    "population": "millennials"
  }
}
```

The model predicts only what changed. All other validated fields remain intact unless the analyst requests a different scope.

## **18. Proposed training dataset size**

I would start with quality-controlled data rather than immediately generating millions of examples.

| Dataset                               | Initial target         |
| ------------------------------------- | ---------------------- |
| Survey metadata records               | All available concepts |
| Natural-language retrieval examples   | 15,000–30,000          |
| Hard negative pairs                   | 10,000–30,000          |
| Intent-labelled examples              | 3,000–5,000            |
| Conversational follow-up turns        | 3,000–5,000            |
| Complex multi-concept plans           | 1,000–3,000            |
| Unanswerable and ambiguous questions  | 500–1,000              |
| Independently reviewed test questions | 300–500 initially      |

These are suggested starting sizes, not evidence that a particular number of examples will deliver a particular accuracy.

You can generate many examples offline from approved survey metadata and compositional templates at no API cost. Analysts should review representative examples and difficult mappings.

Include natural phrasing, abbreviations, misspellings, synonyms, contradictory requests, different survey families, rare topics and questions about newly published surveys.

Do not randomly split paraphrases of the same original question across training and testing. That can produce excellent-looking accuracy while the model fails on genuinely new analyst questions.

Hold out complete question families, conversations and newly introduced concepts in addition to ordinary test examples.

## **19. Deploy only optimized inference models**

Your Colab notebook should handle training, evaluation and model export. Your production server should handle inference only.

**Google Colab GPU**

Training · hard-negative mining · validation

**Model export**

ONNX · INT8 quantization · regression testing

**Versioned model artifacts**

Tokenizer · model · labels · configuration

**Azure: 1 CPU / 4 GB RAM**

ONNX Runtime CPU inference

ONNX Runtime supports dynamic INT8 quantization and recommends considering it for transformer-based models. Quantized models still need to be benchmarked for both accuracy and speed.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://onnxruntime.ai\&sz=32)

onnxruntime



You should also avoid keeping the complete PyTorch training stack and duplicate model instances loaded in production when an optimized inference runtime is sufficient.

# **Part 6: How to achieve extremely high accuracy**

## **20. Redesign your entire evaluation system**

Before training anything else, I would establish four separate diagnostic tests.

| Test | What you supply manually           | What you are testing |
| ---- | ---------------------------------- | -------------------- |
| A    | Correct analytical plan            | Calculation engine   |
| B    | Correct survey candidates          | Planner              |
| C    | Original analyst question          | Retrieval            |
| D    | Original question and conversation | Complete system      |

### **Why this matters**

Suppose the analyst asks:

> Which generation is most likely to buy food from Costco?

The debugging procedure should be:

**Test A:** Manually provide the correct concept, Costco entity, generation breakdown and within-group denominator.

If this produces the wrong answer, you have an analytical-engine problem. Do not retrain an LLM.

**Test B:** Provide the correct survey candidate, but allow the planner to construct the rest of the query.

If Test A passes and Test B fails, you have a planner problem.

**Test C:** Provide only the natural-language question.

If A and B pass but C fails, you have a retrieval or entity-resolution problem.

**Test D:** Ask the question as a follow-up in a conversation.

If A, B and C pass but D fails, you have a conversational-context problem.

This methodology would allow you to identify where the system fails instead of repeatedly changing the model and running the same 271 questions again.

## **21. Evaluate every field, not just the survey code**

The expected answer for each test question should include a gold-standard analytical plan and independently verified results.

```
{
  "test_id": "walmart_yoy_001",
  "question": "Is Walmart gaining food shoppers vs a year ago?",
  "expected": {
    "concept": "food_retailer_penetration",
    "entity": "walmart",
    "operation": "year_over_year",
    "current_survey_id": 725,
    "comparison_survey_id": 450,
    "current_value": 66.1,
    "comparison_value": 63.8,
    "change_pp": 2.3,
    "weighting": "unweighted"
  }
}
```

The scorer must check the entity, metric, time periods, population, calculation, values, methodology, completeness and source references.

Expected figures should be verified independently against trusted survey exports, approved portal calculations or reference SQL, not simply copied from the same function being tested.

## **22. Proposed production release requirements**

| Quality metric                                 | Initial production target |
| ---------------------------------------------- | ------------------------- |
| Recall of all required concepts in top 20      | 99%+                      |
| Entity identification                          | 99%+                      |
| Analytical intent identification               | 98%+                      |
| Period resolution                              | 99%+                      |
| Deterministic calculation tests                | 100% pass                 |
| Correct result provenance                      | 100% pass                 |
| End-to-end correctness on answerable questions | 95%+                      |
| Conversational follow-up correctness           | 95%+                      |
| Unauthorized data exposure                     | Zero observed             |
| Fabricated figures                             | Zero observed             |
| Silent incorrect answers in release tests      | Zero observed             |

These are release targets, not promised model performance.

You also need to track answer coverage separately. A system that refuses every question would have no fabricated answers but would be useless.

The objective is to maximize the number of correct and complete answers while minimizing the number of confidently incorrect answers.

### **Can you achieve zero misses?**

No AI system can honestly guarantee that every conceivable analyst question will be answered correctly, particularly when a question is ambiguous or requests information that does not exist.

However, you can design Ask CIP to avoid silently guessing.

| Situation                                                | Correct behavior                        |
| -------------------------------------------------------- | --------------------------------------- |
| Data exists and request is understood                    | Answer directly                         |
| Multiple surveys are genuinely relevant                  | Combine compatible results              |
| Two interpretations produce materially different results | Clarify or present both interpretations |
| Required demographic is unavailable                      | Explain the limitation                  |
| Data is not comparable                                   | Explain why                             |
| Information does not exist in CIP                        | Say so and show related survey concepts |
| Calculation fails                                        | Do not display an unverified answer     |

For a research company, a clear statement that evidence is unavailable is substantially better than a convincing but incorrect percentage.

# **Part 7: Performance optimization for 1 CPU and 4 GB RAM**

## **23. Use the storage you already have**

Your 500 GB disk is useful. You do not need to hold everything in memory.

Continue the architecture your existing ETL already uses: perform expensive work during publishing and serve compact analytical results during user requests.

Precompute frequently requested operations, including weekly and annual comparisons, rankings, demographic breakdowns, historical trends, significance flags and biggest movers.

Use respondent-level calculations on demand for combinations that cannot reasonably be precomputed.

Do not attempt to materialize every possible combination of survey answers and demographic filters; the number of combinations can become enormous.

## **24. Proposed memory budget**

### **4 GB server — illustrative allocation**

OS, nginx and container overhead

0.65 GB

FastAPI and application

0.55 GB

Embedding and reranking models

0.40 GB

Indexes, catalog and caches

0.35 GB

Active analytical requests

0.30 GB

ETL working allowance

0.75 GB

Reserved headroom

1.00 GB

Design budget only. Actual allocations must be determined by measuring the existing Azure container, especially during ETL.

I would not add a generative LLM to this budget until the rest of the application has been profiled under realistic concurrent workloads.

### **Important CPU optimizations**

- Keep a single model instance rather than loading separate copies for every worker.
- Restrict inference and numerical-library threads to avoid oversubscribing the single core.
- Use memory-mapped embedding arrays where practical.
- Keep cache sizes bounded and avoid repeatedly decompressing popular survey files.
- Cache validated plans and results using data version, weighting, population and access scope.
- Precompute embeddings during publishing, not during analyst requests.
- Queue expensive custom crosstabs and limit concurrent CPU-heavy operations.
- Avoid running training and expensive ETL jobs alongside interactive inference where possible.

The existing one-worker configuration is reasonable as a starting point. But the ETL shares the same container and CPU, so you must measure Ask CIP while ETL is running, not just on an idle development machine.

## **25. Expected latency targets**

These are engineering targets I would use during development, not guaranteed results.

| Question type                  | Target response time      |
| ------------------------------ | ------------------------- |
| Cached result                  | 20–100 ms                 |
| Simple lookup                  | 100–300 ms                |
| Ranking or comparison          | 200–500 ms                |
| Historical trend               | 200–800 ms                |
| Conversational follow-up       | 100–500 ms                |
| Complex multi-concept analysis | 500 ms–2 seconds          |
| Expensive custom crosstab      | Benchmark separately      |
| Optional external LLM fallback | Approximately 2–8 seconds |

Your existing AI-off median of 77 ms suggests that the data-serving architecture is already capable of very fast responses for many queries.

The challenge is to preserve that speed while fixing the interpretation layer.

Measure p50, p95 and p99 latency, peak memory, time to first response, cold-start time and concurrency behavior. A median alone will hide slow requests and resource contention.

# **Part 8: How much will this cost?**

## **26. A three-level intelligence architecture**

**Level 1 — Deterministic fast path**

$0 API cost

Entity lookup, known analytical operations, cached plans and follow-ups.

**Level 2 — Local AI**

$0 API cost

Semantic retrieval, intent classification, reranking and structured planning.

**Level 3 — Optional LLM fallback**

Usage-based

Only for difficult questions where the local planner cannot confidently construct a valid plan.

All three levels must feed the **same** plan validator and analytical engine.

The external model should receive only the minimum approved question metadata and candidate identifiers needed for planning. It does not require access to all your raw survey responses.

If your data-governance rules prohibit sending proprietary questions or survey metadata to an external model provider, disable Level 3 completely.

## **27. Interactive cost calculator**

Claude measured approximately $0.0017 per agent answer in Run 6. Using that historical measured rate as a conservative budgeting assumption:

### **Ask CIP monthly API cost estimator**

Analyst questions per month

Questions requiring paid AI

**10%**

0%

50%

100%

Assumed cost per paid question (USD)

Monthly API cost

# **$1.70**

Annual API cost

# **$20.40**

Local questions

**9,000**

Paid questions

**1,000**

Excludes hosting, engineering and Colab costs. Actual API pricing, fallback frequency and token consumption may differ.

| Monthly questions | All local | 10% paid fallback | 100% paid |
| ----------------- | --------- | ----------------- | --------- |
| 135               | $0        | $0.02             | $0.23     |
| 1,000             | $0        | $0.17             | $1.70     |
| 10,000            | $0        | $1.70             | $17.00    |
| 50,000            | $0        | $8.50             | $85.00    |
| 100,000           | $0        | $17.00            | $170.00   |

The handoff reports approximately $2.88 in measured OpenAI-key expenditure. That does not include your broader engineering effort, development time or other spending.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md



I would not spend more on repeated agent bakeoffs until the free deterministic tests demonstrate that the engine can answer correctly when given the right analytical plan.

# **Part 9: Exact implementation roadmap**

## **28. What your development team should do, in order**

1. **Phase 0 — Stop the regressions and secure the platform**

   Keep the agent switched off. Disable the Run 7 `show_answer` path. Fix the `prior_survey_id` and `ly_survey_id` bug. Preserve all evaluation evidence and create regression tests using actual published-data schemas.

   Rotate exposed credentials and address the public-repository confidentiality problems immediately.
2. **Phase 1 — Build the diagnostic benchmark**

   Rewrite the scorer to validate complete analytical plans and expected answers. Run gold-plan tests against all 13 manager questions before doing any more model training.
3. **Phase 2 — Build the universal semantic catalog**

   Index every existing survey concept, answer, demographic cut, historical date, metric definition and source mapping. Integrate catalog generation into the weekly publishing pipeline.
4. **Phase 3 — Build the structured analytical planner**

   Define a typed query language and a single execution contract. Separate the survey's measurement window from the analyst's analysis period.
5. **Phase 4 — Complete the calculation operators**

   Implement missing comparisons, multi-metric queries, rankings, biggest movers, aggregations and valid cross-tabulations. Use independently verified calculation tests.
6. **Phase 5 — Rebuild retrieval**

   Add FTS5, entity matching, metadata filters and hybrid ranking around the existing embedding model. Measure retrieval recall before deciding whether to fine-tune.
7. **Phase 6 — Build conversational state**

   Store verified analytical context and support follow-ups through structured plan modifications.
8. **Phase 7 — Train only the components that remain weak**

   Use the diagnostic results to decide whether BGE, MiniLM, the intent classifier or the planner needs additional training.
9. **Phase 8 — Optimize deployment**

   Quantize models, restrict CPU threads, profile memory, test concurrent usage and introduce caching.
10. **Phase 9 — Controlled rollout**

    Evaluate the complete system on new, unseen analyst questions. Release behind a feature switch, monitor errors by category and improve the components responsible for actual misses.

## **29. Proposed file architecture**

Since you already have a substantial codebase, I would develop V2 as a parallel module rather than immediately replacing the existing Ask implementation.

```
api/
├── ask_v2/
│   ├── __init__.py
│   ├── service.py
│   ├── schemas.py
│   ├── catalog.py
│   ├── retrieval.py
│   ├── entities.py
│   ├── intent.py
│   ├── periods.py
│   ├── planner.py
│   ├── compiler.py
│   ├── validator.py
│   ├── executor.py
│   ├── evidence.py
│   ├── renderer.py
│   ├── memory.py
│   ├── cache.py
│   ├── confidence.py
│   ├── fallback.py
│   └── operators/
│       ├── lookup.py
│       ├── compare.py
│       ├── trend.py
│       ├── ranking.py
│       ├── aggregate.py
│       ├── crosstab.py
│       ├── movers.py
│       └── significance.py
│
etl/
├── ask_catalog.py
├── ask_embeddings.py
└── ask_precompute.py

training/
├── build_training_data.py
├── train_retriever.ipynb
├── train_reranker.ipynb
├── train_intent.ipynb
├── train_followups.ipynb
└── export_onnx.ipynb

evaluation/
├── gold_plans.jsonl
├── gold_answers.jsonl
├── manager_questions.jsonl
├── conversation_tests.jsonl
├── retrieval_benchmark.py
├── plan_benchmark.py
└── end_to_end_benchmark.py
```

This is a proposed organization. Some modules can be consolidated after inspecting your existing code; you should not duplicate validated functionality merely to conform to this directory layout.

## **30. What the new request handler should do**

The following pseudocode captures the fundamental change:

```
async def ask_v2(question, user, conversation_id):    context = load_verified_context(        conversation_id=conversation_id,        user=user,    )    catalog = get_authorized_catalog(user)    candidates = retrieve_candidates(        question=question,        catalog=catalog,        context=context,    )    plan = build_structured_plan(        question=question,        candidates=candidates,        context=context,    )    validation = validate_plan(        plan=plan,        question=question,        catalog=catalog,        user=user,    )    if not validation.is_valid:        return resolve_or_clarify(            question=question,            validation=validation,        )    result = execute_validated_plan(plan)    verification = verify_result(        question=question,        plan=plan,        result=result,    )    if not verification.is_valid:        return safe_failure_response()    save_verified_context(        conversation_id,        user,        plan,        result,    )    return render_verified_answer(result)
```

Notice what is missing:

No uncontrolled sequence of tool calls. No repeated English-to-English rewriting. No model-generated survey percentages. No automatic fallback to an old implementation that might return the wrong answer.

# **Part 10: Immediate problems in Claude's handoff**

There are several specific issues that I would resolve even before beginning V2 development.

| File or component          | Immediate action                                                                                   |
| -------------------------- | -------------------------------------------------------------------------------------------------- |
| `api/mcp.py:213`           | Correct prior-week and prior-year field references and verify dates against actual published books |
| `api/ask_agent.py`         | Disable `show_answer` / `draw` regression                                                          |
| `api/ask_reader.py`        | Document existing temporal and subject-selection failures                                          |
| `api/ask_plan.py`          | Audit whether its current plan schema can support V2                                               |
| `api/ask_engine.py`        | Run correct-plan tests independently of the reader                                                 |
| `scripts/ask_score.py`     | Replace incomplete scoring checks                                                                  |
| `config/ask_semantic.json` | Use as seed material for the semantic catalog                                                      |
| `tests/`                   | Replace circular tests that reproduce implementation assumptions                                   |
| `config/access.yml`        | Review default user authorization before production rollout                                        |
| `api/ask_model.py`         | Remove hard-coded credentials and use approved secret management                                   |

One particularly serious finding is that the handoff describes a default access configuration that can grant enterprise-level analyst access to unknown signed-in users. It also describes exposed credentials and proprietary survey figures committed to a public repository.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md

ASK-CIP-FULL-HANDOFF-2026-11-30.md

ASK-CIP-FULL-HANDOFF-2026-11-30.md



Those issues should be addressed immediately. Revoking exposed keys is necessary even if the offending files are subsequently deleted, because credentials may remain accessible in Git history.

# **My final recommendation**

If I were responsible for Ask CIP, this is the technology stack I would select.

| Layer                     | Final recommendation                        |
| ------------------------- | ------------------------------------------- |
| Frontend                  | Existing Next.js + React                    |
| Backend                   | Existing FastAPI                            |
| Survey database           | Existing MySQL                              |
| Data serving              | Existing compressed published data          |
| Analytical processing     | NumPy, existing cube and respondent bitmaps |
| Semantic catalog          | SQLite                                      |
| Keyword search            | SQLite FTS5                                 |
| Vector search             | NumPy exact similarity                      |
| Embedding model           | BGE-small, benchmark INT8                   |
| Reranking model           | Fine-tuned MiniLM INT8                      |
| Intent understanding      | Lightweight trained classifier              |
| Query planning            | Typed JSON and deterministic compiler       |
| Conversation memory       | Server-side structured state                |
| Answer generation         | Verified templates                          |
| Charts                    | Existing ECharts                            |
| Training                  | Google Colab                                |
| Optional complex planning | Approved low-cost LLM                       |
| Production model runtime  | ONNX Runtime CPU                            |
| Additional infrastructure | None initially                              |

**You can build a highly capable domain-specific survey assistant on your current hardware, provided you make the AI responsible for language understanding rather than for the whole analytical process.**

It may even outperform a general-purpose ChatGPT or Claude session on specific CIP questions because your system will have explicit definitions, validated calculations, consistent survey methodology and direct access to proprietary data.

## **What I would inspect next to establish the complete root cause**

I have reviewed all 800 lines of Claude's handoff. However, I have not inspected or executed the actual source repository, Colab notebooks, survey metadata or evaluation artifacts. Therefore, this is an architecture-level diagnosis grounded in the reported failures, not yet a verified line-by-line code audit.

The most valuable materials for the next investigation are:

| Priority | Material                                             | Why I need it                                     |
| -------- | ---------------------------------------------------- | ------------------------------------------------- |
| 1        | `api/assistant.py`, `ask_reader.py`, `ask_plan.py`   | Understand current interpretation and planning    |
| 2        | `api/ask_index.py`, `ask_model.py`                   | Audit retrieval and model behavior                |
| 3        | `api/ask_engine.py`, `ask_figures.py`                | Verify analytical capabilities                    |
| 4        | `api/ask_agent.py`, `mcp.py`                         | Understand agent failures                         |
| 5        | `scripts/ask_score.py` and all evaluation YAML files | Audit the accuracy measurements                   |
| 6        | Colab training notebooks and training datasets       | Determine why training failed                     |
| 7        | Manager's 13 original questions                      | Establish real business expectations              |
| 8        | Run 5, 6 and 7 JSONL results                         | Classify every individual failure                 |
| 9        | Sanitized sample published survey files              | Verify schemas, dates and calculation methodology |
| 10       | `etl/harmonise.py` and `etl/publish.py`              | Design the dynamic semantic catalog               |

A sanitized ZIP of the relevant repository files would be the best next input. Exclude `.env`, hard-coded keys, credentials and confidential respondent-level data unless appropriately authorized and protected.

I would prioritize investigating the gold-plan execution path on the manager's 13 questions. That single exercise will tell us how much of the problem is the AI's understanding and how much is the actual analytical engine.

You have not wasted all your previous work. Your ETL, historical data, publishing infrastructure, respondent bitmaps and existing portal are the difficult foundations that many companies do not have.

**The fundamental mistake was trying to make a better model compensate for an incomplete analytical architecture. Fix the architecture first. Train the model second. Optimize inference third.**

then we asked 
Okay But I want again to check everything and I want to again check claude approach and I want you to understand My requiremmet what i Wanted to do I am sharing some Sample Question sna danswes so that You understand what My clients wanted and Based on that I want you to research aagain man and I want you to Give me a Properly AI coding Claude prompt so that we will be stat working on it Please and will fix everything from root so that we dont have tom do anywork again man Like a Agentic AI

he replied 
# **Ask CIP — Second investigation and final development strategy**

After reviewing **Ask CIP Sample Questions.docx**, alongside Claude's earlier 800-line handoff, I have a much clearer understanding of what your clients actually expect.

There is an important distinction that was not sufficiently addressed in the previous development work:

**Your clients are not asking Ask CIP to find survey questions. They are asking it to behave like an experienced consumer research analyst who has access to every survey CIP has ever conducted.**

That analyst needs to independently identify the relevant surveys, combine findings, calculate changes, understand business terminology, choose appropriate charts and explain what the evidence supports.

I would describe your product as an **Agentic Survey Intelligence Platform**, rather than a conventional chatbot or RAG application.

## **1. What your clients actually want**

The newly shared document establishes a specific five-part response contract:

1. **Direct answer:** One or two short, formal and analytical sentences.
2. **Key figures:** Up to three supporting KPI cards.
3. **Chart:** A visualization appropriate to the analysis.
4. **Evidence:** Original survey question, dates and respondent base.
5. **Dig deeper:** Three to five relevant follow-up actions.

The answer must begin with the insight, use exact figures and express differences between percentages in percentage points.&#x20;

Ask CIP Sample Questions.docx



For example, your client expects an experience like this:

**Ask CIP**

Illustrative client experience

How is consumer sentiment in November?

Consumer sentiment regarding personal finances remained negative in November, with **25.9%** expecting better conditions and **34.1%** expecting worse conditions, resulting in a net sentiment of **−8.2 percentage points**.

Expect better

# **25.9%**

Expect worse

# **34.1%**

Net sentiment

# **−8.2 pp**

Illustrative chart showing the two supplied figures. The production chart must include every applicable answer option.

**Survey evidence**

Personal financial outlook · November · CSI-US trackerThe actual dates, respondent bases and economic sentiment results must be retrieved from CIP.

**Dig deeper**

How does sentiment differ by generation?

Compare with October

Show results by household income

How has sentiment changed this year?

The figures above come from the client's example, not a fresh calculation against your database. The client also requests economic sentiment in the same manner.&#x20;

Ask CIP Sample Questions.docx



This looks simple on the screen, but internally it requires a complete analytical system.

## **2. What the new client document reveals about Claude's approach**

There are 13 sample questions in the document, numbered 1–12 and 14. They cover substantially different analytical tasks.

| #  | Client question                          | What Ask CIP must actually do                                                                    |
| -- | ---------------------------------------- | ------------------------------------------------------------------------------------------------ |
| 1  | Consumer sentiment in November           | Analyze both personal financial and economic sentiment across the requested month                |
| 2  | Most popular food retailers              | Rank retailer penetration, preserving the survey's two-week measurement window                   |
| 3  | Is Walmart gaining or losing shoppers?   | Calculate a historical comparison and identify the direction of change                           |
| 4  | Online versus in-store shopping          | Retrieve two compatible weekly survey questions, aggregate each for the month and compare        |
| 5  | Generation most likely to shop at Costco | Calculate penetration within each generation and rank the groups                                 |
| 6  | Spending categories under pressure       | Calculate net spending-change balance across categories and rank them                            |
| 7  | GenAI use when shopping                  | Retrieve the shopping-specific usage metric, trend and tool information                          |
| 8  | Cutting back because of tariffs          | Connect shopping-behavior change with specific actions and preserve conditional respondent bases |
| 9  | GLP-1 usage this year                    | Construct the monthly trend and identify the latest monthly change                               |
| 10 | Lower-income household finances          | Apply the under-$50K population filter to financial sentiment                                    |
| 11 | Biggest consumer behavior changes        | Search across eligible metrics and systematically identify the largest comparable changes        |
| 12 | Will consumers spend more next year?     | Distinguish survey expectations from forecasts and offer relevant survey occasions               |
| 14 | Best-selling lipstick brand              | Identify that the requested metric is unavailable and offer related survey questions             |

Source: client requirements.&#x20;

Ask CIP Sample Questions.docx

Ask CIP Sample Questions.docx

Ask CIP Sample Questions.docx



### **A particularly important finding**

Claude's handoff describes a spending-expectation answer of 38.0% spending more, up 8.4 points, as correct for question 12.

But your actual client document explicitly states that this is a **forecast request outside the survey's scope**. The expected response is to explain the limitation and offer relevant survey occasions for the analyst to select.

These are not the same acceptance criteria.&#x20;

ASK-CIP-FULL-HANDOFF-2026-11-30.md

Ask CIP Sample Questions.docx



This is another reason I would not trust the existing accuracy score until the test suite has been reconciled against your client's original requirements.

## **3. What my additional research confirms**

I investigated agentic architectures, semantic layers, natural-language database querying, structured model outputs and lightweight CPU inference.

| Technology or approach   | Finding                                                                                                   | Decision for CIP                                   |
| ------------------------ | --------------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| Autonomous AI agents     | Flexible, but repeated tool calls increase latency, cost and unpredictability                             | Use bounded autonomy                               |
| Traditional document RAG | Good for retrieving relevant text, but insufficient for complex numerical survey analysis                 | Use retrieval for discovery, not calculation       |
| Text-to-SQL              | Powerful, but ambiguous requests and incorrect analytical definitions can produce valid yet wrong queries | Use a restricted analytical query language         |
| Semantic layers          | Define reusable metrics, dimensions and analytical relationships                                          | Essential                                          |
| Structured LLM outputs   | Guarantee output structure in supported configurations, not the correctness of its contents               | Validate meaning and execution                     |
| Small local LLMs         | Can generate structured plans, but performance on your specific CPU and workload is unproven              | Benchmark before adoption                          |
| Quantized encoder models | Suitable candidates for efficient retrieval and classification                                            | Retain and optimize existing models                |
| Fine-tuning              | Useful for improving specific language-understanding failures                                             | Train only after identifying the failing component |

This is consistent with several established approaches:

- Anthropic recommends beginning with simple, composable workflows and introducing greater agent autonomy when it demonstrably improves results.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://www.anthropic.com\&sz=32)

  anthropic.com

- The BIRD database-querying research demonstrates that database contents, semantic understanding and execution efficiency all matter—not just generating syntactically valid queries.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://arxiv.org\&sz=32)

  arXiv

- AmbiQT research demonstrates the challenges that even capable LLMs face when interpreting ambiguous natural-language database requests.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://aclanthology.org\&sz=32)

  ACL Anthology

- dbt's MetricFlow provides a useful architectural reference for reusable semantic metrics, although I would not introduce its full infrastructure into CIP without a demonstrated need.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://docs.getdbt.com\&sz=32)

  dbt Developer Hub

- OpenAI's structured-output documentation explicitly acknowledges that schema-constrained outputs can still contain mistakes.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://developers.openai.com\&sz=32)

  OpenAI API



These findings reinforce my conclusion that **replacing GPT-5-mini with another model will not, on its own, solve your problem.**

## **4. The agentic architecture I would now implement**

I would make one adjustment to my earlier architecture recommendation: instead of relying entirely on a fixed query planner, build a planner with **bounded agentic capabilities**.

An analyst must be able to ask something that the developer has never explicitly anticipated. The system should dynamically determine the necessary analytical steps, while remaining restricted to authorized CIP data and validated analytical operations.

**Analyst asks any natural-language question**

Including new topics and conversational follow-ups

**1. Understand and retrieve**

Semantic catalog, entities, periods, previous context

**Simple query**

Fast local planner

**Complex query**

Bounded agentic planner

**2. Build an analytical execution plan**

One or multiple concepts, filters, aggregations and calculations

**3. Validate and execute**

Existing survey cube, question histories and respondent bitmaps

4\. Verify the evidence

Verified

Render answer

Incomplete

Retrieve, repair or clarify

**5. Deliver the client's five-part response**

Insight · KPI cards · chart · survey evidence · follow-ups

The agent is allowed to decompose the request, search CIP, examine available metrics, choose appropriate operations and repair an incomplete plan.

It is not allowed to invent data, execute arbitrary database commands, browse the internet or bypass statistical methodology.

For example, "What changed most in consumer behavior this month?" should trigger a systematic analysis across the eligible survey concepts. It should not depend on whether a survey question happens to contain the words "consumer behavior."

That is the kind of intelligence your previous system was missing.

## **5. Which model should be used?**

I would require Claude to benchmark the following architectures rather than choosing a model in advance.

| Architecture                                                     | API cost    | Priority                     |
| ---------------------------------------------------------------- | ----------- | ---------------------------- |
| Hybrid retrieval + compositional rules + lightweight classifiers | $0          | First                        |
| Hybrid retrieval + fine-tuned MiniLM planner components          | $0          | Second                       |
| Quantized Qwen3-0.6B as a constrained planner                    | $0          | Optional experiment          |
| Single structured GPT-5-mini planning call                       | Usage-based | Optional reference benchmark |
| Multiple autonomous LLM agents                                   | Usage-based | Avoid for initial production |

Qwen3-0.6B is a legitimate small-model candidate with a non-thinking mode, and llama.cpp supports grammar-constrained generation. ONNX Runtime also provides model quantization and configurable CPU threading.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://huggingface.co\&sz=32)

Hugging Face+3



However, I would **not promise that Qwen—or any other small LLM—will deliver acceptable accuracy and latency on your single-core server** without testing it.

The winning architecture must be selected using CIP's own real questions, not general-purpose model leaderboards.

# **6. Master prompt for Claude Code**

I have prepared a comprehensive **8,500+ word implementation prompt**, specifically designed around your existing CIP infrastructure, Claude's previous failures, your client's requirements and your hardware limitations.

**Ask CIP V2 — Claude Code Master Prompt**

17 sections · Markdown · Ready for Claude Code

Download master prompt

Download ASK-CIP-CLAUDE-CODE-MASTER-PROMPT.md

### **What I have instructed Claude to do**

| Phase | Responsibility                                              |
| ----- | ----------------------------------------------------------- |
| A     | Investigate and reproduce previous failures                 |
| B     | Build a universal survey semantic catalog                   |
| C     | Implement hybrid retrieval and query understanding          |
| D     | Build a composable analytical execution engine              |
| E     | Implement a bounded agentic planner                         |
| F     | Implement conversational memory and client-facing responses |
| G     | Train lightweight models only where necessary               |
| H     | Build independent and comprehensive accuracy tests          |
| I     | Optimize CPU, RAM, latency and operating costs              |
| J     | Integrate, verify and prepare controlled deployment         |

The prompt also contains all 13 client questions, expected analytical behavior, known mistakes, statistical requirements, security requirements, technical research references and measurable release criteria.

Most importantly, I have explicitly instructed Claude **not to stop after producing another architecture document.** It must investigate, implement, test, verify and deliver working code.

## **7. How to use this prompt**

Place these three files in a private directory accessible to Claude Code:

```
ASK-CIP-CLAUDE-CODE-MASTER-PROMPT.md
ASK-CIP-FULL-HANDOFF-2026-11-30.md
Ask CIP Sample Questions.docx
```

Open Claude Code in your CIP development repository and provide this instruction:

Read ASK-CIP-CLAUDE-CODE-MASTER-PROMPT.md completely and treat it as the master engineering specification for rebuilding Ask CIP.

Also read ASK-CIP-FULL-HANDOFF-2026-11-30.md and Ask CIP Sample Questions.docx, including every table and expected answer.

Follow the master specification from beginning to end. First establish the actual root causes by inspecting our existing code, training artifacts, survey data and evaluation results. Do not assume that the previous implementation or its accuracy scores are correct.

Then proceed with implementation, testing and optimization. Do not stop after giving me recommendations or an implementation plan.

Work autonomously on safe, reversible local engineering tasks. Maintain progress checkpoints so that work can resume across sessions without repeating the investigation.

Do not make paid API calls, train unnecessary models, hard-code sample answers, weaken tests, commit, push or deploy without my approval.

Our goal is a generalizable, production-quality Agentic Survey Intelligence System that answers questions exclusively from our CIP survey data, with maximum accuracy, minimum latency and minimal resource consumption on our existing 1 CPU, 4 GB RAM infrastructure.

Start with Phase A now.

## **8. Definition of success**

I have included the following proposed release targets in the master prompt.

| Metric                                   | Target       |
| ---------------------------------------- | ------------ |
| Client acceptance scenarios              | 13/13        |
| Independently verified calculation tests | 100%         |
| Held-out answerable question accuracy    | ≥95%         |
| Conversational follow-up accuracy        | ≥95%         |
| Required-concept retrieval recall        | ≥99%         |
| Fabricated figures in release tests      | Zero         |
| Unauthorized data exposure               | Zero         |
| Common-query p95 latency                 | ≤500 ms      |
| Typical historical-query p95 latency     | ≤1 second    |
| Peak memory target, including ETL        | ≤3.2 GiB     |
| Default external API expenditure         | $0           |
| Manual retraining for every new survey   | Not required |

These are engineering acceptance targets, not results that have already been achieved.

## **9. What I absolutely do not want Claude to repeat**

- Hard-coding solutions for the 13 sample questions.
- Generating thousands of training examples without identifying what the model needs to learn.
- Switching between LLM providers whenever accuracy drops.
- Creating multiple autonomous agents that consume unnecessary tokens.
- Reporting inflated accuracy using incomplete scoring rules.
- Returning a wrong answer simply because the correct answer took too long.
- Rebuilding working CIP components unnecessarily.
- Adding another layer of complexity to compensate for an unresolved root cause.

## **10. My recommendation**

Do not start another Colab training session yet. Do not purchase additional RAM or GPU infrastructure yet. Do not spend more money on API experiments yet.

First, make Claude demonstrate that your analytical engine can correctly answer every applicable client question **when supplied with the correct structured analytical plan, without any AI involvement**.

If that fails, the analytical engine or data definitions need fixing. If that succeeds, we can focus specifically on the language-understanding and planning components.

One limitation of my investigation is that I have reviewed both supplied documents and the external technical research, but I have not executed your actual CIP repository or inspected your Colab training notebooks. The master prompt makes that verification mandatory before architectural changes.

I cannot guarantee that you will never need future maintenance, particularly as new survey methodologies and question types are introduced. But the objective of this design is to eliminate repeated architectural rebuilds and question-specific fixes.

**Build Ask CIP as an intelligent, self-extending analytical system—not a chatbot that has memorized your surveys.** That is the direction I would take to achieve the experience your clients are asking for.

i asked 
Okay I have given This but stil I wanted to clairify have you reallY done The full analysis right and How much Phases it will take to fully complete all and make our product best of bst and Beat Ask Chatgpt as well Please in just understanding and Giving properly from our surveys only I dont want to compete in Web seeatch That is not our goal at all

he replied 

Yes, I understand your objective very clearly now. You are **not trying to compete with ChatGPT as a general-purpose AI platform.** You want Ask CIP to outperform ChatGPT specifically in understanding, analyzing and answering questions about your proprietary consumer survey data.

That is a much more achievable objective, even with your limited infrastructure.

# **1. Have I really done the complete analysis?**

I have reviewed:

- Claude's complete 800-line technical handoff.
- All seven experimental runs and their reported results.
- The previous Colab training approach.
- The existing survey ingestion, harmonization, indexing and calculation architecture.
- Your client's 13 sample questions and expected answers.
- The failures involving historical comparisons, demographic analysis, survey selection and conversational context.
- Agentic AI architectures, lightweight language models, semantic retrieval, structured planning and CPU optimization.
- The master implementation prompt that you have now given Claude.

However, I want to distinguish between two levels of investigation.

| Investigation                                     | Status         |
| ------------------------------------------------- | -------------- |
| Understanding your business requirements          | Complete       |
| Reviewing client expectations                     | Complete       |
| Reviewing Claude's documented approach            | Complete       |
| Architecture-level root cause analysis            | Complete       |
| Researching alternative architectures             | Complete       |
| Preparing the engineering specification           | Complete       |
| Auditing your actual source code                  | Still required |
| Independently verifying previous training results | Still required |
| Testing against your complete survey database     | Still required |
| Benchmarking on your Azure server                 | Still required |

The remaining investigations are explicitly included in Claude's master prompt. I have also rechecked that prompt now.

I would not claim that every root cause has been independently confirmed until Claude executes those investigations against your actual code and data.

# **2. How many phases will it take?**

The master prompt contains **10 engineering phases, A through J**, with eight implementation checkpoints. Each phase addresses a different part of the intelligence system.

Development roadmap

# **10 phases**

Production constraints

# **1 CPU · 4 GB**

**A**

**Root cause investigation**

Reproduce failures and identify exactly which components are responsible.

**B**

**Universal survey intelligence catalog**

Understand every survey, question, concept, response, demographic and relationship.

**C**

**Advanced query understanding**

Understand natural language, synonyms, business terminology and analytical intent.

**D**

**Analytical calculation engine**

Perform comparisons, trends, rankings, aggregations and complex calculations.

**E**

**Agentic AI reasoning**

Independently decompose questions, discover data, construct plans and verify results.

**F**

**Conversation and answer generation**

Understand follow-ups and deliver the client's five-part response format.

**G**

**Targeted Colab training**

Improve only the models that fail measured language-understanding tests.

**H**

**Accuracy and intelligence evaluation**

Test unseen questions, complex conversations, calculations and unsupported requests.

**I**

**Performance optimization**

Minimize latency, RAM consumption, CPU utilization and API expenditure.

**J**

**Production readiness**

Security, integration, automatic survey updates, monitoring and controlled rollout.

These are not necessarily ten separate development sessions. Some phases can overlap, and Phase G may require very little training if the earlier components perform well.

## **3. How Ask CIP can beat ChatGPT in your domain**

ChatGPT is a general-purpose reasoning system. Ask CIP has the opportunity to become a specialized research intelligence system with considerably deeper knowledge of your own data and methodology.

| Capability                            | General ChatGPT                       | Target Ask CIP                                  |
| ------------------------------------- | ------------------------------------- | ----------------------------------------------- |
| General knowledge                     | Extensive                             | Not required                                    |
| Web search                            | Available                             | Disabled                                        |
| Understanding natural language        | Excellent                             | Must be highly capable within the survey domain |
| Knowledge of CIP survey relationships | Depends on supplied context and tools | Explicit semantic catalog                       |
| Historical survey discovery           | Depends on retrieval access           | Complete authorized catalog                     |
| Statistical calculations              | Depends on tools and instructions     | Dedicated verified engine                       |
| Survey methodology                    | Must be supplied                      | Built into the analytical engine                |
| Respondent-level analysis             | Depends on data access                | Native capability                               |
| Latest survey availability            | Depends on integration                | Automatically updated                           |
| Figure traceability                   | Depends on implementation             | Mandatory                                       |
| Customized analyst responses          | Requires instructions                 | Built into the product                          |
| Inference cost                        | Usage-dependent                       | Target $0 for local requests                    |

Ask CIP's competitive advantage should come from **domain intelligence, reliable calculations and complete access to relevant survey evidence**, not from having a larger language model.

# **4. What I ultimately want Ask CIP to be capable of**

Beyond the 13 questions provided by your clients, it should handle much more sophisticated analytical requests.

**Business understanding**

“Are financially stressed consumers shifting toward discount retailers?”

Discover relevant concepts and examine valid relationships, where supported by survey data.

**Independent analytical reasoning**

“What are the five most important changes in consumer shopping behavior over the past six months?”

Discover, calculate, rank and summarize comparable changes.

**Complex demographic analysis**

“How do Millennials earning under $50K differ from Gen Z in their shopping preferences?”

Apply valid combined filters and compare eligible populations.

**Conversational intelligence**

“What about last year?” → “Only women.” → “Compare that with men.” → “Show me the biggest differences.”

Preserve analytical context across multiple turns.

**Automatic discovery of new surveys**

“What did consumers say about the latest shopping trend?”

Discover newly published survey questions without requiring model retraining.

**Evidence awareness**

“Can we conclude that tariffs caused consumers to switch retailers?”

Distinguish what the surveys establish from what cannot legitimately be concluded.

This is what makes the system genuinely agentic rather than a collection of hard-coded question-and-answer rules.

# **5. When should we consider the product complete?**

I would not consider it complete simply because Claude finishes all ten phases. It must satisfy measurable release criteria.

| Metric                                   | Target            |
| ---------------------------------------- | ----------------- |
| Client sample scenarios                  | 13/13 correct     |
| Unseen answerable questions              | ≥95% correct      |
| Advanced target after initial release    | 98–99% correct    |
| Conversational follow-ups                | ≥95% correct      |
| Required survey concept retrieval        | ≥99% recall       |
| Verified mathematical calculations       | 100% pass         |
| Fabricated figures in release tests      | Zero              |
| Critical silent errors in release tests  | Zero              |
| Common query latency (p95)               | ≤500 ms           |
| Typical historical query latency (p95)   | ≤1 second         |
| Complex analytical query latency (p95)   | Target ≤2 seconds |
| Peak RAM including ETL                   | Target ≤3.2 GiB   |
| Default inference API cost               | $0                |
| Retraining required for new survey waves | No                |
| External web dependency                  | None              |

These are targets that must be verified experimentally, not guaranteed outcomes.

## **6. We should directly benchmark against ChatGPT and Claude**

This is one additional requirement I recommend giving Claude now.

Use your existing MCP integration to compare three systems, subject to your data-sharing approvals:

- Ask CIP V2.
- ChatGPT connected to the authorized CIP survey tools, with web search disabled.
- Claude connected to the same CIP survey tools, with web search disabled.

All three should receive identical unseen questions, access to equivalent survey evidence, and the same evaluation criteria.

Use independently verified answers as the benchmark rather than treating ChatGPT or Claude's answers as automatically correct.

Measure accuracy, completeness, latency, follow-up understanding, statistical correctness, cost and unsupported claims.

**That is how we will establish whether Ask CIP actually beats ChatGPT within your domain, rather than merely claiming that it does.**

You can give Claude this additional instruction without restarting its current work:

Additional mandatory objective for Ask CIP V2:

Our goal is to outperform general-purpose ChatGPT and Claude specifically in understanding and answering natural-language analytical questions using our proprietary CIP survey data.

We are not competing in general knowledge, web search, creative writing or unrelated reasoning capabilities.

Add a domain-specific comparative benchmark to Phase H. Compare Ask CIP V2 against ChatGPT and Claude using equivalent authorized CIP survey tools, identical unseen analyst questions, independently verified expected answers and disabled web search.

Evaluate simple questions, complex multi-survey reasoning, demographic intersections, historical comparisons, open-ended insights, conversational follow-ups, newly published surveys and unanswerable questions.

Measure accuracy, completeness, provenance, statistical correctness, latency, memory consumption and inference cost.

Do not optimize exclusively for the client's 13 sample questions. They are minimum acceptance scenarios, not the entire scope.

The system must generalize to new questions and newly published surveys without requiring repeated architectural changes, manual question-specific fixes or retraining every week.

Maintain the existing hardware constraints and local-first, zero-paid-inference objective. Do not send proprietary data to external providers or incur additional costs without approval.

Continue the existing master implementation specification. Do not restart completed work. Add this benchmark and its results to the final release assessment.

# **7. Will we need to keep doing this work again?**

The architecture should be designed so that most future changes are automatic.

| Future event                | Expected system behavior                           |
| --------------------------- | -------------------------------------------------- |
| New weekly survey           | Automatically indexed                              |
| New retailer added          | Discovered from survey metadata                    |
| New survey answer option    | Automatically available                            |
| New demographic cut         | Registered and exposed where supported             |
| New analyst phrasing        | Handled by semantic understanding                  |
| New survey concept          | Discovered, with review if mapping is uncertain    |
| New historical data         | Automatically included in eligible analysis        |
| New survey methodology      | May require a validated analytical definition      |
| Incorrect answer discovered | Logged, investigated and added to regression tests |

Some future maintenance will always be necessary, particularly when survey methodologies change. But you should not have to rebuild Ask CIP every time an analyst asks a new kind of question.

## **My recommendation**

Do not change the master architecture again until Phase A produces executable evidence of the actual failures.

You already have the survey database, historical information, statistical calculations, publishing infrastructure and frontend. Those are substantial advantages.

What we need to build now is the intelligence layer connecting them.

**I believe Ask CIP can outperform general-purpose assistants on your specific survey-analysis tasks without requiring expensive infrastructure.** The ten-phase specification is designed to establish whether that is achievable on your current hardware and to identify exactly what remains if any target falls short.

Our guiding principle should be: **Think like ChatGPT, analyze like an experienced consumer researcher, calculate like a statistical engine, and answer exclusively from CIP.**