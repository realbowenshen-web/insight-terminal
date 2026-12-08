import { useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  api, type BacktestBatchResult, type BacktestMultiResult,
  type BacktestResult, type BacktestRunRow, type StrategyMeta,
} from "../api";
import { MultiLineChart } from "../components/Charts";
import { EChart } from "../components/EChart";
import { Badge, Empty, ErrorBox, Loading, Panel, Segmented, Stat } from "../components/ui";
import { fmt, money, pct, ratio } from "../lib/format";
import { FALL, RISE } from "../lib/macroCharts";

const QUICK_SYMBOLS = [
  { code: "510300", name: "沪深300ETF" },
  { code: "510500", name: "中证500ETF" },
  { code: "588000", name: "科创50ETF" },
  { code: "159941", name: "纳指ETF" },
  { code: "518880", name: "黄金ETF" },
  { code: "600519", name: "贵州茅台" },
  { code: "300750", name: "宁德时代" },
  { code: "002594", name: "比亚迪" },
];

const QUICK_SCENES = [
  { id: "trend", label: "🛡️ 稳健趋势（沪深300ETF）", sym: "510300", key: "ma_cross", cash: "100000", stop: "0.08", take: "0.25", trail: "", bars: "500", mode: "single" },
  { id: "swing", label: "⚡ 短线波段（科创50ETF）", sym: "588000", key: "macd_cross", cash: "100000", stop: "0.05", take: "0.15", trail: "0.08", bars: "500", mode: "single" },
  { id: "dip", label: "💎 黄金坑抄底（贵州茅台）", sym: "600519", key: "rsi_reversion", cash: "300000", stop: "0.08", take: "0.22", trail: "0.10", bars: "750", mode: "single" },
  { id: "pk", label: "🏆 一键全策略 PK", sym: "510300", key: "ma_cross", cash: "100000", stop: "0.08", take: "0.25", trail: "", bars: "500", mode: "batch" },
];

const REASON: Record<string, string> = {
  signal: "策略信号", stop_loss: "止损", take_profit: "止盈",
  trailing: "移动止损", eod: "期末平仓",
};

/** 对比曲线的配色。顺序固定 —— 同一策略在两次运行中必须是同一个颜色。 */
const LINE_COLORS = [
  "var(--ma5)", "var(--ma10)", "var(--ma20)", "var(--ma60)",
  "var(--accent)", "var(--warn)", "var(--up)", "var(--down)",
];

function Metric({
  label, a, b, c, isPct = true, digits = 2,
}: {
  label: string; a: number | null | undefined;
  b?: number | null; c?: number | null;
  isPct?: boolean; digits?: number;
}) {
  const render = (v: number | null | undefined) => {
    if (v === null || v === undefined || Number.isNaN(v)) return <span className="null">—</span>;
    return isPct ? <span className="num">{pct(v * 100, digits)}</span>
      : <span className="num">{fmt(v, digits)}</span>;
  };
  const tone = (v: number | null | undefined) =>
    v === null || v === undefined ? "" : v > 0 ? "up" : v < 0 ? "down" : "";
  return (
    <tr>
      <td>{label}</td>
      <td className={tone(a)}>{render(a)}</td>
      <td className={tone(b)}>{b === undefined ? "" : render(b)}</td>
      <td className={tone(c)}>{c === undefined ? "" : render(c)}</td>
    </tr>
  );
}

/** 「把本金调到够一手」按钮。
 *
 * 只在本金**确实是被一手挡住**时出现：`cost` 为 0 说明这轮根本没观察到成交价，
 * 那时候给按钮等于给一个瞎猜的数字。点一下就把本金填好并立即重跑 ——
 * 让用户自己去数字符串、改输入框、再点运行，是把一件三步的事拆给他做。
 *
 * 数字用 `cash`（够买一手的本金）而不是 `cost`（一手多少钱）：按权重下单的
 * 策略，权重 0.3 时要三倍本金才买得起同一手，按 cost 调完仍然零成交。
 */
function RaiseCash({ lot, busy, onRaise }: {
  lot?: { cost: number; cash: number } | null; busy: boolean;
  onRaise: (cash: number) => void;
}) {
  if (!lot || !(lot.cost > 0)) return null;
  const target = Math.ceil(lot.cash > 0 ? lot.cash : lot.cost * 1.001);
  return (
    <button className="link-btn" disabled={busy} onClick={() => onRaise(target)}>
      把本金调到 {money(target)} 重跑
    </button>
  );
}

export function BacktestView({ symbol, onPick }: { symbol: string; onPick: (s: string) => void }) {
  const [meta, setMeta] = useState<StrategyMeta[]>([]);
  const [sym, setSym] = useState(symbol);
  const [key, setKey] = useState("ma_cross");
  const [params, setParams] = useState<Record<string, number>>({});
  const [cash, setCash] = useState("100000");
  const [trainRatio, setTrainRatio] = useState("0.7");
  const [stopLoss, setStopLoss] = useState("0.08");
  const [takeProfit, setTakeProfit] = useState("0.25");
  const [trailing, setTrailing] = useState("");
  const [bars, setBars] = useState("500");
  const [slippage, setSlippage] = useState("5");
  const [res, setRes] = useState<BacktestResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // 横向对比：同一只票、同一区间、同一套成本，只看策略差异
  const [mode, setMode] = useState("single");
  const [picked, setPicked] = useState<string[]>([]);
  const [batch, setBatch] = useState<BacktestBatchResult | null>(null);
  const [batchErr, setBatchErr] = useState<string | null>(null);
  // 多标的 × 单策略：同一策略、参数、成本、区间，看它在哪只标的上成立。
  const [multi, setMulti] = useState<BacktestMultiResult | null>(null);
  const [multiErr, setMultiErr] = useState<string | null>(null);
  const [multiSymbols, setMultiSymbols] = useState("600519,000858,601318,510300");
  const [runs, setRuns] = useState<BacktestRunRow[]>([]);
  const [showAdv, setShowAdv] = useState(false);

  useEffect(() => { setSym(symbol); }, [symbol]);

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.strategies();
        setMeta(r.rows);
        setPicked(r.rows.map((x) => x.key));
        const first = r.rows.find((x) => x.key === "ma_cross") ?? r.rows[0];
        if (first) { setKey(first.key); setParams({ ...first.params }); }
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    })();
  }, []);

  const loadRuns = async () => {
    try {
      setRuns((await api.backtestRuns(20)).rows);
    } catch {
      // 历史是附加信息，取不到不该盖掉主结果
      setRuns([]);
    }
  };

  useEffect(() => { void loadRuns(); }, []);

  const current = meta.find((m) => m.key === key);

  const choose = (k: string) => {
    setKey(k);
    const m = meta.find((x) => x.key === k);
    setParams(m ? { ...m.params } : {});
  };

  /** 重跑。`cashOverride` 是给"把本金调到够一手"按钮用的：
   *  setCash 是异步的，紧接着调 run() 读到的还是旧值 —— 按钮会点了没反应。 */
  const run = async (cashOverride?: number) => {
    setBusy(true);
    setErr(null);
    try {
      const body = {
        symbol: sym.trim(),
        strategy: key,
        params,
        initial_cash: cashOverride ?? (Number(cash) || 100000),
        train_ratio: Number(trainRatio) || 0.7,
        stop_loss_pct: stopLoss.trim() ? Number(stopLoss) : null,
        take_profit_pct: takeProfit.trim() ? Number(takeProfit) : null,
        trailing_stop_pct: trailing.trim() ? Number(trailing) : null,
        slippage_bps: slippage.trim() ? Number(slippage) : null,
        bars: Number(bars) || 500,
      };
      setRes(await api.backtest(body));
      void loadRuns();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setRes(null);
    } finally {
      setBusy(false);
    }
  };

  const runBatch = async (cashOverride?: number) => {
    setBusy(true);
    setBatchErr(null);
    try {
      const body = {
        symbol: sym.trim(),
        strategies: picked,
        initial_cash: cashOverride ?? (Number(cash) || 100000),
        train_ratio: Number(trainRatio) || 0.7,
        stop_loss_pct: stopLoss.trim() ? Number(stopLoss) : null,
        take_profit_pct: takeProfit.trim() ? Number(takeProfit) : null,
        trailing_stop_pct: trailing.trim() ? Number(trailing) : null,
        slippage_bps: slippage.trim() ? Number(slippage) : null,
        bars: Number(bars) || 500,
      };
      setBatch(await api.backtestBatch(body));
    } catch (e) {
      setBatchErr(e instanceof Error ? e.message : String(e));
      setBatch(null);
    } finally {
      setBusy(false);
    }
  };

  const runMulti = async (cashOverride?: number) => {
    setBusy(true); setMultiErr(null);
    try {
      const body = {
        symbols: multiSymbols.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
        strategy: key,
        params,
        initial_cash: cashOverride ?? (Number(cash) || 100000),
        train_ratio: Number(trainRatio) || 0.7,
        stop_loss_pct: stopLoss.trim() ? Number(stopLoss) : null,
        take_profit_pct: takeProfit.trim() ? Number(takeProfit) : null,
        trailing_stop_pct: trailing.trim() ? Number(trailing) : null,
        slippage_bps: slippage.trim() ? Number(slippage) : null,
        bars: Number(bars) || 500,
      };
      setMulti(await api.backtestMulti(body));
    } catch (e) {
      setMultiErr(e instanceof Error ? e.message : String(e));
      setMulti(null);
    } finally {
      setBusy(false);
    }
  };

  const st = res?.stats;
  const oos = res?.oos_stats;
  const degraded = st && oos && st.total_return !== null && oos.total_return !== null
    && oos.total_return < st.total_return * 0.5;

  const calmar = useMemo(() => {
    if (!st || st.annual_return == null || st.max_drawdown == null || Math.abs(st.max_drawdown) < 1e-6) return null;
    return st.annual_return / Math.abs(st.max_drawdown);
  }, [st]);

  const equityOption = useMemo<EChartsOption | null>(() => {
    if (!res?.equity_curve?.length) return null;
    const curve = res.equity_curve;
    const dates = curve.map((c) => c.date);
    let peak = curve[0].equity || 1;
    const ddPct = curve.map((c) => {
      if (c.equity > peak) peak = c.equity;
      return peak > 0 ? +(((c.equity - peak) / peak) * 100).toFixed(2) : 0;
    });
    const oosIdx = curve.findIndex((c) => c.in_oos);
    const tradeMark = (res.trades ?? []).slice(0, 60).map((t) => {
      const idx = dates.indexOf(t.date);
      const eq = idx >= 0 ? curve[idx].equity : null;
      return eq == null ? null : {
        name: t.action === "buy" ? "买" : "卖",
        coord: [t.date, eq],
        value: t.action === "buy" ? "B" : "S",
        itemStyle: { color: t.action === "buy" ? RISE : FALL },
      };
    }).filter(Boolean);

    return {
      animation: false,
      tooltip: { trigger: "axis", axisPointer: { type: "cross", link: [{ xAxisIndex: "all" }] }, backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      legend: { data: ["策略权益", "动态回撤(%)"], textStyle: { color: "#9db0c6" }, top: 4 },
      grid: [{ left: 62, right: 20, top: "10%", height: "54%" }, { left: 62, right: 20, top: "71%", height: "20%" }],
      xAxis: [
        { type: "category", data: dates, boundaryGap: false, axisLabel: { show: false }, gridIndex: 0 },
        { type: "category", data: dates, boundaryGap: false, axisLabel: { color: "#8a9bb0" }, gridIndex: 1 },
      ],
      yAxis: [
        { type: "value", scale: true, gridIndex: 0, splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0" } },
        { type: "value", max: 0, gridIndex: 1, splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0", formatter: (v: number) => `${v}%` } },
      ],
      series: [
        {
          name: "策略权益", type: "line", symbol: "none", data: curve.map((c) => +c.equity.toFixed(2)),
          lineStyle: { width: 2, color: RISE }, xAxisIndex: 0, yAxisIndex: 0,
          areaStyle: { color: "rgba(239,83,80,0.12)" },
          markArea: oosIdx >= 0 ? { silent: true, itemStyle: { color: "rgba(64,158,255,0.08)" }, data: [[{ xAxis: dates[oosIdx] }, { xAxis: dates[dates.length - 1] }]] } : undefined,
          markPoint: tradeMark.length ? { symbolSize: 22, data: tradeMark as any } : undefined,
        },
        {
          name: "动态回撤(%)", type: "line", symbol: "none", data: ddPct,
          lineStyle: { width: 1.5, color: FALL }, areaStyle: { color: "rgba(20,177,67,0.22)" }, xAxisIndex: 1, yAxisIndex: 1,
        },
      ],
    };
  }, [res]);

  const applyScene = (sc: (typeof QUICK_SCENES)[number]) => {
    const m = meta.find((x) => x.key === sc.key) ?? meta[0];
    setMode(sc.mode);
    setSym(sc.sym);
    if (m) { setKey(m.key); setParams({ ...m.params }); }
    setCash(sc.cash);
    setStopLoss(sc.stop);
    setTakeProfit(sc.take);
    setTrailing(sc.trail);
    setBars(sc.bars);
    if (sc.mode === "batch") {
      setTimeout(() => void runBatch(Number(sc.cash)), 50);
    } else {
      setBusy(true);
      setErr(null);
      api.backtest({
        symbol: sc.sym, strategy: m?.key || sc.key, params: m?.params ?? {},
        initial_cash: Number(sc.cash), train_ratio: 0.7,
        stop_loss_pct: sc.stop ? Number(sc.stop) : null,
        take_profit_pct: sc.take ? Number(sc.take) : null,
        trailing_stop_pct: sc.trail ? Number(sc.trail) : null,
        slippage_bps: 5, bars: Number(sc.bars),
      }).then((r) => { setRes(r); void loadRuns(); })
        .catch((e) => setErr(e instanceof Error ? e.message : String(e)))
        .finally(() => setBusy(false));
    }
  };

  /** 按钮回调：先把输入框改成目标本金（用户看得见改了什么），再按这个值重跑。 */
  const raiseTo = (cost: number) => {
    setCash(String(cost));
    void (mode === "multi" ? runMulti(cost) : mode === "batch" ? runBatch(cost) : run(cost));
  };

  // 只在"一笔都没成交"时才提示加本金。已经成交过还弹"把本金调到 X"是误导：
  // 那些被挡的信号是卖出后价格上行、现金接不上一手，加钱等于换一道题重做。
  const batchBlocked = (batch?.strategies ?? []).filter(
    (r) => (r.lot?.blocked ?? 0) > 0 && (r.stats?.trade_count ?? 0) === 0);
  const batchLot = batchBlocked
    .map((r) => r.lot!)
    .sort((a, b) => (b.cash || b.cost) - (a.cash || a.cost))[0];

  return (
    <div className="stack">
      <Panel title="一键智能回测（傻瓜式开箱即用 · 专业 A 股约束引擎）" extra={
        <Segmented options={[
          { value: "single", label: "单策略" },
          { value: "batch", label: "横向对比" },
          { value: "multi", label: "多标的" },
        ]} value={mode} onChange={setMode} />
      }>
        <div className="row gap8 mb8" style={{ flexWrap: "wrap", alignItems: "center" }}>
          <span className="tiny muted">一键模板：</span>
          {QUICK_SCENES.map((sc) => (
            <button key={sc.id} className="pick-chip" disabled={busy} onClick={() => applyScene(sc)}>
              {sc.label}
            </button>
          ))}
        </div>
        {mode !== "multi" ? (
          <div className="row gap6 mb8" style={{ flexWrap: "wrap", alignItems: "center" }}>
            <span className="tiny muted">常用标的：</span>
            {QUICK_SYMBOLS.map((qs) => (
              <button key={qs.code} className={`pick-chip${sym === qs.code ? " on" : ""}`} onClick={() => setSym(qs.code)}>
                {qs.name} ({qs.code})
              </button>
            ))}
          </div>
        ) : null}

        <div className="form-grid">
          <label>{mode === "multi" ? "标的列表（逗号分隔，2~20 只）" : "标的代码"}
            {mode === "multi" ? (
              <input value={multiSymbols} placeholder="600519,000858,510300"
                onChange={(e) => setMultiSymbols(e.target.value)} />
            ) : (
              <input value={sym} placeholder="600519 / 510300"
                onChange={(e) => setSym(e.target.value)} />
            )}
          </label>
          {mode !== "batch" ? (
            <label>策略模型
              <select value={key} onChange={(e) => choose(e.target.value)}>
                {meta.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.name}{m.origin ? `（${m.origin}）` : ""}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label>初始资金 (元)
            <input value={cash} onChange={(e) => setCash(e.target.value)} />
          </label>
          <label>回测周期 (交易日)
            <select value={bars} onChange={(e) => setBars(e.target.value)}>
              <option value="250">近 1 年 (250日)</option>
              <option value="500">近 2 年 (500日)</option>
              <option value="750">近 3 年 (750日)</option>
              <option value="1250">近 5 年 (1250日)</option>
            </select>
          </label>
        </div>

        <div className="mt8 mb8">
          <button className="btn ghost sm" onClick={() => setShowAdv((v) => !v)}>
            {showAdv ? "收起高级风控参数 ▲" : "⚙️ 高级专业参数（止损/止盈/样本内外切分/滑点）▼"}
          </button>
        </div>

        {showAdv ? (
          <div className="form-grid mb8">
            <label>止损比例（0.08 = -8%）
              <input value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} />
            </label>
            <label>止盈比例（0.25 = +25%）
              <input value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} />
            </label>
            <label>移动止损（自高点回撤）
              <input value={trailing} placeholder="留空关闭"
                onChange={(e) => setTrailing(e.target.value)} />
            </label>
            <label>样本内训练占比
              <input value={trainRatio} onChange={(e) => setTrainRatio(e.target.value)} />
            </label>
            <label>冲击滑点 (bp)
              <input value={slippage} onChange={(e) => setSlippage(e.target.value)} />
            </label>
          </div>
        ) : null}

        {mode !== "batch" && current && Object.keys(params).length ? (
          <div className="param-row">
            <span className="muted tiny">策略参数：</span>
            {Object.entries(params).map(([k, v]) => (
              <label key={k} className="param">
                {k}
                <input value={String(v)} onChange={(e) => {
                  const n = Number(e.target.value);
                  setParams((p) => ({ ...p, [k]: Number.isFinite(n) ? n : v }));
                }} />
              </label>
            ))}
          </div>
        ) : null}

        {mode === "batch" ? (
          <div className="param-row">
            <span className="muted tiny">参与对比：</span>
            {meta.map((m) => {
              const on = picked.includes(m.key);
              return (
                <button key={m.key} className={`pick-chip ${on ? "on" : ""}`}
                  onClick={() => setPicked((p) => on
                    ? p.filter((x) => x !== m.key) : [...p, m.key])}>
                  {m.name}
                </button>
              );
            })}
          </div>
        ) : current ? <div className="note-bar">{current.desc}</div> : null}

        <div className="form-actions">
          <button className="btn"
            onClick={() => void (mode === "multi" ? runMulti()
              : mode === "batch" ? runBatch() : run())}
            disabled={busy || (mode === "multi"
              ? multiSymbols.split(/[,，\s]+/).filter(Boolean).length < 2
              : !sym.trim()) || (mode === "batch" && !picked.length)}>
            {busy ? "回测中…" : mode === "multi" ? "跑多标的对比"
              : mode === "batch" ? `跑 ${picked.length} 个策略` : "运行回测"}
          </button>
          <span className="muted tiny">
            信号在收盘产生、次日开盘成交；涨跌停封板不成交；T+1；
            佣金万 2.5（最低 5 元）+ 印花税万 5（卖出）+ 过户费十万分之一
            {mode === "batch" ? "；各策略参数取默认值" : ""}
            {mode === "multi" ? "；所有标的对齐到公共区间、共用同一套参数与成本" : ""}
          </span>
        </div>
        <ErrorBox error={mode === "multi" ? multiErr : mode === "batch" ? batchErr : err}
          onRetry={mode === "multi" ? runMulti : mode === "batch" ? runBatch : run} />
      </Panel>

      {busy ? <Loading text="正在跑回测…" /> : null}

      {mode === "multi" && multi ? (
        <>
          <div className="scan-summary">
            <span>{multi.strategy_name} · {multi.rows.length} 只标的</span>
            <span className="muted">
              {multi.window ? `${multi.window.start} → ${multi.window.end}（已对齐）` : "区间未对齐，排名仅供参考"}
            </span>
            <span className="muted">{multi.rows[0]?.bars ?? 0} 根 · 共用参数与成本</span>
          </div>

          <Panel title="多标的对比 · 同一策略在哪只标的上成立" dense
            extra={<span className="muted tiny">按总收益降序 · 对齐公共区间</span>}>
            <div className="scroll-x">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>#</th><th>标的</th><th>总收益</th><th>超额</th>
                    <th>最大回撤</th><th>夏普</th><th>胜率</th>
                    <th>交易</th><th>样本外</th><th>区间</th>
                  </tr>
                </thead>
                <tbody>
                  {multi.rows.map((r, i) => {
                    const s = r.stats;
                    const o = r.oos_stats;
                    return (
                      <tr key={r.symbol}>
                        <td className="muted tiny">{i + 1}</td>
                        <td>
                          <button className="link-btn" onClick={() => onPick(r.symbol)}>
                            {r.symbol}
                          </button>
                        </td>
                        <td className={`num ${(s?.total_return ?? 0) > 0 ? "up"
                          : (s?.total_return ?? 0) < 0 ? "down" : ""}`}>
                          {s?.total_return === null || s?.total_return === undefined
                            ? "—" : pct(s.total_return * 100)}
                        </td>
                        <td className={`num ${(s?.excess_return ?? 0) > 0 ? "up"
                          : (s?.excess_return ?? 0) < 0 ? "down" : ""}`}>
                          {s?.excess_return === null || s?.excess_return === undefined
                            ? "—" : pct(s.excess_return * 100)}
                        </td>
                        <td className="num down">
                          {s?.max_drawdown === null || s?.max_drawdown === undefined
                            ? "—" : pct(s.max_drawdown * 100)}
                        </td>
                        <td className="num">{fmt(s?.sharpe)}</td>
                        <td className="num">{ratio(s?.win_rate, 1)}</td>
                        <td className="num">{s?.trade_count ?? "—"}</td>
                        <td className={`num ${(o?.total_return ?? 0) > 0 ? "up"
                          : (o?.total_return ?? 0) < 0 ? "down" : ""}`}>
                          {o?.total_return === null || o?.total_return === undefined
                            ? "—" : pct(o.total_return * 100)}
                        </td>
                        <td className="muted tiny">{r.range.start} ~ {r.range.end}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {multi.errors.length ? (
              <div className="honest mt8">
                {multi.errors.map((e, i) => <div key={i}>{e.symbol}：{e.error}</div>)}
              </div>
            ) : null}
            <div className="honest mt8">
              {(multi.notes ?? []).map((n, i) => <div key={i}>{n}</div>)}
            </div>
          </Panel>

          <Panel title="权益曲线对比" extra={
            <span className="muted tiny">同一起点、同一区间归一</span>
          }>
            <MultiLineChart
              height={320}
              baseline={1}
              fmtY={(v) => v.toFixed(2)}
              series={multi.rows
                .filter((r) => r.equity.length > 1 && r.equity[0].equity > 0)
                .map((r, i) => ({
                  name: r.symbol,
                  color: LINE_COLORS[i % LINE_COLORS.length],
                  points: r.equity.map((p) => ({
                    date: p.date, value: p.equity / r.equity[0].equity,
                  })),
                }))} />
          </Panel>
        </>
      ) : null}

      {mode === "batch" && batch ? (
        <>
          <div className="scan-summary">
            <span>{batch.symbol} · {batch.strategies.length} 个策略</span>
            <span className="muted">{batch.range.start} → {batch.range.end}</span>
            <span className="muted">{batch.bars} 根 · 源 {batch.source ?? "—"}</span>
            <span className="muted">样本外起点 {batch.split_date ?? "—"}</span>
            <span className="muted">
              基准（买入持有）{pct((batch.benchmark.buy_hold_return ?? 0) * 100)}
            </span>
          </div>

          <Panel title="策略横向对比" dense
            extra={<span className="muted tiny">按总收益降序 · 同一区间同一套成本</span>}>
            <div className="scroll-x">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>策略</th><th>总收益</th><th>超额</th><th>最大回撤</th>
                    <th>夏普</th><th>胜率</th><th>交易</th>
                    <th>样本外收益</th><th>样本外夏普</th>
                  </tr>
                </thead>
                <tbody>
                  {batch.strategies.map((r) => {
                    const s = r.stats;
                    const o = r.oos_stats;
                    const tone = (v: number | null | undefined) =>
                      v === null || v === undefined ? "" : v > 0 ? "up" : v < 0 ? "down" : "";
                    return (
                      <tr key={r.strategy}>
                        <td style={{ textAlign: "left" }}>
                          <div className="cell-name">{r.strategy_name}</div>
                          {r.error
                            ? <span className="signal-err">{r.error}</span>
                            : null}
                        </td>
                        {r.error ? (
                          <td colSpan={8} className="muted tiny">未能完成</td>
                        ) : (
                          <>
                            <td className={`num ${tone(s?.total_return)}`}>
                              {pct((s?.total_return ?? 0) * 100)}
                            </td>
                            <td className={`num ${tone(s?.excess_return)}`}>
                              {pct((s?.excess_return ?? 0) * 100)}
                            </td>
                            <td className="num down">{pct((s?.max_drawdown ?? 0) * 100)}</td>
                            <td className="num">{fmt(s?.sharpe)}</td>
                            <td className="num">{ratio(s?.win_rate, 1)}</td>
                            <td className="num">{s?.trade_count ?? "—"}</td>
                            <td className={`num ${tone(o?.total_return)}`}>
                              {o ? pct((o.total_return ?? 0) * 100) : "—"}
                            </td>
                            <td className="num">{o ? fmt(o.sharpe) : "—"}</td>
                          </>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel title="权益曲线（起点归一为 1）">
            <MultiLineChart
              height={320}
              fmtY={(v) => v.toFixed(2)}
              baseline={1}
              series={batch.strategies
                .filter((r) => r.equity.length > 1 && r.equity[0].equity > 0)
                .map((r, i) => ({
                  name: r.strategy_name,
                  color: LINE_COLORS[i % LINE_COLORS.length],
                  points: r.equity.map((p) => ({
                    date: p.date, value: p.equity / r.equity[0].equity,
                  })),
                }))}
            />
          </Panel>

          {batch.strategies.some((r) => r.warnings.length) || batchLot ? (
            <div className="warn-bar">
              {batch.strategies
                .filter((r) => r.warnings.length)
                .map((r) => (
                  <div key={r.strategy}>
                    · {r.strategy_name}：{r.warnings.join("；")}
                  </div>
                ))}
              <RaiseCash lot={batchLot} busy={busy} onRaise={raiseTo} />
            </div>
          ) : null}
        </>
      ) : null}

      {mode === "single" && res && st ? (
        <>
          <div className="scan-summary">
            <span>{res.strategy_name} · {res.symbol}</span>
            <span className="muted">{res.range.start} → {res.range.end}</span>
            <span className="muted">{res.bars} 根 · 源 {res.source ?? "—"}</span>
            <span className="muted">样本外起点 {res.split_date ?? "—"}</span>
            <span className="muted">run #{res.run_id}</span>
          </div>

          {res.warnings.length || (res.lot?.blocked ?? 0) > 0 ? (
            <div className="warn-bar">
              {res.warnings.map((w) => <div key={w}>· {w}</div>)}
              <RaiseCash lot={res.lot?.blocked && res.trades.length === 0 ? res.lot : null}
                busy={busy} onRaise={raiseTo} />
            </div>
          ) : null}

          {degraded ? (
            <div className="warn-bar">
              样本外收益（{pct((oos!.total_return ?? 0) * 100)}）明显低于全样本
              （{pct((st.total_return ?? 0) * 100)}）—— 该策略在这只股票上大概率过拟合，
              实盘别直接用。
            </div>
          ) : null}

          <div className="stat-strip">
            <Stat label="总收益" value={pct((st.total_return ?? 0) * 100)}
              tone={(st.total_return ?? 0) > 0 ? "up" : "down"}
              hint={`基准 ${pct((res.benchmark.buy_hold_return ?? 0) * 100)}`} />
            <Stat label="超额收益" value={pct((st.excess_return ?? 0) * 100)}
              tone={(st.excess_return ?? 0) > 0 ? "up" : "down"}
              hint="相对买入持有" />
            <Stat label="最大回撤" value={pct((st.max_drawdown ?? 0) * 100)}
              tone="down" hint={`基准 ${pct((res.benchmark.buy_hold_max_dd ?? 0) * 100)}`} />
            <Stat label="夏普" value={fmt(st.sharpe)} />
            <Stat label="卡玛比率" value={fmt(calmar)} hint="年化 ÷ |最大回撤|" />
            <Stat label="胜率" value={ratio(st.win_rate, 1)} />
            <Stat label="盈亏比" value={fmt(st.profit_factor)} />
            <Stat label="交易次数" value={st.trade_count} />
            <Stat label="期末权益" value={money(st.final_equity)} />
          </div>

          <div className="note-bar">
            <b>📊 回测诊断结论：</b>
            {res.strategy_name} 在 {res.symbol} 区间内总收益 <b>{pct((st.total_return ?? 0) * 100)}</b>
            （{(st.excess_return ?? 0) >= 0 ? "跑赢" : "跑输"}买入持有 {pct(Math.abs((st.excess_return ?? 0) * 100))}），
            最大回撤 <b>{pct((st.max_drawdown ?? 0) * 100)}</b>，
            {degraded ? "⚠️ 样本外收益明显衰减，注意过拟合风险。" : "✅ 样本外表现稳健，无显著过拟合迹象。"}
          </div>

          <Panel title="专业权益净值 & 动态回撤联动图" extra={
            <span className="muted tiny">蓝色阴影=样本外验证区 · B/S=买卖成交点</span>
          }>
            {equityOption ? <EChart option={equityOption} height={420} /> : null}
          </Panel>

          <Panel title="样本内 / 样本外对照" className="span-6">
            <table className="tbl metric-tbl">
              <thead>
                <tr><th>指标</th><th>全样本</th><th>样本外</th><th>基准（买入持有）</th></tr>
              </thead>
              <tbody>
                <Metric label="总收益" a={st.total_return}
                  b={oos?.total_return} c={res.benchmark.buy_hold_return} />
                <Metric label="年化收益" a={st.annual_return}
                  b={oos?.annual_return} c={null} />
                <Metric label="最大回撤" a={st.max_drawdown}
                  b={oos?.max_drawdown} c={res.benchmark.buy_hold_max_dd} />
                <Metric label="夏普" a={st.sharpe} b={oos?.sharpe} c={null} isPct={false} />
                <Metric label="波动率" a={st.volatility} b={oos?.volatility} c={null} />
                <Metric label="胜率" a={st.win_rate} b={oos?.win_rate} c={null} />
                <Metric label="盈亏比" a={st.profit_factor} b={oos?.profit_factor}
                  c={null} isPct={false} />
                <Metric label="交易次数" a={st.trade_count} b={oos?.trade_count}
                  c={null} isPct={false} digits={0} />
                <Metric label="期末权益" a={st.final_equity} b={oos?.final_equity}
                  c={null} isPct={false} digits={0} />
              </tbody>
            </table>
            <div className="muted tiny mt8">
              样本外 = 训练区间之后的 {res.bars - Math.round(res.bars * Number(trainRatio))} 根。
              只有样本外也站得住，策略才值得看。
            </div>
          </Panel>

          <Panel title={`成交明细（${res.trades.length} 笔）`} className="span-6" dense>
            {res.trades.length === 0 ? (
              <Empty>
                没有任何成交。常见原因有两个：
                ① 初始资金买不起一手（一手 = 100 股，1500 元的股票一手要 15 万）；
                ② 该策略在这段区间确实没给信号（趋势策略在震荡市就是这样）。
                {res.lot?.blocked ? (
                  <div className="mt8">
                    这一轮有 {res.lot.blocked} 次信号是①挡下的，不是策略没信号。
                    <RaiseCash lot={res.lot} busy={busy} onRaise={raiseTo} />
                  </div>
                ) : null}
              </Empty>
            ) : (
              <div className="scroll-y">
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>日期</th><th>方向</th><th>价格</th>
                      <th>股数</th><th>金额</th><th>费用</th><th>原因</th><th>盈亏</th>
                    </tr>
                  </thead>
                  <tbody>
                    {res.trades.map((t, i) => (
                      <tr key={`${t.date}-${i}`}>
                        <td className="num">{t.date}</td>
                        <td>
                          <Badge tone={t.action === "buy" ? "up" : "down"}>
                            {t.action === "buy" ? "买入" : "卖出"}
                          </Badge>
                        </td>
                        <td className="num">{fmt(t.price, 3)}</td>
                        <td className="num">{t.shares}</td>
                        <td className="num">{money(t.amount)}</td>
                        <td className="num muted">{fmt(t.fee)}</td>
                        <td className="muted">{REASON[t.reason] ?? t.reason}</td>
                        <td className={`num ${(t.pnl ?? 0) > 0 ? "up" : (t.pnl ?? 0) < 0 ? "down" : ""}`}>
                          {t.pnl === null ? "—" : fmt(t.pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <div className="quick-links">
            <span className="muted tiny">看这只股票：</span>
            <button className="link-btn" onClick={() => onPick(res.symbol)}>
              {res.symbol} 详情
            </button>
          </div>
        </>
      ) : null}

      {mode === "multi" && !multi && !busy && !multiErr ? (
        <Empty>
          填 2~20 只标的（逗号分隔），选好策略后点「跑多标的对比」。
          所有标的取公共日期区间、共用同一套参数与成本 —— 排名才可比，
          否则"收益最高"的那只可能只是恰好覆盖了一段单边行情。
        </Empty>
      ) : null}

      {mode === "single" && !res && !busy ? (
        <Empty>
          选好股票与策略后点「运行回测」。
          报告同时给全样本与样本外成绩，并与买入持有做对照 —— 只给一条好看曲线的回测没有意义。
        </Empty>
      ) : null}

      {mode === "batch" && !batch && !busy && !batchErr ? (
        <Empty>
          勾选要对比的策略后点「跑 N 个策略」。
          同一只票、同一区间、同一套成本与风控，差异只来自策略本身。
        </Empty>
      ) : null}

      {runs.length ? (
        <Panel title="回测历史" dense
          extra={<span className="muted tiny">最近 {runs.length} 次 · 点「回填」用同一组参数重跑</span>}>
          <div className="scroll-y">
            <table className="tbl">
              <thead>
                <tr>
                  <th>时间</th><th>标的</th><th>策略</th>
                  <th>总收益</th><th>回撤</th><th>夏普</th><th>样本外</th><th></th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id}>
                    <td className="muted tiny">{r.created_at.slice(5, 16)}</td>
                    <td className="num">{r.code}</td>
                    <td style={{ textAlign: "left" }}>{r.strategy_name}</td>
                    <td className={`num ${(r.stats?.total_return ?? 0) > 0 ? "up"
                      : (r.stats?.total_return ?? 0) < 0 ? "down" : ""}`}>
                      {r.stats?.total_return === null || r.stats?.total_return === undefined
                        ? "—" : pct(r.stats.total_return * 100)}
                    </td>
                    <td className="num down">
                      {r.stats?.max_drawdown === null || r.stats?.max_drawdown === undefined
                        ? "—" : pct(r.stats.max_drawdown * 100)}
                    </td>
                    <td className="num">{fmt(r.stats?.sharpe)}</td>
                    <td className={`num ${(r.oos_stats?.total_return ?? 0) > 0 ? "up"
                      : (r.oos_stats?.total_return ?? 0) < 0 ? "down" : ""}`}>
                      {r.oos_stats?.total_return === null || r.oos_stats?.total_return === undefined
                        ? "—" : pct(r.oos_stats.total_return * 100)}
                    </td>
                    <td>
                      <button className="link-btn" onClick={() => {
                        setSym(r.code);
                        if (meta.some((m) => m.key === r.strategy)) choose(r.strategy);
                        setCash(String(r.config.initial_cash ?? 100000));
                        setBars(String(r.stats?.days ?? 500));
                        const sl = r.config.stop_loss_pct;
                        const tp = r.config.take_profit_pct;
                        const ts = r.config.trailing_stop_pct;
                        setStopLoss(sl === null || sl === undefined ? "" : String(sl));
                        setTakeProfit(tp === null || tp === undefined ? "" : String(tp));
                        setTrailing(ts === null || ts === undefined ? "" : String(ts));
                        if (Object.keys(r.params || {}).length) setParams({ ...r.params });
                        setMode("single");
                      }}>回填</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      ) : null}
    </div>
  );
}
