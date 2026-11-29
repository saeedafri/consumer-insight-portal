// How one survey's numbers are made: where its answers come from, who counts, how each % and each change is worked
// out, what it is compared with and when a change is called significant. Opened from a Survey library row ("How it's
// calculated", screens/Library.tsx) and for any chosen survey on How every figure is calculated (screens/Calculations.tsx).
// Everything comes from the survey list already loaded (useWaves): nothing is fetched or computed on the server.
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Wave } from "../api";
import { compared, population, provenance, SIG_RULE } from "./bits";
import { fmtDate, SMALL_BASE, TEST_BASE } from "../stats";

const people = (w: Wave) => `${fmtDate(w.wave_date)}, ${w.qualified_n.toLocaleString("en-US")} people`;

/** Weighting as a reader needs it: whether the figures are raw shares, and what the Weighted switch changes. */
function weighting(w: Wave) {
  if (w.weighting && !/^(none|unweighted)$/i.test(w.weighting)) return `Weighted: ${w.weighting}.`;
  if (w.country === "CN") return "Unweighted: every person counts once. China's weekly survey is never weighted, because the Census weights are US adult shares.";
  if (w.weighting_available) return `Unweighted by default: every person counts once. The Weighted switch at the top of the page shows the figures weighted to US Census shares of ${w.weighting_available}; changes are always tested on the unweighted figures.`;
  return "Unweighted: every person counts once.";
}

export default function SurveyFacts({ w, waves }: { w: Wave; waves: Wave[] }) {
  const prior = waves.find(x => x.survey_id === w.prior_survey_id);
  const ly = waves.find(x => x.survey_id === w.ly_survey_id);
  const vs = compared(w, waves);
  const tracker = w.study_type === "tracker";
  // the US weekly survey asked age in bands until 27 Oct 2025 (etl/survey_map.py classify_age): 18-29 spans two generations
  const banded = w.survey_family === "CSI-US" && tracker && w.wave_date < "2025-10-27";
  const facts: [string, ReactNode][] = [
    ["Where the answers come from", provenance(w) || "The survey platform's own export (no fielding window recorded for this survey)"],
    ["Who it stands for", population(w)],
    ["Who counts", `${w.qualified_n.toLocaleString("en-US")} qualified respondents: people who finished the whole interview and fit the sample. People screened out, over quota or who left part-way are in no figure.`],
    ["Each percentage", "People who chose the answer ÷ people asked the question × 100, rounded once to one decimal. A question asked of only some people uses those people as its base, and its page says who they were."],
    ["Weighting", weighting(w)],
    ["Compared with", tracker
      ? <>{vs.prior === "last week" ? "Last week" : "The survey before (no survey in the week between)"}: {prior ? <Link to={`/w/${prior.survey_id}`}>{people(prior)}</Link> : "none within 14 days"}. The same week last year: {ly ? <Link to={`/w/${ly.survey_id}`}>{people(ly)}</Link> : w.ly_status === "not_loaded" ? "fielded but not loaded" : "none"}.</>
      : <>The previous wave: {prior ? <Link to={`/w/${prior.survey_id}`}>{people(prior)}</Link> : "none, so no changes are shown"}.</>],
    ["Each change", "This survey's share minus the earlier one's, in percentage points (pts), worked out from the people on each side and rounded once: 20.0% to 22.0% is ▲ 2.0 pts, not a 10% rise."],
    ["When a change is significant", `${SIG_RULE}. Not tested when either side has fewer than ${TEST_BASE} people, or when the question was asked of other people or in other words.`],
    ["Small groups", `A figure from fewer than ${SMALL_BASE} people is shown faded and flagged as a small base: read it with caution. Only a group with nobody in it has no figure.`],
  ];
  if (banded) facts.push(["Generations", "This week asked age in bands: 18-29 spans Gen Z and Millennials, so those people are in no generation and the generation columns add up to less than the Total."]);
  if (w.in_field) facts.push(["Still in field", "Partial results: the figures can change until fieldwork closes."]);
  return <div className="survey-facts">
    <dl className="details terms-list">{facts.map(([term, meaning]) => <div key={term}><dt>{term}</dt><dd>{meaning}</dd></div>)}</dl>
    <p className="small"><Link to={`/w/${w.survey_id}`}>Open this survey</Link> · <Link to="/methodology">Methodology</Link> · <Link to="/methodology/calculations">How every figure is calculated</Link></p>
  </div>;
}
