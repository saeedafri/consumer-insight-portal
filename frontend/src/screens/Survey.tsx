// The questionnaire as a respondent saw it, one question at a time, with the live result beside it. For a Forsta wave,
// when each question was shown and the screen-out rules, from its survey.xml (useLogic: etl/fieldwork.py logic).
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { allowed, useBook, useLogic, useMe } from "../api";
import { BaseNote, Card, Empty, Failure, Loading, QuestionCode } from "../components/bits";
import QuestionChart from "../components/QuestionChart";
import { fmtDate, pct } from "../stats";
import { Button, buttonVariants } from "@/components/ui/button";

export default function Survey() {
  const { id: raw, q: code } = useParams();
  const id = Number(raw);
  const navigate = useNavigate();
  const { data: book, isLoading, error } = useBook(id);
  const logic = useLogic(id).data;   // none for a wave not loaded from Forsta: the screen is as before
  const [picked, setPicked] = useState<Record<string, string[]>>({});
  const me = useMe().data;
  const at = useMemo(() => Math.max(0, book?.questions.findIndex(x => x.id === code) ?? 0), [book, code]);
  useEffect(() => {
    if (!book) return;   // hooks run on every render, so before the loading returns below
    const handleKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (e.key === "ArrowLeft" && at > 0) {
        e.preventDefault();
        navigate(`/w/${id}/survey/${encodeURIComponent(book!.questions[at - 1].id)}`);
      } else if (e.key === "ArrowRight" && at < (book?.questions.length ?? 0) - 1) {
        e.preventDefault();
        navigate(`/w/${id}/survey/${encodeURIComponent(book!.questions[at + 1].id)}`);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [at, book]);

  if (isLoading) return <Loading what="questionnaire" />;
  if (error || !book) return <Failure error={error} />;
  const q = book.questions[at];
  if (!q) return <Empty>This wave has no questions to preview.</Empty>;
  const go = (i: number) => navigate(`/w/${id}/survey/${encodeURIComponent(book.questions[i].id)}`);

  const multi = q.type === "multi" || q.type === "grid_multi";
  const choose = (key: string, label: string) => setPicked(p => {
    const now = p[key] ?? [];
    return { ...p, [key]: multi ? (now.includes(label) ? now.filter(x => x !== label) : [...now, label]) : [label] };
  });
  const sections = [...book.questions.reduce((m, x, i) => m.has(x.section) ? m : m.set(x.section, i), new Map<string, number>()).entries()];   // each section's first question
  return <>
    <div className="page-head"><div>
      <h1>What respondents were asked</h1>
      <p className="lede">Wave of {fmtDate(book.wave.wave_date)} · {book.questions.length} questions in {sections.length} sections. Answer for yourself to see where you sit against {book.wave.qualified_n.toLocaleString("en-US")} qualified respondents.</p>
      {logic?.terms.length ? <p className="logic-line">Screened out: {logic.terms.map(([label, cond, said]) =>
        <span key={label ?? cond}><b>{said || label}</b> <code title="The condition in Forsta's questionnaire (survey.xml)">{cond}</code></span>)}</p> : null}
    </div></div>
    <div className="grid g3" style={{ marginBottom: 18 }}>
      <div className="span2">
        <Card className="respondent">
          <div className="qhead"><span style={{ color: "var(--ink)", fontWeight: 700 }}>{q.section}</span><span>· Question {at + 1} of {book.questions.length}</span><QuestionCode q={q} /></div>
          <h2>{q.text}</h2>
          <p className="muted">{multi ? "Select all that apply." : "Select one."}{q.base_desc ? ` Asked of: ${q.base_desc}.` : ""}</p>
          {logic?.questions[q.id] && <p className="logic-line">Shown only when <code title="The condition in Forsta's questionnaire (survey.xml), with the blocks around it">{logic.questions[q.id]}</code></p>}
          {q.groups.length > 1 ? <div className="table-wrap"><table className="data">
            <thead><tr><th />{q.groups[0].rows.map(r => <th key={r.label} className="num" style={{ whiteSpace: "normal" }}>{r.label}</th>)}</tr></thead>
            <tbody>{q.groups.map(g => <tr key={g.label}><th scope="row">{g.label}</th>{g.rows.map(r => {
              const on = (picked[q.id + g.label] ?? []).includes(r.label);
              return <td key={r.label} className="num"><button className={`option ${on ? "on" : ""}`} style={{ padding: 8, justifyContent: "center" }}
                aria-pressed={on} aria-label={`${g.label}: ${r.label}`} onClick={() => choose(q.id + g.label, r.label)}><span className="box radio" /></button></td>;
            })}</tr>)}</tbody></table></div>
          : <div className="options">{q.groups[0].rows.map(r => {
              const on = (picked[q.id] ?? []).includes(r.label);
              return <button key={r.label} className={`option ${on ? "on" : ""}`} aria-pressed={on} onClick={() => choose(q.id, r.label)}>
                <span className={`box ${multi ? "" : "radio"}`} />
                <span style={{ textAlign: "left" }}>{r.label}</span>
                {on && r.Total != null && <b style={{ marginLeft: "auto", color: "var(--sig)", fontVariantNumeric: "tabular-nums", fontSize: 13 }}>{pct(r.Total)}</b>}
              </button>;
            })}</div>}
          <div className="toolbar" style={{ marginTop: 20, display: "flex", alignItems: "center", gap: 10 }}>
            <Button variant="outline" disabled={at === 0} onClick={() => go(at - 1)} title="Previous question (←)">‹ Previous</Button>
            <Button variant="default" disabled={at >= book.questions.length - 1} onClick={() => go(at + 1)} title="Next question (→)">Next question ›</Button>
            <span style={{ flex: 1 }} />
            {allowed(me, "explorer") && <Link className={buttonVariants({ variant: "outline" })} to={`/w/${id}/questions/${encodeURIComponent(q.id)}`}>Open in Question Explorer →</Link>}
          </div>
        </Card>
      </div>
      <Card title="Questionnaire flow" className="flow">
        <div style={{ maxHeight: 460, overflowY: "auto" }}>
          {sections.map(([section, first], k) => <button key={section} className={q.section === section ? "on" : ""} onClick={() => go(first)}>
            <span className="no">{k + 1}</span><span>{section}<br /><small className="muted">{book.questions.filter(x => x.section === section).length} questions</small></span>
          </button>)}
        </div>
      </Card>
    </div>

    <Card title="How everyone answered" sub={`${q.number} · Total`} aside={<BaseNote base={q.groups[0].base} />}>
      <QuestionChart question={q} view={q.groups.length > 1 ? "stacked" : "bars"} columns={["Total"]} sort={false} wave={fmtDate(book.wave.wave_date)} />
    </Card>
  </>;
}
