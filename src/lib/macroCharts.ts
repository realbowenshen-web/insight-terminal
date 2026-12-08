/** 1:1 移植自 value300 站点 axisUtils / layoutUtils / tooltipUtils / dualChartOptionBuilder / seriesUtils（桌面端分支），
 *  仅把配色换成深色主题。所有宏观/工具箱双图页面共用。 */
import type { EChartsOption } from "echarts";

export const RISE = "#ef5350";
export const FALL = "#14b143";
const AXIS = "#8a9bb0";
const SPLIT = "#1f2b3a";

/** 桌面端 y 轴刻度格式：|v|<100 保留 1 位小数，否则取整 */
export function axisNum(v: number): string {
  const s = Math.abs(v);
  return s < 100 ? v.toFixed(1) : Math.round(v).toString();
}

export function yAxisCfg(o: { gridIndex?: number; min?: number; max?: number; scale?: boolean; formatter?: (v: number) => string } = {}) {
  const c: any = {
    type: "value",
    scale: o.scale ?? true,
    gridIndex: o.gridIndex ?? 0,
    splitLine: { show: true, lineStyle: { color: SPLIT } },
    splitArea: { show: false },
    axisLabel: { inside: true, margin: 0, formatter: o.formatter ?? axisNum, color: AXIS },
  };
  if (o.min !== undefined) c.min = o.min;
  if (o.max !== undefined) c.max = o.max;
  return c;
}

/** 上下两栏 grid（PC：主图 5%/58%，副图 68%/25%，总高 600px） */
export function dualGrid() {
  return [
    { left: 20, right: 20, top: "5%", height: "58%" },
    { left: 20, right: 20, top: "68%", height: "25%" },
  ];
}

/** 副图 x 轴：仅显示 5 个日期（首/尾带内边距），日期类目轴 */
export function xAxisBottom(dates: string[], gridIndex = 1, pcDateCount = 5, normalizeYM = false) {
  const first = dates[0] || "";
  const isYM = normalizeYM || (!!first && first.length === 7 && /^\d{4}-\d{2}$/.test(first)) || (first.includes("年") && first.includes("月"));
  const norm = (a: string) => {
    if (!isYM) return a;
    const m = a.match(/(\d{4})年(\d{1,2})月/);
    if (m) return `${m[1]}-${m[2].padStart(2, "0")}`;
    return a.length >= 7 ? a.substring(0, 7) : a;
  };
  const p = dates.map(norm);
  const x = Math.ceil((isYM ? 52 : 74) / 2) + 25;
  return {
    type: "category",
    data: p,
    boundaryGap: gridIndex !== 0,
    axisLine: { onZero: false, show: true, lineStyle: { color: SPLIT } },
    axisTick: { show: false },
    splitLine: { show: false },
    gridIndex,
    axisLabel: {
      interval: 0,
      color: AXIS,
      formatter: (a: string, idx: number) => {
        const g = p.length;
        if (g <= pcDateCount) return idx === 0 ? `{first|${a}}` : idx === g - 1 ? `{last|${a}}` : a;
        const last = g - 1;
        const step = Math.floor(g / (pcDateCount - 1));
        const keep: number[] = [];
        for (let i = 0; i < pcDateCount - 1; i++) keep.push(i * step);
        keep.push(last);
        return keep.includes(idx) ? (idx === 0 ? `{first|${a}}` : idx === last ? `{last|${a}}` : a) : "";
      },
      rotate: 0,
      fontWeight: "normal",
      inside: false,
      margin: 12,
      rich: { first: { padding: [0, 0, 0, x] }, last: { padding: [0, x, 0, 0] } },
    },
  };
}

export function tooltipDual(o: { mainSeriesNames?: string[]; mainSeriesUnit?: string; subSeriesUnit?: string; digits?: number } = {}) {
  const main = o.mainSeriesNames ?? [];
  const mu = o.mainSeriesUnit ?? "";
  const su = o.subSeriesUnit ?? "%";
  const d = o.digits ?? 2;
  return {
    trigger: "axis" as const,
    axisPointer: { type: "cross" as const, link: [{ xAxisIndex: "all" as const }] },
    backgroundColor: "#101720",
    borderColor: "#26333f",
    textStyle: { color: "#dbe4f0" },
    formatter: (n: any) => {
      if (!Array.isArray(n) || !n.length) return "";
      let html = `<div style="font-weight:600;margin-bottom:4px">${n[0].axisValue}</div>`;
      const a: string[] = [];
      const b: string[] = [];
      n.forEach((e: any) => {
        let v: string;
        if (Array.isArray(e.value)) v = e.value.length >= 2 && e.value[1] != null ? Number(e.value[1]).toFixed(d) : "-";
        else v = e.value !== null && e.value !== undefined ? Number(e.value).toFixed(d) : "-";
        const unit = main.includes(e.seriesName) ? mu : su;
        const row = `<div style="display:flex;justify-content:space-between;gap:18px"><span>${e.marker} ${e.seriesName}:</span><strong>${v}${unit}</strong></div>`;
        (main.includes(e.seriesName) ? a : b).push(row);
      });
      html += a.join("");
      if (a.length && b.length) html += `<div style="border-top:1px solid #26333f;margin:4px 0"></div>`;
      return html + b.join("");
    },
  };
}

function rgba(hex: string, a: number): string {
  if (!hex || !hex.startsWith("#") || hex.length < 7) return hex;
  const r = parseInt(hex.slice(1, 3), 16), g = parseInt(hex.slice(3, 5), 16), b = parseInt(hex.slice(5, 7), 16);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/** 主图面积折线（沪深300 等） */
export function areaSeries(data: (number | null)[], o: { name?: string; color?: string; connectNulls?: boolean; xAxisIndex?: number; yAxisIndex?: number } = {}) {
  const color = o.color ?? RISE;
  return {
    name: o.name ?? "沪深300",
    type: "line" as const,
    data,
    smooth: false,
    symbol: "none",
    connectNulls: o.connectNulls ?? true,
    lineStyle: { width: 2, color },
    xAxisIndex: o.xAxisIndex ?? 0,
    yAxisIndex: o.yAxisIndex ?? 0,
    areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: rgba(color, 0.3) }, { offset: 1, color: rgba(color, 0.05) }] } },
  };
}

/** 站点双图 option 构建器：上主图（grid0）+ 下副图（grid1），x 轴联动 */
export function buildDualOption(a: {
  dates: string[];
  series: any[];
  mainSeriesNames?: string[];
  mainSeriesUnit?: string;
  subSeriesUnit?: string;
  yAxis?: any[];
  extra?: Partial<EChartsOption>;
  digits?: number;
}): EChartsOption {
  return {
    animation: false,
    tooltip: tooltipDual({ mainSeriesNames: a.mainSeriesNames, mainSeriesUnit: a.mainSeriesUnit, subSeriesUnit: a.subSeriesUnit ?? "", digits: a.digits }),
    legend: { show: false, top: 0 },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: dualGrid(),
    xAxis: [
      { type: "category", data: a.dates, boundaryGap: false, axisLabel: { show: false }, axisTick: { show: false }, gridIndex: 0 },
      xAxisBottom(a.dates, 1),
    ],
    yAxis: a.yAxis ?? [yAxisCfg({ gridIndex: 0 }), yAxisCfg({ gridIndex: 1 })],
    series: a.series,
    ...(a.extra ?? {}),
  } as EChartsOption;
}

/** 站点预测线拼接（A股/美股/黄金共用）：历史价格 + 虚线预测，末尾追加 `${month}-28` 的未来点 */
export function forecastMerge(
  rows: { date: string; close: number }[],
  fc: { historical?: { month?: string; date?: string; price: number | string }[]; forecast?: { month: string; price: number | string }[] } | null,
  mode: "exactDate" | "month",
) {
  const hist: (number | null)[] = rows.map((r) => r.close);
  const dates = rows.map((r) => String(r.date).substring(0, 10));
  const pred: (number | null)[] = rows.map(() => null);
  if (!fc || !Array.isArray(fc.forecast) || fc.forecast.length === 0) return { historicalPrices: hist, forecastPrices: pred, xAxisDates: dates };
  const last = hist.length ? hist[hist.length - 1] : null;
  if (last == null) return { historicalPrices: hist, forecastPrices: pred, xAxisDates: dates };
  if (mode === "exactDate") {
    const pts: { idx: number; price: number }[] = [];
    const pos = new Map<string, number>();
    dates.forEach((d, i) => pos.set(d, i));
    for (const r of fc.historical ?? []) {
      const i = pos.get(String(r.date ?? r.month));
      if (i !== undefined) pts.push({ idx: i, price: parseFloat(String(r.price)) });
    }
    pts.sort((a, b) => a.idx - b.idx);
    if (pts.length >= 1) for (let i = 0; i < dates.length; i++) pred[i] = interp(i, pts);
  } else {
    const m = new Map<string, number>();
    for (const r of fc.historical ?? []) m.set(String(r.month).substring(0, 7), parseFloat(String(r.price)));
    if (m.size > 0) for (let i = 0; i < dates.length; i++) { const v = m.get(dates[i].substring(0, 7)); if (v != null) pred[i] = v; }
    pred[pred.length - 1] = last;
  }
  for (const r of fc.forecast) {
    hist.push(null);
    pred.push(parseFloat(String(r.price)));
    dates.push(`${r.month}-28`);
  }
  return { historicalPrices: hist, forecastPrices: pred, xAxisDates: dates };
}

function interp(l: number, a: { idx: number; price: number }[]): number | null {
  if (!a.length) return null;
  if (l <= a[0].idx) return a[0].price;
  if (l >= a[a.length - 1].idx) return a[a.length - 1].price;
  for (let n = 0; n < a.length - 1; n++) {
    const u = a[n], c = a[n + 1];
    if (l >= u.idx && l <= c.idx) return u.price + (c.price - u.price) * ((l - u.idx) / (c.idx - u.idx));
  }
  return a[a.length - 1].price;
}

export const forecastSeries = (data: (number | null)[]) => ({
  name: "预测线", type: "line" as const, data, smooth: false, symbol: "none", connectNulls: true,
  lineStyle: { width: 2, color: "#FF8C00", type: "dashed" as const }, xAxisIndex: 0, yAxisIndex: 0,
});

export const fnum = (v: unknown, d = 2): string => {
  if (v == null || v === "") return "-";
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  if (!Number.isFinite(n)) return "-";
  return n.toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });
};
/** 站点 getChangeClass：0 无色，正红负绿（A 股习惯） */
export const chgClass = (v: unknown): string => {
  if (v == null || v === "") return "";
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return "";
  return n >= 0 ? "up" : "down";
};
export const fmtMonthCN = (t?: string | null): string => {
  if (!t) return "-";
  if (t.includes("-")) { const [r, n] = t.split("-"); return `${r}年${parseInt(n, 10)}月`; }
  return t.replace("月份", "月").replace(/年0(\d)月/, "年$1月");
};
