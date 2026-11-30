// One ECharts canvas: only the chart types and components CIP uses are bundled (≈204 KB gzipped, its own cached chunk).
import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart, PictorialBarChart, PieChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendPlainComponent, LegendScrollComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { LabelLayout } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";
import { DARK, FONT, inLight, LIGHT, REDUCED_MOTION, savedTheme, useTheme } from "../theme";

// MarkLine: the news and retail events on the weekly report's charts; LegendScroll: a report table's many answers;
// LabelLayout: end labels of lines that end close together move apart (In store vs online's trend); PictorialBar:
// In store vs online's Everyone tick on each bar
echarts.use([AriaComponent, BarChart, LineChart, PictorialBarChart, PieChart, GridComponent, LegendPlainComponent, LegendScrollComponent, MarkLineComponent,
  TooltipComponent, LabelLayout, CanvasRenderer]);

// The house chart look, registered once per theme: 12 px axes (category in ink-2, values in ink-3), no category
// axis line, a faint solid value grid (the 8 Nov 2026 mockups), the solid series ramp. Screens set only what is particular to their chart.
const look = (t: typeof LIGHT) => ({
  color: [t.redLine, t.s1, t.s2, t.s3, t.other],
  backgroundColor: "transparent",
  textStyle: { fontFamily: FONT, color: t.ink, fontSize: 12 },
  categoryAxis: { axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: t.ink2, fontSize: 12, hideOverlap: true }, splitLine: { show: false } },
  valueAxis: { axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: t.ink3, fontSize: 12, hideOverlap: true }, splitLine: { lineStyle: { color: t.line } } },
  timeAxis: { axisLine: { lineStyle: { color: t.lineStrong } }, axisLabel: { color: t.ink3, fontSize: 12, hideOverlap: true }, splitLine: { show: false } },
  line: { symbol: "circle", symbolSize: 5, lineStyle: { width: 1.5 } },
  // value labels in the theme's ink with no outline: ECharts' own halo, drawn for a light page, smeared them in dark (12 Nov 2026)
  bar: { label: { color: t.ink2, textBorderWidth: 0, textShadowBlur: 0 } },
  pie: { label: { color: t.ink2, textBorderWidth: 0, textShadowBlur: 0 } },
  legend: { textStyle: { color: t.ink2, fontSize: 12 }, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
  // the hover guide solid too, ECharts draws it dashed (no dashed lines on any chart: the research team, 26 Nov 2026)
  tooltip: { backgroundColor: t.raised, borderColor: t.line, borderWidth: 1, textStyle: { color: t.ink, fontSize: 12 },
             axisPointer: { lineStyle: { type: "solid" } } },
});
echarts.registerTheme("cip-light", look(LIGHT));
echarts.registerTheme("cip-dark", look(DARK));
const themeName = () => (savedTheme() === "dark" ? "cip-dark" : "cip-light");

export { axisText, tooltip, valueText } from "../theme";   // kept here too: the chart screens import them with EChart

export type Chart = echarts.ECharts;

/** A PNG a reader can paste into a deck: the question on top, the chart, the source and base underneath. */
export async function downloadPng(chart: Chart, title: string, source: string, file: string) {
  // always the light theme, whatever the screen shows: the option is rebuilt with the light palette off screen
  const box = Object.assign(document.createElement("div"), { style: `position:fixed;left:-10000px;top:0;width:${chart.getWidth()}px;height:${chart.getHeight()}px` });
  document.body.append(box);
  const light = echarts.init(box, "cip-light", { renderer: "canvas" });
  const build = builders.get(chart);
  light.setOption({ ...common(""), ...(build ? inLight(build) : chart.getOption()), animation: false });
  const img = new Image();
  img.src = light.getDataURL({ pixelRatio: 2, backgroundColor: LIGHT.surface });
  light.dispose(); box.remove();
  await img.decode();
  const pad = 48, width = img.width + pad * 2, font = "Montserrat Variable, sans-serif";
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;
  const wrap = (text: string, size: number, weight: number) => {
    ctx.font = `${weight} ${size}px ${font}`;
    const lines: string[] = [];
    let line = "";
    for (const word of text.split(" ")) {
      if (ctx.measureText(line + word).width > width - pad * 2 && line) { lines.push(line.trim()); line = ""; }
      line += word + " ";
    }
    return [...lines, line.trim()];
  };
  const head = wrap(title, 34, 600), foot = wrap(source, 22, 400);
  canvas.width = width;
  canvas.height = pad + head.length * 44 + 24 + img.height + 24 + foot.length * 30 + pad;
  ctx.fillStyle = LIGHT.surface; ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = LIGHT.red; ctx.fillRect(pad - 20, pad - 4, 8, head.length * 44);   // the report's red bar
  ctx.fillStyle = LIGHT.ink; ctx.font = `600 34px ${font}`;
  head.forEach((l, i) => ctx.fillText(l, pad, pad + 32 + i * 44));
  ctx.drawImage(img, pad, pad + head.length * 44 + 24);
  ctx.fillStyle = LIGHT.ink2; ctx.font = `400 22px ${font}`;
  foot.forEach((l, i) => ctx.fillText(l, pad, canvas.height - pad - (foot.length - 1 - i) * 30));
  const a = Object.assign(document.createElement("a"), { href: canvas.toDataURL("image/png"), download: `${file}.png` });
  a.click();
}

/** The option builder behind each chart, so a PNG can be rebuilt in the light palette. */
const builders = new WeakMap<Chart, () => EChartsCoreOption>();
const common = (label: string) => ({
  animation: !REDUCED_MOTION,
  animationDuration: 480, animationEasing: "cubicOut" as const,
  animationDurationUpdate: 320, animationEasingUpdate: "cubicInOut" as const,
  aria: { enabled: true, label: { general: { withoutTitle: `${label}. ` } } },
});

export default function EChart({ option, build, height, onClick, label, onReady }:
  { option: EChartsCoreOption; build?: () => EChartsCoreOption; height: number;
    // componentType "yAxis" with value: a category label clicked (the axis's triggerEvent), not a bar
    onClick?: (p: { name: string; seriesName: string; dataIndex: number; componentType?: string; value?: unknown }) => void;
    label: string; onReady?: (chart: Chart) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const theme = useTheme();
  // a hidden chart (a Table view on, components/ChartTable.tsx) keeps its last size, so its PNG still downloads
  const resized = () => !!el.current?.clientWidth && (el.current.clientWidth !== chart.current!.getWidth() || el.current.clientHeight !== chart.current!.getHeight());
  useEffect(() => {
    const c = echarts.init(el.current!, themeName(), { renderer: "canvas" });
    chart.current = c;
    onReady?.(c);
    // only a real change of size redraws: ECharts' resize() jumps to the finished picture, so an extra one (the
    // observer always reports once at the start) would cut short the animation that has just begun
    const resize = new ResizeObserver(() => { if (resized()) c.resize(); });
    resize.observe(el.current!);
    return () => { resize.disconnect(); c.dispose(); };
  }, []);
  useEffect(() => { if (build && chart.current) builders.set(chart.current, build); }, [build]);
  // a theme switch re-colours this canvas in place (the screen rebuilds its option with the new palette too)
  useEffect(() => { chart.current?.setTheme(themeName()); }, [theme]);
  // aria: ECharts writes a spoken description of the data (series, ranges, values) onto the chart element
  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    // Bars grow from the axis when a question opens; a new cut or sort moves the same bars to their new values
    // instead of redrawing, so the change itself is visible. Parts a new chart type does not share are replaced.
    // A new view can have a new height (Bars are as tall as their answers, a Donut 340 px): size the canvas first, so
    // the animation below runs to the end instead of being cut short by the resize that would follow it.
    if (resized()) c.resize();
    c.setOption({ ...common(label), ...option }, { replaceMerge: ["series", "xAxis", "yAxis", "grid", "legend"] });   // only registered components: ECharts asserts on others
  }, [option, label]);
  useEffect(() => {
    const c = chart.current!;
    c.off("click");
    if (onClick) c.on("click", p => onClick(p as never));
  }, [onClick]);
  return <div ref={el} role="img" aria-label={label} tabIndex={0} style={{ height, width: "100%" }} />;
}
