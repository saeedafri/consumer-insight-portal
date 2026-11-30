// A line chart's Table view (the business team, 30 Nov 2026: "few people might want to check data week by week"): a
// Chart / Table switch above the chart, and the same figures as a table, a column a week (oldest left; the newest on the
// right, highlighted and scrolled into view; earlier weeks a scroll or a ‹ click away), a row a line. Wraps every line
// chart that has no table of its own: In store vs online and the weekly topic screens' trends (screens/Channels.tsx,
// Weekly.tsx), the Retailer databank's Week by week (Retailers.tsx), a tracker's headline figures (Trackers.tsx), a
// question's trend (Trends.tsx), the weekly report's sentiment charts (Report.tsx) and a sector's average spend
// (Sectors.tsx). The figures come from the screen, the same ones its chart and export use: nothing is computed here.
import { useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ChartLine, ChevronLeft, ChevronRight, Table2 } from "lucide-react";
import { fmtDate, pct, SMALL_BASE } from "../stats";
import { REDUCED_MOTION } from "../theme";
import { baseText } from "../weekly";

/** A line of the chart: its figure in each column (null: none that week) and, where the screen has them, its bases. */
export type Line = { name: string; color: string; values: (number | null | undefined)[]; bases?: (number | null | undefined)[] };

/** The chart, or its figures as a table. The chart stays mounted (hidden) under the table, so its PNG still downloads. */
export default function ChartTable({ dates, lines, head, format = pct, children }: { dates: (string | null)[]; lines: Line[];
  head: string; format?: (v: number | null) => string; children: ReactNode }) {
  const [table, setTable] = useState(false);
  return <>
    <div className="view-switch"><div className="seg" role="group" aria-label="Show as">
      <button type="button" aria-pressed={!table} onClick={() => setTable(false)}><ChartLine size={14} aria-hidden="true" />Chart</button>
      <button type="button" aria-pressed={table} onClick={() => setTable(true)}><Table2 size={14} aria-hidden="true" />Table</button>
    </div></div>
    <div hidden={table}>{children}</div>
    {table && <WeekTable dates={dates} lines={lines} head={head} format={format} />}
  </>;
}

/** The weeks as columns, scrolled to the newest on opening and whenever the weeks change (the observer reports once as
 *  it starts, which does the first scroll). A figure from fewer than
 *  SMALL_BASE people carries ⚠, as the charts' hovers warn; hovering a figure gives its base. */
function WeekTable({ dates, lines, head, format }: { dates: (string | null)[]; lines: Line[]; head: string; format: (v: number | null) => string }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [edge, setEdge] = useState({ first: true, last: true });   // scrolled to the oldest / to the newest week
  const measure = () => {
    const el = wrap.current!;
    setEdge({ first: el.scrollLeft < 1, last: el.scrollLeft + el.clientWidth >= el.scrollWidth - 1 });
  };
  useLayoutEffect(() => {
    const el = wrap.current!;
    const showNewest = () => { el.scrollLeft = el.scrollWidth; measure(); };
    // also when the card changes width (a phone turned, the left menu folded) or the table does (a longer answer
    // ticked on Trends), else the newest slides out of view
    const resize = new ResizeObserver(showNewest);
    resize.observe(el);
    resize.observe(el.firstElementChild!);
    return () => resize.disconnect();
  }, [dates.join()]);
  const scroll = (way: number) => wrap.current!.scrollBy({ left: way * wrap.current!.clientWidth * 0.8, behavior: REDUCED_MOTION ? "auto" : "smooth" });
  const newest = dates.length - 1;
  return <>
    <div className="table-wrap week-table" ref={wrap} onScroll={measure}><table className="data">
      <thead><tr><th scope="col">{head}</th>{dates.map((d, i) => <th key={i} scope="col" className={i === newest ? "num latest" : "num"}>{d ? fmtDate(d) : "–"}</th>)}</tr></thead>
      <tbody>{lines.map((line, k) => <tr key={k}>
        <th scope="row"><i style={{ background: line.color }} aria-hidden="true" />{line.name}</th>
        {dates.map((_, i) => {
          const n = line.bases?.[i];
          return <td key={i} className={i === newest ? "num latest" : "num"} style={i === newest ? { "--line": line.color } as React.CSSProperties : undefined} title={line.bases ? baseText(n) : undefined}>
            {format(line.values[i] ?? null)}{n != null && n < SMALL_BASE && <span role="img" aria-label="small base, read with caution"> ⚠</span>}</td>;
        })}
      </tr>)}</tbody>
    </table></div>
    {!(edge.first && edge.last) && <div className="week-table-foot">
      <span className="muted">Scroll sideways to see earlier weeks</span>
      <span><button type="button" className="btn" aria-label="Earlier weeks" aria-disabled={edge.first} onClick={() => scroll(-1)}><ChevronLeft size={16} aria-hidden="true" /></button>
        <button type="button" className="btn" aria-label="Later weeks" aria-disabled={edge.last} onClick={() => scroll(1)}><ChevronRight size={16} aria-hidden="true" /></button></span>
    </div>}
  </>;
}
