import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { EChart } from "../components/EChart";
import { CheckGroup, MetricBar, Pager, RadioBtns, SiteCard, Toolbar } from "../components/SiteUI";
import { Badge, ErrorBox, Loading } from "../components/ui";
import {
  areaSeries,
  buildDualOption,
  chgClass,
  FALL,
  fmtMonthCN,
  fnum,
  forecastMerge,
  forecastSeries,
  RISE,
  yAxisCfg,
} from "../lib/macroCharts";
import { unwrap, v300Get } from "../lib/v300";

type R = Record<string, any>;

const MACRO_SIDEBAR: { id: string; label: string; icon: string }[] = [
  { id: "a_stock", label: "A股走势", icon: "📈" },
  { id: "us_stock", label: "美股走势", icon: "🇺🇸" },
  { id: "gold", label: "黄金走势", icon: "🪙" },
  { id: "cycle", label: "经济周期", icon: "🔄" },
  { id: "operation", label: "经济运行", icon: "⚙️" },
  { id: "troika", label: "三驾马车", icon: "🚂" },
  { id: "ai_macro", label: "AI宏观", icon: "🧠" },
  { id: "ai_house", label: "AI房价", icon: "🏠" },
];

function num(v: any): number | null {
  if (v === null || v === undefined || v === "" || v === "-") return null;
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  return Number.isFinite(n) ? n : null;
}

/** 1. A股走势（MarketValuationView.CHXK23l3.js 1:1 移植） */
function AStockMacro() {
  const [years, setYears] = useState("3");
  const [ind, setInd] = useState<"pe" | "pb" | "roe" | "spread" | "cn10" | "us10" | "cn_us">("pe");
  const [rows, setRows] = useState<R[]>([]);
  const [spreadRows, setSpreadRows] = useState<R[]>([]);
  const [sig, setSig] = useState<R | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const limit = parseInt(years, 10) * 250;
      const [p, x, r] = await Promise.all([
        v300Get("/api/macro/market-valuation/history", { limit }),
        v300Get("/api/macro/market-valuation/forecast-signal"),
        v300Get("/api/macro/equity-bond-spread/history", { limit }),
      ]);
      const sigD = unwrap<R>(x);
      setSig(sigD?.data ?? sigD ?? null);
      const spRaw = unwrap<R>(r);
      const spArr: R[] = Array.isArray(spRaw) ? spRaw : (spRaw?.data ?? []);
      setSpreadRows(spArr);
      const valRaw = unwrap<R>(p);
      const valArr: R[] = [...(valRaw?.data ?? valRaw ?? [])].sort((a, b) => String(a.date).localeCompare(String(b.date)));
      if (spArr.length) {
        const spMap = new Map<string, R>();
        for (const s of spArr) spMap.set(String(s.date).substring(0, 10), s);
        for (const row of valArr) {
          const s = spMap.get(String(row.date).substring(0, 10));
          if (s) {
            row.equity_bond_spread = s.equity_bond_spread;
            row.cn10 = s.cn10;
            row.us10 = s.us10;
            row.cn_us_spread = s.cn10 != null && s.us10 != null ? Number(s.cn10) - Number(s.us10) : null;
          }
        }
      }
      setRows(valArr);
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const latest = rows[rows.length - 1] ?? {};
  const latestSp = spreadRows[spreadRows.length - 1] ?? {};

  const sigInfo = useMemo(() => {
    if (!sig) return { label: "加载中...", cls: "", detail: "" };
    const detail = `PE 分位 ${sig.pe_percentile ?? "-"}% · 利差分位 ${sig.spread_percentile ?? "-"}% · 评分 ${sig.score != null ? (Number(sig.score) * 100).toFixed(0) : "-"}`;
    if (sig.signal === "bullish") return { label: "看涨", cls: "up", detail };
    if (sig.signal === "bearish") return { label: "看跌", cls: "down", detail };
    return { label: "中性", cls: "", detail };
  }, [sig]);

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const cfg: Record<typeof ind, { field: string; name: string; color: string; source: "val" | "sp" }> = {
      pe: { field: "pe_ratio", name: "PE", color: "#5470c6", source: "val" },
      pb: { field: "pb_ratio", name: "PB", color: "#91cc75", source: "val" },
      roe: { field: "roe_ratio", name: "ROE", color: "#fac858", source: "val" },
      spread: { field: "equity_bond_spread", name: "股债利差", color: "#ef5350", source: "sp" },
      cn10: { field: "cn10", name: "中国10年期", color: "#5470c6", source: "sp" },
      us10: { field: "us10", name: "美国10年期", color: "#91cc75", source: "sp" },
      cn_us: { field: "_cn_us", name: "中美利差", color: "#fac858", source: "sp" },
    };
    const a = cfg[ind];
    const merged = forecastMerge(rows.map((r) => ({ date: String(r.date), close: parseFloat(r.close) })), sig, "exactDate");
    const srcArr = a.source === "sp" ? spreadRows : rows;
    const map = new Map<string, number | null>();
    for (const o of srcArr) {
      const dt = String(o.date).substring(0, 10);
      map.set(dt, a.field === "_cn_us" ? (o.cn10 != null && o.us10 != null ? Number(o.cn10) - Number(o.us10) : null) : num(o[a.field]));
    }
    const subVals = merged.xAxisDates.map((d) => map.get(d) ?? null);
    const valid = subVals.filter((v): v is number => v != null).sort((x, y) => x - y);
    const q1 = valid[Math.floor(valid.length * 0.25)];
    const q2 = valid[Math.floor(valid.length * 0.5)];
    const q3 = valid[Math.floor(valid.length * 0.75)];
    const markData = [
      q1 !== undefined ? { name: "Q1", yAxis: q1, lineStyle: { color: "#91cc75", type: "dashed" } } : null,
      q2 !== undefined ? { name: "Q2", yAxis: q2, lineStyle: { color: "#fac858", type: "dashed" } } : null,
      q3 !== undefined ? { name: "Q3", yAxis: q3, lineStyle: { color: "#ee6666", type: "dashed" } } : null,
    ].filter(Boolean);

    return buildDualOption({
      dates: merged.xAxisDates,
      mainSeriesNames: ["沪深300", "预测线"],
      mainSeriesUnit: "",
      subSeriesUnit: ind === "roe" || ind === "spread" || ind === "cn10" || ind === "us10" || ind === "cn_us" ? "%" : "",
      series: [
        areaSeries(merged.historicalPrices, { name: "沪深300", color: RISE }),
        forecastSeries(merged.forecastPrices),
        {
          name: a.name,
          type: "line",
          data: subVals,
          smooth: false,
          symbol: "none",
          connectNulls: true,
          lineStyle: { width: 2, color: a.color },
          xAxisIndex: 1,
          yAxisIndex: 1,
          markLine: markData.length ? {
            silent: true,
            symbol: "none",
            label: { position: "insideEndTop", formatter: (o: any) => `${o.name}: ${o.value != null ? Number(o.value).toFixed(2) : "--"}` },
            data: markData,
          } : undefined,
        },
      ],
    });
  }, [rows, spreadRows, sig, ind]);

  const descRows = useMemo(() => [...rows].reverse(), [rows]);
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "A股方向信号", value: sigInfo.label, colorClass: sigInfo.cls, suffix: sigInfo.detail },
          { label: "最新数据", value: latest.date || "加载中..." },
          { label: "沪深300", value: fnum(latest.close) },
          { label: "PE", value: fnum(latest.pe_ratio) },
          { label: "股债利差", value: fnum(latestSp.equity_bond_spread), suffix: "%" },
          { label: "中国10年期", value: fnum(latestSp.cn10), suffix: "%" },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns
              value={ind}
              options={[
                { value: "pe", label: "PE" }, { value: "pb", label: "PB" }, { value: "roe", label: "ROE" },
                { value: "spread", label: "股债利差" }, { value: "cn10", label: "中国10年期" }, { value: "us10", label: "美国10年期" }, { value: "cn_us", label: "中美利差" },
              ]}
              onChange={(v) => setInd(v as any)}
            />
          </>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载 A股走势数据…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>日期</th><th>沪深300</th><th>PE</th><th>PB</th><th>ROE</th>
                <th>股债利差</th><th>中国10年期</th><th>美国10年期</th><th>中美利差</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.date}>
                  <td>{r.date}</td>
                  <td>{fnum(r.close)}</td>
                  <td>{fnum(r.pe_ratio)}</td>
                  <td>{fnum(r.pb_ratio)}</td>
                  <td>{r.roe_ratio != null ? `${(Number(r.roe_ratio) * 100).toFixed(2)}%` : "-"}</td>
                  <td>{r.equity_bond_spread != null ? `${fnum(r.equity_bond_spread)}%` : "-"}</td>
                  <td>{r.cn10 != null ? `${fnum(r.cn10)}%` : "-"}</td>
                  <td>{r.us10 != null ? `${fnum(r.us10)}%` : "-"}</td>
                  <td className={chgClass(r.cn_us_spread)}>{r.cn_us_spread != null ? `${fnum(r.cn_us_spread)}%` : "-"}</td>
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

/** 2. 美股走势（UsStockCycleView.Bjbpx-VL.js 1:1 移植：日线绘图 + 连续曲线 + 月度历史表） */
function UsStockMacro() {
  const [years, setYears] = useState("3");
  const [chartType, setChartType] = useState<"fundamental" | "rate" | "bond">("fundamental");
  const [inds, setInds] = useState<string[]>(["inflation_rate", "unemployment_rate"]);
  const [dailyRows, setDailyRows] = useState<R[]>([]);
  const [monthlyRows, setMonthlyRows] = useState<R[]>([]);
  const [forecast, setForecast] = useState<R | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [iRes, fRes] = await Promise.all([
        v300Get("/api/macro/us-stock-cycle/data"),
        v300Get("/api/macro/us-stock-cycle/price-forecast", { months: 12 }),
      ]);
      const fD = unwrap<R>(fRes);
      setForecast(fD?.data ?? fD ?? null);
      const raw: R[] = unwrap<R>(iRes)?.data ?? unwrap<R>(iRes) ?? [];
      const cut = new Date();
      cut.setFullYear(cut.getFullYear() - parseInt(years, 10));
      const cutStr = cut.toISOString().split("T")[0];
      const filtered = raw.filter((x) => String(x.date) >= cutStr);
      setDailyRows(filtered.map((x) => ({ ...x, us2_10: x.spread })));

      const map = new Map<string, R>();
      for (const i of filtered) {
        const ym = String(i.date).substring(0, 7);
        if (!map.has(ym)) {
          map.set(ym, {
            month: ym, us_stock_price: null, gold_reserve: null,
            inflation_rate: null, nominal_rate: null, real_rate: null,
            unemployment_rate: null, us10: null, us2_10: null,
          });
        }
        const f = map.get(ym)!;
        f.us_stock_price = parseFloat(i.price) || f.us_stock_price;
        f.inflation_rate = parseFloat(i.inflation_rate) || f.inflation_rate;
        f.nominal_rate = parseFloat(i.interest_rate) || f.nominal_rate;
        const ir = parseFloat(i.interest_rate) || 0;
        const inf = parseFloat(i.inflation_rate) || 0;
        if (ir !== 0 && inf !== 0) f.real_rate = ir - inf;
        f.unemployment_rate = parseFloat(i.unemployment_rate) || f.unemployment_rate;
        f.gold_reserve = parseFloat(i.gold_reserve) || f.gold_reserve;
        f.us10 = parseFloat(i.us10) || f.us10;
        f.us2_10 = parseFloat(i.spread) || f.us2_10;
      }
      setMonthlyRows(Array.from(map.values()).sort((a, b) => b.month.localeCompare(a.month)));
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const switchType = (t: "fundamental" | "rate" | "bond") => {
    setChartType(t);
    if (t === "fundamental") setInds(["inflation_rate", "unemployment_rate"]);
    else if (t === "rate") setInds(["nominal_rate", "real_rate"]);
    else setInds(["us10", "us2_10"]);
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!dailyRows.length) return null;
    const merged = forecastMerge(
      dailyRows.map((r) => ({ date: String(r.date), close: parseFloat(r.price) })),
      forecast,
      "month",
    );
    const k = merged.xAxisDates;
    const mMap = new Map<string, R>();
    for (const r of monthlyRows) mMap.set(r.month, r);
    const byM = (d: string, f: string) => num(mMap.get(d.substring(0, 7))?.[f]);
    const dMap = new Map<string, R>();
    for (const r of dailyRows) dMap.set(String(r.date).substring(0, 10), r);

    const sub: any[] = [];
    if (inds.includes("inflation_rate")) {
      sub.push({
        name: "核心通胀率", type: "line", data: k.map((d) => byM(d, "inflation_rate")),
        smooth: false, symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#4ECDC4" }, xAxisIndex: 1, yAxisIndex: 1,
        markLine: { silent: true, symbol: "none", label: { position: "insideEndTop", formatter: "目标: 2%" }, data: [{ yAxis: 2, lineStyle: { color: "#999", type: "dashed" } }] },
      });
    }
    if (inds.includes("nominal_rate")) {
      sub.push({
        name: "名义利率", type: "line", data: k.map((d) => byM(d, "nominal_rate")),
        smooth: false, symbol: "none", connectNulls: true, step: "end", lineStyle: { width: 2, color: "#95E1D3" }, xAxisIndex: 1, yAxisIndex: 1,
      });
    }
    if (inds.includes("real_rate")) {
      sub.push({
        name: "实际利率", type: "line", data: k.map((d) => byM(d, "real_rate")),
        smooth: false, symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#F38181" }, xAxisIndex: 1, yAxisIndex: 1,
        markLine: { silent: true, symbol: "none", label: { position: "insideEndTop", formatter: "零利率" }, data: [{ yAxis: 0, lineStyle: { color: "#999", type: "dashed" } }] },
        areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: "rgba(243,129,129,0.3)" }, { offset: 1, color: "rgba(243,129,129,0.05)" }] } },
      });
    }
    if (inds.includes("unemployment_rate")) {
      sub.push({
        name: "失业率", type: "line", data: k.map((d) => byM(d, "unemployment_rate")),
        smooth: false, symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#FFB347" }, xAxisIndex: 1, yAxisIndex: 1,
      });
    }
    if (inds.includes("us10")) {
      sub.push({
        name: "10年期", type: "line", data: k.map((d) => num(dMap.get(d)?.us10)),
        smooth: false, symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#91cc75" }, xAxisIndex: 1, yAxisIndex: 1,
      });
    }
    if (inds.includes("us2_10")) {
      sub.push({
        name: "2-10年期", type: "line", data: k.map((d) => num(dMap.get(d)?.us2_10)),
        smooth: false, symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#FF6B6B" }, xAxisIndex: 1, yAxisIndex: 1,
      });
    }

    return buildDualOption({
      dates: k,
      mainSeriesNames: ["纳指100ETF", "预测线"],
      mainSeriesUnit: " 元",
      subSeriesUnit: "%",
      series: [
        areaSeries(merged.historicalPrices, { name: "纳指100ETF", color: "#667EEA" }),
        forecastSeries(merged.forecastPrices),
        ...sub,
      ],
    });
  }, [dailyRows, monthlyRows, forecast, inds]);

  const latest = monthlyRows[0] ?? {};
  const paged = useMemo(() => monthlyRows.slice((page - 1) * pageSize, page * pageSize), [monthlyRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.month ? fmtMonthCN(latest.month) : "加载中..." },
          { label: "纳指100ETF", value: fnum(latest.us_stock_price) },
          { label: "实际利率", value: fnum(latest.real_rate), suffix: "%", colorClass: chgClass(latest.real_rate) },
          { label: "名义利率", value: fnum(latest.nominal_rate), suffix: "%", colorClass: chgClass(latest.nominal_rate) },
          { label: "核心通胀率", value: fnum(latest.inflation_rate), suffix: "%", colorClass: chgClass(latest.inflation_rate) },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns value={chartType} options={[{ value: "fundamental", label: "基本面" }, { value: "rate", label: "利率" }, { value: "bond", label: "国债" }]} onChange={(v) => switchType(v as any)} />
          </>
        }
        right={
          <CheckGroup
            value={inds}
            options={[
              { value: "inflation_rate", label: "核心通胀率" }, { value: "nominal_rate", label: "名义利率" },
              { value: "real_rate", label: "实际利率" }, { value: "unemployment_rate", label: "失业率" },
              { value: "us10", label: "10年期" }, { value: "us2_10", label: "2-10年期" },
            ]}
            onChange={setInds}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !dailyRows.length ? <Loading text="正在加载美股走势日线数据…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>统计周期</th><th>纳指100ETF</th><th>黄金储备</th>
                <th>核心通胀率</th><th>名义利率</th><th>实际利率</th><th>美国10年期</th><th>美国2-10年利差</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.month}>
                  <td>{fmtMonthCN(r.month)}</td>
                  <td>{fnum(r.us_stock_price)}</td>
                  <td>{r.gold_reserve != null ? `${fnum(r.gold_reserve)} 吨` : "-"}</td>
                  <td className={chgClass(r.inflation_rate)}>{r.inflation_rate != null ? `${fnum(r.inflation_rate)}%` : "-"}</td>
                  <td className={chgClass(r.nominal_rate)}>{r.nominal_rate != null ? `${fnum(r.nominal_rate)}%` : "-"}</td>
                  <td className={chgClass(r.real_rate)}>{r.real_rate != null ? `${fnum(r.real_rate)}%` : "-"}</td>
                  <td>{r.us10 != null ? `${fnum(r.us10)}%` : "-"}</td>
                  <td className={chgClass(r.us2_10)}>{r.us2_10 != null ? `${fnum(r.us2_10)}%` : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager total={monthlyRows.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} />
      </SiteCard>
    </div>
  );
}

/** 3. 黄金走势（GoldAnalysisView.DLIA4zw3.js 1:1 移植） */
function GoldMacro() {
  const [years, setYears] = useState("5");
  const [tab, setTab] = useState<"reserve" | "inflation" | "rate" | "all">("reserve");
  const [inds, setInds] = useState<string[]>(["gold_reserve"]);
  const [rows, setRows] = useState<R[]>([]);
  const [forecast, setForecast] = useState<R | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [mRes, fRes] = await Promise.all([
        v300Get("/api/macro/gold-analysis/monthly-summary"),
        v300Get("/api/macro/gold-analysis/price-forecast"),
      ]);
      const fD = unwrap<R>(fRes);
      setForecast(fD?.data ?? fD ?? null);
      const raw: R[] = unwrap<R>(mRes)?.data ?? unwrap<R>(mRes) ?? [];
      const sorted = [...raw].sort((a, b) => String(a.month).localeCompare(String(b.month)));
      const sliced = sorted.slice(-(parseInt(years, 10) * 12));
      setRows(sliced);
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const switchTab = (t: "reserve" | "inflation" | "rate" | "all") => {
    setTab(t);
    if (t === "reserve") setInds(["gold_reserve"]);
    else if (t === "inflation") setInds(["inflation_rate"]);
    else if (t === "rate") setInds(["nominal_rate", "real_rate"]);
    else setInds(["gold_reserve", "real_rate", "inflation_rate", "nominal_rate"]);
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const base = num(rows[0]?.gold_price) ?? 1;
    const pctRows = rows.map((r) => ({ date: String(r.month), close: ((Number(r.gold_price) / base) - 1) * 100 }));
    const dates = pctRows.map((x) => x.date);
    const hist: (number | null)[] = pctRows.map((x) => x.close);
    const pred: (number | null)[] = pctRows.map(() => null);
    if (forecast && Array.isArray(forecast.forecast) && forecast.forecast.length) {
      const fMap = new Map<string, number>();
      for (const h of forecast.historical ?? []) fMap.set(String(h.month).substring(0, 7), parseFloat(h.price));
      dates.forEach((d, i) => {
        const v = fMap.get(d.substring(0, 7));
        if (v != null) pred[i] = ((v / base) - 1) * 100;
      });
      pred[pred.length - 1] = hist[hist.length - 1];
      for (const f of forecast.forecast) {
        hist.push(null);
        pred.push(((parseFloat(f.price) / base) - 1) * 100);
        dates.push(`${f.month}-28`);
      }
    }

    const hasRes = inds.includes("gold_reserve");
    const hasPct = inds.includes("inflation_rate") || inds.includes("nominal_rate") || inds.includes("real_rate");
    const yAxes: any[] = [yAxisCfg({ gridIndex: 0 })];
    if (hasRes && hasPct) yAxes.push({ ...yAxisCfg({ gridIndex: 1 }), position: "left" }, { ...yAxisCfg({ gridIndex: 1 }), position: "right" });
    else yAxes.push(yAxisCfg({ gridIndex: 1 }));

    const mMap = new Map<string, R>();
    for (const r of rows) mMap.set(String(r.month).substring(0, 7), r);
    const val = (d: string, k: string) => num(mMap.get(d.substring(0, 7))?.[k]);

    const sub: any[] = [];
    if (hasRes) sub.push({ name: "黄金储备", type: "line", data: dates.map((d) => val(d, "gold_reserve")), symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#FF6B6B" }, xAxisIndex: 1, yAxisIndex: 1 });
    const yi = hasRes && hasPct ? 2 : 1;
    if (inds.includes("inflation_rate")) sub.push({ name: "核心通胀率", type: "line", data: dates.map((d) => val(d, "inflation_rate")), symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#4ECDC4" }, xAxisIndex: 1, yAxisIndex: yi, markLine: { silent: true, symbol: "none", label: { position: "insideEndTop", formatter: "目标: 2%" }, data: [{ yAxis: 2, lineStyle: { color: "#999", type: "dashed" } }] } });
    if (inds.includes("nominal_rate")) sub.push({ name: "名义利率", type: "line", data: dates.map((d) => val(d, "nominal_rate")), symbol: "none", connectNulls: true, step: "end", lineStyle: { width: 2, color: "#95E1D3" }, xAxisIndex: 1, yAxisIndex: yi });
    if (inds.includes("real_rate")) sub.push({ name: "实际利率", type: "line", data: dates.map((d) => val(d, "real_rate")), symbol: "none", connectNulls: true, lineStyle: { width: 2, color: "#F38181" }, xAxisIndex: 1, yAxisIndex: yi, markLine: { silent: true, symbol: "none", label: { position: "insideEndTop", formatter: "零利率" }, data: [{ yAxis: 0, lineStyle: { color: "#999", type: "dashed" } }] } });

    return buildDualOption({
      dates,
      yAxis: yAxes,
      mainSeriesNames: ["黄金ETF", "预测线"],
      mainSeriesUnit: "%",
      subSeriesUnit: "",
      series: [
        areaSeries(hist, { name: "黄金ETF", color: "#FFD700" }),
        forecastSeries(pred),
        ...sub,
      ],
    });
  }, [rows, forecast, inds]);

  const descRows = useMemo(() => [...rows].reverse(), [rows]);
  const latest = descRows[0] ?? {};
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.month ? fmtMonthCN(latest.month) : "加载中..." },
          { label: "黄金ETF", value: fnum(latest.gold_price) },
          { label: "黄金储备", value: latest.gold_reserve != null ? `${fnum(latest.gold_reserve)} 吨` : "-" },
          { label: "实际利率", value: fnum(latest.real_rate), suffix: "%", colorClass: chgClass(latest.real_rate) },
          { label: "核心通胀率", value: fnum(latest.inflation_rate), suffix: "%", colorClass: chgClass(latest.inflation_rate) },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns value={tab} options={[{ value: "reserve", label: "储备" }, { value: "inflation", label: "通胀" }, { value: "rate", label: "利率" }, { value: "all", label: "综合" }]} onChange={(v) => switchTab(v as any)} />
          </>
        }
        right={
          <CheckGroup
            value={inds}
            options={[{ value: "gold_reserve", label: "黄金储备" }, { value: "real_rate", label: "实际利率" }, { value: "inflation_rate", label: "核心通胀率" }, { value: "nominal_rate", label: "名义利率" }]}
            onChange={setInds}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载黄金走势…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr><th>统计周期</th><th>黄金ETF</th><th>黄金储备</th><th>核心通胀率</th><th>名义利率</th><th>实际利率</th></tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.month}>
                  <td>{fmtMonthCN(r.month)}</td>
                  <td>{fnum(r.gold_price)}</td>
                  <td>{r.gold_reserve != null ? `${fnum(r.gold_reserve)} 吨` : "-"}</td>
                  <td>{r.inflation_rate != null ? `${fnum(r.inflation_rate)}%` : "-"}</td>
                  <td>{r.nominal_rate != null ? `${fnum(r.nominal_rate)}%` : "-"}</td>
                  <td className={chgClass(r.real_rate)}>{r.real_rate != null ? `${fnum(r.real_rate)}%` : "-"}</td>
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

/** 4. 经济周期（EconomicCycleView.DO3f-1AK.js 1:1 移植） */
function EconomicCycleMacro() {
  const [years, setYears] = useState("10");
  const [tab, setTab] = useState<"m2" | "sr" | "all">("m2");
  const [inds, setInds] = useState<string[]>(["m1", "m2"]);
  const [rows, setRows] = useState<R[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/macro/economic-cycle/data", { limit: 360 });
      const raw: R[] = unwrap<R>(r)?.data ?? unwrap<R>(r) ?? [];
      setRows(raw.slice(-(parseInt(years, 10) * 12)));
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const switchTab = (t: "m2" | "sr" | "all") => {
    setTab(t);
    if (t === "m2") setInds(["m1", "m2"]);
    else if (t === "sr") setInds(["social_financing", "social_financing_5"]);
    else setInds(["m2", "social_financing"]);
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const dates = rows.map((r) => String(r.date).substring(0, 7));
    const hasM = inds.includes("m1") || inds.includes("m2");
    const hasS = inds.includes("social_financing") || inds.includes("social_financing_5");
    const yAxes: any[] = [yAxisCfg({ gridIndex: 0 })];
    if (hasM && hasS) yAxes.push({ ...yAxisCfg({ gridIndex: 1 }), position: "left" }, { ...yAxisCfg({ gridIndex: 1 }), position: "right" });
    else yAxes.push(yAxisCfg({ gridIndex: 1 }));
    const yi = hasM && hasS ? 2 : 1;
    const sub: any[] = [];
    if (inds.includes("m1")) sub.push({ name: "M1增长率", type: "line", data: rows.map((r) => num(r.m1_growth)), symbol: "none", lineStyle: { width: 2, color: "#5470c6" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (inds.includes("m2")) sub.push({ name: "M2增长率", type: "line", data: rows.map((r) => num(r.m2_growth)), symbol: "none", lineStyle: { width: 2, color: "#91cc75" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (inds.includes("social_financing")) sub.push({ name: "社融增量", type: "line", data: rows.map((r) => num(r.social_financing)), symbol: "none", lineStyle: { width: 2, color: "#fac858" }, xAxisIndex: 1, yAxisIndex: yi });
    if (inds.includes("social_financing_5")) sub.push({ name: "社融增量(5期均值)", type: "line", data: rows.map((r) => num(r.social_financing_5)), symbol: "none", lineStyle: { width: 2, color: "#ee6666", type: "dashed" }, xAxisIndex: 1, yAxisIndex: yi });
    return buildDualOption({
      dates,
      yAxis: yAxes,
      mainSeriesNames: ["沪深300"],
      subSeriesUnit: "",
      series: [areaSeries(rows.map((r) => num(r.sh300_index)), { name: "沪深300", color: RISE }), ...sub],
    });
  }, [rows, inds]);

  const descRows = useMemo(() => [...rows].reverse(), [rows]);
  const latest = descRows[0] ?? {};
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.date || "加载中..." },
          { label: "沪深300", value: fnum(latest.sh300_index) },
          { label: "M1增长", value: fnum(latest.m1_growth), suffix: "%", colorClass: chgClass(latest.m1_growth) },
          { label: "M2增长", value: fnum(latest.m2_growth), suffix: "%", colorClass: chgClass(latest.m2_growth) },
          { label: "M1-M2", value: fnum(latest.m1_m2_diff), suffix: "%", colorClass: chgClass(latest.m1_m2_diff) },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns value={tab} options={[{ value: "m2", label: "货币" }, { value: "sr", label: "社融" }, { value: "all", label: "综合" }]} onChange={(v) => switchTab(v as any)} />
          </>
        }
        right={
          <CheckGroup
            value={inds}
            options={[{ value: "m1", label: "M1增长率" }, { value: "m2", label: "M2增长率" }, { value: "social_financing", label: "社融增量" }, { value: "social_financing_5", label: "社融增量(5期均值)" }]}
            onChange={setInds}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载经济周期…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead><tr><th>统计周期</th><th>沪深300</th><th>M1增长</th><th>M2增长</th><th>M1-M2</th><th>社融增量</th></tr></thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.date}>
                  <td>{fmtMonthCN(r.date)}</td>
                  <td>{fnum(r.sh300_index)}</td>
                  <td className={chgClass(r.m1_growth)}>{r.m1_growth != null ? `${fnum(r.m1_growth)}%` : "-"}</td>
                  <td className={chgClass(r.m2_growth)}>{r.m2_growth != null ? `${fnum(r.m2_growth)}%` : "-"}</td>
                  <td className={chgClass(r.m1_m2_diff)}>{r.m1_m2_diff != null ? `${fnum(r.m1_m2_diff)}%` : "-"}</td>
                  <td>{fnum(r.social_financing, 0)}</td>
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

/** 5. 经济运行（EconomicOperationView.D4ci9hSK.js 1:1 移植） */
function EconomicOperationMacro() {
  const [years, setYears] = useState("5");
  const [tab, setTab] = useState<"price" | "pmi" | "all">("price");
  const [inds, setInds] = useState<string[]>(["cpi_yoy", "ppi_yoy"]);
  const [rows, setRows] = useState<R[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [mRes, hRes] = await Promise.all([
        v300Get("/api/macro/economic-operation/monthly-summary"),
        v300Get("/api/macro/economic-operation/hs300"),
      ]);
      const hsMap = new Map<string, number>();
      const hRaw: R[] = unwrap<R>(hRes)?.data ?? unwrap<R>(hRes) ?? [];
      for (const h of hRaw) {
        const d = String(h.date || h.month || "");
        const m = d.match(/(\d{4})[^\d]?(\d{1,2})/);
        if (m) hsMap.set(`${m[1]}-${m[2].padStart(2, "0")}`, Number(h.close ?? h.hs300));
      }
      const mRaw: R[] = unwrap<R>(mRes)?.data ?? unwrap<R>(mRes) ?? [];
      const sorted = [...mRaw].map((x) => {
        const rawM = String(x.month || x.date || "");
        const mm = rawM.match(/(\d{4})[^\d]?(\d{1,2})/);
        const ym = mm ? `${mm[1]}-${mm[2].padStart(2, "0")}` : rawM.substring(0, 7);
        return { ...x, ym, hs300: num(x.hs300) ?? hsMap.get(ym) ?? null };
      }).sort((a, b) => a.ym.localeCompare(b.ym));
      setRows(sorted.slice(-(parseInt(years, 10) * 12)));
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const switchTab = (t: "price" | "pmi" | "all") => {
    setTab(t);
    if (t === "price") setInds(["cpi_yoy", "ppi_yoy"]);
    else if (t === "pmi") setInds(["pmi"]);
    else setInds(["cpi_yoy", "ppi_yoy", "pmi"]);
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const dates = rows.map((r) => r.ym);
    const hasPr = inds.some((k) => k !== "pmi");
    const hasPmi = inds.includes("pmi");
    const yAxes: any[] = [yAxisCfg({ gridIndex: 0 })];
    if (hasPr && hasPmi) yAxes.push({ ...yAxisCfg({ gridIndex: 1 }), position: "left" }, { ...yAxisCfg({ gridIndex: 1 }), position: "right" });
    else yAxes.push(yAxisCfg({ gridIndex: 1 }));
    const sub: any[] = [];
    if (inds.includes("cpi_current")) sub.push({ name: "CPI当月", type: "line", data: rows.map((r) => num(r.cpi_current)), symbol: "none", lineStyle: { width: 2, color: "#91cc75" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (inds.includes("cpi_yoy")) sub.push({ name: "CPI同比", type: "line", data: rows.map((r) => num(r.cpi_yoy)), symbol: "none", lineStyle: { width: 2, color: "#5470c6" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (inds.includes("ppi_current")) sub.push({ name: "PPI当月", type: "line", data: rows.map((r) => num(r.ppi_current)), symbol: "none", lineStyle: { width: 2, color: "#73c0de" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (inds.includes("ppi_yoy")) sub.push({ name: "PPI同比", type: "line", data: rows.map((r) => num(r.ppi_yoy)), symbol: "none", lineStyle: { width: 2, color: "#ee6666" }, xAxisIndex: 1, yAxisIndex: 1 });
    if (hasPmi) sub.push({
      name: "PMI", type: "line", data: rows.map((r) => num(r.pmi)), symbol: "none", lineStyle: { width: 2, color: "#fac858" },
      xAxisIndex: 1, yAxisIndex: hasPr && hasPmi ? 2 : 1,
      markLine: { silent: true, symbol: "none", label: { position: "insideEndTop", formatter: "荣枯线: 50" }, data: [{ yAxis: 50, lineStyle: { color: "#999", type: "dashed" } }] },
    });
    return buildDualOption({
      dates, yAxis: yAxes, mainSeriesNames: ["沪深300"], subSeriesUnit: "",
      series: [areaSeries(rows.map((r) => num(r.hs300)), { name: "沪深300", color: RISE }), ...sub],
    });
  }, [rows, inds]);

  const descRows = useMemo(() => [...rows].reverse(), [rows]);
  const latest = descRows[0] ?? {};
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.ym ? fmtMonthCN(latest.ym) : "加载中..." },
          { label: "沪深300", value: fnum(latest.hs300) },
          { label: "CPI同比", value: fnum(latest.cpi_yoy), suffix: "%", colorClass: chgClass(latest.cpi_yoy) },
          { label: "PPI同比", value: fnum(latest.ppi_yoy), suffix: "%", colorClass: chgClass(latest.ppi_yoy) },
          { label: "PMI", value: fnum(latest.pmi, 1) },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns value={tab} options={[{ value: "price", label: "物价" }, { value: "pmi", label: "PMI" }, { value: "all", label: "综合" }]} onChange={(v) => switchTab(v as any)} />
          </>
        }
        right={
          <CheckGroup
            value={inds}
            options={[{ value: "cpi_current", label: "CPI当月" }, { value: "cpi_yoy", label: "CPI同比" }, { value: "ppi_current", label: "PPI当月" }, { value: "ppi_yoy", label: "PPI同比" }, { value: "pmi", label: "PMI" }]}
            onChange={setInds}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载经济运行…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead><tr><th>统计周期</th><th>沪深300</th><th>CPI当月</th><th>CPI同比</th><th>PPI当月</th><th>PPI同比</th><th>PMI</th></tr></thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.ym}>
                  <td>{fmtMonthCN(r.ym)}</td>
                  <td>{fnum(r.hs300)}</td>
                  <td>{fnum(r.cpi_current, 1)}</td>
                  <td className={chgClass(r.cpi_yoy)}>{r.cpi_yoy != null ? `${fnum(r.cpi_yoy)}%` : "-"}</td>
                  <td>{fnum(r.ppi_current, 1)}</td>
                  <td className={chgClass(r.ppi_yoy)}>{r.ppi_yoy != null ? `${fnum(r.ppi_yoy)}%` : "-"}</td>
                  <td>{fnum(r.pmi, 1)}</td>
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

/** 6. 三驾马车（ThreeEnginesView.BcH5ZSjX.js 1:1 移植 + 用户截图像素级还原） */
function TroikaMacro() {
  const [years, setYears] = useState("10");
  const [primary, setPrimary] = useState<"consumption" | "trade" | "investment">("consumption");
  const [yoyChecks, setYoyChecks] = useState<string[]>(["consumption_yoy"]);
  const [rows, setRows] = useState<R[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(12);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/macro/three-engines/data");
      const raw: R[] = unwrap<R>(r)?.data ?? unwrap<R>(r) ?? [];
      const sorted = [...raw].sort((a, b) => String(a.month).localeCompare(String(b.month)));
      setRows(sorted.slice(-(parseInt(years, 10) * 12)));
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [years]);

  useEffect(() => { void load(); }, [load]);

  const switchPrimary = (p: "consumption" | "trade" | "investment") => {
    setPrimary(p);
    setYoyChecks([p === "consumption" ? "consumption_yoy" : p === "trade" ? "export_yoy" : "investment_yoy"]);
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const dates = rows.map((r) => String(r.month).substring(0, 7));
    const mainField = primary === "consumption" ? "consumption_current" : primary === "trade" ? "export_current_amount" : "investment_current";
    const mainName = primary === "consumption" ? "消费额(亿元)" : primary === "trade" ? "出口额(亿元)" : "投资额(亿元)";
    const yoyMeta: Record<string, { name: string; color: string }> = {
      consumption_yoy: { name: "消费当月同比", color: "#ef5350" },
      export_yoy: { name: "出口当月同比", color: "#409eff" },
      investment_yoy: { name: "投资当月同比", color: "#e6a23c" },
    };
    const subSeries = yoyChecks.map((k) => ({
      name: yoyMeta[k].name,
      type: "bar",
      data: rows.map((r) => num(r[k])),
      xAxisIndex: 1,
      yAxisIndex: 1,
      itemStyle: yoyChecks.length === 1
        ? { color: (p: any) => (Number(p.value) >= 0 ? RISE : FALL) }
        : { color: yoyMeta[k].color },
    }));

    return buildDualOption({
      dates,
      mainSeriesNames: [mainName],
      mainSeriesUnit: " 亿",
      subSeriesUnit: "%",
      series: [
        {
          name: mainName, type: "bar", data: rows.map((r) => num(r[mainField])),
          xAxisIndex: 0, yAxisIndex: 0, itemStyle: { color: RISE },
        },
        ...subSeries,
      ],
    });
  }, [rows, primary, yoyChecks]);

  const descRows = useMemo(() => [...rows].reverse(), [rows]);
  const latest = descRows[0] ?? {};
  const paged = useMemo(() => descRows.slice((page - 1) * pageSize, page * pageSize), [descRows, page, pageSize]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: latest.month ? fmtMonthCN(String(latest.month).substring(0, 7)) : "加载中..." },
          { label: "消费", value: latest.consumption_cumulative_yoy != null ? `${Number(latest.consumption_cumulative_yoy) >= 0 ? "+" : ""}${fnum(latest.consumption_cumulative_yoy)}%` : "-", colorClass: chgClass(latest.consumption_cumulative_yoy) },
          { label: "出口", value: latest.export_cumulative_yoy != null ? `${Number(latest.export_cumulative_yoy) >= 0 ? "+" : ""}${fnum(latest.export_cumulative_yoy)}%` : "-", colorClass: chgClass(latest.export_cumulative_yoy) },
          { label: "投资", value: latest.investment_cumulative_yoy != null ? `${Number(latest.investment_cumulative_yoy) >= 0 ? "+" : ""}${fnum(latest.investment_cumulative_yoy)}%` : "-", colorClass: chgClass(latest.investment_cumulative_yoy) },
        ]}
      />
      <Toolbar
        left={
          <>
            <RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />
            <RadioBtns value={primary} options={[{ value: "consumption", label: "消费" }, { value: "trade", label: "出口" }, { value: "investment", label: "投资" }]} onChange={(v) => switchPrimary(v as any)} />
          </>
        }
        right={
          <CheckGroup
            value={yoyChecks}
            options={[{ value: "consumption_yoy", label: "消费当月同比" }, { value: "export_yoy", label: "出口当月同比" }, { value: "investment_yoy", label: "投资当月同比" }]}
            onChange={setYoyChecks}
          />
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载三驾马车…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={560} /> : null}</SiteCard>
      <SiteCard title="历史数据">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th rowSpan={2}>统计周期</th>
                <th colSpan={3} className="g">消费</th>
                <th colSpan={3} className="g">出口</th>
                <th colSpan={3} className="g">投资</th>
              </tr>
              <tr>
                <th className="bl">消费额</th><th>消费同比</th><th>累计消费同比</th>
                <th className="bl">出口额</th><th>出口同比</th><th>累计出口同比</th>
                <th className="bl">投资额</th><th>投资同比</th><th>累计投资同比</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.month}>
                  <td>{fmtMonthCN(String(r.month).substring(0, 7))}</td>
                  <td className="bl">{r.consumption_current != null ? `${fnum(r.consumption_current)} 亿` : "-"}</td>
                  <td className={chgClass(r.consumption_yoy)}>{r.consumption_yoy != null ? `${Number(r.consumption_yoy) >= 0 ? "+" : ""}${fnum(r.consumption_yoy)}%` : "-"}</td>
                  <td className={chgClass(r.consumption_cumulative_yoy)}>{r.consumption_cumulative_yoy != null ? `${Number(r.consumption_cumulative_yoy) >= 0 ? "+" : ""}${fnum(r.consumption_cumulative_yoy)}%` : "-"}</td>
                  <td className="bl">{r.export_current_amount != null ? `${fnum(r.export_current_amount)} 亿` : "-"}</td>
                  <td className={chgClass(r.export_yoy)}>{r.export_yoy != null ? `${Number(r.export_yoy) >= 0 ? "+" : ""}${fnum(r.export_yoy)}%` : "-"}</td>
                  <td className={chgClass(r.export_cumulative_yoy)}>{r.export_cumulative_yoy != null ? `${Number(r.export_cumulative_yoy) >= 0 ? "+" : ""}${fnum(r.export_cumulative_yoy)}%` : "-"}</td>
                  <td className="bl">{r.investment_current != null ? `${fnum(r.investment_current)} 亿` : "-"}</td>
                  <td className={chgClass(r.investment_yoy)}>{r.investment_yoy != null ? `${Number(r.investment_yoy) >= 0 ? "+" : ""}${fnum(r.investment_yoy)}%` : "-"}</td>
                  <td className={chgClass(r.investment_cumulative_yoy)}>{r.investment_cumulative_yoy != null ? `${Number(r.investment_cumulative_yoy) >= 0 ? "+" : ""}${fnum(r.investment_cumulative_yoy)}%` : "-"}</td>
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

/** 7. AI宏观（AiMacroView.BZVG0bZi.js 1:1 移植） */
function AiMacro() {
  const [rep, setRep] = useState<R | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/ai-macro");
      setRep(unwrap<R>(r));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (err) return <ErrorBox error={err} onRetry={load} />;
  if (loading && !rep) return <Loading text="正在加载 AI 宏观研判…" />;
  if (!rep) return null;

  const signals: R[] = rep.signals ?? [];
  const risks: string[] = rep.risks ?? [];

  return (
    <div className="stack">
      <SiteCard
        title="AI 宏观全景研判"
        extra={<span className="row gap8"><Badge tone="warn">周期：{rep.cycle_phase ?? "—"}</Badge><span className="tiny muted">{rep.timestamp ?? ""}</span></span>}
      >
        <div className="note-bar mb12" style={{ fontSize: 13.5, lineHeight: 1.7 }}>{rep.summary}</div>
        <div className="mb12" style={{ padding: "12px 14px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
          <div className="tiny muted mb4">📊 大类资产配置</div>
          <div style={{ fontSize: 13.5, lineHeight: 1.65 }}>{rep.asset_allocation}</div>
        </div>
        <div className="grid3 mb12">
          <div style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
            <b style={{ display: "block", marginBottom: 6 }}>🇨🇳 A股研判</b>
            <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.a_stock_analysis}</div>
          </div>
          <div style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
            <b style={{ display: "block", marginBottom: 6 }}>🇺🇸 美股研判</b>
            <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.us_analysis}</div>
          </div>
          <div style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
            <b style={{ display: "block", marginBottom: 6 }}>🪙 黄金研判</b>
            <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.gold_analysis}</div>
          </div>
        </div>
        {signals.length ? (
          <table className="site-table mb12">
            <thead><tr><th>信号指标</th><th className="c">当前值</th><th className="c">趋势</th><th style={{ textAlign: "left" }}>研判说明</th></tr></thead>
            <tbody>
              {signals.map((s, i) => (
                <tr key={i}>
                  <td><b>{s.name}</b></td>
                  <td className="c">{s.value}</td>
                  <td className="c"><Badge tone="info">{s.trend}</Badge></td>
                  <td style={{ textAlign: "left" }} className="tiny muted">{s.comment}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        {risks.length ? (
          <div style={{ padding: "10px 14px", borderRadius: 8, background: "rgba(239,68,68,0.08)", border: "1px solid rgba(239,68,68,0.28)" }}>
            <b style={{ color: RISE, display: "block", marginBottom: 4 }}>⚠️ 风险提示</b>
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, lineHeight: 1.65 }}>
              {risks.map((rk, i) => <li key={i}>{rk}</li>)}
            </ul>
          </div>
        ) : null}
      </SiteCard>
    </div>
  );
}

/** 8. AI房价（AiHouseView + HousePriceView 1:1 移植） */
function AiHouseMacro() {
  const [rep, setRep] = useState<R | null>(null);
  const [rows, setRows] = useState<R[]>([]);
  const [latestDate, setLatestDate] = useState("");
  const [cityQ, setCityQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [aiR, hpR] = await Promise.all([
        v300Get("/api/tools/ai-house").catch(() => ({ data: null })),
        v300Get("/api/macro/house-price/latest"),
      ]);
      setRep(unwrap<R>(aiR));
      const hpD = unwrap<R>(hpR);
      setLatestDate(hpD?.latest_date ?? "");
      setRows(hpD?.data ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const stats = useMemo(() => ({
    total: rows.length,
    newUp: rows.filter((r) => (num(r.new_house_mom) ?? 100) > 100).length,
    newDn: rows.filter((r) => (num(r.new_house_mom) ?? 100) < 100).length,
    secUp: rows.filter((r) => (num(r.second_hand_mom) ?? 100) > 100).length,
    secDn: rows.filter((r) => (num(r.second_hand_mom) ?? 100) < 100).length,
  }), [rows]);

  const cp = useMemo(() => {
    const list = rows.map((r) => {
      const g = num(r.gdp), sp = num(r.second_price);
      return g && sp && sp > 0 ? { city: r.city, val: +(g / sp).toFixed(3) } : null;
    }).filter((x): x is { city: string; val: number } => Boolean(x));
    list.sort((a, b) => b.val - a.val);
    return { top5: list.slice(0, 5), bottom5: [...list.slice(-5)].reverse() };
  }, [rows]);

  const filtered = useMemo(() => {
    const q = cityQ.trim();
    return q ? rows.filter((r) => String(r.city ?? "").includes(q)) : rows;
  }, [rows, cityQ]);

  const idxSpan = (v: any) => {
    const n = num(v);
    if (n == null) return "-";
    return <span className={n > 100 ? "up" : n < 100 ? "down" : ""}>{n.toFixed(1)}</span>;
  };

  if (err) return <ErrorBox error={err} onRetry={load} />;
  if (loading && !rows.length) return <Loading text="正在加载 AI 房价与 70 城指数…" />;

  return (
    <div className="stack">
      {rep ? (
        <SiteCard title={rep.title || "AI 房价研判"} extra={<span className="tiny muted">数据截止：{latestDate || rep.latest_date || "—"}</span>}>
          <div className="note-bar mb12" style={{ fontSize: 13.5, lineHeight: 1.65 }}>{rep.summary}</div>
          <div className="grid2 mb12">
            <div style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
              <b className="tiny" style={{ display: "block", marginBottom: 4 }}>🏙️ 重点城市</b>
              <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.key_cities}</div>
            </div>
            <div style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
              <b className="tiny" style={{ display: "block", marginBottom: 4 }}>🏠 新房 vs 二手房</b>
              <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.new_vs_second}</div>
            </div>
          </div>
          {rep.price_outlook ? (
            <div className="mb12" style={{ padding: 12, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
              <b className="tiny" style={{ display: "block", marginBottom: 4 }}>🔮 未来展望</b>
              <div className="tiny" style={{ lineHeight: 1.65 }}>{rep.price_outlook}</div>
            </div>
          ) : null}
          {cp.top5.length ? (
            <div className="grid2">
              <div style={{ padding: 10, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
                <b className="tiny" style={{ display: "block", marginBottom: 6 }}>💰 房价性价比 TOP5（GDP ÷ 二手均价）</b>
                <div className="row gap8" style={{ flexWrap: "wrap" }}>
                  {cp.top5.map((c) => <Badge key={c.city} tone="down">{c.city} · {c.val}</Badge>)}
                </div>
              </div>
              <div style={{ padding: 10, borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
                <b className="tiny" style={{ display: "block", marginBottom: 6 }}>⚠️ 房价性价比后 5 名</b>
                <div className="row gap8" style={{ flexWrap: "wrap" }}>
                  {cp.bottom5.map((c) => <Badge key={c.city} tone="warn">{c.city} · {c.val}</Badge>)}
                </div>
              </div>
            </div>
          ) : null}
        </SiteCard>
      ) : null}

      <MetricBar
        metrics={[
          { label: "数据日期", value: latestDate || "-" },
          { label: "城市总数", value: stats.total },
          { label: "新房上涨", value: stats.newUp, colorClass: "up" },
          { label: "新房下跌", value: stats.newDn, colorClass: "down" },
          { label: "二手房上涨", value: stats.secUp, colorClass: "up" },
          { label: "二手房下跌", value: stats.secDn, colorClass: "down" },
        ]}
      />

      <SiteCard
        title="70城房价指数"
        extra={<input className="input" style={{ width: 160 }} value={cityQ} onChange={(e) => setCityQ(e.target.value)} placeholder="搜城市名" />}
      >
        <div style={{ maxHeight: 520, overflow: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th rowSpan={2}>序号</th><th rowSpan={2}>城市</th>
                <th colSpan={2} className="g">成交均价(元/㎡)</th>
                <th colSpan={4} className="g">2024年 GDP & 人口</th>
                <th colSpan={3} className="g">新房指数</th>
                <th colSpan={3} className="g">二手房指数</th>
              </tr>
              <tr>
                <th className="bl">新房均价</th><th>二手均价</th>
                <th className="bl">GDP(亿)</th><th>GDP增长</th><th>常住人口(万)</th><th>人口增长(万)</th>
                <th className="bl">环比</th><th>同比</th><th>定基</th>
                <th className="bl">环比</th><th>同比</th><th>定基</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((r, i) => (
                <tr key={r.city ?? i}>
                  <td>{i + 1}</td>
                  <td><b>{r.city}</b></td>
                  <td className="bl">{fnum(r.new_price, 0)}</td>
                  <td>{fnum(r.second_price, 0)}</td>
                  <td className="bl">{fnum(r.gdp, 0)}</td>
                  <td className={chgClass(r.gdp_growth)}>{r.gdp_growth != null ? `${fnum(r.gdp_growth)}%` : "-"}</td>
                  <td>{fnum(r.population, 1)}</td>
                  <td className={chgClass(r.population_growth)}>{fnum(r.population_growth, 1)}</td>
                  <td className="bl">{idxSpan(r.new_house_mom)}</td>
                  <td>{idxSpan(r.new_house_yoy)}</td>
                  <td>{idxSpan(r.new_house_base)}</td>
                  <td className="bl">{idxSpan(r.second_hand_mom)}</td>
                  <td>{idxSpan(r.second_hand_yoy)}</td>
                  <td>{idxSpan(r.second_hand_base)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SiteCard>
    </div>
  );
}

/** 宏观经济数据主视图（右侧固定 8 项宏观侧边栏 + 左侧 1:1 主内容区） */
export function Macro8View({ initialItem = "a_stock" }: { initialItem?: string }) {
  const [item, setItem] = useState(initialItem);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 196px", gap: 14, alignItems: "start" }}>
      <div className="stack">
        {item === "a_stock" ? <AStockMacro /> : null}
        {item === "us_stock" ? <UsStockMacro /> : null}
        {item === "gold" ? <GoldMacro /> : null}
        {item === "cycle" ? <EconomicCycleMacro /> : null}
        {item === "operation" ? <EconomicOperationMacro /> : null}
        {item === "troika" ? <TroikaMacro /> : null}
        {item === "ai_macro" ? <AiMacro /> : null}
        {item === "ai_house" ? <AiHouseMacro /> : null}
      </div>

      <aside style={{
        position: "sticky", top: 12,
        background: "var(--panel)", border: "1px solid var(--border)", borderRadius: 10, padding: "12px 10px",
      }}>
        <div style={{ fontWeight: 700, fontSize: 14, padding: "4px 8px 10px", borderBottom: "1px solid var(--border)", marginBottom: 8 }}>
          宏观经济数据
        </div>
        <div className="stack" style={{ gap: 4 }}>
          {MACRO_SIDEBAR.map((m) => (
            <button
              key={m.id}
              onClick={() => setItem(m.id)}
              style={{
                display: "flex", alignItems: "center", gap: 8, width: "100%", textAlign: "left",
                padding: "9px 10px", borderRadius: 7, border: "none", cursor: "pointer", fontSize: 13,
                background: item === m.id ? "rgba(64,158,255,0.16)" : "transparent",
                color: item === m.id ? "#409eff" : "var(--text)",
                fontWeight: item === m.id ? 600 : 400,
              }}
            >
              <span>{m.icon}</span>
              <span>{m.label}</span>
            </button>
          ))}
        </div>
      </aside>
    </div>
  );
}
