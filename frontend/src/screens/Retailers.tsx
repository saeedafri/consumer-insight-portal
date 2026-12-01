// The retailer databank (/app/retailers): one retailer or retailers side by side, from the weekly tracker since Jul 2025.
// Its two sector views, one sector or two sectors with any of their retailers, are drawn by RetailViews here but shown
// on the Sector databank (screens/Sectors.tsx), so retailer items sit under Retailer and sector items under Sector (the
// business team, 29 Nov 2026); an old /retailers?view=sector link opens them there. Every count is built by the ETL when data is published
// (etl/retailers.py → api/v1/retailers.json.gz: counts per week; rules in config/retailers.yml and config/sectors.yml);
// this screen only adds up the weeks chosen (one, or several) and draws: first a row of cards (rank or leader, the
// generation and income most shoppers are in, how positive people feel; the research team's call of 23 Nov 2026 and
// their mock-ups of 24 Nov: one retailer under its name, several as a line each, name left and figure right), each
// scrolling to its chart. Only weeks in which every chosen retailer was asked can be chosen, so a comparison is always
// like for like. Opened from the left menu (Core research → Retailer databank); the view, sectors, retailers and weeks
// are kept in the address, so a link opens the same comparison. The Market filter (US, China) lists China but cannot
// choose it: China's weekly survey asks no retailer questions.
import { Fragment } from "react";
import type { ReactNode } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { isFiller, useRetailers } from "../api";
import type { RetailMarket, Retailers as Data } from "../api";
import ChartTable from "../components/ChartTable";
import EChart from "../components/EChart";
import { FigureCard } from "../components/Glance";
import { Card, Empty, ExportButtons, Failure, marketOptions, shortDay, Skeleton } from "../components/bits";
import { downloadTable } from "../csv";
import { fmtDate } from "../stats";
import { C } from "../theme";
import { baseText } from "../weekly";

type Mode = "retailer" | "retailers" | "sector" | "sectors";
const RETAILER_VIEWS: [Mode, string][] = [["retailer", "Retailer"], ["retailers", "Compare retailers"]];
/** Why a kind of group is not known for the chosen weeks (etl/retailers.py profile: null). */
const unknown = (dim: string) => dim === "generation"
  ? "not known for these weeks: until 27 Oct 2025 age was asked in bands, and 18-29 spans Gen Z and Millennials" : "not known for these weeks";
const TITLES: Record<string, string> = { gender: "Gender", generation: "Generation", income: "Annual household income", region: "Region", area: "Area" };
const pct = (v: number | null | undefined) => v == null ? "–" : `${v.toFixed(1)}%`;
const share = (n: number | null | undefined, of: number) => n != null && of ? Math.round(1000 * n / of) / 10 : null;
const keyOf = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/g, "");
/** A series' colour, the same on every chart of the page (the chart theme's order: red first, then the blues). */
const colour = (i: number) => [C.redLine, C.s1, C.s2, C.s3, C.other][Math.min(i, 4)];

/** One side of the page: a market (the weekly retailers or a sector), the retailers chosen in it, and its weeks. */
type Side = { market: RetailMarket; picked: RetailMarket["retailers"]; valid: number[]; weeks: number[]; param: string };
/** A line on every chart: a retailer's counts over the side's chosen weeks, as a share of the side's base. */
type Series = { label: string; counts: (number | null)[]; base: number; side: number };

/** A sector's shoppers as titles say it ("department store shoppers", config/sectors.yml buyers); an older file: from its base. */
const shoppersOf = (market: RetailMarket) => market.shoppers ?? market.base.replace(/ asked$/, "");

/** Counts added over weeks: a retailer's (missing weeks count nothing) or any per-week list. A group a week cannot tell
 *  (null: Gen Z while age was asked in bands, until 27 Oct 2025) stays unknown over any weeks that include it. */
const sum = (rows: ((number | null)[] | undefined)[]) =>
  rows.reduce<(number | null)[]>((t, r) => r ? r.map((v, i) => v == null || t[i] === null ? null : v + (t[i] ?? 0)) : t, []);

/** The weeks the address names for this side, else the newest `pool` valid weeks (several) or the newest (one). */
function chosenWeeks(param: string | null, valid: number[], data: Data, several: boolean): number[] {
  const ids = new Set((param ?? "").split(",").filter(Boolean));
  const named = valid.filter(w => ids.has(String(data.weeks[w].survey_id)));
  if (named.length) return several ? named : named.slice(-1);
  return several ? valid.slice(-data.pool) : valid.slice(-1);
}

/** The Retailer databank page: its two views. A sector view's link (before 29 Nov 2026) opens on the Sector databank. */
export default function Retailers() {
  const [params] = useSearchParams();
  const view = params.get("view");
  if (view === "sector" || view === "sectors") return <Navigate to={`/sectors?${params}`} replace />;
  const mode = RETAILER_VIEWS.find(([m]) => m === view)?.[0] ?? "retailers";
  return <div className="stack">
    <div className="page-head"><div>
      <h1>Retailer databank</h1>
      <p className="lede">Compare retailers side by side to explore shopping activity, shopper demographics and consumer sentiment. Sectors and their
        retailers are in the Sector databank.</p>
    </div>
      <ViewSwitch views={RETAILER_VIEWS} mode={mode} />
    </div>
    <RetailViews mode={mode} />
  </div>;
}

/** A databank page's view buttons (here and screens/Sectors.tsx): a view opens on its own defaults, its sectors,
 *  retailers and weeks cleared; One week / Several weeks is kept. An empty view name is the page's first view. */
export function ViewSwitch({ views, mode }: { views: [string, string][]; mode: string }) {
  const [, setParams] = useSearchParams();
  const open = (view: string) => setParams(p => {
    const next = new URLSearchParams();
    if (view) next.set("view", view);
    if (p.get("one")) next.set("one", p.get("one")!);
    return next;
  }, { replace: true });
  return <div className="seg" role="group" aria-label="View">{views.map(([m, label]) =>
    <button key={m} aria-pressed={m === mode} onClick={() => open(m)}>{label}</button>)}</div>;
}

/** One view's filters and figures (Retailer, Compare retailers, Sector or Compare sectors), under its page's head. */
export function RetailViews({ mode }: { mode: Mode }) {
  const { data, isLoading, error } = useRetailers();
  const [params, setParams] = useSearchParams();
  if (isLoading) return <Skeleton height={420} className="card" label="the databank" />;
  if ((error as { status?: number } | null)?.status === 404) return <Empty>The retailer databank has not been published yet.</Empty>;
  if (error || !data) return <Failure error={error} />;
  if (!data.markets.length || !data.weeks.length) return <Empty>No retailer questions published yet.</Empty>;
  const set = (changes: Record<string, string | null>) => setParams(p => {
    for (const [k, v] of Object.entries(changes)) v == null ? p.delete(k) : p.set(k, v);
    return p;
  }, { replace: true });
  const several = params.get("one") !== "1";
  const sectors = data.markets.filter(m => m.sector);
  const weekly = data.markets.find(m => !m.sector) ?? data.markets[0];
  const sideCount = mode === "sectors" ? 2 : 1;
  const sides: Side[] = Array.from({ length: sideCount }, (_, s) => {
    const suffix = s ? "2" : "";
    const pool = mode === "sector" || mode === "sectors" ? sectors : data.markets;
    const fallback = mode === "sectors" ? sectors[s] ?? sectors[0] : mode === "sector" ? sectors[0] : weekly;
    const market = pool.find(m => m.name === params.get(`m${suffix}`)) ?? fallback;
    const wanted = (params.get(`r${suffix}`) ?? (mode === "retailers" ? "Walmart,Costco" : mode === "retailer" ? "Walmart" : "")).split(",").map(keyOf);
    let picked = market.retailers.filter(r => wanted.includes(keyOf(r.name)));
    if (mode === "retailer") picked = picked.slice(0, 1);
    if (!picked.length && mode !== "sector" && mode !== "sectors") picked = market.retailers.slice(0, mode === "retailer" ? 1 : 2);
    if (!picked.length) picked = market.retailers.slice(0, 3);
    const valid = market.weeks.filter(w => picked.every(r => r.weeks[String(w)]));   // every chosen retailer asked
    return { market, picked, valid, weeks: chosenWeeks(params.get(`w${suffix}`), valid, data, several), param: suffix };
  });
  const series: Series[] = sides.flatMap((side, s) => {
    const at = side.weeks.map(w => side.market.weeks.indexOf(w));
    const base = at.reduce((t, i) => t + side.market.asked[i], 0);
    return side.picked.map(r => ({ label: sideCount > 1 ? `${r.name} (${side.market.name})` : r.name,
                                   counts: sum(side.weeks.map(w => r.weeks[String(w)])), base, side: s }));
  });
  const ready = sides.every(s => s.weeks.length);
  const two = sides.length > 1;
  const market = <label className="market"><span>Market</span><select defaultValue="US">{marketOptions(["US"], "no retailer questions")}</select></label>;
  const weeks = <div className="seg small" role="group" aria-label="Weeks">
    <button aria-pressed={!several} onClick={() => set({ one: "1", w: null, w2: null })}>One week</button>
    <button aria-pressed={several} onClick={() => set({ one: null, w: null, w2: null })}>Several weeks</button>
  </div>;
  return <>
    {/* Compare sectors: the market and the weeks switch apply to both sides, so they sit above two named panels (Sector A,
        Sector B) with the same rows; one bar of seven fields wrapped the two sides into each other (29 Nov 2026) */}
    <section className={`card retail-bar${two ? " two" : ""}`} aria-label="Choose what to show">
      {two && <div className="retail-head">{market}{weeks}</div>}
      {sides.map((side, s) => <Fragment key={s}>
        {s > 0 && <span className="vs" aria-hidden="true">vs</span>}
        <Chooser data={data} side={side} mode={mode} markets={mode === "sector" || mode === "sectors" ? sectors : data.markets} several={several} set={set}
                 title={two ? `Sector ${"AB"[s]}` : undefined} colour={colour(s)}>{!two && !s && market}</Chooser>
      </Fragment>)}
      {!two && weeks}
      {two && ready && <p className="retail-reading">Comparing what <b>{shoppersOf(sides[0].market)}</b> bought from {list(sides[0].picked)} ({weekSpan(data, sides[0].weeks)}) with
        what <b>{shoppersOf(sides[1].market)}</b> bought from {list(sides[1].picked)} ({weekSpan(data, sides[1].weeks)}). Each sector is asked in its own
        weeks, about every 12 weeks, so each side has its own.</p>}
    </section>

    {!ready ? <Empty>The chosen retailers were never asked in the same week. Choose others, or compare them by sector.</Empty> : <>
      <Highlights data={data} sides={sides} series={series} mode={mode} />
      {(mode === "sector" || mode === "sectors") && <SectorOverview data={data} sides={sides} />}
      <Reach data={data} sides={sides} series={series} />
      {mode === "retailer" && <Everywhere data={data} name={sides[0].picked[0]?.name ?? ""} />}
      <ShopperProfile data={data} sides={sides} series={series} />
      <Sentiment data={data} sides={sides} />
      <p className="source-line">Source: Coresight Research US Consumer Survey, weekly tracker. {sides.map(s =>
        `${s.market.name}: ${weekSpan(data, s.weeks)}, base ${s.market.base}`).join("; ")}. Unweighted. Shopper profiles shown from
        {" "}{data.min_buyers} shoppers; groups do not add to 100% where people preferred not to say.</p>
    </>}
  </>;
}

const list = (picked: Side["picked"]) => new Intl.ListFormat("en-GB").format(picked.map(r => r.name));
/** The weeks in a picker's box, short enough for one line beside the other fields: "4 weeks: Nov 2 – Nov 23, 2026". */
const weekRange = (data: Data, weeks: number[]) => {
  const [first, last] = [data.weeks[weeks[0]].date, data.weeks[weeks[weeks.length - 1]].date];
  return weeks.length === 1 ? fmtDate(last) : `${weeks.length} weeks: ${first.slice(0, 4) === last.slice(0, 4) ? shortDay(first) : fmtDate(first)} – ${fmtDate(last)}`;
};
const weekSpan = (data: Data, weeks: number[]) => weeks.length === 1 ? `week of ${fmtDate(data.weeks[weeks[0]].date)}`
  : `${weeks.length} weeks, ${fmtDate(data.weeks[weeks[0]].date)} to ${fmtDate(data.weeks[weeks[weeks.length - 1]].date)}`;

/** Everyone asked in `weeks` (all adults), by group. */
const adults = (data: Data, weeks: number[]) =>
  ({ label: "All respondents", counts: sum(weeks.map(w => data.weeks[w].profile)), n: weeks.reduce((t, w) => t + data.weeks[w].n, 0) });

/** The group a side's shoppers are set against: all adults over its weeks, or a sector's own shoppers. */
function reference(data: Data, side: Side) {
  if (!side.market.sector) return adults(data, side.weeks);
  const at = side.weeks.map(w => side.market.weeks.indexOf(w));
  const shoppers = shoppersOf(side.market);
  return { label: shoppers === "adults" ? "All respondents" : `All ${shoppers}`, counts: sum(at.map(i => side.market.buyers[i])), n: at.reduce((t, i) => t + side.market.asked[i], 0) };
}

/** A retailer's sentiment figure, the newest up to its side's last chosen week (else the oldest): [date, positive, asked,
 *  sector]. In a sector, from that sector's own grid; in the weekly retailers, from the grid that asked the most people
 *  about it (Walmart: the mass merchants grid's 294, not the footwear grid's 58 footwear buyers a week later). */
const feeling = (data: Data, side: Side, r: RetailMarket["retailers"][number]) => {
  const own = (r.sentiment ?? []).filter(f => !side.market.sector || f[3] === side.market.name);
  const last = data.weeks[side.weeks[side.weeks.length - 1]].date;
  const newest = [...new Map(own.filter(([d]) => d <= last).map(f => [f[3], f])).values()];   // each grid's newest: the list is oldest first
  return newest.sort((a, b) => b[2] - a[2])[0] ?? own[0] ?? null;
};

/** A side's retailers asked in its chosen weeks, by their share of shoppers over those weeks, highest first: each over
 *  only the weeks it was asked, so a retailer added to the list later is not ranked down for the weeks before, and one
 *  not asked at all is not counted (Foot Locker was "#3 of 30" with 22 asked). v: % of those asked. */
const ranking = (side: Side) => side.market.retailers.filter(r => side.weeks.some(w => r.weeks[String(w)])).map(r => {
  const asked = side.weeks.filter(w => r.weeks[String(w)]);
  const base = asked.reduce((t, w) => t + side.market.asked[side.market.weeks.indexOf(w)], 0);
  return { name: r.name, v: share(sum(asked.map(w => r.weeks[String(w)]))[0] ?? 0, base) ?? 0 };
}).sort((a, b) => b.v - a.v);

/** The research team's cards over the chosen weeks: where each retailer ranks in its market (a sector: who leads it),
 *  the generation and the household income that shop there the most (against all adults, or the sector's shoppers), and
 *  how positive people feel. One line per retailer (or sector) when several are shown; a card scrolls to its chart. */
function Highlights({ data, sides, series, mode }: { data: Data; sides: Side[]; series: Series[]; mode: Mode }) {
  const dims = Object.keys(data.groups);
  const start = (dim: string) => dims.slice(0, dims.indexOf(dim)).reduce((t, d) => t + data.groups[d].length, 0);   // where a kind of group's counts begin
  type People = { counts: (number | null)[]; n: number; from: number };   // counts of each group from `from`, of n people
  /** the group of `dim` that shops the most: the highest share of `shoppers` ÷ share of `base` (all adults, or the sector's
   *  shoppers), with both shares. Not the biggest group: Costco's was $50K-$99K, 31.4% of its shoppers and 31.5% of adults,
   *  while $100K-$149K are 24.6% of them and 14.6% of adults (the E2E check of 28 Nov 2026). */
  const most = (dim: string, shoppers: People, base: { label: string; counts: (number | null)[]; n: number }) => {
    if (shoppers.n < data.min_buyers) return { value: "–", note: `fewer than ${data.min_buyers} shoppers: choose more weeks` };
    if (base.counts[start(dim)] === null) return { value: "–", note: unknown(dim) };
    const top = data.groups[dim]?.map((group, i) => ({ group, mine: shoppers.counts[shoppers.from + start(dim) + i] ?? 0, theirs: base.counts[start(dim) + i] ?? 0 }))
      .filter(g => !isFiller(g.group) && g.theirs).sort((a, b) => b.mine / b.theirs - a.mine / a.theirs)[0];
    if (!top || top.mine / shoppers.n <= top.theirs / base.n) return { value: "–", note: `no group stands out against ${base.label.toLowerCase()}` };   // mass merchants: every adult asked
    const [mine, theirs] = [pct(share(top.mine, shoppers.n)), pct(share(top.theirs, base.n))];
    if (mode === "retailer" || mode === "retailers") {
      const note = `${mine} of shoppers`;
      return { value: top.group, note, short: <>{top.group}<small>{note}</small></> };
    }
    return { value: top.group, short: `${top.group} · ${mine} vs ${theirs}`, note: `${mine} of shoppers vs ${theirs} of ${base.label.toLowerCase()}` };
  };
  type Line = { who: string; value: string; note: string; colour: string; short?: ReactNode };   // short: the value with its share, on a line
  const cards: { title: string; target: string; lines: Line[] }[] = [];
  if (mode === "sector" || mode === "sectors") {
    const lines = sides.map((side, s) => {
      const ranked = ranking(side);
      return { side, s, ranked, ref: reference(data, side) };
    });
    cards.push({ title: "Leading retailer", target: "sector-overview", lines: lines.map(({ side, s, ranked }) =>
      ({ who: side.market.name, value: ranked[0]?.name ?? "–", short: ranked[0] && `${ranked[0].name} · ${pct(ranked[0].v)}`,
         note: `${pct(ranked[0]?.v)} of ${side.market.base}`, colour: colour(s) })) });
    for (const [dim, title] of [["generation", "Generation that shops the most"], ["income", "Income group that shops the most"]] as const)
      cards.push({ title, target: "who-shops", lines: lines.map(({ side, s, ref }) =>
        ({ who: side.market.name, ...most(dim, { ...ref, from: 0 }, adults(data, side.weeks)), colour: colour(s) })) });
  } else {
    const offset = sides[0].market.sector ? 1 : 3;   // counts start after [shoppers] or [shoppers, food, nonfood]
    const shown = series.map((s, i) => {
      const side = sides[s.side], r = side.picked[i];   // one side here: series are its picks, in order
      return { s, i, side, r, ranked: ranking(side) };
    });
    const market = sides[0].market;   // one side in these views
    const rankTitle = market.sector ? `Market rank in ${market.name}` : `Market rank among ${market.name.toLowerCase()}`;
    cards.push({ title: rankTitle, target: "reach", lines: shown.map(({ s, i, ranked, r }) => {
      const at = ranked.findIndex(x => x.name === r.name), next = ranked[at === 0 ? 1 : 0];
      return { who: s.label, value: `#${at + 1} of ${ranked.length}`, colour: colour(i), note: "" };
    }) });
    for (const [dim, title] of [["generation", "Generation that shops the most"], ["income", "Income group that shops the most"]] as const)
      cards.push({ title, target: "who-shops", lines: shown.map(({ s, i }) =>
        ({ who: s.label, ...most(dim, { counts: s.counts, n: s.counts[0] ?? 0, from: offset }, reference(data, sides[0])), colour: colour(i) })) });
    const feelings = shown.map(({ s, i, side, r }) => ({ s, i, figure: feeling(data, side, r) }));
    if (feelings.some(x => x.figure)) cards.push({ title: "Shoppers who feel positive", target: "sentiment", lines: feelings.map(({ s, i, figure }) =>
      ({ who: s.label, value: figure ? pct(share(figure[1], figure[2])) : "not asked", colour: colour(i),
         note: figure ? `Very or somewhat positive · ${fmtDate(figure[0])} · ${baseText(figure[2])}` : market.sector ? `Not asked in the ${market.name.toLowerCase()} survey` : "No sector module asked about it" })) });
  }
  const go = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });   // a card's chart
  const compareRows = mode === "retailers" && series.length > 1;
  return <section aria-label="At a glance">
    {mode === "retailer" && <h2 className="glance-name">{series[0]?.label}</h2>}
    <div className={`grid g${Math.min(4, cards.length)}${compareRows ? " retailer-highlights" : ""}`}
         style={compareRows ? { "--retailer-count": series.length } as React.CSSProperties : undefined}>{cards.map((c, i) =>
      <FigureCard key={c.title} title={c.title} value={c.lines[0].value} note={c.lines[0].note} lead={i === 0} onClick={() => go(c.target)}>
        {c.lines.length > 1 ? <ul className="glance-lines">{c.lines.map(l =>
          <li key={l.who}><b style={{ color: l.colour }}>{l.who}</b><span>{l.short ?? l.value}</span></li>)}</ul> : undefined}
      </FigureCard>)}</div>
  </section>;
}

/** One side's controls: its sector, its retailers (one, or several to tick), and its weeks (one, or several to tick);
 *  `children` go first (the Market filter in the one-side views). With a `title` (Compare sectors) it is a named panel
 *  whose top edge has the side's colour, the colour its name has in the cards below. */
function Chooser({ data, side, mode, markets, several, set, title, colour, children }: { data: Data; side: Side; mode: Mode; markets: RetailMarket[];
  several: boolean; set: (c: Record<string, string | null>) => void; title?: string; colour: string; children?: ReactNode }) {
  const p = side.param;
  const names = side.picked.map(r => r.name);
  const toggle = (name: string) => {
    const next = names.includes(name) ? names.filter(n => n !== name) : [...names, name];
    set({ [`r${p}`]: next.join(",") || null, [`w${p}`]: null });
  };
  const ids = (weeks: number[]) => weeks.map(w => data.weeks[w].survey_id).join(",");
  const tickWeek = (w: number) => {
    const next = side.weeks.includes(w) ? side.weeks.filter(x => x !== w) : [...side.weeks, w].sort((a, b) => a - b);
    if (next.length) set({ [`w${p}`]: ids(next) });
  };
  return <div className={`retail-side${title ? " panel" : ""}`} role={title ? "group" : undefined} aria-label={title}
              style={title ? { "--side": colour } as React.CSSProperties : undefined}>
    {title && <div className="side-title"><i aria-hidden="true" />{title}</div>}
    {children}
    <label><span>Sector</span>
      <select value={side.market.name} onChange={e => set({ [`m${p}`]: e.target.value, [`r${p}`]: null, [`w${p}`]: null })}>
        {markets.map(m => <option key={m.name}>{m.name}</option>)}</select></label>
    {mode === "retailer"
      ? <label><span>Retailer</span><select value={names[0]} onChange={e => set({ [`r${p}`]: e.target.value, [`w${p}`]: null })}>
          {side.market.retailers.map(r => <option key={r.name}>{r.name}</option>)}</select></label>
      : <div className="pick-field"><span>Retailers</span><details className="picker"><summary aria-label={`Retailers: ${names.join(", ") || "none"}`} title={names.join(", ")}><span>{names.join(", ") || "None"}</span></summary>
          <div className="picker-list">{side.market.retailers.map(r =>
            <label key={r.name}><input type="checkbox" checked={names.includes(r.name)} onChange={() => toggle(r.name)} />{r.name}</label>)}</div>
        </details></div>}
    {several
      ? <div className="pick-field weeks"><span>Weeks</span><details className="picker"><summary aria-label={`Weeks: ${weekSpan(data, side.weeks)}`} title={weekSpan(data, side.weeks)}><span>{weekRange(data, side.weeks)}</span></summary>
          <div className="picker-quick">
            {[4, 13, 26].filter(n => n < side.valid.length).map(n => <button key={n} type="button" className="btn-chip" onClick={() => set({ [`w${p}`]: ids(side.valid.slice(-n)) })}>Last {n}</button>)}
            <button type="button" className="btn-chip" onClick={() => set({ [`w${p}`]: ids(side.valid) })}>All {side.valid.length}</button>
          </div>
          <div className="picker-list">{[...side.valid].reverse().map(w =>
            <label key={w}><input type="checkbox" checked={side.weeks.includes(w)} onChange={() => tickWeek(w)} />{fmtDate(data.weeks[w].date)}</label>)}</div>
        </details></div>
      : <label><span>Week</span><select value={side.weeks[0]} onChange={e => set({ [`w${p}`]: String(data.weeks[Number(e.target.value)].survey_id) })}>
          {[...side.valid].reverse().map(w => <option key={w} value={w}>{fmtDate(data.weeks[w].date)}</option>)}</select></label>}
  </div>;
}

/** A sector's own figures: how many bought in it, and its retailers ranked, over the side's weeks. */
function SectorOverview({ data, sides }: { data: Data; sides: Side[] }) {
  return <div className={`grid ${sides.length > 1 ? "g2" : ""}`}>{sides.map((side, s) => {
    const at = side.weeks.map(w => side.market.weeks.indexOf(w));
    const asked = at.reduce((t, i) => t + side.market.asked[i], 0);
    const bought = at.reduce((t, i) => t + (side.market.bought[i] ?? 0), 0);
    const everyone = side.weeks.reduce((t, w) => t + data.weeks[w].n, 0);
    const ranked = side.market.retailers.map(r => ({ name: r.name, v: share(sum(side.weeks.map(w => r.weeks[String(w)]))[0] ?? 0, asked) ?? 0 }))
      .sort((a, b) => b.v - a.v).slice(0, 15);
    const picked = new Set(side.picked.map(r => r.name));
    const sub = `${side.market.purchase ? `${pct(share(bought, everyone))} ${side.market.purchase.toLowerCase()} · ` : ""}retailers bought from, % of ${asked.toLocaleString("en-US")} ${side.market.base} · ${weekSpan(data, side.weeks)}`;
    return <Card key={s} id={s ? undefined : "sector-overview"} title={side.market.name} sub={sub}
                 aside={<ExportButtons onExport={format => downloadTable(format, `${side.market.name} retailers`, ["Retailer", "% bought from"],
                   ranked.map(r => [r.name, r.v]), [`${side.market.name}: ${sub}`, "Source: Coresight Research US Consumer Survey"])} />}>
      <EChart label={`${side.market.name}: retailers`} height={Math.max(200, ranked.length * 24 + 30)} option={{
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: unknown) => `${v}%` },
        grid: { left: 8, right: 48, top: 8, bottom: 8, containLabel: true },
        xAxis: { type: "value", axisLabel: { formatter: "{value}%" } },
        yAxis: { type: "category", data: ranked.map(r => r.name).reverse(), axisLabel: { width: 200, overflow: "truncate" } },
        series: [{ type: "bar", barMaxWidth: 16, label: { show: true, position: "right", formatter: "{c}%" },
                   data: ranked.map(r => ({ value: r.v, itemStyle: picked.has(r.name) ? undefined : { opacity: 0.45 } })).reverse() }],
      }} />
    </Card>;
  })}</div>;
}

/** How many shop at each: a bar per series (% of its base), the weekly trend, and the food/nonfood split (weekly market). */
function Reach({ data, sides, series }: { data: Data; sides: Side[]; series: Series[] }) {
  const weekly = !sides[0].market.sector;
  const values = series.map(s => share(s.counts[0] ?? 0, s.base));
  const trendWeeks = [...new Set(sides.flatMap(s => s.valid))].sort((a, b) => a - b);
  const trend = series.map(ser => {
    const side = sides[ser.side];
    const r = side.picked.find(p => ser.label.startsWith(p.name))!;
    return { name: ser.label, type: "line", connectNulls: side.market.sector, symbolSize: 5, color: colour(series.indexOf(ser)),   // a sector runs every few months: its surveys joined
             data: trendWeeks.map(w => { const c = r.weeks[String(w)]; const i = side.market.weeks.indexOf(w); return c && i >= 0 ? share(c[0], side.market.asked[i]) : null; }) };
  });
  const exportTable = (format: Parameters<typeof downloadTable>[0]) => downloadTable(format, "Retailer shoppers",
    ["Retailer", "% shoppers", "Shoppers", "Base", ...(weekly ? ["Food %", "Nonfood %"] : [])],
    series.map((s, i) => [s.label, values[i], s.counts[0] ?? 0, s.base, ...(weekly ? [share(s.counts[1] ?? 0, s.base), share(s.counts[2] ?? 0, s.base)] : [])]),
    ["Shoppers in the past two weeks (weekly) or among the sector's shoppers", "Source: Coresight Research US Consumer Survey"]);
  return <>
    <div className="grid g2">
      <Card id="reach" title={weekly ? "Bought food or nonfood items in the past two weeks." : `Share of ${sides.map(s => shoppersOf(s.market)).join(" / ")} who bought from ${new Intl.ListFormat("en-GB").format(new Set(sides.flatMap(s => s.picked.map(r => r.name))))}`}
            sub={<>{weekly && <>Percentage of respondents who bought food or nonfood items from each retailer in the past two weeks.<br /></>}
              <span className="chip flat">Aggregate of the selected time period</span>{" "}
              <span title={sides.map(s => s.weeks.map(w => fmtDate(data.weeks[w].date)).join(", ")).join(" / ")}>
                {sides.map(s => weekSpan(data, s.weeks)).join(" / ")}</span> · {weekly
                ? `US · ${sides[0].market.name} · ${list(sides[0].picked)}`
                : `% of ${sides.map(s => s.market.base).join(" / ")}`}</>}
            aside={<ExportButtons onExport={exportTable} />}>
        <div className="kpis">{series.map((s, i) => <div key={s.label} className={`kpi${i ? "" : " lead"}`}
            title={`${s.label}: ${pct(values[i])} of ${s.base.toLocaleString("en-US")} ${sides[s.side].market.base}, ${weekSpan(data, sides[s.side].weeks)} (added together)`}>
          <span>{s.label}</span><b>{pct(values[i])}</b>
          <small>{(s.counts[0] ?? 0).toLocaleString("en-US")} of {s.base.toLocaleString("en-US")}</small></div>)}</div>
        <EChart label="Shoppers by retailer" height={Math.max(160, series.length * 34 + 30)} option={{
          // the hover says what the % is made of: its shoppers, its base and the weeks added together
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: ([p]: { dataIndex: number }[]) => {
            const s = series[series.length - 1 - p.dataIndex];
            return `<b>${s.label}</b>: ${pct(values[series.length - 1 - p.dataIndex])}<br/>${(s.counts[0] ?? 0).toLocaleString("en-US")} of ${s.base.toLocaleString("en-US")} ${sides[s.side].market.base}<br/>${weekSpan(data, sides[s.side].weeks)}`;
          } },
          grid: { left: 8, right: 48, top: 8, bottom: 8, containLabel: true },
          xAxis: { type: "value", axisLabel: { formatter: "{value}%" } },
          yAxis: { type: "category", data: series.map(s => s.label).reverse(), axisLabel: { width: 220, overflow: "truncate" } },
          series: [{ type: "bar", barMaxWidth: 18, label: { show: true, position: "right", formatter: "{c}%" },
                     data: values.map((v, i) => ({ value: v, itemStyle: { color: colour(i) } })).reverse() }],
        }} />
      </Card>
      <Card title="Week by week" sub={weekly ? "Percentage of respondents who bought from each retailer in the past two weeks, by each week."
        : "Percentage of those asked in each sector who bought from each retailer, by survey week."}
            aside={<ExportButtons onExport={format => downloadTable(format, "Retailer shoppers week by week", ["Week", ...trend.map(t => `${t.name} %`)],
              trendWeeks.map((w, i) => [data.weeks[w].date, ...trend.map(t => t.data[i])]),
              ["Shoppers each week, every week each was asked", "Source: Coresight Research US Consumer Survey"])} />}>
        <ChartTable head="Retailer" dates={trendWeeks.map(w => data.weeks[w].date)} lines={trend.map(t => ({ name: t.name, color: t.color, values: t.data }))}>
          <EChart label="Shoppers week by week" height={300} option={{
            tooltip: { trigger: "axis", valueFormatter: (v: unknown) => (v == null ? "not asked" : `${v}%`) },
            legend: { bottom: 0, type: "scroll" }, grid: { left: 44, right: 16, top: 12, bottom: 48 },
            xAxis: { type: "category", data: trendWeeks.map(w => fmtDate(data.weeks[w].date)) },
            yAxis: { type: "value", axisLabel: { formatter: "{value}%" } }, series: trend,
          }} />
        </ChartTable>
      </Card>
    </div>
    {weekly && <Card title="Purchase mix: food, nonfood or both." sub="Percentage of each retailer’s shoppers, by category bought at that retailer in the past two weeks.">
      <div className={`grid g${Math.min(4, series.length)}`}>{series.map(s => {
        const [any = 0, food = 0, nonfood = 0] = s.counts.map(v => v ?? 0), both = food + nonfood - any;
        return <figure key={s.label} className="chart-cell"><figcaption>{s.label}</figcaption>
          <EChart label={`${s.label}: food and nonfood`} height={220} option={{
            tooltip: { trigger: "item", valueFormatter: (v: unknown) => `${v}%` },
            series: [{ type: "pie", radius: "62%", label: { formatter: "{b}\n{d}%" }, color: [C.redLine, C.s2, C.sky],   // full circle; s1 is sky in dark
                       data: [["Food only", food - both], ["Nonfood only", nonfood - both], ["Both", both]].map(([name, n]) => ({ name, value: share(n as number, any) }))}],
          }} /></figure>;
      })}</div>
    </Card>}
  </>;
}

/** Who each retailer's shoppers are: gender as full circles (male blue, female red: two blues read as one in dark mode), the other groups as bars next to the base's own mix. */
function ShopperProfile({ data, sides, series }: { data: Data; sides: Side[]; series: Series[] }) {
  const offset = sides[0].market.sector ? 1 : 3;   // counts start after [shoppers] or [shoppers, food, nonfood]
  const dims = Object.entries(data.groups);
  const start = (d: number) => dims.slice(0, d).reduce((t, [, g]) => t + g.length, 0);
  // one grey line per group: Compare sectors drew each sector's own buyers, two lines a group (the business team asked for
  // one, 29 Nov 2026), so two sectors are set against all adults asked in either sector's weeks
  const references = sides.length > 1 ? [adults(data, [...new Set(sides.flatMap(side => side.weeks))].sort((a, b) => a - b))]
    : [reference(data, sides[0])];
  const shown = series.filter(s => (s.counts[0] ?? 0) >= data.min_buyers);
  const hidden = series.filter(s => (s.counts[0] ?? 0) < data.min_buyers);
  const rows = [...shown.map(s => ({ label: s.label, n: s.counts[0] ?? 0, at: (i: number) => s.counts[offset + i] })),
                ...references.map(r => ({ label: r.label, n: r.n, at: (i: number) => r.counts[i] }))];
  const exportTable = (format: Parameters<typeof downloadTable>[0]) => downloadTable(format, "Shopper profile", ["Group", ...rows.map(r => r.label)],
    dims.flatMap(([d, groups], k) => groups.map((g, i) => [`${TITLES[d] ?? d}: ${g}`, ...rows.map(r => share(r.at(start(k) + i), r.n))])),
    ["Shopper profile: % of each retailer's shoppers in each group", "Source: Coresight Research US Consumer Survey"], { unit: "%" });
  return <Card id="who-shops" title="Shopper profile." sub={`Demographic composition of each retailer’s shoppers (% of shoppers). Grey markers show ${references[0].label.toLowerCase()} for comparison.${hidden.length ? ` · not shown (under ${data.min_buyers} shoppers): ${hidden.map(s => s.label).join(", ")}` : ""}`}
               aside={<ExportButtons onExport={exportTable} />}>
    {shown.length ? <>
      <div className="center-row">{shown.map(s => <figure key={s.label} className="chart-cell">
        <figcaption>{s.label}: gender split.</figcaption>
        <EChart label={`${s.label}: gender split.`} height={200} option={{
          tooltip: { trigger: "item", valueFormatter: (v: unknown) => `${v}%` },
          legend: { bottom: 0 },
          series: [{ type: "pie", radius: "62%", center: ["50%", "44%"], label: { position: "inside", formatter: "{d}%", color: "#fff", fontWeight: 700 }, color: [C.s2, C.red, C.other],
                     data: dims[0][1].map((g, i) => ({ name: g, value: share(s.counts[offset + i], s.counts[0] ?? 0) })) }],
        }} /></figure>)}</div>
      <div className="grid g2">{dims.slice(1).map(([d, groups], k) => {
        const values = rows.map(r => groups.map((_, i) => share(r.at(start(k + 1) + i), r.n)));
        // Horizontal bars (design reference, 16 Nov 2026): a bar per retailer, the base's own share (all adults, or the
        // sector's shoppers) as a grey tick across the group, so a bar past the tick is over-represented, and each
        // retailer's % in its colour in a column on the right (at the bar's end the tick could cross it).
        // The ticks sit on a hidden value axis (-0.5 … n-0.5) because a category axis rounds positions to whole groups.
        const title = d === "income" ? "Annual household income." : TITLES[d] ?? d;
        return <figure key={d} className="chart-cell"><figcaption>{title}{values[0]?.[0] === null && <span className="muted small"> · {unknown(d)}</span>}</figcaption>
        <EChart label={title} height={Math.max(200, groups.length * (shown.length * 14 + 18) + 50)} option={{
          tooltip: { trigger: "axis", axisPointer: { type: "shadow" },   // lists the ticks too: they sit on another axis
                     formatter: ([p]: { dataIndex: number; axisValueLabel: string }[]) => [p.axisValueLabel,
                       ...rows.map((r, j) => `${r.label}: ${pct(values[j][p.dataIndex])}`)].join("<br/>") },
          legend: { bottom: 0, type: "scroll" }, grid: { left: 8, right: 8, top: 8, bottom: 36, containLabel: true },
          xAxis: { type: "value", axisLabel: { formatter: "{value}%" } },
          yAxis: [{ type: "category", data: groups, inverse: true, axisLabel: { width: 120, overflow: "truncate" } },
                  { type: "value", show: false, min: -0.5, max: groups.length - 0.5, inverse: true },
                  { type: "category", data: groups, inverse: true, position: "right", axisLabel: { align: "right", margin: 48, lineHeight: 14,
                    formatter: (_: string, i: number) => shown.map((_, j) => `{s${j}|${pct(values[j][i])}}`).join("\n"),
                    rich: Object.fromEntries(shown.map((s, j) => [`s${j}`, { color: colour(series.indexOf(s)), fontWeight: 700, fontSize: 11 }])) } }],
          series: rows.map((r, j) => j < shown.length
            ? { name: r.label, type: "bar", barMaxWidth: 12, barGap: "15%", color: colour(series.indexOf(shown[j])), data: values[j] }
            : { name: r.label, type: "line", yAxisIndex: 1, color: C.other, showSymbol: false, lineStyle: { opacity: 0 },
                data: values[j].map((v, i) => [v, i]),   // invisible: keeps the ticks inside the value axis's range
                markLine: { silent: true, symbol: "none", label: { show: false }, lineStyle: { color: C.other, width: 2, type: "solid" },
                            data: values[j].flatMap((v, i) => v == null ? [] : [[{ coord: [v, i - 0.42] }, { coord: [v, i + 0.42] }]]) } }),
        }} /></figure>;
      })}</div>
    </> : <p className="muted">Too few shoppers in the chosen weeks to describe: choose more weeks.</p>}
  </Card>;
}

/** How positive people feel (each sector module's retailer grid, etl/retailers.py sentiment): each retailer's newest
 *  figure up to its side's last chosen week, named with the module that asked it. */
function Sentiment({ data, sides }: { data: Data; sides: Side[] }) {
  const found = sides.flatMap(side => side.picked.map(r => ({ name: r.name, figure: feeling(data, side, r) })));
  if (!found.some(f => f.figure)) return null;
  const exportTable = (format: Parameters<typeof downloadTable>[0]) => downloadTable(format, "Consumer sentiment",
    ["Retailer", "Positive %", "Asked", "Survey", "Module"], found.map(f => [f.name, f.figure ? share(f.figure[1], f.figure[2]) : null,
      f.figure?.[2] ?? null, f.figure?.[0] ?? null, f.figure?.[3] ?? null]),
    ["Percentage of respondents asked about the retailer who feel very or somewhat positive toward it.", "Source: Coresight Research US Consumer Survey"]);
  return <Card id="sentiment" title="Consumer sentiment." sub="Percentage of respondents asked about the retailer who feel very or somewhat positive toward it."
               aside={<ExportButtons onExport={exportTable} />}>
    <EChart label="Sentiment" height={Math.max(140, found.length * 44 + 30)} option={{
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: unknown) => (v == null ? "not asked" : `${v}%`) },
      grid: { left: 8, right: 48, top: 8, bottom: 8, containLabel: true },
      xAxis: { type: "value", max: 100, axisLabel: { formatter: "{value}%" } },
      yAxis: { type: "category", data: found.map(f => f.figure ? `${f.name}\n${[f.figure[3], fmtDate(f.figure[0]), `n=${f.figure[2]}`].filter(Boolean).join(" · ")}` : `${f.name}\nnot asked`).reverse(),
               axisLabel: { width: 360, overflow: "truncate", lineHeight: 15 } },
      series: [{ type: "bar", barMaxWidth: 18, label: { show: true, position: "right", formatter: "{c}%" },
                 data: found.map((f, i) => ({ value: f.figure ? share(f.figure[1], f.figure[2]) : null, itemStyle: { color: colour(i) } })).reverse() }],
    }} />
  </Card>;
}

/** One retailer across every sector it is asked in: % of each sector's shoppers in that sector's newest survey. */
function Everywhere({ data, name }: { data: Data; name: string }) {
  const k = keyOf(name);
  const rows = data.markets.filter(m => m.sector).flatMap(m => {
    const r = m.retailers.find(x => keyOf(x.name) === k);
    const w = r && [...m.weeks].reverse().find(x => r.weeks[String(x)]);
    if (!r || w == null) return [];
    return [{ sector: m.name, date: data.weeks[w].date, v: share(r.weeks[String(w)][0], m.asked[m.weeks.indexOf(w)]) ?? 0 }];
  }).sort((a, b) => b.v - a.v);
  if (!rows.length) return null;
  return <Card title={`${name} in each sector`} sub="% of each sector's shoppers who bought from it, in that sector's newest survey"
               aside={<ExportButtons onExport={format => downloadTable(format, `${name} in each sector`, ["Sector", "Survey", "% bought from"],
                 rows.map(r => [r.sector, r.date, r.v]), [`${name}: % of each sector's shoppers who bought from it, in that sector's newest survey`, "Source: Coresight Research US Consumer Survey"])} />}>
    <EChart label={`${name} by sector`} height={Math.max(160, rows.length * 28 + 30)} option={{
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: unknown) => `${v}%` },
      grid: { left: 8, right: 48, top: 8, bottom: 8, containLabel: true },
      xAxis: { type: "value", axisLabel: { formatter: "{value}%" } },
      yAxis: { type: "category", data: rows.map(r => `${r.sector} (${fmtDate(r.date)})`).reverse(), axisLabel: { width: 260, overflow: "truncate" } },
      series: [{ type: "bar", barMaxWidth: 16, label: { show: true, position: "right", formatter: "{c}%" }, data: rows.map(r => r.v).reverse() }],
    }} />
    <p className="small muted"><Link to={`/sectors?view=sector&m=${encodeURIComponent(rows[0].sector)}&r=${encodeURIComponent(name)}`}>Open {rows[0].sector} →</Link></p>
  </Card>;
}
