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

[BUILT]

---

## 4. Results

[RESULTS]

---

## 5. Reviews

[REVIEWS]

---

## 6. Spend

[SPEND]

---

## 7. Checks

[CHECKS]
