// How every figure is calculated (/app/methodology/calculations, opened in a new tab from Methodology): what each number,
// change, arrow and colour on CIP means, with this week's own figures worked through: Home's "This week at a glance",
// the grocery figures, any survey's rules, then every screen's figures and controls and the data pipeline.
// The worked examples are drawn live from the signed-in API (glance, the newest weekly book, the survey list), never
// written into this file: the app's code is a public static file (deploy/cip_locations.conf), survey figures are not.
// The per-screen text (guide.json) is the 29 Nov 2026 release check's inventory, text only; each screen is listed only
// for people whose menu has it (config/access.yml, as the left menu does).
import { useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { allowed, bookOf, useGlance, useMe, useWaves } from "../api";
import type { Book, GlanceCard, GlanceSurvey, Wave } from "../api";
import { Delta } from "../components/Glance";
import SurveyFacts from "../components/SurveyFacts";
import { Card, SIG_RULE } from "../components/bits";
import { count, fmtDate, SMALL_BASE, TEST_BASE } from "../stats";
import guide from "../guide.json";

type Stage = { stage: string; what: string; when: string };
const stages: Stage[] = guide.groups.flatMap(g => g.screens).flatMap(s => "stages" in s ? s.stages as Stage[] : []);   // the pipeline's 19 stages
const SECTIONS: [string, string][] = [["glance", "This week at a glance"], ["numbers", "The numbers"], ["points", "The points (pts)"],
  ["arrows", "Arrows: up and down"], ["colours", "Colours"], ["grocery", "This week's grocery shopping"], ["survey", "Any survey's rules"],
  ["pipeline", "From survey to screen"], ["screens", "Every screen"]];

/** How a Home card's figure is worked out, by the kind of card etl/glance.py builds (its badge and title). */
function howWorked(c: GlanceCard, s: GlanceSurvey): string {
  const t = c.title;
  if (/^Leading /.test(t)) return `Among the people who bought in the ${c.badge} sector in the past three months, asked in the sector's newest survey: the one the most of them bought from. Its % is its buyers ÷ the sector's buyers asked × 100.`;
  if (/^Top (product|category)/.test(t) && c.badge !== "Bought online") return `Among the same sector buyers: the ${t.split(" ")[1]} the most of them bought. Its % is its buyers ÷ the sector's buyers asked × 100.`;
  if (t === "Median spend") return "The middle answer when the sector's buyers' spending is put in order: half spent less, half more.";
  if (t.startsWith("Biggest change") && c.badge === "Weekly report") return "From the weekly report: the biggest significant change in food, nonfood, in-store or online buying. Each side is a four-week average (a week and the three before it); the change is the newer average minus the older, in points, and only a change that passes the 95% test is picked.";
  if (t.startsWith("Biggest change")) return "The biggest significant move since the survey before among the categories bought in a store or online: this survey's % minus the survey before's, in points.";
  if (t.startsWith("Widest gap")) return "For each category, the % who bought it in a store minus the % who bought it online in the past two weeks (two questions, the same people). The card shows the category with the widest gap; its chip is how that gap moved since the survey before, worked out from the people on each side.";
  if (t.endsWith("outlook")) return "A net score: the % who expect their personal finances to get better over the next 12 months minus the % who expect worse. It can be below zero and has no % sign." +
    (/utilities/i.test(c.note) ? " The utilities share is the people who said that bill went up ÷ everyone who answered." : "");
  if (c.badge === "New this week") return "A one-off module of this week: the biggest answer of its first question (not a “No”), as a % of the people asked.";
  if (c.badge === "Monthly topic" || c.badge === "Seasonal") return "From this week's topic tracker: the answer at the top of its first list, as a % of the people asked. Its chips compare it with the tracker's previous wave and with a year earlier.";
  if (c.badge === "Spending plans") return "A net score: the % who will spend more on everyday goods and dining over the next two weeks minus the % who will spend less.";
  return `The answer the most people chose, as a % of all ${s.respondents.toLocaleString("en-US")} ${s.people} in the survey.`;
}

/** A small worked sum: each step on its own line, the result last. */
function Sum({ lines }: { lines: ReactNode[] }) {
  return <ol className="calc-sum">{lines.map((l, i) => <li key={i}>{l}</li>)}</ol>;
}

export default function Calculations() {
  const me = useMe().data;
  const waves = useWaves().data ?? [];
  const glance = useGlance().data;
  const listed = waves.filter(w => w.listed !== false && w.rows_built !== 0);
  const latest = listed.find(w => w.survey_family === "CSI-US" && w.study_type === "tracker");
  // the unweighted book whatever the Weighted switch says: the worked sums count people
  const book = useQuery({ queryKey: ["book", latest?.survey_id ?? 0, false], queryFn: () => bookOf(latest!.survey_id, false), enabled: !!latest, staleTime: 5 * 60_000 }).data;
  const isAdmin = !!me?.permissions?.includes("admin_pages");
  return <div className="stack calc-page">
    <div className="page-head"><div>
      <h1>How every figure is calculated</h1>
      <p className="lede">What each number, change, arrow and colour on CIP means, worked through with this week's own figures, then every screen's figures and controls. <Link to="/methodology">Back to Methodology</Link></p>
    </div></div>
    <nav className="calc-toc" aria-label="On this page">{SECTIONS.map(([id, label]) => <a key={id} className="btn-chip" href={`#${id}`}>{label}</a>)}</nav>

    <Card id="glance" title="Home: this week at a glance" sub="Six cards per weekly survey, picked when the survey's data is published, so Home only draws them">
      <p className="calc-text">Each weekly survey (US, China) gets two rows of three cards from its newest week. Row one is that week's own subject: in the US, the
        retail sector asked that week (its leading retailer and top product) and what is new (a one-off module, else a monthly topic); in China, the top activity,
        the top category bought online and spending plans. Row two is the same every week: the biggest significant change, the widest gap between buying in a
        store and online, and the personal-finances outlook. A card the week has no figures for is left empty, so the other cards keep their place.</p>
      {!glance ? <p className="muted">Loading this week's cards…</p> : glance.surveys.map(s => <div key={s.name} className="calc-block">
        <h3>{s.name} weekly survey of {fmtDate(s.wave_date)} · {s.respondents.toLocaleString("en-US")} {s.people}</h3>
        <ul className="calc-cards">{s.cards.map((c, i) => c ? <li key={i}>
          <div className="calc-shown"><span className="chip flat">{c.badge}</span><b>{c.title}</b><span className="calc-value">{c.value}</span>
            <span className="muted">{c.note}</span>
            {c.changes.length > 0 && <span className="calc-chips">{c.changes.map(x => <Delta key={x.label} d={x.d} label={x.label} flags={x.flags ?? []} />)}</span>}</div>
          <p>{howWorked(c, s)}{!c.changes.length && " It has no change chip: its note says what it is compared with."}</p>
        </li> : <li key={i} className="muted">Card {i + 1}: no figures this week, so its place is left empty.</li>)}</ul>
      </div>)}
    </Card>

    <Grocery id="numbers" book={book} part="numbers" />
    <Grocery id="points" book={book} part="points" />

    <Card id="arrows" title="Arrows: going up and going down" sub="Every change chip says which way, by how much and against what">
      <dl className="details terms-list">
        <div><dt><Delta d={2.5} label="vs last week" flags={[]} /></dt><dd>▲ the figure is higher than the survey it is compared with, by 2.5 points.</dd></div>
        <div><dt><Delta d={-1.2} label="vs last week" flags={[]} /></dt><dd>▼ going down: the figure is lower, by 1.2 points. The number after the arrow is always the size of the move; the arrow gives its direction.</dd></div>
        <div><dt><Delta d={0} label="vs last week" flags={[]} /></dt><dd>± no change: the move rounds to less than 0.05 points.</dd></div>
        <div><dt><Delta d={null} label="vs LY" flags={[]} /></dt><dd>A dash: there is no earlier figure to compare with (the question was not asked then).</dd></div>
        <div><dt><Delta d={3} label="vs last week" flags={["base_changed_prior"]} /></dt><dd>Base changed: the question was asked of different people the time before, so the two figures are not compared.</dd></div>
        <div><dt>vs last week · vs Oct 26 · vs LY · vs previous wave</dt><dd>What it is compared with: the survey a week earlier; a named day when the week in between had no survey; the same week a year earlier (“LY”, last year); or, for annual and ad hoc studies and topic trackers, their previous wave.</dd></div>
      </dl>
    </Card>

    <Card id="colours" title="Colours" sub="Colour shows direction and warnings; a tinted chip shows significance">
      <dl className="details terms-list">
        <div><dt><span className="chip flat up">▲ 2.5 pts</span></dt><dd>Green: the figure rose. It says nothing about good or bad: more people worried is also green.</dd></div>
        <div><dt><span className="chip flat down">▼ 1.2 pts</span></dt><dd>Red: the figure fell.</dd></div>
        <div><dt><span className="chip sig up">▲ 6.1 pts</span> <span className="chip sig down">▼ 5.5 pts</span></dt><dd>A tinted chip, on a survey's own screens (Overview, Questions, What changed): the change is significant. {SIG_RULE}. Under {TEST_BASE} people on either side a change is never tested. Home's cards and the weekly screens do not test their chips, so theirs are never tinted; a card that picks a significant change says so in its note.</dd></div>
        <div><dt><span className="chip warn">Small base (n=42)</span></dt><dd>Amber: read with caution. Under {SMALL_BASE} people a figure is flagged and drawn faded; a changed base is amber too.</dd></div>
        <div><dt><span className="calc-tab red" /> <span className="calc-tab sky" /></dt><dd>The short bar on top of a card: red marks the first card of a row, light blue the others. It is not a signal.</dd></div>
      </dl>
    </Card>

    <Grocery id="grocery" book={book} part="source" />

    <SurveyPicker waves={listed} first={latest} />

    <Card id="pipeline" title="From survey to screen" sub="Every figure is worked out once, when a survey's data is published, and never when someone opens a page">
      <ol className="calc-flow">{[["Survey platforms", "Forsta (2025 on), Baidu for China, SurveyMonkey and Qualtrics before that"],
        ["Extract", "every completed interview is read, without changing anything in the platform"],
        ["Transform", "questions, answers and the people asked are matched across weeks; codes reused for another question are kept apart"],
        ["Load", "into the CIP database, then checked count for count against the platform's own export"],
        ["Publish", "every screen's figures are worked out from the counts and written as ready files"],
        ["Your screen", "the ready file opens in milliseconds; Ask CIP and cross-tabs count the same people on request"]].map(([step, what]) =>
        <li key={step}><b>{step}</b><span>{what}</span></li>)}</ol>
      <details className="calc-more"><summary>All {stages.length} stages, step by step</summary>
        <div className="table-wrap"><table className="data calc-table"><thead><tr><th>Stage</th><th>What happens</th><th>When</th></tr></thead>
          <tbody>{stages.map(x => <tr key={x.stage}><td><b>{x.stage}</b></td><td>{x.what}</td><td>{x.when}</td></tr>)}</tbody></table></div>
      </details>
    </Card>

    <section id="screens" className="stack" aria-labelledby="screens-title">
      <h2 id="screens-title" className="report-section">Every screen: what it is for, its controls and its figures</h2>
      {guide.groups.map(g => {
        const shown = g.screens.filter(s => !("stages" in s) && (s.feature === "admin" ? isAdmin : !s.feature || allowed(me, s.feature)));
        return shown.length > 0 && <div key={g.name} className="stack">
          <h3 className="calc-group">{g.name}</h3>
          {shown.map(s => <details key={s.name} className="card calc-screen">
            <summary><b>{s.name}</b><span className="muted">{s.purpose}</span></summary>
            {s.steps.length > 0 && <><h4>How to use it</h4><ol className="calc-steps">{s.steps.map(x => <li key={x}>{x}</li>)}</ol></>}
            {s.controls.length > 0 && <><h4>Every control</h4><ul className="calc-steps">{s.controls.map(c => <li key={c.name}><b>{c.name}</b>{c.does ? `: ${c.does}` : ""}</li>)}</ul></>}
            {s.figures.length > 0 && <><h4>Its figures</h4><div className="table-wrap"><table className="data calc-table">
              <thead><tr><th>Figure</th><th>What it means</th><th>How it is worked out</th></tr></thead>
              <tbody>{s.figures.map((f, i) => <tr key={i}><td><b>{f.figure}</b></td><td>{f.means}</td><td>{f.worked_out}</td></tr>)}</tbody>
            </table></div></>}
          </details>)}
        </div>;
      })}
    </section>
  </div>;
}

/** The grocery figures of the newest US weekly survey (Home's "This week's grocery shopping": q2 in a store, q3 online,
 *  the answer "Food or beverages"), worked through three ways: the % (numbers), its change (points) and where it comes from. */
function Grocery({ id, book, part }: { id: string; book?: Book; part: "numbers" | "points" | "source" }) {
  const found = (["q2", "q3"] as const).map(code => {
    const q = book?.questions.find(x => x.id === code);
    const g = q?.groups[0];
    const row = g?.rows.find(r => r.label.startsWith("Food or beverages"));
    return q && g && row && row.Total != null ? { q, g, row, where: code === "q2" ? "in a store" : "online" } : null;
  });
  const [store, online] = found;
  const date = book ? fmtDate(book.wave.wave_date) : "";
  if (part === "numbers") return <Card id={id} title="The numbers: what a percentage is" sub="Every % on CIP is people, counted">
    <p className="calc-text">A percentage is the people who chose an answer, divided by the people who were asked the question, times 100, rounded once to one
      decimal. The people asked are the question's base (the “n”): everyone in the survey, or only the people a question was routed to.</p>
    {store ? <Sum lines={[<>Question: “{store.q.text}” ({date})</>, <>People asked: <b>{store.g.base.toLocaleString("en-US")}</b>{store.g.base === book!.wave.qualified_n ? " (everyone in this week's survey)" : ` (of the ${book!.wave.qualified_n.toLocaleString("en-US")} in this week's survey)`}</>,
      <>People who chose “{store.row.label}”: <b>{count(store.row.Total!, store.g.base).toLocaleString("en-US")}</b></>,
      <>{count(store.row.Total!, store.g.base)} ÷ {store.g.base} × 100 = <b>{store.row.Total!.toFixed(1)}%</b>, the figure on Home</>]} /> : <p className="muted">Loading this week's figures…</p>}
    <p className="calc-text">When people can pick several answers, each answer is still its own share of the people asked, so the answers add up to more than 100%.
      Under {SMALL_BASE} people a figure is flagged as a small base and drawn faded.</p>
  </Card>;
  if (part === "points") {
    const row = store?.row;
    const before = row && row.prior != null && row.prior_base ? count(row.prior, row.prior_base) : null;
    // from the two counts, as the book's change is (shared/data/payloads.py): files published before 29 Nov 2026 carry
    // no exact change, and their 69.1 − 73.0 = −3.9 would contradict the sum above it (−3.96, so −4.0)
    const exact = store && row && before != null ? Math.round(10 * (100 * count(row.Total!, store.g.base) / store.g.base - 100 * before / row.prior_base!)) / 10 : null;
    return <Card id={id} title="The points (pts): how a change is worked out" sub="A change is a difference of two percentages, in percentage points">
      <p className="calc-text">A change is this survey's % minus the earlier survey's %, written in points (pts). It is worked out from the people on each side and
        rounded once, so it can differ by 0.1 from subtracting the two rounded figures you see. Points are not percent: 20.0% to 22.0% is 2.0 points, a rise of a
        tenth (10%) in the share.</p>
      {store && row && before != null ? <Sum lines={[<>Now ({date}): {count(row.Total!, store.g.base)} of {store.g.base} = {row.Total!.toFixed(1)}%</>,
        <>The survey before: {before} of {row.prior_base} = {row.prior!.toFixed(1)}%</>,
        <>{(100 * count(row.Total!, store.g.base) / store.g.base).toFixed(2)} − {(100 * before / row.prior_base!).toFixed(2)} = <b>{exact!.toFixed(1).replace("-", "−")} pts</b>,
          shown as <Delta d={exact} label="vs last week" flags={row.flags.split(/[\s,;|]+/)} /></>]} />
        : <p className="muted">{book ? "This week's grocery figure has no earlier survey to compare with." : "Loading this week's figures…"}</p>}
    </Card>;
  }
  return <Card id={id} title="This week's grocery shopping: where the numbers come from" sub={book ? `The newest US weekly survey, ${date} · ${book.wave.qualified_n.toLocaleString("en-US")} US adults` : undefined}>
    <p className="calc-text">Home's “This week's grocery shopping” shows two figures from the US weekly survey, the same two questions every week. {store && online && store.g.base === book?.wave.qualified_n && online.g.base === store.g.base
        ? " Everyone in the survey is asked both, so both have the same base." : " The People column shows who was asked each."}</p>
    {book && <div className="table-wrap"><table className="data calc-table">
      <thead><tr><th>Figure</th><th>Question</th><th>Answer counted</th><th className="num">People</th><th className="num">Now</th><th className="num">Survey before</th><th className="num">Change</th></tr></thead>
      <tbody>{[["Groceries in store", store], ["Groceries online", online]].map(([title, hit]) => {
        const h = hit as typeof store;
        return h ? <tr key={title as string}><td><b>{title as string}</b></td><td><Link to={`/w/${book.wave.survey_id}/questions/${h.q.id}`}>{h.q.number}</Link> {h.q.text}</td><td>{h.row.label}</td>
          <td className="num">{count(h.row.Total!, h.g.base)} of {h.g.base}</td><td className="num">{h.row.Total!.toFixed(1)}%</td>
          <td className="num">{h.row.prior == null ? "–" : `${h.row.prior.toFixed(1)}%`}</td>
          <td className="num">{h.row.prior == null ? "–" : <Delta d={h.row.change ?? h.row.Total! - h.row.prior} label="" flags={h.row.flags.split(/[\s,;|]+/)} />}</td></tr>
          : <tr key={title as string}><td colSpan={7} className="muted">{title as string}: not asked this week</td></tr>;
      })}</tbody></table></div>}
    <p className="calc-text">“In a store” and “online” are separate questions, so the same person can count in both: the two figures do not add up to 100%. The same
      questions drive In store vs online, which shows every category, not only groceries.</p>
  </Card>;
}

/** Any survey's own rules: pick one, see how its numbers are made (the same panel as a Survey library row). */
function SurveyPicker({ waves, first }: { waves: Wave[]; first?: Wave }) {
  const [id, setId] = useState<number | null>(null);
  const w = waves.find(x => x.survey_id === id) ?? first ?? waves[0];
  if (!w) return null;
  return <Card id="survey" title="Any survey's rules" sub="Pick a survey to see where its answers come from, who counts, what it is compared with and how it is tested; each row of the Survey library opens the same">
    <label className="calc-pick"><span>Survey</span>
      <select value={w.survey_id} onChange={e => setId(Number(e.target.value))}>
        {waves.map(x => <option key={x.survey_id} value={x.survey_id}>{fmtDate(x.wave_date)} · {x.title}</option>)}</select></label>
    <SurveyFacts w={w} waves={waves} />
  </Card>;
}
