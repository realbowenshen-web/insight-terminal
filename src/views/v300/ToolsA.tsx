import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { api } from "../../api";
import { ContextMenu, type MenuItem } from "../../components/ContextMenu";
import { EChart } from "../../components/EChart";
import { MetricBar, Pager, RadioBtns, SiteCard, Toolbar } from "../../components/SiteUI";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { money } from "../../lib/format";
import { areaSeries, buildDualOption, chgClass, FALL, fnum, RISE, yAxisCfg } from "../../lib/macroCharts";
import { unwrap, v300Get } from "../../lib/v300";

type R = Record<string, any>;

export interface ToolProps {
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}

function num(v: any): number | null {
  if (v === null || v === undefined || v === "" || v === "-") return null;
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  return Number.isFinite(n) ? n : null;
}

function cleanCode(raw: any): string {
  return String(raw ?? "").split(".")[0].trim();
}

function useStockCtx(p: ToolProps) {
  const [menu, setMenu] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null);
  const open = (e: React.MouseEvent, rawCode: string, name: string, isFund = false) => {
    e.preventDefault();
    const code = cleanCode(rawCode);
    if (!code) return;
    const key = isFund ? `${code.startsWith("5") ? "sh" : "sz"}${code}` : code;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: `打开 ${name} (${code}) 详情`, onClick: () => (isFund ? p.onPickFund(key) : p.onPick(code)) },
        {
          label: "+ 加入自选池",
          onClick: async () => {
            try {
              await api.watchAdd(key);
              p.notify(`已将 ${name} (${code}) 加入自选池`);
            } catch (ex) {
              p.notify(`加入自选失败：${String(ex)}`, "warn");
            }
          },
        },
        { label: "一键策略回测", onClick: () => p.onBacktest(code) },
        { label: "复制代码", onClick: () => { void navigator.clipboard?.writeText(code); p.notify(`已复制 ${code}`); } },
      ],
    });
  };
  return { menu, setMenu, open };
}

const ETF_PRESETS = [
  { code: "510300", name: "沪深300ETF" },
  { code: "510500", name: "中证500ETF" },
  { code: "510050", name: "上证50ETF" },
  { code: "588000", name: "科创50ETF" },
  { code: "159915", name: "创业板ETF" },
  { code: "159941", name: "纳指ETF" },
  { code: "518880", name: "黄金ETF" },
  { code: "512480", name: "半导体ETF" },
  { code: "512880", name: "证券ETF" },
  { code: "512010", name: "医药ETF" },
];

/** 1. 情绪周期（SentimentView + useSentiment 1:1 移植） */
export function SentimentTool({ onPickFund }: ToolProps) {
  const [symbol, setSymbol] = useState("510300");
  const [rangeDays, setRangeDays] = useState("250");
  const [subMode, setSubMode] = useState<"main_cycle" | "fflow" | "rsi" | "volume">("main_cycle");
  const [rows, setRows] = useState<R[]>([]);
  const [fflowMap, setFflowMap] = useState<Map<string, R>>(new Map());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [hR, fR] = await Promise.all([
        v300Get("/api/macro/sentiment/history", { symbol }),
        v300Get("/api/macro/sentiment/fflow", { symbol }).catch(() => ({ data: null })),
      ]);
      const hRaw: R[] = unwrap<R>(hR)?.data ?? [];
      setRows(hRaw);
      const fm = new Map<string, R>();
      const fRaw: R[] = unwrap<R>(fR)?.data ?? [];
      for (const x of fRaw) if (x.date) fm.set(String(x.date).substring(0, 10), x);
      setFflowMap(fm);
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [symbol]);

  useEffect(() => { void load(); }, [load]);

  const sliced = useMemo(() => rows.slice(-parseInt(rangeDays, 10)), [rows, rangeDays]);
  const latest = sliced[sliced.length - 1] ?? {};

  const option = useMemo<EChartsOption | null>(() => {
    if (!sliced.length) return null;
    const dates = sliced.map((r) => String(r.date).substring(0, 10));
    const sub: any[] = [];
    if (subMode === "main_cycle") {
      sub.push(
        { name: "主力进场", type: "bar", data: sliced.map((r) => num(r.entry_indicator)), xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: RISE } },
        { name: "主力拉升", type: "bar", data: sliced.map((r) => num(r.pullup_indicator)), xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: "#fac858" } },
        { name: "主力出货", type: "bar", data: sliced.map((r) => num(r.exit_indicator)), xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: FALL } },
      );
    } else if (subMode === "fflow") {
      sub.push(
        {
          name: "主力净流(亿)", type: "bar",
          data: dates.map((d) => { const v = num(fflowMap.get(d)?.main_net_inflow); return v != null ? +(v / 1e8).toFixed(3) : null; }),
          xAxisIndex: 1, yAxisIndex: 1,
          itemStyle: { color: (p: any) => (Number(p.value) >= 0 ? RISE : FALL) },
        },
        {
          name: "MA5", type: "line", symbol: "none", connectNulls: true,
          data: dates.map((d) => { const v = num(fflowMap.get(d)?.ma5); return v != null ? +(v / 1e8).toFixed(3) : null; }),
          xAxisIndex: 1, yAxisIndex: 1, lineStyle: { width: 1.6, color: "#fac858" },
        },
      );
    } else if (subMode === "rsi") {
      sub.push(
        {
          name: "RSI(14)", type: "line", symbol: "none", data: sliced.map((r) => num(r.rsi_14)), xAxisIndex: 1, yAxisIndex: 1, lineStyle: { width: 2, color: RISE },
          markLine: { silent: true, symbol: "none", data: [{ yAxis: 70, lineStyle: { color: RISE, type: "dashed" } }, { yAxis: 30, lineStyle: { color: FALL, type: "dashed" } }] },
        },
        { name: "ADX", type: "line", symbol: "none", data: sliced.map((r) => num(r.adx)), xAxisIndex: 1, yAxisIndex: 1, lineStyle: { width: 1.6, color: "#5470c6" } },
      );
    } else {
      sub.push({ name: "成交量", type: "bar", data: sliced.map((r) => num(r.volume)), xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: "#409eff" } });
    }
    return buildDualOption({
      dates,
      mainSeriesNames: [`${symbol} 收盘价`],
      subSeriesUnit: subMode === "fflow" ? "亿" : "",
      digits: 3,
      series: [areaSeries(sliced.map((r) => num(r.close)), { name: `${symbol} 收盘价`, color: RISE }), ...sub],
    });
  }, [sliced, fflowMap, subMode, symbol]);

  const descRows = useMemo(() => [...sliced].reverse(), [sliced]);
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.date || "加载中..." },
          { label: "收盘价", value: fnum(latest.close, 3) },
          { label: "RSI(14)", value: fnum(latest.rsi_14, 1) },
          { label: "主力进场", value: fnum(latest.entry_indicator, 3), colorClass: "up" },
          { label: "主力出货", value: fnum(latest.exit_indicator, 3), colorClass: "down" },
        ]}
      />
      <Toolbar
        left={
          <div className="pick-list">
            {ETF_PRESETS.map((e) => (
              <button key={e.code} className={`pick-chip${symbol === e.code ? " on" : ""}`} onClick={() => setSymbol(e.code)}>{e.name}</button>
            ))}
            <button className="btn ghost sm" onClick={() => onPickFund(`${symbol.startsWith("5") ? "sh" : "sz"}${symbol}`)}>详情页 →</button>
          </div>
        }
        right={
          <>
            <RadioBtns value={rangeDays} options={[{ value: "125", label: "近6月" }, { value: "250", label: "近1年" }, { value: "750", label: "近3年" }, { value: "1250", label: "近5年" }, { value: "2500", label: "近10年" }]} onChange={setRangeDays} />
            <RadioBtns value={subMode} options={[{ value: "main_cycle", label: "主力进场/出货" }, { value: "fflow", label: "资金流" }, { value: "rsi", label: "RSI动量" }, { value: "volume", label: "成交量" }]} onChange={(v) => setSubMode(v as any)} />
          </>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载 ETF 情绪周期…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={540} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead><tr><th>日期</th><th>收盘价</th><th>RSI(14)</th><th>主力进场</th><th>主力洗盘</th><th>主力出货</th></tr></thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.date}>
                  <td>{r.date}</td>
                  <td>{fnum(r.close, 3)}</td>
                  <td>{fnum(r.rsi_14, 1)}</td>
                  <td className="up">{fnum(r.entry_indicator, 3)}</td>
                  <td>{fnum(r.wash_indicator, 3)}</td>
                  <td className="down">{fnum(r.exit_indicator, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager total={descRows.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} />
      </SiteCard>
    </div>
  );
}

/** 2. 大盘资金（MarginTradingView 1:1 移植） */
export function MarginHistoryTool() {
  const [years, setYears] = useState("3");
  const [showRzmre, setShowRzmre] = useState(true);
  const [showRzye, setShowRzye] = useState(true);
  const [rows, setRows] = useState<R[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/macro/margin-trading/history");
      const raw: R[] = unwrap<R>(r)?.data ?? [];
      setRows([...raw].sort((a, b) => String(a.date).localeCompare(String(b.date))));
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const sliced = useMemo(() => rows.slice(-(parseInt(years, 10) * 245)), [rows, years]);
  const latest = sliced[sliced.length - 1] ?? {};

  const option = useMemo<EChartsOption | null>(() => {
    if (!sliced.length) return null;
    const dates = sliced.map((r) => String(r.date).substring(0, 10));
    const sub: any[] = [];
    if (showRzmre) sub.push({ name: "融资买入额", type: "bar", data: sliced.map((r) => num(r.rzmre)), xAxisIndex: 1, yAxisIndex: 1, itemStyle: { color: "#409eff" } });
    if (showRzye) sub.push({ name: "融资余额", type: "line", symbol: "none", data: sliced.map((r) => num(r.rzye)), xAxisIndex: 1, yAxisIndex: showRzmre ? 2 : 1, lineStyle: { width: 2, color: "#fac858" } });
    const yAxes: any[] = [yAxisCfg({ gridIndex: 0 })];
    if (showRzmre && showRzye) yAxes.push({ ...yAxisCfg({ gridIndex: 1 }), position: "left" }, { ...yAxisCfg({ gridIndex: 1 }), position: "right" });
    else yAxes.push(yAxisCfg({ gridIndex: 1 }));
    return buildDualOption({
      dates,
      yAxis: yAxes,
      mainSeriesNames: ["沪深300"],
      subSeriesUnit: "亿",
      series: [areaSeries(sliced.map((r) => num(r.sh300_close)), { name: "沪深300", color: RISE }), ...sub],
    });
  }, [sliced, showRzmre, showRzye]);

  const descRows = useMemo(() => [...sliced].reverse(), [sliced]);
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.date || "加载中..." },
          { label: "沪深300", value: fnum(latest.sh300_close) },
          { label: "融资余额", value: fnum(latest.rzye), suffix: "亿" },
          { label: "融资买入额", value: fnum(latest.rzmre), suffix: "亿" },
        ]}
      />
      <Toolbar
        left={<RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />}
        right={
          <div className="row gap12 tiny">
            <label className="row gap4" style={{ cursor: "pointer" }}><input type="checkbox" checked={showRzmre} onChange={() => setShowRzmre((v) => !v)} /> 融资买入额(柱)</label>
            <label className="row gap4" style={{ cursor: "pointer" }}><input type="checkbox" checked={showRzye} onChange={() => setShowRzye((v) => !v)} /> 融资余额(线)</label>
          </div>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载大盘两融数据…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={540} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <table className="site-table">
          <thead><tr><th>日期</th><th>沪深300</th><th>融资买入额(亿)</th><th>融资余额(亿)</th></tr></thead>
          <tbody>
            {paged.map((r) => (
              <tr key={r.date}><td>{r.date}</td><td>{fnum(r.sh300_close)}</td><td>{fnum(r.rzmre)}</td><td>{fnum(r.rzye)}</td></tr>
            ))}
          </tbody>
        </table>
        <Pager total={descRows.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} />
      </SiteCard>
    </div>
  );
}

/** 3. 行业宽度（ToolsIndustryBreadthView.C9Y2f8ml.js 1:1 移植 — 彻底修复空白卡片与数值不对齐问题） */
type BreadthDim = "composite" | "breadth" | "rsi" | "crowding" | "close_strength" | "yin_days" | "distribution" | "score";
const BREADTH_THRESH: Record<string, { t: number; c: string }[]> = {
  breadth: [{ t: 80, c: "lv1-strong" }, { t: 65, c: "lv2-good" }, { t: 50, c: "lv3-neutral" }, { t: 35, c: "lv4-weak" }],
  rsi: [{ t: 80, c: "lv5-danger" }, { t: 70, c: "lv4-weak" }, { t: 55, c: "lv1-strong" }, { t: 45, c: "lv2-good" }, { t: 35, c: "lv3-neutral" }, { t: 20, c: "lv4-weak" }],
  crowding: [{ t: 2, c: "lv5-danger" }, { t: 1.5, c: "lv4-weak" }, { t: 1.2, c: "lv2-good" }, { t: 0.8, c: "lv1-strong" }, { t: 0.5, c: "lv3-neutral" }],
  score: [{ t: 7, c: "lv1-strong" }, { t: 5, c: "lv2-good" }, { t: 3, c: "lv3-neutral" }, { t: 0, c: "lv4-weak" }],
  close_strength: [{ t: 8, c: "lv1-strong" }, { t: 6, c: "lv2-good" }, { t: 4, c: "lv3-neutral" }, { t: 2, c: "lv4-weak" }],
  momentum: [{ t: 1, c: "lv1-strong" }, { t: 0, c: "lv2-good" }, { t: -1, c: "lv3-neutral" }, { t: -3, c: "lv4-weak" }],
  distribution: [{ t: 7, c: "lv5-danger" }, { t: 4, c: "lv4-weak" }, { t: 2, c: "lv3-neutral" }, { t: 0.5, c: "lv2-good" }],
  yinDays: [{ t: 5, c: "lv5-danger" }, { t: 3, c: "lv4-weak" }, { t: 2, c: "lv3-neutral" }, { t: 1, c: "lv2-good" }],
};

function heatClass(v: number | null, rules: { t: number; c: string }[]): string {
  if (v == null) return "";
  for (const r of rules) if (v >= r.t) return r.c;
  return "lv5-danger";
}

export function IndustryBreadthTool({ onPickFund }: ToolProps) {
  const [dim, setDim] = useState<BreadthDim>("composite");
  const [sortProp, setSortProp] = useState("score");
  const [sortDesc, setSortDesc] = useState(true);
  const [rows, setRows] = useState<R[]>([]);
  const [histDates, setHistDates] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/etfs/industry-breadth");
      const d = unwrap<R>(r);
      setRows(d?.industries ?? []);
      setHistDates(d?.history_dates ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const sorted = useMemo(() => {
    const arr = [...rows];
    arr.sort((a, b) => {
      const av = a[sortProp], bv = b[sortProp];
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      if (typeof av === "string") return sortDesc ? String(bv).localeCompare(String(av), "zh") : String(av).localeCompare(String(bv), "zh");
      return sortDesc ? Number(bv) - Number(av) : Number(av) - Number(bv);
    });
    return arr;
  }, [rows, sortProp, sortDesc]);

  const highScore = useMemo(() => rows.filter((r) => r.score != null && Number(r.score) >= 5).length, [rows]);
  const riskAlert = useMemo(() => rows.filter((r) => r.distribution_risk != null && Number(r.distribution_risk) >= 4).length, [rows]);
  const revDates = useMemo(() => [...histDates].reverse(), [histDates]);

  const DIM_META: Record<BreadthDim, { label: string; historyKey: string }> = {
    composite: { label: "综合", historyKey: "" },
    breadth: { label: "趋势", historyKey: "breadth_history" },
    rsi: { label: "RSI动量", historyKey: "rsi_history" },
    crowding: { label: "量能", historyKey: "crowding_history" },
    close_strength: { label: "K线形态", historyKey: "close_strength_history" },
    yin_days: { label: "连阴", historyKey: "consecutive_yin_history" },
    distribution: { label: "出货风险", historyKey: "distribution_risk_history" },
    score: { label: "评分", historyKey: "score_history" },
  };

  const ruleKeyFor = (d: BreadthDim) => d === "yin_days" ? "yinDays" : d === "distribution" ? "distribution" : d;

  const COMPOSITE_COLS = [
    { prop: "breadth", label: "趋势", rule: BREADTH_THRESH.breadth, fmt: (v: any) => (v != null ? Number(v).toFixed(1) : "-") },
    { prop: "short_term_momentum", label: "动量", rule: BREADTH_THRESH.momentum, fmt: (v: any) => (v != null ? `${Number(v) >= 0 ? "+" : ""}${Number(v).toFixed(1)}%` : "-") },
    { prop: "close_strength", label: "K 线", rule: BREADTH_THRESH.close_strength, fmt: (v: any) => (v != null ? String(Math.round(Number(v))) : "-") },
    { prop: "distribution_risk", label: "出货", rule: BREADTH_THRESH.distribution, fmt: (v: any) => (v != null ? Number(v).toFixed(1) : "-") },
    { prop: "consecutive_yin_days", label: "连阴", rule: BREADTH_THRESH.yinDays, fmt: (v: any) => (v != null && Number(v) > 0 ? `${v}天` : "—") },
    { prop: "score", label: "评分", rule: BREADTH_THRESH.score, fmt: (v: any) => (v != null ? Number(v).toFixed(1) : "-") },
  ];

  const toggleSort = (prop: string) => {
    if (sortProp === prop) setSortDesc((d) => !d);
    else { setSortProp(prop); setSortDesc(true); }
  };

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "行业总数", value: rows.length },
          { label: "★ 评分≥5", value: highScore, suffix: "个", colorClass: "up" },
          { label: "出货告警", value: riskAlert, suffix: "个", colorClass: "down" },
        ]}
      />
      <Toolbar
        left={
          <RadioBtns
            value={dim}
            options={[
              { value: "composite", label: "综合" }, { value: "breadth", label: "趋势" },
              { value: "rsi", label: "RSI" }, { value: "crowding", label: "量能" },
              { value: "close_strength", label: "K线" }, { value: "yin_days", label: "连阴" },
              { value: "distribution", label: "出货" }, { value: "score", label: "评分" },
            ]}
            onChange={(v) => setDim(v as BreadthDim)}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载行业宽度矩阵…" /> : null}
      <SiteCard title={`${DIM_META[dim].label}（${rows.length} 个行业）`}>
        <div style={{ overflowX: "auto", maxHeight: 600 }}>
          {dim === "composite" ? (
            <table className="site-table">
              <thead>
                <tr>
                  <th style={{ cursor: "pointer" }} onClick={() => toggleSort("short_name")}>行业 {sortProp === "short_name" ? (sortDesc ? "▼" : "▲") : ""}</th>
                  {COMPOSITE_COLS.map((c) => (
                    <th key={c.prop} className="c" style={{ cursor: "pointer" }} onClick={() => toggleSort(c.prop)}>
                      {c.label} {sortProp === c.prop ? (sortDesc ? "▼" : "▲") : ""}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sorted.map((r) => (
                  <tr key={r.code || r.short_name}>
                    <td>
                      <span
                        className="clickable"
                        style={{ color: "#409eff", fontWeight: 600 }}
                        onClick={() => r.code && onPickFund(`${String(r.code).startsWith("5") ? "sh" : "sz"}${r.code}`)}
                      >
                        {r.short_name || r.name}
                      </span>
                    </td>
                    {COMPOSITE_COLS.map((c) => (
                      <td key={c.prop} className={`c ${heatClass(num(r[c.prop]), c.rule)}`}>
                        {c.fmt(r[c.prop])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <table className="site-table">
              <thead>
                <tr>
                  <th>行业</th>
                  {revDates.map((d) => <th key={d}>{d}</th>)}
                </tr>
              </thead>
              <tbody>
                {sorted.map((r) => {
                  const arr: any[] = r[DIM_META[dim].historyKey] ?? [];
                  return (
                    <tr key={r.code || r.short_name}>
                      <td>
                        <span
                          className="clickable"
                          style={{ color: "#409eff", fontWeight: 600 }}
                          onClick={() => r.code && onPickFund(`${String(r.code).startsWith("5") ? "sh" : "sz"}${r.code}`)}
                        >
                          {r.short_name || r.name}
                        </span>
                      </td>
                      {revDates.map((dt, idx) => {
                        const i = arr.length - 1 - idx;
                        const v = i >= 0 && i < arr.length ? num(arr[i]) : null;
                        const disp = v == null ? "-" : (dim === "close_strength" || dim === "yin_days" ? String(Math.round(v)) : v.toFixed(1));
                        return (
                          <td key={dt} className={heatClass(v, BREADTH_THRESH[ruleKeyFor(dim)] ?? [])}>
                            {disp}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </SiteCard>
    </div>
  );
}

/** 4. 个股资金（ToolsMarginTradingView 1:1 移植） */
export function StockMarginTool(p: ToolProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [q, setQ] = useState("");
  const [minPct, setMinPct] = useState("");
  const [maxPct, setMaxPct] = useState("");
  const [minScore, setMinScore] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useStockCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/margin-trading");
      setRows(unwrap<R[]>(r) ?? []);
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const lo = minPct !== "" ? Number(minPct) : null;
    const hi = maxPct !== "" ? Number(maxPct) : null;
    const ms = minScore !== "" ? Number(minScore) : null;
    return rows.filter((r) => {
      if (ql && !`${r.code ?? ""} ${r.name ?? ""}`.toLowerCase().includes(ql)) return false;
      const pc = num(r.pct_chg);
      if (lo != null && Number.isFinite(lo) && (pc == null || pc < lo)) return false;
      if (hi != null && Number.isFinite(hi) && (pc == null || pc > hi)) return false;
      const sc = num(r.total_score);
      if (ms != null && Number.isFinite(ms) && (sc == null || sc < ms)) return false;
      return true;
    });
  }, [rows, q, minPct, maxPct, minScore]);

  const paged = useMemo(() => filtered.slice((page - 1) * pageSize, page * pageSize), [filtered, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <div className="row gap8" style={{ flexWrap: "wrap" }}>
            <input className="input" style={{ width: 150 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="代码 / 名称" />
            <input className="input" style={{ width: 90 }} value={minPct} onChange={(e) => { setMinPct(e.target.value); setPage(1); }} placeholder="涨跌幅 ≥ %" />
            <input className="input" style={{ width: 90 }} value={maxPct} onChange={(e) => { setMaxPct(e.target.value); setPage(1); }} placeholder="涨跌幅 ≤ %" />
            <input className="input" style={{ width: 95 }} value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }} placeholder="性价比 ≥" />
            <button className="btn ghost sm" onClick={() => { setQ(""); setMinPct(""); setMaxPct(""); setMinScore(""); setPage(1); }}>重置</button>
          </div>
        }
        right={<span className="tiny muted">共 {filtered.length} 只 · 右键行加自选/回测</span>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载个股融资资金…" /> : null}
      <SiteCard title="个股资金（融资净买入排行）">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>排名</th><th>代码</th><th>股票名称</th><th>最新价</th><th>涨跌幅</th>
                <th>融资净买入额</th><th>占流通市值比</th><th>余额增长率</th>
                <th>3日变化</th><th>5日变化</th><th>10日变化</th><th>性价比</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r, i) => {
                const code = cleanCode(r.code);
                return (
                  <tr key={r.code || i} className="clickable" onClick={() => p.onPick(code)} onContextMenu={(e) => ctx.open(e, code, r.name)}>
                    <td>{(page - 1) * pageSize + i + 1}</td>
                    <td className="mono">{code}</td>
                    <td><b>{r.name}</b></td>
                    <td>{fnum(r.price)}</td>
                    <td className={chgClass(r.pct_chg)}>{r.pct_chg != null ? `${Number(r.pct_chg) >= 0 ? "+" : ""}${fnum(r.pct_chg)}%` : "-"}</td>
                    <td className={chgClass(r.rzjme)}>{money(num(r.rzjme))}</td>
                    <td>{r.rzyezb != null ? `${fnum(r.rzyezb)}%` : "-"}</td>
                    <td className={chgClass(r.fin_balance_gr)}>{r.fin_balance_gr != null ? `${fnum(r.fin_balance_gr)}%` : "-"}</td>
                    <td className={chgClass(r.rchange3d)}>{r.rchange3d != null ? `${fnum(r.rchange3d)}%` : "-"}</td>
                    <td className={chgClass(r.rchange5d)}>{r.rchange5d != null ? `${fnum(r.rchange5d)}%` : "-"}</td>
                    <td className={chgClass(r.rchange10d)}>{r.rchange10d != null ? `${fnum(r.rchange10d)}%` : "-"}</td>
                    <td><Badge tone="info">{fnum(r.total_score, 1)}</Badge></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Pager total={filtered.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 5. 个股热度（ToolsHotStocksView 1:1 移植） */
export function HotStocksTool(p: ToolProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [q, setQ] = useState("");
  const [minPct, setMinPct] = useState("");
  const [minHsl, setMinHsl] = useState("");
  const [minScore, setMinScore] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useStockCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/hot-stocks");
      setRows(unwrap<R[]>(r) ?? []);
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const mp = minPct !== "" ? Number(minPct) : null;
    const mh = minHsl !== "" ? Number(minHsl) : null;
    const ms = minScore !== "" ? Number(minScore) : null;
    return rows.filter((r) => {
      if (ql && !`${r.code ?? ""} ${r.name ?? ""} ${r.industry_name ?? ""}`.toLowerCase().includes(ql)) return false;
      const pc = num(r.pct_chg);
      if (mp != null && Number.isFinite(mp) && (pc == null || pc < mp)) return false;
      const hsl = num(r.hsl);
      if (mh != null && Number.isFinite(mh) && (hsl == null || hsl < mh)) return false;
      const sc = num(r.total_score);
      if (ms != null && Number.isFinite(ms) && (sc == null || sc < ms)) return false;
      return true;
    });
  }, [rows, q, minPct, minHsl, minScore]);

  const paged = useMemo(() => filtered.slice((page - 1) * pageSize, page * pageSize), [filtered, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <div className="row gap8" style={{ flexWrap: "wrap" }}>
            <input className="input" style={{ width: 150 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="代码 / 名称 / 行业" />
            <input className="input" style={{ width: 90 }} value={minPct} onChange={(e) => { setMinPct(e.target.value); setPage(1); }} placeholder="涨跌幅 ≥ %" />
            <input className="input" style={{ width: 90 }} value={minHsl} onChange={(e) => { setMinHsl(e.target.value); setPage(1); }} placeholder="换手率 ≥ %" />
            <input className="input" style={{ width: 95 }} value={minScore} onChange={(e) => { setMinScore(e.target.value); setPage(1); }} placeholder="性价比 ≥" />
            <button className="btn ghost sm" onClick={() => { setQ(""); setMinPct(""); setMinHsl(""); setMinScore(""); setPage(1); }}>重置</button>
          </div>
        }
        right={<span className="tiny muted">共 {filtered.length} 只</span>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载个股热度榜…" /> : null}
      <SiteCard title="个股热度（人气排行）">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>排名</th><th>变化</th><th>代码</th><th>股票名称</th><th>行业</th>
                <th>最新价</th><th>涨跌幅</th><th>换手率</th><th>成交额</th>
                <th>估值分</th><th>基本面</th><th>性价比</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r, i) => {
                const code = cleanCode(r.code);
                const rc = num(r.his_rank_change ?? r.rank_change);
                return (
                  <tr key={code + i} className="clickable" onClick={() => p.onPick(code)} onContextMenu={(e) => ctx.open(e, code, r.name)}>
                    <td><b>#{r.rank ?? i + 1}</b></td>
                    <td className={rc && rc > 0 ? "up" : rc && rc < 0 ? "down" : "muted"}>
                      {rc == null || rc === 0 ? "-" : rc > 0 ? `▲${rc}` : `▼${Math.abs(rc)}`}
                    </td>
                    <td className="mono">{code}</td>
                    <td><b>{r.name}</b></td>
                    <td className="tiny muted">{r.industry_name || "-"}</td>
                    <td>{fnum(r.price)}</td>
                    <td className={chgClass(r.pct_chg)}>{r.pct_chg != null ? `${Number(r.pct_chg) >= 0 ? "+" : ""}${fnum(r.pct_chg)}%` : "-"}</td>
                    <td>{r.hsl != null ? `${fnum(r.hsl)}%` : "-"}</td>
                    <td>{money(num(r.turnover))}</td>
                    <td>{fnum(r.market_cap_score, 1)}</td>
                    <td>{fnum(r.profit_score, 1)}</td>
                    <td><Badge tone="info">{fnum(r.total_score, 1)}</Badge></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Pager total={filtered.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 6. 机构动向（ToolsSocialSecurityView 1:1 移植 — 精确对齐 funds/hold_num_wan/market_cap_yi/float_pct/change_ratio/holders） */
export function SocialSecurityTool(p: ToolProps) {
  const [orgType, setOrgType] = useState("all");
  const [types, setTypes] = useState<{ key: string; label: string }[]>([{ key: "all", label: "全部机构" }]);
  const [reportName, setReportName] = useState("");
  const [rows, setRows] = useState<R[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(30);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useStockCtx(p);

  useEffect(() => {
    v300Get("/api/tools/social-security/types")
      .then((r) => { const d = unwrap<any[]>(r); if (Array.isArray(d) && d.length) setTypes(d); })
      .catch(() => {});
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/social-security", { type: orgType, page, page_size: pageSize });
      const d = unwrap<R>(r);
      setReportName(d?.report_date_name ?? "");
      setTotal(d?.total ?? (d?.rows?.length || 0));
      setRows(d?.rows ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [orgType, page, pageSize]);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <RadioBtns
            value={orgType}
            options={types.map((t) => ({ value: t.key, label: t.label }))}
            onChange={(v) => { setOrgType(v); setPage(1); }}
          />
        }
        right={<span className="tiny muted">报告期：<b>{reportName || "—"}</b> · 共 {total} 只</span>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载机构重仓动向…" /> : null}
      <SiteCard title={`机构重仓与持仓变动 · ${reportName || "最新"}`}>
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>机构家数</th><th>持股量(万股)</th>
                <th>持股市值(亿)</th><th>占流通股(%)</th><th>数量变化比例(%)</th>
                <th>估值</th><th>基本面</th><th>性价比</th><th>机构明细</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const code = cleanCode(r.code);
                const holders: R[] = r.holders ?? [];
                const isOpen = expanded === code;
                return (
                  <>
                    <tr key={code} className="clickable" onClick={() => p.onPick(code)} onContextMenu={(e) => ctx.open(e, code, r.name)}>
                      <td className="mono">{code}</td>
                      <td><b>{r.name}</b></td>
                      <td>{r.funds ?? holders.length ?? "-"}</td>
                      <td>{fnum(r.hold_num_wan, 1)}</td>
                      <td>{fnum(r.market_cap_yi, 2)}</td>
                      <td>{r.float_pct != null ? `${fnum(r.float_pct, 2)}%` : "-"}</td>
                      <td className={chgClass(r.change_ratio)}>{r.change_ratio != null ? `${Number(r.change_ratio) >= 0 ? "+" : ""}${fnum(r.change_ratio, 2)}%` : "-"}</td>
                      <td>{fnum(r.market_cap_score, 1)}</td>
                      <td>{fnum(r.profit_score, 1)}</td>
                      <td><Badge tone="info">{fnum(r.total_score, 1)}</Badge></td>
                      <td>
                        {holders.length ? (
                          <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); setExpanded(isOpen ? null : code); }}>
                            {isOpen ? "收起" : `展开(${holders.length})`}
                          </button>
                        ) : "-"}
                      </td>
                    </tr>
                    {isOpen && holders.length ? (
                      <tr key={code + "-h"}>
                        <td colSpan={11} style={{ textAlign: "left", background: "var(--panel-2)", padding: "8px 14px" }}>
                          <div className="row gap8" style={{ flexWrap: "wrap" }}>
                            {holders.map((h, idx) => (
                              <Badge key={idx} tone="info">
                                {h.holder_name || h.org_name || "机构"} · {h.hold_change_state || ""} {h.hold_num_wan != null ? `${fnum(h.hold_num_wan, 1)}万股` : ""}
                              </Badge>
                            ))}
                          </div>
                        </td>
                      </tr>
                    ) : null}
                  </>
                );
              })}
            </tbody>
          </table>
        </div>
        <Pager total={total} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 30, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}
