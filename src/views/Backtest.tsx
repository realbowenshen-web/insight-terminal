import { useEffect, useState } from "react";
import { api, type BacktestResult, type StrategyMeta } from "../api";
import { EquityChart } from "../components/Charts";
import { Badge, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pct, ratio } from "../lib/format";

const REASON: Record<string, string> = {
  signal: "策略信号", stop_loss: "止损", take_profit: "止盈",
  trailing: "移动止损", eod: "期末平仓",
};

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

  useEffect(() => { setSym(symbol); }, [symbol]);

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.strategies();
        setMeta(r.rows);
        const first = r.rows.find((x) => x.key === "ma_cross") ?? r.rows[0];
        if (first) { setKey(first.key); setParams({ ...first.params }); }
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    })();
  }, []);

  const current = meta.find((m) => m.key === key);

  const choose = (k: string) => {
    setKey(k);
    const m = meta.find((x) => x.key === k);
    setParams(m ? { ...m.params } : {});
  };

  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const body = {
        symbol: sym.trim(),
        strategy: key,
        params,
        initial_cash: Number(cash) || 100000,
        train_ratio: Number(trainRatio) || 0.7,
        stop_loss_pct: stopLoss.trim() ? Number(stopLoss) : null,
        take_profit_pct: takeProfit.trim() ? Number(takeProfit) : null,
        trailing_stop_pct: trailing.trim() ? Number(trailing) : null,
        slippage_bps: slippage.trim() ? Number(slippage) : null,
        bars: Number(bars) || 500,
      };
      setRes(await api.backtest(body));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setRes(null);
    } finally {
      setBusy(false);
    }
  };

  const st = res?.stats;
  const oos = res?.oos_stats;
  const degraded = st && oos && st.total_return !== null && oos.total_return !== null
    && oos.total_return < st.total_return * 0.5;

  return (
    <div className="stack">
      <Panel title="回测设置">
        <div className="form-grid">
          <label>股票代码
            <input value={sym} placeholder="600519 / sh000001"
              onChange={(e) => setSym(e.target.value)} />
          </label>
          <label>策略
            <select value={key} onChange={(e) => choose(e.target.value)}>
              {meta.map((m) => <option key={m.key} value={m.key}>{m.name}</option>)}
            </select>
          </label>
          <label>初始资金 元
            <input value={cash} onChange={(e) => setCash(e.target.value)} />
          </label>
          <label>回测根数（日K）
            <input value={bars} onChange={(e) => setBars(e.target.value)} />
          </label>
          <label>止损（如 0.08 = -8%，留空关闭）
            <input value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} />
          </label>
          <label>止盈（如 0.25 = +25%，留空关闭）
            <input value={takeProfit} onChange={(e) => setTakeProfit(e.target.value)} />
          </label>
          <label>移动止损（自最高点回撤，如 0.1）
            <input value={trailing} placeholder="留空关闭"
              onChange={(e) => setTrailing(e.target.value)} />
          </label>
          <label>样本内占比
            <input value={trainRatio} onChange={(e) => setTrainRatio(e.target.value)} />
          </label>
          <label>滑点 bp
            <input value={slippage} onChange={(e) => setSlippage(e.target.value)} />
          </label>
        </div>

        {current && Object.keys(params).length ? (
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

        {current ? <div className="note-bar">{current.desc}</div> : null}

        <div className="form-actions">
          <button className="btn" onClick={run} disabled={busy || !sym.trim()}>
            {busy ? "回测中…" : "运行回测"}
          </button>
          <span className="muted tiny">
            信号在收盘产生、次日开盘成交；涨跌停封板不成交；T+1；
            佣金万 2.5（最低 5 元）+ 印花税万 5（卖出）+ 过户费十万分之一
          </span>
        </div>
        <ErrorBox error={err} onRetry={run} />
      </Panel>

      {busy ? <Loading text="正在跑回测…" /> : null}

      {res && st ? (
        <>
          <div className="scan-summary">
            <span>{res.strategy_name} · {res.symbol}</span>
            <span className="muted">{res.range.start} → {res.range.end}</span>
            <span className="muted">{res.bars} 根 · 源 {res.source ?? "—"}</span>
            <span className="muted">样本外起点 {res.split_date ?? "—"}</span>
            <span className="muted">run #{res.run_id}</span>
          </div>

          {res.warnings.length ? (
            <div className="warn-bar">
              {res.warnings.map((w) => <div key={w}>· {w}</div>)}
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
            <Stat label="胜率" value={ratio(st.win_rate, 1)} />
            <Stat label="盈亏比" value={fmt(st.profit_factor)} />
            <Stat label="交易次数" value={st.trade_count} />
            <Stat label="期末权益" value={money(st.final_equity)} />
          </div>

          <Panel title="权益曲线" extra={
            <span className="muted tiny">虚线=初始本金，阴影=样本外区间</span>
          }>
            <EquityChart curve={res.equity_curve} initial={Number(cash) || 100000} />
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
                若是原因①，后端会在上方警告里写明"一手约需多少钱"。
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

      {!res && !busy ? (
        <Empty>
          选好股票与策略后点「运行回测」。
          报告同时给全样本与样本外成绩，并与买入持有做对照 —— 只给一条好看曲线的回测没有意义。
        </Empty>
      ) : null}
    </div>
  );
}
