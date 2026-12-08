import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { API_BASE, api } from "../../api";
import { ContextMenu, type MenuItem } from "../../components/ContextMenu";
import { EChart } from "../../components/EChart";
import { MetricBar, RadioBtns, SiteCard, Toolbar } from "../../components/SiteUI";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { chgClass, FALL, fnum, RISE, yAxisCfg } from "../../lib/macroCharts";
import { unwrap, v300Get } from "../../lib/v300";
import type { ToolProps } from "./ToolsA";

type R = Record<string, any>;

function num(v: any): number | null {
  if (v === null || v === undefined || v === "" || v === "-") return null;
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  return Number.isFinite(n) ? n : null;
}

function useRowCtx(p: ToolProps) {
  const [menu, setMenu] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null);
  const open = (e: React.MouseEvent, rawCode: string, name: string) => {
    e.preventDefault();
    const code = String(rawCode ?? "").split(".")[0].trim();
    if (!code) return;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: `打开 ${name} (${code}) 详情`, onClick: () => p.onPick(code) },
        {
          label: "+ 加入自选池",
          onClick: async () => {
            try {
              await api.watchAdd(code);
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

/** 7. 行业机会（ToolsAiStockPickView 1:1 移植） */
export function AiStockPickTool(p: ToolProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [updatedAt, setUpdatedAt] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useRowCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/ai-stock-pick");
      const d = unwrap<R>(r);
      setRows(d?.stocks ?? []);
      setUpdatedAt(d?.updated_at ?? "");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载 AI 行业机会精选…" /> : null}
      <SiteCard title={`行业机会（AI 量价与宽度精选 · 共 ${rows.length} 只）`} extra={<span className="tiny muted">更新：{updatedAt || "实时"}</span>}>
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>名称 / 代码</th><th>行业</th><th>最新价</th><th>涨跌幅</th>
                <th>5日涨幅</th><th>20日涨幅</th><th>1日量比</th><th>5日量比</th>
                <th>行业宽度</th><th>性价比</th><th style={{ textAlign: "left" }}>AI 量价解读</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => p.onPick(r.code)} onContextMenu={(e) => ctx.open(e, r.code, r.name)}>
                  <td><b>{r.name}</b> <span className="tiny muted mono">{r.code}</span></td>
                  <td><Badge tone="info">{r.etf_short_name || r.industry_name}</Badge></td>
                  <td>{fnum(r.price)}</td>
                  <td className={chgClass(r.pct_chg)}>{r.pct_chg != null ? `${Number(r.pct_chg) >= 0 ? "+" : ""}${fnum(r.pct_chg)}%` : "-"}</td>
                  <td className={chgClass(r.change_5d)}>{r.change_5d != null ? `${fnum(r.change_5d)}%` : "-"}</td>
                  <td className={chgClass(r.change_20d)}>{r.change_20d != null ? `${fnum(r.change_20d)}%` : "-"}</td>
                  <td>{fnum(r.vol_ratio_1d)}</td>
                  <td>{fnum(r.vol_ratio_5_20)}</td>
                  <td>{fnum(r.industry_breadth_score, 1)}</td>
                  <td><Badge tone="up">{fnum(r.total_score, 1)}</Badge></td>
                  <td style={{ textAlign: "left", maxWidth: 320, whiteSpace: "normal" }} className="tiny muted">
                    {r.stock_ai || r.industry_remark || "-"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 8. 个股机会（ToolsInvestmentOpportunityView 1:1 移植） */
export function InvestmentOpportunityTool(p: ToolProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [stats, setStats] = useState<R>({});
  const [updatedAt, setUpdatedAt] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useRowCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/investment-opportunity");
      const d = unwrap<R>(r);
      setRows(d?.stocks ?? d?.rows ?? d?.opportunities ?? []);
      setStats(d?.source_stats ?? {});
      setUpdatedAt(d?.updated_at ?? "");
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "精选标的", value: rows.length },
          { label: "机构池", value: stats.institution_pool ?? "-" },
          { label: "热度池", value: stats.hot_pool ?? "-" },
          { label: "更新日期", value: updatedAt || "-" },
        ]}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载多池共振个股机会…" /> : null}
      <SiteCard title="个股机会（多因子综合共振）">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>名称 / 代码</th><th>行业</th><th>评级</th><th>最新价</th><th>涨跌幅</th>
                <th>综合分</th><th>机构分</th><th>动量分</th><th>性价比</th><th style={{ textAlign: "left" }}>AI 解读</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => p.onPick(r.code)} onContextMenu={(e) => ctx.open(e, r.code, r.name)}>
                  <td><b>{r.name}</b> <span className="tiny muted mono">{r.code}</span></td>
                  <td>{r.etf_short_name || r.industry_name || "-"}</td>
                  <td><Badge tone="up">{r.grade || "-"}</Badge></td>
                  <td>{fnum(r.price)}</td>
                  <td className={chgClass(r.pct_chg)}>{r.pct_chg != null ? `${Number(r.pct_chg) >= 0 ? "+" : ""}${fnum(r.pct_chg)}%` : "-"}</td>
                  <td><b>{fnum(r.composite_score, 1)}</b></td>
                  <td>{fnum(r.institution_score, 1)}</td>
                  <td>{fnum(r.momentum_score, 1)}</td>
                  <td>{fnum(r.total_score, 1)}</td>
                  <td style={{ textAlign: "left", maxWidth: 320, whiteSpace: "normal" }} className="tiny muted">
                    {r.stock_ai || r.industry_remark || "-"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 9. 全天候策略（ToolsAllWeatherView 1:1 移植） */
export function AllWeatherTool() {
  const [years, setYears] = useState("5");
  const [data, setData] = useState<R | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/macro/all-weather/strategy");
      setData(unwrap<R>(r));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const summ = data?.summary ?? {};
  const rcAll: R[] = data?.return_curve ?? [];
  const bcAll: R[] = data?.benchmark_curve ?? [];
  const rebal: R[] = data?.rebalance_records ?? [];

  const option = useMemo<EChartsOption | null>(() => {
    const rc = rcAll.slice(-(parseInt(years, 10) * 245));
    if (!rc.length) return null;
    const dates = rc.map((x) => String(x.date).substring(0, 10));
    const bMap = new Map<string, number>();
    for (const b of bcAll) if (b.date && b.value != null) bMap.set(String(b.date).substring(0, 10), Number(b.value));
    const firstB = bMap.get(dates.find((d) => bMap.has(d)) ?? "") ?? 1;
    const firstP = Number(rc[0]?.portfolio_value ?? 1) || 1;
    return {
      animation: false,
      tooltip: { trigger: "axis", backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      legend: { data: ["全天候策略", "沪深300基准"], textStyle: { color: "#9db0c6" }, top: 6 },
      grid: { left: 48, right: 20, top: 40, bottom: 32 },
      xAxis: { type: "category", data: dates, boundaryGap: false, axisLabel: { color: "#8a9bb0" } },
      yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0" } },
      series: [
        { name: "全天候策略", type: "line", symbol: "none", data: rc.map((x) => +(Number(x.portfolio_value) / firstP).toFixed(4)), lineStyle: { width: 2, color: RISE } },
        { name: "沪深300基准", type: "line", symbol: "none", connectNulls: true, data: dates.map((d) => bMap.has(d) ? +(bMap.get(d)! / firstB).toFixed(4) : null), lineStyle: { width: 1.8, color: "#409eff", type: "dashed" } },
      ],
    };
  }, [rcAll, bcAll, years]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "最新数据", value: summ.end_date || "-" },
          { label: "累计收益", value: summ.total_return != null ? `${fnum(summ.total_return)}%` : "-", colorClass: chgClass(summ.total_return) },
          { label: "年化收益", value: summ.annual_return != null ? `${fnum(summ.annual_return)}%` : "-", colorClass: chgClass(summ.annual_return) },
          { label: "最大回撤", value: summ.max_drawdown != null ? `${fnum(summ.max_drawdown)}%` : "-", colorClass: "down" },
          { label: "夏普比率", value: fnum(summ.sharpe_ratio) },
        ]}
      />
      <Toolbar left={<RadioBtns value={years} options={[{ value: "1", label: "近1年" }, { value: "3", label: "近3年" }, { value: "5", label: "近5年" }, { value: "10", label: "近10年" }]} onChange={setYears} />} />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !data ? <Loading text="正在加载全天候策略…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={420} /> : null}</SiteCard>
      {rebal.length ? (
        <SiteCard title="历史调仓记录">
          <div style={{ maxHeight: 340, overflow: "auto" }}>
            <table className="site-table">
              <thead><tr><th>调仓日期</th><th style={{ textAlign: "left" }}>资产配置明细</th></tr></thead>
              <tbody>
                {[...rebal].reverse().slice(0, 30).map((r, i) => (
                  <tr key={i}>
                    <td>{r.date}</td>
                    <td style={{ textAlign: "left", whiteSpace: "normal" }}>
                      <div className="row gap6" style={{ flexWrap: "wrap" }}>
                        {(r.holdings ?? []).map((h: R, j: number) => (
                          <Badge key={j} tone="info">{h.name || h.code} {h.weight != null ? `${(Number(h.weight) * (Number(h.weight) <= 1 ? 100 : 1)).toFixed(1)}%` : ""}</Badge>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </SiteCard>
      ) : null}
    </div>
  );
}

/** 10. 大盘趋势（ToolsHs300StrategyView 1:1 移植） */
export function Hs300StrategyTool() {
  const [years, setYears] = useState("5");
  const [data, setData] = useState<R | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/macro/hs300-strategy/strategy");
      setData(unwrap<R>(r));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const summ = data?.summary ?? {};
  const rcAll: R[] = data?.return_curve ?? [];
  const bcAll: R[] = data?.benchmark_curve ?? [];

  const option = useMemo<EChartsOption | null>(() => {
    const rc = rcAll.slice(-(parseInt(years, 10) * 245));
    if (!rc.length) return null;
    const dates = rc.map((x) => String(x.date).substring(0, 10));
    const bMap = new Map<string, number>();
    for (const b of bcAll) if (b.date && (b.close ?? b.value) != null) bMap.set(String(b.date).substring(0, 10), Number(b.close ?? b.value));
    const firstB = bMap.get(dates.find((d) => bMap.has(d)) ?? "") ?? 1;
    const firstP = Number(rc[0]?.portfolio_value ?? 1) || 1;
    return {
      animation: false,
      tooltip: { trigger: "axis", axisPointer: { type: "cross", link: [{ xAxisIndex: "all" }] }, backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      legend: { data: ["策略净值", "沪深300基准"], textStyle: { color: "#9db0c6" }, top: 6 },
      grid: [{ left: 48, right: 20, top: "10%", height: "54%" }, { left: 48, right: 20, top: "70%", height: "22%" }],
      xAxis: [
        { type: "category", data: dates, boundaryGap: false, axisLabel: { show: false }, gridIndex: 0 },
        { type: "category", data: dates, boundaryGap: false, axisLabel: { color: "#8a9bb0" }, gridIndex: 1 },
      ],
      yAxis: [yAxisCfg({ gridIndex: 0 }), yAxisCfg({ gridIndex: 1 })],
      series: [
        { name: "策略净值", type: "line", symbol: "none", data: rc.map((x) => +(Number(x.portfolio_value) / firstP).toFixed(4)), lineStyle: { width: 2, color: RISE }, xAxisIndex: 0, yAxisIndex: 0 },
        { name: "沪深300基准", type: "line", symbol: "none", connectNulls: true, data: dates.map((d) => bMap.has(d) ? +(bMap.get(d)! / firstB).toFixed(4) : null), lineStyle: { width: 1.8, color: "#409eff", type: "dashed" }, xAxisIndex: 0, yAxisIndex: 0 },
        { name: "仓位比例", type: "bar", data: rc.map((x) => num(x.position_ratio)), itemStyle: { color: FALL }, xAxisIndex: 1, yAxisIndex: 1 },
      ],
    };
  }, [rcAll, bcAll, years]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "策略收益", value: summ.total_return != null ? `${fnum(summ.total_return)}%` : "-", colorClass: chgClass(summ.total_return) },
          { label: "年化收益", value: summ.annual_return != null ? `${fnum(summ.annual_return)}%` : "-" },
          { label: "最大回撤", value: summ.max_drawdown != null ? `${fnum(summ.max_drawdown)}%` : "-", colorClass: "down" },
          { label: "夏普比率", value: fnum(summ.sharpe_ratio) },
          { label: "交易次数", value: summ.trade_count ?? "-" },
        ]}
      />
      <Toolbar left={<RadioBtns value={years} options={[{ value: "1", label: "近 1 年" }, { value: "3", label: "近 3 年" }, { value: "5", label: "近 5 年" }]} onChange={setYears} />} />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !data ? <Loading text="正在加载沪深300趋势策略…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={520} /> : null}</SiteCard>
    </div>
  );
}

/** 11. 指数趋势（ToolsAiEtfPredictionView 1:1 移植 + 本地多因子 401 兜底） */
export function AiEtfPredictionTool() {
  const [etfList, setEtfList] = useState<R[]>([]);
  const [cat1, setCat1] = useState("");
  const [q, setQ] = useState("");
  const [symbol, setSymbol] = useState("510300");
  const [years, setYears] = useState("3");
  const [pred, setPred] = useState<R | null>(null);
  const [fallbackNote, setFallbackNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    v300Get("/api/tools/ai-etf-prediction/etf-list")
      .then((r) => setEtfList(unwrap<R[]>(r) ?? []))
      .catch(() => {});
  }, []);

  const loadPred = useCallback(async (sym: string) => {
    setLoading(true);
    setFallbackNote(null);
    try {
      const r = await v300Get(`/api/tools/ai-etf-prediction/predict/${sym}`);
      setPred(unwrap<R>(r));
    } catch {
      const resp = await fetch(`${API_BASE}/api/v300/tool/ai_etf_prediction?symbol=${encodeURIComponent(sym)}`);
      const d = await resp.json();
      setPred(d);
      setFallbackNote("站点预测接口需登录态，已自动切换为本地多因子模型实时回测");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadPred(symbol); }, [symbol, loadPred]);

  const cats1 = useMemo(() => Array.from(new Set(etfList.map((e) => e.category_1).filter(Boolean))), [etfList]);
  const filteredEtfs = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return etfList.filter((e) => {
      if (cat1 && e.category_1 !== cat1) return false;
      if (ql && !`${e.code ?? ""} ${e.name ?? ""} ${e.short_name ?? ""}`.toLowerCase().includes(ql)) return false;
      return true;
    }).slice(0, 28);
  }, [etfList, cat1, q]);

  const summ = pred?.summary ?? {};
  const pts: R[] = (pred?.points ?? []).slice(-(parseInt(years, 10) * 245));

  const option = useMemo<EChartsOption | null>(() => {
    if (!pts.length) return null;
    const dates = pts.map((x) => x.date);
    return {
      animation: false,
      tooltip: { trigger: "axis", backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      legend: { data: ["策略净值", "基准净值"], textStyle: { color: "#9db0c6" }, top: 6 },
      grid: { left: 48, right: 20, top: 40, bottom: 32 },
      xAxis: { type: "category", data: dates, boundaryGap: false, axisLabel: { color: "#8a9bb0" } },
      yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0" } },
      series: [
        { name: "策略净值", type: "line", symbol: "none", data: pts.map((x) => x.strategy), lineStyle: { width: 2, color: RISE } },
        { name: "基准净值", type: "line", symbol: "none", data: pts.map((x) => x.benchmark), lineStyle: { width: 1.8, color: "#409eff", type: "dashed" } },
      ],
    };
  }, [pts]);

  return (
    <div className="stack">
      <SiteCard
        title="选择 ETF 标的"
        extra={
          <div className="row gap8">
            <select className="input" value={cat1} onChange={(e) => setCat1(e.target.value)} style={{ width: 120 }}>
              <option value="">全部一级分类</option>
              {cats1.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <input className="input" style={{ width: 170 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索代码或名称" />
            <button className="btn ghost sm" onClick={() => { setCat1(""); setQ(""); }}>重置</button>
          </div>
        }
      >
        <div className="pick-list">
          {filteredEtfs.map((e) => (
            <button key={e.code} className={`pick-chip${symbol === e.code ? " on" : ""}`} onClick={() => setSymbol(e.code)}>
              {e.name} ({e.code})
            </button>
          ))}
        </div>
      </SiteCard>

      {fallbackNote ? <div className="note-bar">{fallbackNote}</div> : null}

      <MetricBar
        metrics={[
          { label: "标的", value: symbol },
          { label: "策略收益", value: summ.strategy_return != null ? `${fnum(summ.strategy_return)}%` : "-", colorClass: chgClass(summ.strategy_return) },
          { label: "超额收益", value: summ.excess_return != null ? `${fnum(summ.excess_return)}%` : "-", colorClass: chgClass(summ.excess_return) },
          { label: "最大回撤", value: summ.max_drawdown != null ? `${fnum(summ.max_drawdown)}%` : "-", colorClass: "down" },
          { label: "方向信号", value: summ.direction ?? "-" },
        ]}
      />
      <Toolbar left={<RadioBtns value={years} options={[{ value: "1", label: "近 1 年" }, { value: "3", label: "近 3 年" }, { value: "5", label: "近 5 年" }]} onChange={setYears} />} />
      {loading && !pts.length ? <Loading text="正在运行多因子趋势预测…" /> : null}
      <SiteCard>{option ? <EChart option={option} height={420} /> : null}</SiteCard>
    </div>
  );
}

/** 12. 大模型测评（ToolsModelBenchmarkView 1:1 移植） */
export function ModelBenchmarkTool() {
  const [bench, setBench] = useState<R[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/tools/model-benchmark");
      setBench(unwrap<R>(r)?.benchmark ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !bench.length ? <Loading text="正在加载大模型测评排行榜…" /> : null}
      <SiteCard title="大模型综合能力测评排行榜">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th className="c">排名</th><th>模型</th><th>机构</th><th className="c">属性</th>
                <th>总分</th><th>数学推理</th><th>科学推理</th><th>智能体编程</th><th>任务规划</th><th>输出价格</th>
              </tr>
            </thead>
            <tbody>
              {bench.map((m, i) => (
                <tr key={m.id ?? i}>
                  <td className="c"><b>#{m.rank || i + 1}</b></td>
                  <td><b>{m.model_name}</b></td>
                  <td>{m.organization || "-"}</td>
                  <td className="c"><Badge tone={m.open_source === "开源" ? "down" : "info"}>{m.open_source || "-"}</Badge></td>
                  <td><b>{fnum(m.total_score, 2)}</b></td>
                  <td>{fnum(m.math_score, 2)}</td>
                  <td>{fnum(m.science_score, 2)}</td>
                  <td>{fnum(m.agent_score, 2)}</td>
                  <td>{fnum(m.planning_score, 2)}</td>
                  <td>{m.output_price != null ? `$${m.output_price}` : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SiteCard>
    </div>
  );
}

/** 13. 地图标注 + 地缘冲突（MapView + MapMarkerView 1:1 移植） */
export function MapMarkerTool() {
  const [layers, setLayers] = useState<R[]>([]);
  const [markers, setMarkers] = useState<R[]>([]);
  const [conflicts, setConflicts] = useState<R[]>([]);
  const [vis, setVis] = useState<Set<number>>(new Set());
  const [sel, setSel] = useState<R | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [lR, mR, cR] = await Promise.all([
        v300Get("/api/tools/map-markers/layers"),
        v300Get("/api/tools/map-markers"),
        v300Get("/api/tools/geopolitical-conflicts"),
      ]);
      const ly: R[] = unwrap<R[]>(lR) ?? [];
      setLayers(ly);
      setVis(new Set(ly.map((l) => Number(l.id))));
      setMarkers(unwrap<R[]>(mR) ?? []);
      setConflicts(unwrap<R>(cR)?.elements ?? []);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const activeMarkers = useMemo(
    () => markers.filter((m) => !layers.length || vis.has(Number(m.layer_id))),
    [markers, layers.length, vis],
  );

  const box = useMemo(() => {
    const pts: { lat: number; lng: number }[] = [];
    for (const m of activeMarkers) for (const c of (m.coordinates ?? []) as any[]) if (typeof c.lat === "number" && typeof c.lng === "number") pts.push(c);
    if (!pts.length) return { minLat: 18, maxLat: 54, minLng: 73, maxLng: 135 };
    const lats = pts.map((p) => p.lat), lngs = pts.map((p) => p.lng);
    const pLat = Math.max(0.05, (Math.max(...lats) - Math.min(...lats)) * 0.15);
    const pLng = Math.max(0.05, (Math.max(...lngs) - Math.min(...lngs)) * 0.15);
    return { minLat: Math.min(...lats) - pLat, maxLat: Math.max(...lats) + pLat, minLng: Math.min(...lngs) - pLng, maxLng: Math.max(...lngs) + pLng };
  }, [activeMarkers]);

  const toX = (lng: number) => 40 + ((lng - box.minLng) / (box.maxLng - box.minLng || 1)) * 680;
  const toY = (lat: number) => 320 - ((lat - box.minLat) / (box.maxLat - box.minLat || 1)) * 280;

  if (loading && !markers.length && !conflicts.length) return <Loading text="正在加载地图标注与地缘事件…" />;

  return (
    <div className="grid2">
      <SiteCard
        title={`地图标注（${activeMarkers.length} 个标注）`}
        extra={
          <div className="row gap6">
            <button className="btn ghost sm" onClick={() => setVis(new Set(layers.map((l) => Number(l.id))))}>全显</button>
            <button className="btn ghost sm" onClick={() => setVis(new Set())}>全隐</button>
          </div>
        }
      >
        <div className="pick-list mb8">
          {layers.map((l) => {
            const id = Number(l.id);
            const on = vis.has(id);
            return (
              <button key={id} className={`pick-chip${on ? " on" : ""}`} onClick={() => setVis((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; })}>
                <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: "50%", background: l.color || "#409eff", marginRight: 5 }} />
                {l.name || "未分类"}
              </button>
            );
          })}
        </div>
        <svg viewBox="0 0 760 360" style={{ width: "100%", height: "auto", background: "var(--bg)", borderRadius: 8, border: "1px solid var(--border)" }}>
          {activeMarkers.map((m) => {
            const coords = (m.coordinates ?? []) as { lat: number; lng: number }[];
            if (!coords.length) return null;
            const col = m.color || layers.find((l) => Number(l.id) === Number(m.layer_id))?.color || RISE;
            const pts = coords.map((c) => `${toX(c.lng).toFixed(1)},${toY(c.lat).toFixed(1)}`).join(" ");
            const cx = toX(coords[0].lng), cy = toY(coords[0].lat);
            return (
              <g key={m.id} style={{ cursor: "pointer" }} onClick={() => setSel(m)}>
                {coords.length >= 3 ? <polygon points={pts} fill={col} fillOpacity="0.24" stroke={col} strokeWidth="1.6" /> : null}
                {coords.length === 2 ? <polyline points={pts} fill="none" stroke={col} strokeWidth="2" /> : null}
                <circle cx={cx} cy={cy} r="5" fill={col} stroke="#fff" strokeWidth="1.2" />
                <text x={cx + 8} y={cy + 4} fontSize="10.5" fill="var(--text)">{m.name}</text>
              </g>
            );
          })}
        </svg>
        {sel ? <div className="note-bar mt8"><b>{sel.name}</b>（{sel.type}）· {sel.description || "无描述"}</div> : null}
      </SiteCard>

      <SiteCard title="全球地缘政治冲突追踪">
        <div className="stack" style={{ maxHeight: 460, overflow: "auto", gap: 10 }}>
          {conflicts.map((c, i) => (
            <div key={c.id ?? i} style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
              <Badge tone="warn">{c.date}</Badge>
              <div className="tiny mt4" style={{ whiteSpace: "pre-wrap", lineHeight: 1.65 }}>{c.content}</div>
            </div>
          ))}
        </div>
      </SiteCard>
    </div>
  );
}
