// A wave at a glance: the biggest significant moves, then one chart per section. Every number is
// computed from the wave, so the page works for any survey, not one written by hand. Opened as the US and China
// weekly tracker (left menu) and from the Library; Export downloads the whole survey as a workbook (surveyBook).
import CountUp from "../components/CountUp";
import { useMemo } from "react";
import { useQueries } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";
import { allowed, dashboardQuery, useBook, useMe, useWaves } from "../api";
import type { Book, Question, Wave } from "../api";
import { BaseNote, Card, Change, compared, ExportButtons, Failure, hasComparison, SkeletonScreen, SourceLine, SIG_RULE, sourceText, QuestionCode } from "../components/bits";
import { downloadBook } from "../csv";
import type { Sheet } from "../csv";
import Glance from "../components/Glance";
import QuestionChart from "../components/QuestionChart";
import { biggest, isProfile, moves } from "../moves";
import { dashboardFeature } from "../trackers";
import { direction, fmtDate, pct, pts } from "../stats";
import { Button, buttonVariants } from "@/components/ui/button";
import { Printer as PrinterIcon } from "lucide-react";

export default function Overview() {
  const id = Number(useParams().id);
  const { data: book, isLoading, error } = useBook(id);
  const waves = useWaves().data ?? [];
  const navigate = useNavigate();
  const me = useMe().data;
  const can = (feature: string) => allowed(me, feature);   // links only to screens on this person's menu
  // the topic dashboards on this person's menu, a tracker's only with its own (config/access.yml, 15 Nov 2026)
  const dashboards = (waves.find(x => x.survey_id === id)?.dashboards ?? []).filter(code => allowed(me, "dashboards") && allowed(me, dashboardFeature(code)));
  useQueries({ queries: dashboards.map(code => dashboardQuery(code, id)) });   // in parallel with the book, not after it
  const all = useMemo(() => (book ? moves(book) : []), [book]);
  if (isLoading) return <SkeletonScreen kind="overview" />;
  if (error || !book) return <Failure error={error} />;
  const w = book.wave;
  const prior = waves.find(x => x.survey_id === w.prior_survey_id);
  const up = biggest(all);
  const lead = up[0];
  // each section's first question (a Map of every question kept the last: q6's grid for Shopping and Spending; 29 Nov 2026)
  const sections = [...book.questions.reduce((m, q) => m.has(q.section) ? m : m.set(q.section, q), new Map<string, Question>()).values()]
    .sort((a, b) => a.section.localeCompare(b.section));   // sections in alphabetical order
  const firstOf = (q: Question) => q.groups.length > 1 ? "stacked" as const : "bars" as const;
  const vs = compared(w, waves);
  const tested = all.filter(m => m.testable).length;
  const cards = (up.length ? up : all.filter(m => m.q.type === "single" && !isProfile(m))).filter((m, i, list) =>
    list.findIndex(x => x.q.id === m.q.id) === i).slice(0, 4);   // one card per question
  return <>
    <div className="page-head"><div>
      <h1>{lead ? `${lead.label} ${lead.d! > 0 ? "rose" : "fell"} ${Math.abs(lead.d!).toFixed(1)} points to ${lead.now.toFixed(1)}%`
                : all[0]?.weighted ? "Weighted figures: significance is tested on the unweighted ones"   // moves.ts marks none (15 Nov 2026)
                : w.prior_survey_id ? `No significant change against ${vs.prior}` : w.title}</h1>
      <p className="lede">{w.in_field && <><span className="badge-partial">In field — partial</span>{" "}</>}Wave of {fmtDate(w.wave_date)} · {w.qualified_n.toLocaleString("en-US")} qualified respondents · {book.questions.length} {book.questions.length === 1 ? "question" : "questions"}. {lead ? <>{lead.q.text} {up.length > 1 && <>· {up.length} answers moved significantly against {prior ? fmtDate(prior.wave_date) : vs.prior}.</>}</> : w.title}</p>
    </div>
      <div className="toolbar">
        {can("explorer") && <Link className={buttonVariants({ variant: "default" })} to={`/w/${id}/questions`}>{book.questions.length === 1 ? "Explore the question" : `Explore all ${book.questions.length} questions`}</Link>}
        {can("changes") && hasComparison(w) && <Link className={buttonVariants({ variant: "outline" })} to={`/w/${id}/changes`}>What changed</Link>}
        <Button variant="outline" onClick={() => window.print()} title="Print briefing or save as PDF">
          <PrinterIcon size={14} />
          Print report
        </Button>
        <ExportButtons pin={false} deck={false} onExport={format => downloadBook(format, `${w.title} ${w.wave_date}`, surveyBook(book, waves))} />
      </div>
    </div>

    {dashboards.map(code => <Glance key={code} code={code} id={id} />)}

    {/* one column per card: a week with fewer than four significant moves left an empty fifth slot (29 Nov 2026) */}
    <div className={`grid g${1 + cards.length}`} style={{ marginBottom: 16 }}>
      <div className="card kpi lead"><div className="k-label">Qualified respondents</div><div className="k-value"><CountUp text={w.qualified_n.toLocaleString("en-US")} /></div>
        <div className="k-note">{Object.entries(book.n).filter(([k, v]) => k !== "Total" && v > 0).slice(0, 2).map(([k, v]) => `${k} ${v}`).join(" · ")}</div></div>
      {cards.map(m =>
        <button key={m.q.id + m.label} className="card kpi" disabled={!can("explorer")} onClick={() => navigate(`/w/${id}/questions/${encodeURIComponent(m.q.id)}`)}>
          <div className="k-label clamp">{m.q.short || m.q.text}</div>
          <div className="k-value"><CountUp text={pct(m.now)} /></div>
          <div className="k-note"><b>{m.label.length > 48 ? m.label.slice(0, 46) + "…" : m.label}</b><br />
            <Change now={m.now} before={m.prior} label={`vs ${vs.prior}`} routing={m.routing} move={m} /></div>
        </button>)}
    </div>

    <div className="grid g3" style={{ marginBottom: 16 }}>
      <Card className="span2" title={`Biggest significant moves against ${vs.prior}`} sub={prior ? `Against the wave of ${fmtDate(prior.wave_date)} · ${SIG_RULE.replace(/^Significant: /, "")} · ${tested} answers tested · routing changes excluded` : `No ${vs.Prior.toLowerCase()} to compare against`}
            aside={can("changes") && hasComparison(w) && <Link to={`/w/${id}/changes`} className={buttonVariants({ variant: "outline", size: "sm" })}>What changed</Link>}>
        {up.length ? <div className="table-wrap"><table className="data">
          <thead><tr><th>Answer</th><th className="num">Now</th><th className="num">{vs.Prior}</th><th className="num">Change</th></tr></thead>
          <tbody>{up.slice(0, 8).map(m => <tr key={m.q.id + m.label}>
            <th scope="row">{can("trends") ? <Link to={`/w/${id}/trends/${encodeURIComponent(m.q.id)}`}>{m.label}</Link> : m.label}<br /><small className="muted">{m.q.id} · {m.q.short || m.q.text}</small></th>
            <td className="num"><b>{pct(m.now)}</b></td><td className="num muted">{pct(m.prior)}</td>
            <td className={`num ${direction(m.d!)}`}>{m.d! > 0 ? "▲" : "▼"} {pts(m.d!).replace(/^[+−]/, "")}</td></tr>)}</tbody>
        </table></div> : <p className="muted">{w.prior_survey_id
          ? `Nothing moved beyond the margin of error. With ${w.qualified_n} respondents each week, a change needs to be about ±${(196 * Math.sqrt(0.5 / Math.max(w.qualified_n, 1))).toFixed(0)} points to count.`
          : w.study_type === "tracker" ? "This survey has no earlier wave within 14 days to compare against." : "This survey has no earlier wave to compare against."}</p>}
      </Card>
      <Card title="Comparisons for this wave">
        <dl className="facts">
          <dt>{vs.Prior}</dt><dd>{prior ? <Link to={`/w/${prior.survey_id}`}>{fmtDate(prior.wave_date)} · n={prior.qualified_n.toLocaleString("en-US")}</Link> : w.study_type === "tracker" ? "none within 14 days" : "none"}</dd>
          <dt>{vs.ly.replace(/^\w/, c => c.toUpperCase())}</dt><dd>{w.ly_status === "loaded" ? "loaded" : w.ly_status === "not_loaded" ? "fielded but not loaded" : "none"}</dd>
          <dt>Significant vs {vs.prior}</dt><dd>{up.length} of {tested} answers tested</dd>
          <dt>Routing changes</dt><dd>{all.filter(m => m.routing).length} answers not comparable</dd>
        </dl>
        <BaseNote base={w.qualified_n} label="wave base" />
      </Card>
    </div>

    <div className="grid g2">
      {sections.map(q => <Card key={q.id} title={can("explorer") ? <Link to={`/w/${id}/questions/${encodeURIComponent(q.id)}`} style={{ color: "inherit", textDecoration: "none" }}>{q.short || q.text}</Link> : q.short || q.text}
                              sub={<>{q.section} · <QuestionCode q={q} /> · {q.type.replace("_", " ")}</>} aside={<BaseNote base={q.groups[0].base} />}>
        <QuestionChart question={{ ...q, groups: q.groups.map(g => ({ ...g, rows: g.rows.slice(0, 10) })) }} view={firstOf(q)} columns={["Total"]} sort wave={fmtDate(w.wave_date)} vs={vs.prior} />
        <SourceLine wave={fmtDate(w.wave_date)} base={`base n=${q.groups[0].base}`} asked={q.base_desc} from={w} />
      </Card>)}
    </div>
  </>;
}

/** The whole survey as a workbook (the business team, 27 Nov 2026): a tab per section in the survey's order, a row
 *  per answer with each column's % (Total, gender, generation) and last time's, then the people asked in each column.
 *  Weighted when the Weighted switch is on, as the book on screen. */
function surveyBook(book: Book, waves: Wave[]): Sheet[] {
  const wave = fmtDate(book.wave.wave_date), vs = compared(book.wave, waves);
  return [...new Set(book.questions.map(q => q.section))].map(section => {
    const rows: Sheet["rows"] = [], plain: number[] = [];
    for (const q of book.questions.filter(x => x.section === section)) for (const g of q.groups) {
      g.rows.forEach(r => rows.push([q.number, q.text, g.label, r.label, ...book.columns.map(c => r[c] ?? null), r.prior]));
      plain.push(rows.length);
      rows.push([q.number, q.text, g.label, "Respondents asked", ...book.columns.map(c => g.bases[c] ?? null), g.rows[0]?.prior_base ?? null]);
    }
    return { title: section, rows, plain, header: ["Question", "Wording", "Statement", "Answer", ...book.columns.map(c => `${c} %`), `${vs.Prior} %`],
             notes: [`${book.wave.title}: ${section}`, `Wave of ${wave} · ${book.wave.qualified_n.toLocaleString("en-US")} qualified respondents`,
                     sourceText(book.wave, wave, `Total n=${book.n.Total}`)] };
  });
}
