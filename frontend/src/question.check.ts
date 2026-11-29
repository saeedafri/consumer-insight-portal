// node src/question.check.ts — Compare waves' rewording test (question.ts sameTopic), on wordings that share a code.
import assert from "node:assert/strict";
import { sameTopic } from "./question.ts";

// rewordings: listed as "not compared" (TF5, TF6 and D2 of the US weekly tracker)
assert.ok(sameTopic("Have you changed your shopping behavior to avoid the effects of tariffs?",
                    "Have you changed, or do you anticipate changing, your shopping behavior to avoid the effects of tariffs?"));
assert.ok(sameTopic("How have you changed your shopping behavior to avoid the impact of tariffs?",
                    "How have, or will, you change your shopping behavior to avoid the impact of tariffs?"));
assert.ok(sameTopic("What is your age?", "What is your age group?"));
assert.ok(sameTopic("How worried are you about the tariff?", "How worried are you about tariffs?"));   // a plural is the same word
// a code reused for a new topic: left off, even when the frame words match ("Which, if any, of these … past two weeks")
assert.ok(!sameTopic("And which, if any, of these categories have you purchased ONLINE in the past two weeks?",
                     "Which, if any, of these have you done in the past two weeks? Select all that apply."));
assert.ok(!sameTopic("Have you purchased from a drug store or pharmacy in the past three months?",
                     "Have you purchased from a dollar store retailer in the past three months?"));
assert.ok(!sameTopic("Which of the following best describes your political philosophy?", "In which state is your primary residence?"));
console.log("question checks passed");
