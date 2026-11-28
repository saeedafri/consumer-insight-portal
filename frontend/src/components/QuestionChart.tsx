// One question as a chart, following the Coresight chart rules: light-blue bars with one red highlight,
// horizontal bars for long labels (never angled), an ombre of blues for several series, data labels in ink.
import { lazy, Suspense, useMemo } from "react";
import type { Column, Group, Question, Row } from "../api";
import { isFiller } from "../api";
import { axisText, C, blues, labelOn, scaleColours, tooltip, useTheme, valueText } from "../theme";
import { direction, count, HIDDEN_BASE, HIDDEN_NOTE, moe, pct, pts, SMALL_BASE } from "../stats";
import { moveOf } from "../moves";
import type { Chart } from "./EChart";

// The chart library (≈190 KB gzipped) loads when a chart is drawn, so a screen's words and figures show first: on a
// 200 kbit/s line that is about 8 s sooner (8 Nov 2026). The space is kept at the chart's height meanwhile.
const EChart = lazy(() => import("./EChart"));

export type View = "bars" | "stacked" | "donut" | "table";   // no columns: the same figures as bars, and long answers never fit under them
export const VIEWS: { key: View; label: string }[] = [
  { key: "bars", label: "Bars" }, { key: "stacked", label: "Stacked" },
  { key: "donut", label: "Donut" }, { key: "table", label: "Table" }];

/** Answers that can add up to more than 100% (a person could pick several): the donut and stacked views then show
 *  each answer's share of all mentions, and Explorer says so under the chart. */
export const sharesOfMentions = (q: Question) => q.type !== "single" && q.groups.length === 1;

const esc = (s: string) => s.replace(/[&<>"]/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]!));

/** The hover card: answer, value, people behind it, its base and how it moved. */
export function tip(row: Row, column: Column, group: Group, question: Question, wave: string, vs: string): string {
  const v = row[column];
  const base = group.bases[column] ?? group.base;
  if (v == null) return `<div style="font-weight:600">${esc(row.label)}</div><div style="color:${C.ink2}">${column}: only ${base} respondents, so no figure is shown (fewer than ${HIDDEN_BASE})</div>`;
  const lines = [`<div style="font-weight:600;margin-bottom:4px">${esc(row.label)}</div>`,
    `<div style="font-size:20px;font-weight:700;color:${C.red}">${pct(v)} <span style="font-size:12px;font-weight:500;color:${C.ink2}">±${moe(v ?? 0, base).toFixed(1)} pts</span></div>`,
    `<div style="color:${C.ink2}">${column}${group.label ? ` · ${esc(group.label)}` : ""} · ≈${count(v ?? 0, base).toLocaleString("en-US")} of ${base.toLocaleString("en-US")} respondents</div>`];
  if (base < SMALL_BASE) lines.push(`<div style="color:${C.warn};margin-top:4px">Small base (under ${SMALL_BASE}): read with caution</div>`);
  if (column === "Total") {
    const m = moveOf(row);   // the wave's one significance rule (moves.ts)
    const verdict = (sig: boolean | undefined, tested: boolean | undefined) => sig ? "<b>significant</b>" : tested ? "not significant" : "not tested";
    // the changes moves.ts took from the book, rounded once from the counts
    const d = m?.d ?? (v ?? 0) - (row.prior ?? 0), dLy = m?.dLy ?? (v ?? 0) - (row.ly ?? 0);
    const vsPrior = row.flags.includes("wording_changed_prior") ? `a different question in ${vs} (code reused)`
      : row.flags.includes("base_changed_prior") ? "base changed, not comparable"
      : row.prior == null ? "not available"
      : `<span class="${direction(d)}">${pts(d)}</span> (${pct(row.prior)}) ${verdict(m?.sig, m?.testable)}`;
    const vsLy = row.flags.includes("wording_changed_ly") ? "a different question last year" : row.ly == null ? "not loaded"
      : `<span class="${direction(dLy)}">${pts(dLy)}</span> (${pct(row.ly)}) ${verdict(m?.sigLy, m?.testableLy)}`;
    lines.push(`<div style="margin-top:6px;border-top:1px solid ${C.line};padding-top:6px">vs ${vs}: ${vsPrior}<br/>vs last year: ${vsLy}</div>`);
  }
  lines.push(`<div style="color:${C.ink3};margin-top:4px;font-size:12px">${esc(question.id)} · wave of ${wave}</div>`);
  return lines.join("");
}

function ordered(rows: Row[], sort: boolean, column: Column): Row[] {
  if (!sort) return rows;
  const body = rows.filter(r => !isFiller(r.label)).sort((a, b) => (b[column] ?? 0) - (a[column] ?? 0));
  return [...body, ...rows.filter(r => isFiller(r.label))];
}

export default function QuestionChart({ question, group = 0, view, columns, sort, wave, vs = "the previous wave", height, onReady }:
  { question: Question; group?: number; view: View; columns: Column[]; sort: boolean; wave: string; vs?: string; height?: number;
    onReady?: (chart: Chart) => void }) {
  const g = question.groups[Math.min(group, question.groups.length - 1)];
  const rows = ordered(g.rows, sort, columns[0]);
  const theme = useTheme();
  const make = useMemo(() => () => build(question, g, rows, view, columns, wave, vs), [question, g, rows, view, columns, wave, vs]);
  const option = useMemo(() => make(), [make, theme]);   // theme: rebuilt with the new palette on a switch
  if (rows.every(r => columns.every(c => r[c] == null)))
    return <p className="muted" style={{ padding: "24px 4px" }}>Only {(g.bases[columns[0]] ?? g.base).toLocaleString("en-US")} respondents answered{columns[0] === "Total" ? "" : ` in ${columns[0]}`}: no figure is shown under {HIDDEN_BASE}, as on every screen and export.</p>;
  if (view === "table") return <QuestionTable question={question} rows={rows} group={g} columns={columns} vs={vs} />;
  const h = height ?? (view === "bars" ? Math.max(180, rows.length * (columns.length > 1 ? 18 * columns.length + 12 : 34) + 40)
    : view === "stacked" ? Math.max(160, (question.groups.length > 1 ? question.groups.length : 1) * 46 + 80) : 340);
  return (
    <Suspense fallback={<div style={{ height: h }} aria-busy="true" />}>
      <EChart option={option} build={make} height={h} label={`${question.number}: ${question.text}`} onReady={onReady} />
    </Suspense>
  );
}

function build(q: Question, g: Group, rows: Row[], view: View, columns: Column[], wave: string, vs: string) {
  const multiSeries = columns.length > 1;
  const top = Math.max(...rows.filter(r => !isFiller(r.label)).map(r => r[columns[0]] ?? 0));
  // several columns: Total in red (the guide wants red in every chart), the cuts in the blue ombre
  const cuts = blues(Math.max(columns.length - 1, 1));
  const palette = multiSeries ? columns.map((c, i) => (c === "Total" ? C.red : cuts[columns[0] === "Total" ? i - 1 : i])) : [C.bar];
  const hover = { ...tooltip(), formatter: (p: { dataIndex: number; seriesIndex: number; data?: { row?: Row; group?: Group } }) => {
    const d = p.data ?? {};
    return tip(d.row ?? rows[p.dataIndex], columns[p.seriesIndex] ?? columns[0], d.group ?? g, q, wave, vs);
  } };
  const labels = rows.map(r => r.label);

  if (view === "donut") {
    const shades = blues(rows.length - 1);
    // Labels only where they fit: the 8 biggest slices, each wide enough (minShowLabelAngle), and any label that would
    // still overlap another is hidden (hideOverlap). Every slice shows its label when hovered, and the full figures
    // (n, base, change) in the hover card, so nothing is lost: e.g. 50 US states no longer pile up on one side.
    const labelled = new Set([...rows].sort((a, b) => (b.Total ?? 0) - (a.Total ?? 0)).slice(0, 8).map(r => r.label));
    const text = (p: { name: string; value: number }) => `${p.name.length > 28 ? p.name.slice(0, 27) + "…" : p.name}\n{b|${p.value.toFixed(1)}%}`;
    return {
      tooltip: hover, legend: { show: false },
      series: [{
        type: "pie", radius: ["52%", "78%"], avoidLabelOverlap: true, padAngle: 1, itemStyle: { borderRadius: 3 },
        minShowLabelAngle: 4, labelLayout: { hideOverlap: true },
        label: { formatter: text, color: C.ink, fontSize: 12, rich: { b: { fontWeight: 700, fontSize: 13 } } },
        emphasis: { label: { show: true, fontSize: 13 }, scaleSize: 4 },
        data: rows.map((r, i) => ({ name: r.label, value: r.Total ?? 0, row: r, group: g,
                                    label: { show: labelled.has(r.label) }, labelLine: { show: labelled.has(r.label) },
                                    itemStyle: { color: i === 0 ? C.red : shades[i - 1] } })),
      }],
    };
  }

  if (view === "stacked") {
    const groups = q.groups.length > 1 ? q.groups : [g];
    const answers = groups[0].rows.map(r => r.label);
    const shades = scaleColours(answers) ?? blues(answers.length);
    return {
      tooltip: { ...tooltip(), formatter: (p: { data: { row: Row; group: Group } }) => tip(p.data.row, "Total", p.data.group, q, wave, vs) },
      // one scrolling line: 12+ answers wrapped onto the bar and its axis (Q1, 7 Nov 2026)
      legend: { type: "scroll", bottom: 0, textStyle: axisText(), itemWidth: 12, itemHeight: 12, icon: "roundRect" },
      grid: { left: 8, right: 16, top: 8, bottom: 56, containLabel: true },
      xAxis: { type: "value", max: sharesOfMentions(q) ? undefined : 100, axisLabel: { ...valueText(), formatter: "{value}%" }, splitLine: { lineStyle: { color: C.line } } },
      yAxis: { type: "category", inverse: true, data: groups.map(x => x.label || "Total"),
               axisLabel: { ...axisText(), width: 200, overflow: "break" }, axisTick: { show: false } },
      series: answers.map((a, i) => ({
        type: "bar", stack: "all", name: a, barWidth: 26,
        itemStyle: { color: shades[i] },
        label: { show: true, formatter: (p: { value: number }) => (p.value >= 7 ? Math.round(p.value) : ""), color: labelOn(shades[i]), fontSize: 12, fontWeight: 600 },
        data: groups.map(x => { const r = x.rows.find(r => r.label === a); return { value: r?.Total ?? 0, row: r ?? x.rows[0], group: x }; }),
      })),
    };
  }

  const category = { type: "category", data: labels, inverse: true, axisTick: { show: false },
                     axisLine: { lineStyle: { color: C.lineStrong } },
                     axisLabel: { ...axisText(), width: innerWidth < 600 ? 130 : 230, overflow: "break", lineHeight: 14 } };   // phones: room for the bars
  const value = { type: "value", max: (v: { max: number }) => Math.min(100, Math.ceil((v.max + 8) / 10) * 10),
                  axisLabel: { ...valueText(), formatter: "{value}%" }, axisLine: { show: false }, splitLine: { lineStyle: { color: C.line } } };
  return {
    tooltip: hover, legend: multiSeries ? { top: 0, textStyle: axisText(), icon: "roundRect", itemWidth: 12, itemHeight: 12 } : { show: false },
    grid: { left: 8, right: 48, top: multiSeries ? 32 : 8, bottom: 8, containLabel: true },
    xAxis: value, yAxis: category,
    series: columns.map((col, si) => ({
      type: "bar", name: col, barMaxWidth: multiSeries ? 12 : 16, barGap: "15%", color: palette[si],
      itemStyle: { borderRadius: [2, 4, 4, 2], color: palette[si] },
      label: { show: !multiSeries || rows.length <= 8, position: "right", color: C.ink, fontSize: 12,
               fontWeight: 600, formatter: (p: { value: number }) => `${p.value.toFixed(multiSeries ? 0 : 1)}%` },
      data: rows.map(r => ({
        value: r[col] ?? null, row: r, group: g,   // null: under HIDDEN_BASE people, no bar
        itemStyle: { color: !multiSeries && (r[col] ?? 0) === top && !isFiller(r.label) ? C.red : palette[si],
                     opacity: (g.bases[col] ?? g.base) < SMALL_BASE ? 0.55 : 1 },
      })),
    })),
  };
}

export function QuestionTable({ question, rows, group, columns, vs }: { question: Question; rows: Row[]; group: Group; columns: Column[]; vs: string }) {
  return <div className="table-wrap"><table className="data">
    <caption className="sr-only">{question.text}</caption>
    <thead><tr><th>Answer</th>{columns.map(c => <th key={c} className="num">{c}<small>n={(group.bases[c] ?? 0).toLocaleString("en-US")}</small></th>)}
      {columns.includes("Total") && <><th className="num">{vs.replace(/^the /, "").replace(/^\w/, c => c.toUpperCase())}</th><th className="num">Change</th></>}</tr></thead>
    <tbody>{rows.map(r => {
      const m = moveOf(r), sig = !!m?.sig;
      const d = m?.d ?? (r.Total ?? 0) - (r.prior ?? 0);   // the book's change, rounded once (moves.ts)
      return <tr key={r.label}><th scope="row">{r.label}</th>
        {columns.map(c => <td key={c} className={`num ${(group.bases[c] ?? 0) < SMALL_BASE ? "small" : ""}`}>{r[c] == null && (group.bases[c] ?? 0) > 0 ? HIDDEN_NOTE : pct(r[c])}</td>)}
        {columns.includes("Total") && <><td className="num muted">{pct(r.prior)}</td>
          <td className={`num ${r.prior == null || r.flags.includes("wording_changed_prior") || r.flags.includes("base_changed_prior") ? "muted" : direction(d)}`}>{r.flags.includes("wording_changed_prior") ? "question changed" : r.flags.includes("base_changed_prior") ? "base changed" : r.prior == null ? "–" : pts(d)}</td></>}
      </tr>;
    })}</tbody>
  </table></div>;
}
