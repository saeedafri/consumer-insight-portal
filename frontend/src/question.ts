// Reading a question file (api.ts QuestionFile): cells by wave × cut × answer, and the Trends view of one cut.
import type { QuestionFile, Trend } from "./api";

export type Cell = { n: number | null; base: number; pct: number | null };   // n, pct: null under HIDDEN_BASE people
export type Cells = (w: number, c: number, a: number) => Cell | undefined;

/** A lookup over the file's cells, built once per file. */
export function cellsOf(f: QuestionFile): Cells {
  const nc = f.cuts.length, na = f.answers.length, map = new Map<number, Cell>();
  for (let k = 0; k < f.w.length; k++) map.set((f.w[k] * nc + f.c[k]) * na + f.a[k], { n: f.n[k], base: f.b[k], pct: f.n[k] == null ? null : Math.round(1000 * f.n[k]! / f.b[k]) / 10 });
  return (w, c, a) => map.get((w * nc + c) * na + a);
}

/** The file with its joined waves (shared/data/payloads.py question_from: one of its wordings asked under another code in
 *  a week this code asked another question, as in-store buying under Q4 while q2 asked about Covid) folded in, oldest
 *  first and a week's own question before its joined one: each wording's whole history, for Trends and Compare. */
export function withJoined(f: QuestionFile): QuestionFile {
  const j = f.joined;
  if (!j) return f;
  const all = [...f.waves.map((wave, i) => ({ wave, i, own: 1 })), ...j.waves.map((wave, i) => ({ wave, i, own: 0 }))]
    .sort((x, y) => x.wave[1].localeCompare(y.wave[1]) || y.own - x.own);
  const at = new Map(all.map((x, k) => [`${x.own}|${x.i}`, k]));
  return { ...f, waves: all.map(x => x.wave), w: [...f.w.map(i => at.get(`1|${i}`)!), ...j.w.map(i => at.get(`0|${i}`)!)],
           c: [...f.c, ...j.c], a: [...f.a, ...j.a], n: [...f.n, ...j.n], b: [...f.b, ...j.b] };
}

export const answerLabel = ([item, , label]: QuestionFile["answers"][number]) => (item && item !== label ? `${item} · ${label}` : label);

/** The Trends shape for one cut value: the waves where that group answered, one series per answer. */
export function toTrend(f: QuestionFile, cell: Cells, dim: string, value: string): Trend {
  const c = f.cuts.findIndex(([d, v]) => d === dim && v === value);
  const asked = c < 0 ? [] : f.waves.map((_, i) => i).filter(i => f.answers.some((_, a) => cell(i, c, a)));
  return {
    qcode: f.qcode, dim, value, versions: f.versions,
    waves: asked.map(i => ({ survey_id: f.waves[i][0], wave_date: f.waves[i][1], version: f.waves[i][2] })),
    series: f.answers.map((ans, a) => ({
      item_label: ans[0], code: ans[1], label: ans[2] || ans[0],
      pct: asked.map(i => cell(i, c, a)?.pct ?? null), base: asked.map(i => cell(i, c, a)?.base ?? null),
    })).filter(s => s.pct.some(v => v != null)),
  };
}

// words that name no subject: the question's frame and its time span ("Which, if any, of these … in the past two weeks?")
const FRAME = new Set(("all and any are apply currently did does for from have how into its last month months now past please select "
  + "than that the these this three twelve two was were what when which who will with would you your days week weeks year years following").split(" "));
// a word's plural counts as the word ("tariff" and "tariffs")
const subjectWords = (text: string) => new Set(text.toLowerCase().replace(/&[a-z]+;/g, " ").match(/[a-z]+/g)
  ?.filter(w => w.length > 2 && !FRAME.has(w)).map(w => w.length > 3 ? w.replace(/s$/, "") : w));

/** Whether two wordings under one code ask about the same thing in other words (a reworded question), not a code reused
 *  for a new topic: at least half of their subject words shared. Compare waves lists only rewordings as not compared;
 *  a completely different question under the same code is left off (the business team, 29 Nov 2026). */
export function sameTopic(a: string, b: string): boolean {
  const x = subjectWords(a), y = subjectWords(b);
  const shared = [...x].filter(w => y.has(w)).length;
  return shared > 0 && 2 * shared >= x.size + y.size - shared;   // shared ÷ all distinct words ≥ 0.5
}
