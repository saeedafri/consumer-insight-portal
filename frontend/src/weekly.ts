// What In store vs online (screens/Channels.tsx) and the weekly topic screens (screens/Weekly.tsx: Activities &
// retailers, Spending pressure, Consumer sentiment) share: the group in the address and its name, the trend's weeks, a
// figure's rounding, a small base's warning, a value axis's minus sign (the Weekly report's axes too). All of them read
// the figures the ETL computes (etl/weekly_topics.py → api/v1/weekly/<topic>.json.gz): nothing is joined here.
import type { WeeklyTab } from "./api";
import { fmtDate, SMALL_BASE } from "./stats";

export type Week = [number, string];   // [survey_id, date]
export const EVERYONE = "total:Total";   // the cut of every respondent: the grey tick on the bars
const YEAR = 365 * 86_400_000;   // the trend's default range: the year up to the chosen week
export const time = (iso: string) => Date.parse(`${iso}T00:00:00Z`);
export const figure = (v: number | null | undefined) => v == null ? null : +v.toFixed(1);   // a figure as charts and exports show it
/** A group as the screens name it: the data's GenZ and GenX are "Gen Z" and "Gen X", as on the Retailer databank. */
export const groupLabel = (value: string) => value.replace(/^Gen([A-Z])$/, "Gen $1");
/** A group's base for a hover, "n 4", with the small-base caution the rest of CIP gives under SMALL_BASE people. */
export const baseText = (n: number | null | undefined) => `n ${n ?? "–"}${n != null && n < SMALL_BASE ? " ⚠ small base, read with caution" : ""}`;
/** A bar's row label, with ⚠ when its group's base is under SMALL_BASE (as the Cross-tab's amber bases). */
export const rowLabel = (row: string, n: number | null | undefined) => `${groupLabel(row)}${n != null && n < SMALL_BASE ? " ⚠" : ""}`;
/** A value axis's numbers with a true minus (−10), as every figure writes it: ECharts' own "{value}" writes a hyphen. */
export const axisNumber = (unit = "") => (v: number) => `${v < 0 ? "−" : ""}${Math.abs(v)}${unit}`;

/** The group in the address (g, "dim:value"): itself when this week has answers from it, else its kind's first group,
 *  else everyone. */
export const chosenCut = (offered: [string, string][], asked: string) =>
  (offered.find(c => c.join(":") === asked) ?? offered.find(c => c[0] === asked.split(":")[0]))?.join(":") ?? EVERYONE;

/** The trend's weeks, oldest first: the year up to the chosen week (`at` in `weeks`, newest first; the Week filter moves
 *  it, 27 Nov 2026) unless the address's From / To pick others (a From after To is swapped). */
export function trendWeeks(weeks: Week[], at: number, from: string | null, to: string | null) {
  const oldestFirst = [...weeks].reverse();
  const yearBefore = oldestFirst.findIndex(w => time(w[1]) >= time(weeks[at][1]) - YEAR);
  const place = (week: string | null, fallback: number) => { const i = oldestFirst.findIndex(w => String(w[0]) === week); return i < 0 ? fallback : i; };
  const [first, last] = [place(from, yearBefore), place(to, oldestFirst.length - 1 - at)].sort((x, y) => x - y);
  return { oldestFirst, span: oldestFirst.slice(first, last + 1) };
}

/** The weeks a line is drawn over: from the first to the last the group answered (so its end label is a real week's);
 *  a week between without an answer breaks the line, and `unanswered` counts them for the note under it. */
export function drawnWeeks(span: Week[], answered: (w: Week) => boolean) {
  const start = span.findIndex(answered), end = span.length - [...span].reverse().findIndex(answered);
  const drawn = start < 0 ? [] : span.slice(start, end);
  return { drawn, unanswered: drawn.filter(w => !answered(w)).length,
           rangeText: drawn.length ? `${fmtDate(drawn[0][1])} to ${fmtDate(drawn.at(-1)![1])}` : "no weeks" };
}

/** A weekly topic tab's figures (etl/weekly_topics.py), by survey_id and "dim:value": value → % of the group asked who
 *  gave the answer, or null; base → people asked. Read by Weekly.tsx and Channels.tsx. */
export function tabFigures(tab: WeeklyTab) {
  const groups = new Map(tab.groups.map(([w, c, base, people]) => [`${tab.weeks[w][0]}|${tab.cuts[c].join(":")}`, [base, people] as const]));
  const answerAt = new Map(tab.answers.map((a, i) => [a, i]));
  return {
    base: (survey: number, cut: string) => groups.get(`${survey}|${cut}`)?.[0] ?? null,
    value: (survey: number, cut: string, answer: string) => {
      const group = groups.get(`${survey}|${cut}`), n = group?.[1][answerAt.get(answer) ?? -1];
      return group && n != null ? 100 * n / group[0] : null;
    },
  };
}
