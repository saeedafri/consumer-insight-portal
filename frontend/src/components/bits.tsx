// Small shared pieces: base note, change chip, states, section card, source line, Market filter choices, undo bar.
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { allowed, useMe } from "../api";
import type { Wave } from "../api";
import type { Format } from "../csv";
import type { Move } from "../moves";
import { direction, fmtDate, pts, SMALL_BASE } from "../stats";
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip";
import { ChevronDown, Inbox } from "lucide-react";

/** A question as people read it: "Q3", its place in the survey. The survey's own code (BD1, LX5RA8OE), which the data
 *  team matches against Forsta, shows on hover. Used wherever a screen names a question. */
export function QuestionCode({ q }: { q: { id: string; number?: string } }) {
  return <code title={`Survey code ${q.id}`}>{q.number ?? q.id}</code>;
}

export function BaseNote({ base, label = "base" }: { base: number; label?: string }) {
  const content = (
    <span className={`base ${base < SMALL_BASE ? "small" : ""}`}>
      {label} n={base.toLocaleString("en-US")}{base < SMALL_BASE ? " · small" : ""}
    </span>
  );
  if (base < SMALL_BASE) {
    return (
      <Tooltip>
        <TooltipTrigger render={content} />
        <TooltipContent side="top">Small base (n &lt; 50): sample estimates carry wider margins of error</TooltipContent>
      </Tooltip>
    );
  }
  return content;
}

/** What "significant" means wherever a change is called one (moves.ts). */
export const SIG_RULE = "Significant: survives the correction for testing every answer of this wave at once (two-proportion z-test, Benjamini–Hochberg, 5 % false discoveries)";

/** Change vs the comparison wave. Red only when the wave's one significance rule (moves.ts) calls it significant. */
export function Change({ now, before, label, routing, move }:
  { now?: number; before: number | null; label: string; routing?: boolean; move?: Move }) {
  if (now == null) return null;
  if (routing) {
    return (
      <Tooltip>
        <TooltipTrigger render={<span className="chip warn">{label}: base changed</span>} />
        <TooltipContent side="top">Who was asked this question changed, so the two numbers are not comparable</TooltipContent>
      </Tooltip>
    );
  }
  if (before == null) return <span className="chip none">{label}: –</span>;
  const d = move?.d ?? now - before;   // the book's change, rounded once from the counts (moves.ts), not 1-dp − 1-dp
  const sig = !!move?.sig;
  const chip = (
    <span className={`chip ${sig ? "sig" : "flat"} ${direction(d)}`}>
      <span className="nowrap">{Math.abs(d) < 0.05 ? "no change" : `${d > 0 ? "▲" : "▼"} ${pts(d).replace(/^[+−]/, "")}`}</span> <small>{label}</small>
    </span>
  );
  return (
    <Tooltip>
      <TooltipTrigger render={chip} />
      <TooltipContent side="top">
        {sig ? SIG_RULE : move?.testable ? "Not significant once corrected for testing every answer of this wave (Benjamini–Hochberg)"
          : move?.weighted ? "Not tested: significance is tested on the unweighted figures; switch weighting off to see it"
          : "Not tested: fewer than 30 people on one side, or the question changed"}
      </TooltipContent>
    </Tooltip>
  );
}

/** A titled box. `fold`: its head opens and closes it (native <details>, starts open), as every box on the Logs page does
 *  so an admin keeps only what they need in view (21 Nov 2026). */
export function Card({ title, sub, aside, children, className = "", as = "h2", fold = false, id }:
  { title?: ReactNode; sub?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; as?: "h1" | "h2" | "h3"; fold?: boolean; id?: string }) {
  const Heading = as;
  const head = <div><Heading>{title}</Heading>{sub && <p className="sub">{sub}</p>}</div>;
  if (fold) return <details id={id} className={`card fold ${className}`} open>
    <summary className="card-head">{head}<span className="head-actions">{aside}<ChevronDown className="fold-mark" size={18} aria-hidden="true" /></span></summary>
    {children}
  </details>;
  return <section id={id} className={`card ${className}`}>
    {(title || aside) && <header className="card-head">{head}{aside}</header>}
    {children}
  </section>;
}

export function Loading({ what = "data" }: { what?: string }) {
  return <div className="state" role="status"><span className="spinner" aria-hidden /> Loading {what}…</div>;
}

/** A grey block the size of what is coming, so nothing jumps when it arrives (shimmer off under reduced motion). */
export function Skeleton({ height, width = "100%", className = "", label }: { height: number | string; width?: number | string; className?: string; label?: string }) {
  return <div className={`skel ${className}`} style={{ height, width }} {...(label ? { role: "status" } : { "aria-hidden": true })}>
    {label && <span className="sr-only">Loading {label}…</span>}
  </div>;
}

const SkeletonHead = () => <div className="page-head"><div style={{ flex: 1 }}><Skeleton height={34} width="min(620px, 90%)" /><Skeleton height={16} width="min(480px, 70%)" className="skel-line" /></div></div>;

/** The layout of a main screen while its data loads: the same boxes at the same sizes as the real page. */
export function SkeletonScreen({ kind }: { kind: "page" | "library" | "overview" | "question" }) {
  const body = {
    page: <SkeletonHead />,
    library: <><SkeletonHead /><div className="hero"><Skeleton height={232} className="card" /><div className="grid g2">{Array.from({ length: 4 }, (_, i) => <Skeleton key={i} height={132} className="card" />)}</div></div>
      <div className="card">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} height={40} className="skel-line" />)}</div></>,
    overview: <><SkeletonHead /><Skeleton height={236} className="glance-block" />
      <div className="grid g5" style={{ marginBottom: 16 }}>{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} height={148} className="card" />)}</div>
      <div className="grid g3"><Skeleton height={360} className="card span2" /><Skeleton height={360} className="card" /></div></>,
    question: <div className="split"><Skeleton height="min(640px, calc(100vh - 100px))" className="qnav" />
      <div className="stack"><Skeleton height={176} className="card" /><Skeleton height={460} className="card" /></div></div>,
  }[kind];
  return <div role="status" aria-busy="true"><span className="sr-only">Loading…</span>{body}</div>;
}

export function Failure({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  const missing = /no such|not found|^404/i.test(message);   // a refresh cannot bring back what does not exist
  return (
    <div className="state error" role="alert">
      <p style={{ margin: "0 0 12px", fontWeight: 600 }}>Could not load: {message}</p>
      {!missing && <button className="btn" onClick={() => window.location.reload()}>Refresh to try again</button>}{" "}
      <Link className="btn" to="/library">Back to the survey library</Link>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="state empty-hero"><span className="empty-icon" aria-hidden="true"><Inbox size={26} strokeWidth={1.8} /></span><p>{children}</p></div>;
}


/** A count as people read it ("1,193"), or "–" when there is none. */
export const count = (value: number | null | undefined) => value == null ? "–" : value.toLocaleString("en-US");
/** The date part of a time or date ("Nov 2, 2026"), or "–". */
export const day = (iso: string | null | undefined) => iso ? fmtDate(iso.slice(0, 10)) : "–";

// ---- Times: a 12-hour clock with AM/PM and the zone's name ----------------------------------------------------------
// The Logs page shows India time (ist); every other page the viewer's own zone, which their browser already knows
// (local): no address lookup, nothing sent to the server. Server times are UTC ("2026-11-07 09:05:11", "…T08:52", "…Z").
const FULL: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" };
const NO_YEAR: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" };
const zoneNames = new Map<string, string>();

/** "IST", "EST", "CET", else "GMT+4": each English names different zones (only Indian English says IST). */
function zoneName(at: Date, zone?: string) {
  const key = `${zone}|${at.getUTCFullYear()}-${at.getUTCMonth()}`;   // summer and winter time differ by month
  let name = zoneNames.get(key);
  if (name == null) {
    const named = ["en-US", "en-IN", "en-GB"].map(language => new Intl.DateTimeFormat(language, { timeZone: zone, timeZoneName: "short" })
      .formatToParts(at).find(part => part.type === "timeZoneName")?.value ?? "");
    name = named.find(n => !/^GMT[+-]/.test(n)) ?? named[0];
    zoneNames.set(key, name);
  }
  return name;
}

/** A time as people say it, in `zone` (undefined: the viewer's own): "7 Nov 2026, 8:20 PM IST". */
export function clock(when: string | null | undefined, zone?: string, parts: Intl.DateTimeFormatOptions = FULL) {
  if (!when) return "–";
  const at = new Date(/Z$|[+-]\d\d:?\d\d$/.test(when) ? when : `${when.replace(" ", "T")}Z`);
  if (Number.isNaN(at.getTime())) return when;
  return `${at.toLocaleString("en-GB", { timeZone: zone, hour12: true, ...parts }).replace(/\b(am|pm)\b/, x => x.toUpperCase())} ${zoneName(at, zone)}`;
}
/** India time, for the Logs page (the admin team works in India): "7 Nov 2026, 2:35 PM IST". */
export const ist = (utc: string | null | undefined, withYear = true) => clock(utc, "Asia/Kolkata", withYear ? FULL : NO_YEAR);
/** The viewer's own time, for every other page: "7 Nov 2026, 9:05 AM EST" in New York, "… 7:35 PM IST" in India. */
export const local = (utc: string | null | undefined, parts: Intl.DateTimeFormatOptions = FULL) => clock(utc, undefined, parts);

/** The line competitors put under every chart (YouGov, OWID, Civiqs): who, when, how many, how tested. */
const PLATFORM = { forsta: "Forsta", qualtrics: "Qualtrics", surveymonkey: "SurveyMonkey", baidu: "Baidu QSS" };

/** Where a wave came from: platform, its source reference, and the fielding window when the platform recorded one. */
export function provenance(w?: Wave | null): string {
  if (!w?.platform) return "";
  const window = w.field_start && w.field_end ? ` · in field ${local(w.field_start)} – ${local(w.field_end)}` : "";
  return `${PLATFORM[w.platform]} ${w.source_ref ?? ""}${window}`.trim();
}

/** The weekly surveys' markets as the Market filters name them (Library, In store vs online, the databanks): a wave's
 *  country (cip_survey.country, US when empty). */
export const MARKETS: Record<string, string> = { US: "United States", CN: "China" };

/** A Market filter's choices: a market not in `available` (no data on this screen) is listed but cannot be chosen, saying why. */
export const marketOptions = (available: string[], missing = "not available") => Object.entries(MARKETS).map(([code, name]) =>
  available.includes(code) ? <option key={code} value={code}>{name}</option>
    : <option key={code} value={code} disabled>{name} ({missing})</option>);

/** Who the sample stands for: the wave's own population, else the tracker's universe, never a guess for other studies. */
export const population = (w: Wave) => w.population || (w.study_type === "tracker" ? "US adults 18+" : "Survey respondents");
const survey = (w: Wave) => (w.study_type !== "tracker" ? `Coresight Research · ${w.title}`
  : `Coresight Research ${w.survey_family === "CSI-CN" ? "China" : "US"} Consumer Survey`);
const weighting = (w: Wave) => (w.weighting && !/^(none|unweighted)$/i.test(w.weighting) ? `weighted (${w.weighting})` : "unweighted");
const partial = (w: Wave) => (w.in_field ? " · still in field: partial results" : "");

/** "Oct 26": a day without its year (a chip's "vs Oct 26", a databank picker's week range). */
export const shortDay = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
/** Whether What changed has anything to show: an earlier wave or a loaded wave a year earlier. An ad hoc study run once
 *  has neither, and its What changed read "0 of 0 answers tested" (Back-to-school 2026, the business team, 29 Nov 2026). */
export const hasComparison = (w: Wave) => !!w.prior_survey_id || w.ly_status === "loaded";

/** How this wave compares: a weekly tracker's previous wave is last week, or its day ("Oct 26") when that was more than a
 *  week earlier (China 9 Nov 2026 against 26 Oct: no survey on 2 Nov); other studies have a previous wave. The day is
 *  short, as Home's cards write it (etl/glance.py compare_label): "vs the survey of Oct 26, 2026" ran out of the
 *  Overview cards (29 Nov 2026). `waves`: the survey list (useWaves), to find the previous wave's date. */
export const compared = (w: Wave, waves: Wave[] = []) => {
  if (w.study_type !== "tracker") return { prior: "the previous wave", Prior: "Previous wave", ly: "last year" };
  const before = waves.find(x => x.survey_id === w.prior_survey_id);
  const days = before ? (Date.parse(w.wave_date) - Date.parse(before.wave_date)) / 86_400_000 : 7;
  return days <= 8 ? { prior: "last week", Prior: "Last week", ly: "the same week last year" }
    : { prior: shortDay(before!.wave_date), Prior: `Survey of ${shortDay(before!.wave_date)}`, ly: "the same week last year" };
};

export function SourceLine({ wave, base, asked, extra, from }: { wave: string; base: string; asked?: string | null; extra?: string; from: Wave }) {
  const origin = provenance(from);
  return <p className="source-line">
    Source: {survey(from)} · {population(from)} · fielded week of {wave} · {asked ? `asked of ${asked} · ` : ""}{base} · {weighting(from)}{partial(from)} · tested at 95 %{extra ? ` · ${extra}` : ""}
    {" · "}<Link to="/methodology">Methodology</Link>
    {origin && <><br />Data: {origin}</>}
  </p>;
}

/** The same source line as text, for a PNG footer and every download's notes. */
export const sourceText = (from: Wave, wave: string, base: string) =>
  `Source: ${survey(from)} · ${population(from)} · fielded week of ${wave} · ${base} · ${weighting(from)}${partial(from)}`
  + `${from.platform ? ` · ${provenance(from)}` : ""} · methodology: ${location.origin}/methodology`;

export function IconDownload() {
  return <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z" fill="currentColor"/></svg>;
}

export function IconLink() {
  return <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1zM8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z" fill="currentColor"/></svg>;
}

export async function copyLink(button: HTMLButtonElement) {
  const target = button.querySelector("span") || button;
  const original = target.textContent;
  try {
    await navigator.clipboard.writeText(location.href);
    target.textContent = "Link copied";
  } catch {
    target.textContent = "Copy the address bar";
  }
  setTimeout(() => { target.textContent = original; }, 1800);
}

/** A small menu on native <details>: Escape or a click elsewhere closes it (Shell's closeDropdowns); `keep` leaves it
 *  open after a choice. */
export function Menu({ label, icon, children, keep = false, name, className = "" }:
  { label: string; icon?: ReactNode; children: ReactNode; keep?: boolean; name?: string; className?: string }) {
  const menu = useRef<HTMLDetailsElement>(null);
  return <details ref={menu} className={`menu ${className}`}>
    <summary className="btn" aria-label={icon && !label ? name ?? "More actions" : undefined} title={name}>{icon}{label}{label && <span aria-hidden className="caret">▾</span>}</summary>
    <div className="menu-list" onClick={e => { if (!keep && (e.target as HTMLElement).closest("button, a")) menu.current!.open = false; }}>{children}</div>
  </details>;
}

/** CSV, Excel, PowerPoint (and the chart as PNG) of the same table under one Export menu, and Pin to a board:
 *  every download on every screen carries the same rows and notes. */
/** The Export menu (CSV, Excel, PowerPoint, PNG) and Pin. deck={false}: no PowerPoint, for a workbook of many tabs
 *  (csv.ts downloadBook), whose slides would chart a few columns of each tab only. view: the same screen's one view
 *  (the tab or week on screen) as Excel or CSV too, beside the whole workbook (the business team, 27 Nov 2026). */
export function ExportButtons({ onExport, png, pin = true, deck = true, view }: { onExport: (format: Format) => unknown; png?: () => unknown;
  pin?: boolean; deck?: boolean; view?: { whole: string; one: string; onExport: (format: Format) => unknown } }) {
  const me = useMe().data;
  const [note, setNote] = useState("");
  const run = (format: Format, build = onExport) => { setNote(""); void Promise.resolve().then(() => build(format)).catch((e: Error) => setNote(e.message)); };
  const files = allowed(me, "export");
  const canPin = pin && allowed(me, "boards");
  if (!files && !png && !canPin) return null;
  return <div className="head-actions export" role="group" aria-label="Download">
    {(files || png) && <Menu label="Export" icon={<IconDownload />}>
      {files && ([["csv", "CSV"], ["xlsx", "Excel"], ["pptx", "PowerPoint"]] as const).filter(([format]) => deck || format !== "pptx").map(([format, label]) => {
        const whole = format !== "pptx" && view?.whole;   // a slide is always the table on screen
        return <button key={format} onClick={() => run(format)} aria-label={`Download ${whole || "this table"} as ${label}`}>{whole ? `${label}: ${whole}` : label}</button>;
      })}
      {files && view && ([["csv", "CSV"], ["xlsx", "Excel"]] as const).map(([format, label]) =>
        <button key={`one-${format}`} onClick={() => run(format, view.onExport)} aria-label={`Download ${view.one} only as ${label}`}>{label}: {view.one} only</button>)}
      {png && <button onClick={() => void png()} aria-label="Download the chart as a PNG image (light theme, with the source line)">PNG image</button>}
    </Menu>}
    {canPin && <button className="btn" onClick={() => run("board")} aria-label="Pin this table, as it is now, to a board you can share and download as a deck">
      <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path fill="currentColor" d="M16 3l5 5-3 1-4 4 1 5-2 2-4-4-5 5-1-1 5-5-4-4 2-2 5 1 4-4z" /></svg> Pin
    </button>}
    {note && <span className="muted" role="alert" style={{ alignSelf: "center", padding: "0 8px" }}>{note}</span>}
  </div>;
}

type Pending = { what: string; run: () => Promise<unknown>; undo?: () => void };
const WAIT = 6000;

/** A delete that can be taken back: the screen hides the thing now, and the request goes out after a few seconds
 *  unless Undo is pressed in the bar the shell shows (UndoBar). Leaving the page before then keeps the thing. */
export const deleteLater = (pending: Pending) => void window.dispatchEvent(new CustomEvent<Pending>("cip:undo", { detail: pending }));

export function UndoBar() {
  const [pending, setPending] = useState<Pending | null>(null);
  const [error, setError] = useState("");
  const timer = useRef(0), current = useRef<Pending | null>(null);
  useEffect(() => {
    const go = (p: Pending) => void p.run().catch((e: Error) => { p.undo?.(); setError(`Could not delete ${p.what}: ${e.message}`); });
    const add = (e: Event) => {
      if (current.current) { clearTimeout(timer.current); go(current.current); }   // a second delete sends the first
      const p = (e as CustomEvent<Pending>).detail;
      current.current = p; setPending(p); setError("");
      timer.current = window.setTimeout(() => { current.current = null; setPending(null); go(p); }, WAIT);
    };
    window.addEventListener("cip:undo", add);
    return () => window.removeEventListener("cip:undo", add);
  }, []);
  const undo = () => { clearTimeout(timer.current); current.current?.undo?.(); current.current = null; setPending(null); };
  if (!pending && !error) return null;
  return <div className="undo-bar" role="status">
    {pending ? <>{pending.what} deleted. <button className="btn-chip" onClick={undo}>Undo</button></>
      : <>{error} <button className="btn-chip" onClick={() => setError("")}>Dismiss</button></>}
  </div>;
}
