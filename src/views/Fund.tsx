import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api, type CompareResult, type DcaResult, type FeeLadder, type FundDetail,
  type FundEstimate, type IndustryAllocation, type RankRow, type Screen4433,
} from "../api";
import { LineChart, MultiLineChart } from "../components/Charts";
import {
  AddPosition, Badge, Chg, Empty, ErrorBox, Loading, Panel, Segmented, Stat,
} from "../components/ui";
import { fmt, money, pct, pctPlain } from "../lib/format";

/** 基金类型筛选。取值必须与后端 `fund_type` 的 pattern 一致，否则 422。 */
const TYPES = [
  { value: "all", label: "全部" },
  { value: "gp", label: "股票型" },
  { value: "hh", label: "混合型" },
  { value: "zq", label: "债券型" },
  { value: "zs", label: "指数型" },
  { value: "qdii", label: "QDII" },
  { value: "etf", label: "ETF" },
  { value: "lof", label: "LOF" },
];

const SORTS = [
  { value: "1nzf", label: "近1年" },
  { value: "3yzf", label: "近3月" },
  { value: "6yzf", label: "近6月" },
  { value: "jnzf", label: "今年以来" },
  { value: "zzf", label: "成立以来" },
];

const KIND_LABEL: Record<string, string> = {
  fund_otc: "场外基金",
  etf: "场内 ETF",
  lof: "场内 LOF",
};

const HORIZONS: { k: string; label: string }[] = [
  { k: "1y", label: "近1年" }, { k: "2y", label: "近2年" },
  { k: "3y", label: "近3年" }, { k: "5y", label: "近5年" },
  { k: "6m", label: "近6月" }, { k: "3m", label: "近3月" },
];

/** 分位条：0~100% 的绝对刻度 + 指针。 */
function PercentileBar({ v }: { v: number | null }) {
  if (v === null) return <div className="muted tiny">—</div>;
  return (
    <>
      <div className="pct-track">
        <div className="pct-pin" style={{ left: `${Math.max(0, Math.min(100, v * 100))}%` }} />
      </div>
      <div className="pct-scale"><span>靠前</span><span>中位</span><span>靠后</span></div>
    </>
  );
}

function PeriodGrid({ period }: { period?: Record<string, number | null> }) {
  const keys: { k: string; label: string }[] = [
    { k: "1w", label: "近1周" }, { k: "1m", label: "近1月" },
    { k: "3m", label: "近3月" }, { k: "6m", label: "近6月" },
    { k: "1y", label: "近1年" }, { k: "3y", label: "近3年" },
    { k: "since", label: "成立以来" },
  ];
  return (
    <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
      {keys.map(({ k, label }) => {
        const v = period?.[k] ?? null;
        return (
          <div className="mini" key={k}>
            <div className="mini-label">{label}</div>
            <div className={`mini-value num ${v === null ? "null" : v > 0 ? "up" : v < 0 ? "down" : "flat"}`}>
              {v === null ? "—" : pct(v * 100, 2)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function rate(v: number | null): string {
  return v === null ? "—" : pctPlain(v);
}

// ------------------------------------------------------------ 排行

function RankPanel({
  onPickFund, onAddCompare, compareKeys,
}: {
  onPickFund: (key: string) => void;
  onAddCompare: (key: string) => void;
  compareKeys: string[];
}) {
  const [type, setType] = useState("all");
  const [sort, setSort] = useState("1nzf");
  const [rows, setRows] = useState<RankRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setErr(null);
    try {
      const d = await api.fundRank(type, sort, "desc", 1, 40);
      setRows(d.rows);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setRows([]);
    }
  }, [type, sort]);

  useEffect(() => { void load(); }, [load]);

  return (
    <Panel
      title="基金排行"
      extra={
        <div className="row gap8">
          <Segmented options={TYPES} value={type} onChange={setType} />
          <select className="minput" style={{ width: 96 }} value={sort}
            onChange={(e) => setSort(e.target.value)}>
            {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
        </div>
      }
      dense
    >
      {err ? <div style={{ padding: 12 }}><ErrorBox error={err} onRetry={load} /></div> : null}
      {rows === null ? <div style={{ padding: 12 }}><Loading text="正在取基金排行…" /></div>
        : rows.length === 0 ? <Empty>该分类下没有取到数据</Empty> : (
          <div className="scroll-y" style={{ maxHeight: 460 }}>
            <table className="tbl">
              <thead>
                <tr>
                  <th>基金</th><th>单位净值</th><th>近1周</th><th>近1月</th>
                  <th>近3月</th><th>近1年</th><th>近3年</th><th>费率</th>
                  <th>规模(亿)</th><th>评分</th><th />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const k = `of${r.code}`;
                  const picked = compareKeys.includes(k);
                  return (
                    <tr key={r.code} className="clickable" onClick={() => onPickFund(k)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code} · {r.established ?? "—"} 成立</div>
                      </td>
                      <td className="num">{fmt(r.nav, 4)}</td>
                      <td><Chg value={r.ret_1w === null ? null : r.ret_1w * 100} /></td>
                      <td><Chg value={r.ret_1m === null ? null : r.ret_1m * 100} /></td>
                      <td><Chg value={r.ret_3m === null ? null : r.ret_3m * 100} /></td>
                      <td><Chg value={r.ret_1y === null ? null : r.ret_1y * 100} /></td>
                      <td><Chg value={r.ret_3y === null ? null : r.ret_3y * 100} /></td>
                      <td className="num muted">{rate(r.fee_current)}</td>
                      <td className="num muted">{fmt(r.scale)}</td>
                      <td className="num muted">{fmt(r.score, 1)}</td>
                      <td>
                        <button className={`pick-chip ${picked ? "on" : ""}`}
                          disabled={picked || compareKeys.length >= 5}
                          onClick={(e) => { e.stopPropagation(); onAddCompare(k); }}
                          title="加入对比">
                          {picked ? "已选" : "对比"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
    </Panel>
  );
}

// ------------------------------------------------------------ 4433

function ScreenPanel({ onPickFund }: { onPickFund: (key: string) => void }) {
  const [type, setType] = useState("gp");
  const [data, setData] = useState<Screen4433 | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api.screen4433(type, 60));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setData(null);
    } finally {
      setBusy(false);
    }
  }, [type]);

  useEffect(() => { void load(); }, [load]);

  return (
    <Panel
      title="4433 筛选"
      extra={
        <div className="row gap8">
          <Segmented options={TYPES.filter((t) => t.value !== "all")} value={type}
            onChange={setType} />
          {data ? (
            <Badge tone="info">{data.matched} / {data.universe} 只</Badge>
          ) : null}
        </div>
      }
      dense
    >
      {err ? <div style={{ padding: 12 }}><ErrorBox error={err} onRetry={load} /></div> : null}
      {busy && !data ? <div style={{ padding: 12 }}><Loading text="正在按 4433 法则筛全市场…" /></div>
        : !data ? null
          : data.rows.length === 0 ? <Empty>没有同时满足 4 个档位的基金</Empty> : (
            <>
              <div className="scroll-y" style={{ maxHeight: 460 }}>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>基金</th>
                      {HORIZONS.map((h) => <th key={h.k}>{h.label}名次</th>)}
                      <th>近1年</th><th>规模(亿)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.rows.map((r) => (
                      <tr key={r.code} className="clickable"
                        onClick={() => onPickFund(`of${r.code}`)}>
                        <td>
                          <div className="cell-name">{r.name}</div>
                          <div className="cell-code">{r.code}</div>
                        </td>
                        {HORIZONS.map((h) => {
                          const d = r.ranks[h.k];
                          return (
                            <td key={h.k} className="num muted">
                              {d ? `${d.rank}/${d.total}` : "—"}
                              {d ? <span className="tiny" style={{ marginLeft: 4 }}>
                                {pctPlain(d.pct * 100, 0)}
                              </span> : null}
                            </td>
                          );
                        })}
                        <td><Chg value={r.ret_1y === null ? null : r.ret_1y * 100} /></td>
                        <td className="num muted">{fmt(r.scale)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="panel-body" style={{ paddingTop: 8 }}>
                <div className="tiny muted">
                  各档命中：{HORIZONS.map((h) => `${h.label} ${data.funnel[h.k] ?? 0} 只`).join(" · ")}
                </div>
                <div className="tiny muted">{data.note}　名次为同类型基金内排名。</div>
              </div>
            </>
          )}
    </Panel>
  );
}

// ------------------------------------------------------------ 对比

function ComparePanel({
  keys, onRemove, onNeedPick,
}: {
  keys: string[];
  onRemove: (k: string) => void;
  onNeedPick: () => void;
}) {
  const [data, setData] = useState<CompareResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (keys.length < 2) { setData(null); return; }
    let alive = true;
    setBusy(true);
    setErr(null);
    api.compareFunds(keys)
      .then((d) => { if (alive) setData(d); })
      .catch((e) => {
        if (!alive) return;
        setErr(e instanceof Error ? e.message : String(e));
        setData(null);
      })
      .finally(() => { if (alive) setBusy(false); });
    return () => { alive = false; };
  }, [keys]);

  const colors = ["var(--accent)", "var(--ma60)", "#e0a33a", "#22b57f", "#c084fc"];

  return (
    <Panel
      title="多基金对比"
      extra={<span className="muted tiny">最多 5 只 · 共同区间归一</span>}
      dense
    >
      <div className="panel-body">
        <div className="pick-list">
          {keys.length === 0 ? (
            <span className="muted tiny">还没有选择基金</span>
          ) : keys.map((k) => (
            <button key={k} className="pick-chip on" onClick={() => onRemove(k)}>
              {k} ×
            </button>
          ))}
          <button className="pick-chip" onClick={onNeedPick}>从排行里选</button>
        </div>
        {keys.length < 2 ? (
          <div className="muted tiny mt8">至少选 2 只才能对比。</div>
        ) : null}
        {err ? <div className="mt12"><ErrorBox error={err} /></div> : null}
        {busy ? <div className="mt12"><Loading text="正在对齐净值区间…" /></div> : null}
        {data?.errors?.length ? (
          <div className="warn-bar mt12">{data.errors.join("；")}</div>
        ) : null}
      </div>

      {data && data.items.length >= 2 && data.items[0].nav ? (
        <>
          <div className="panel-body">
            <MultiLineChart
              series={data.items.map((it, i) => ({
                name: it.name ?? it.key,
                color: colors[i % colors.length],
                points: (it.nav ?? []).map((p) => ({ date: p.date, value: p.value })),
              }))}
              baseline={1}
              height={260}
              fmtY={(v) => v.toFixed(2)}
            />
            {data.window ? (
              <div className="tiny muted mt8">
                共同区间 {data.window.start} ~ {data.window.end}，起点归一为 1.00
              </div>
            ) : null}
          </div>
          <table className="tbl">
            <thead>
              <tr>
                <th>基金</th><th>区间收益</th><th>最大回撤</th>
                <th>年化波动</th><th>夏普</th><th>同类名次</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((it) => (
                <tr key={it.key}>
                  <td>
                    <div className="cell-name">{it.name ?? it.key}</div>
                    <div className="cell-code">{it.key}</div>
                  </td>
                  <td><Chg value={it.window ? it.window.return * 100 : null} /></td>
                  <td><Chg value={it.window?.max_drawdown === null || it.window?.max_drawdown === undefined
                    ? null : it.window.max_drawdown * 100} /></td>
                  <td className="num muted">{it.window?.volatility === null || it.window?.volatility === undefined
                    ? "—" : pctPlain(it.window.volatility * 100)}</td>
                  <td className="num muted">{fmt(it.window?.sharpe)}</td>
                  <td className="num muted">
                    {it.peer?.rank ? `${it.peer.rank}/${it.peer.total}` : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </Panel>
  );
}

// ------------------------------------------------------------ 定投

function DcaPanel({ fundKey }: { fundKey: string | null }) {
  const today = new Date().toISOString().slice(0, 10);
  const defaultStart = new Date(Date.now() - 5 * 365 * 864e5).toISOString().slice(0, 10);
  const [key, setKey] = useState(fundKey ?? "");
  const [start, setStart] = useState(defaultStart);
  const [end, setEnd] = useState(today);
  const [amount, setAmount] = useState("1000");
  const [freq, setFreq] = useState<"monthly" | "weekly">("monthly");
  const [mode, setMode] = useState<"fixed" | "value_avg">("fixed");
  const [tp, setTp] = useState("");
  const [drop, setDrop] = useState("");
  const [data, setData] = useState<DcaResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (fundKey) setKey(fundKey); }, [fundKey]);

  const run = useCallback(async () => {
    if (!key.trim()) { setErr("请先填写基金代码"); return; }
    setBusy(true);
    setErr(null);
    try {
      const k = key.includes("of") || /^(sh|sz)/.test(key) ? key : `of${key.trim()}`;
      setData(await api.dca({
        key: k, start, end,
        amount: Number(amount) || 1000,
        freq, mode,
        take_profit: tp ? Number(tp) / 100 : null,
        add_on_drop: drop ? Number(drop) / 100 : null,
      }));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setData(null);
    } finally {
      setBusy(false);
    }
  }, [key, start, end, amount, freq, mode, tp, drop]);

  const curve = useMemo(() => {
    if (!data) return { value: [], cost: [] };
    return {
      value: data.curve.map((c) => ({ date: c.date, value: c.value })),
      cost: data.curve.map((c) => ({ date: c.date, value: c.cost })),
    };
  }, [data]);

  return (
    <Panel title="定投回测" extra={<span className="muted tiny">按复权净值成交，不计申赎费</span>}>
      <div className="form-row">
        <div className="form-field">
          <label>基金代码</label>
          <input className="minput" style={{ width: 120 }} value={key}
            placeholder="of000001" onChange={(e) => setKey(e.target.value)} />
        </div>
        <div className="form-field">
          <label>开始</label>
          <input className="minput" style={{ width: 118 }} value={start}
            onChange={(e) => setStart(e.target.value)} />
        </div>
        <div className="form-field">
          <label>结束</label>
          <input className="minput" style={{ width: 118 }} value={end}
            onChange={(e) => setEnd(e.target.value)} />
        </div>
        <div className="form-field">
          <label>每期金额</label>
          <input className="minput" style={{ width: 86 }} value={amount}
            onChange={(e) => setAmount(e.target.value)} />
        </div>
        <div className="form-field">
          <label>频率</label>
          <Segmented options={[{ value: "monthly", label: "每月" }, { value: "weekly", label: "每周" }]}
            value={freq} onChange={setFreq} />
        </div>
        <div className="form-field">
          <label>方式</label>
          <Segmented options={[{ value: "fixed", label: "等额" }, { value: "value_avg", label: "市值定投" }]}
            value={mode} onChange={setMode} />
        </div>
        <div className="form-field">
          <label>止盈 %</label>
          <input className="minput" style={{ width: 70 }} value={tp}
            placeholder="不设" onChange={(e) => setTp(e.target.value)} />
        </div>
        <div className="form-field">
          <label>回撤加仓 %</label>
          <input className="minput" style={{ width: 70 }} value={drop}
            placeholder="不设" onChange={(e) => setDrop(e.target.value)} />
        </div>
        <button className="btn sm" onClick={() => void run()} disabled={busy}>
          {busy ? "计算中…" : "开始回测"}
        </button>
      </div>

      {err ? <div className="mt12"><ErrorBox error={err} /></div> : null}

      {data ? (
        <>
          <div className="mini-grid mt12" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
            <Stat label="累计投入" value={`¥${money(data.invested)}`} />
            <Stat label="期末市值" value={`¥${money(data.value)}`} />
            <Stat label="总收益" value={pctPlain((data.pnl_pct ?? 0) * 100)}
              tone={(data.pnl_pct ?? 0) >= 0 ? "up" : "down"}
              hint={`¥${money(data.pnl)}`} />
            <Stat label="年化（IRR）" value={data.irr === null ? "—" : pctPlain(data.irr * 100)}
              tone={(data.irr ?? 0) >= 0 ? "up" : "down"} hint="资金加权" />
            <Stat label="最大回撤" value={data.max_drawdown === null ? "—" : pctPlain(data.max_drawdown * 100)} />
            <Stat label="买入笔数" value={String(data.trades)} />
            <Stat label="区间" value={`${data.window.points} 个净值日`}
              hint={`${data.window.start} ~ ${data.window.end}`} />
            <Stat label="止盈次数"
              value={String(data.records.filter((r) => r.action === "sell").length)} />
          </div>

          <div className="mt12">
            <MultiLineChart
              series={[
                { name: "市值", color: "var(--accent)", points: curve.value },
                { name: "累计投入", color: "var(--ma60)", points: curve.cost },
              ]}
              height={240}
              fmtY={(v) => v.toFixed(0)}
            />
          </div>

          {data.records.some((r) => r.action === "sell") ? (
            <table className="tbl metric-tbl mt12">
              <thead><tr><th>日期</th><th>动作</th><th>净值</th><th>金额</th><th>收益率</th></tr></thead>
              <tbody>
                {data.records.filter((r) => r.action === "sell").map((r) => (
                  <tr key={r.date}>
                    <td>{r.date}</td>
                    <td>止盈赎回</td>
                    <td className="num">{fmt(r.price, 4)}</td>
                    <td className="num">¥{money(r.amount)}</td>
                    <td><Chg value={r.ret === undefined ? null : r.ret * 100} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </>
      ) : null}
    </Panel>
  );
}

// ------------------------------------------------------------ 详情

export function FundView({
  fundKey, onPickFund, onPick, notify,
}: {
  fundKey: string | null;
  onPickFund: (key: string) => void;
  onPick: (symbol: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [tab, setTab] = useState<"rank" | "screen" | "compare" | "dca">("rank");
  const [detail, setDetail] = useState<FundDetail | null>(null);
  const [detErr, setDetErr] = useState<string | null>(null);
  const [loadingDet, setLoadingDet] = useState(false);
  const [compareKeys, setCompareKeys] = useState<string[]>([]);
  const [industry, setIndustry] = useState<IndustryAllocation | null>(null);
  const [indErr, setIndErr] = useState<string | null>(null);
  const [fees, setFees] = useState<FeeLadder | null>(null);
  const [feeErr, setFeeErr] = useState<string | null>(null);
  const [est, setEst] = useState<FundEstimate | null>(null);
  const [estErr, setEstErr] = useState<string | null>(null);

  // 三块附件各自取、各自容错：行业配置 / 费率表 / 盘中测算分别来自三个
  // F10 端点，其中一个被限流（东财偶发 514）不该让另外两块跟着消失。
  useEffect(() => {
    if (!fundKey) {
      setIndustry(null); setFees(null); setEst(null);
      return;
    }
    let alive = true;
    setIndustry(null); setIndErr(null);
    setFees(null); setFeeErr(null);
    setEst(null); setEstErr(null);
    const run = <T,>(fn: () => Promise<T>, set: (v: T) => void,
                     setErr: (v: string | null) => void) => {
      void (async () => {
        try {
          const v = await fn();
          if (alive) set(v);
        } catch (e) {
          if (alive) setErr(e instanceof Error ? e.message : String(e));
        }
      })();
    };
    run(() => api.fundIndustry(fundKey), setIndustry, setIndErr);
    run(() => api.fundFees(fundKey), setFees, setFeeErr);
    run(() => api.fundEstimate(fundKey), setEst, setEstErr);
    return () => { alive = false; };
  }, [fundKey]);

  const loadDetail = useCallback(async () => {
    if (!fundKey) { setDetail(null); return; }
    setLoadingDet(true);
    try {
      setDetail(await api.fund(fundKey));
      setDetErr(null);
    } catch (e) {
      setDetErr(e instanceof Error ? e.message : String(e));
      setDetail(null);
    } finally {
      setLoadingDet(false);
    }
  }, [fundKey]);

  useEffect(() => { void loadDetail(); }, [loadDetail]);

  const points = useMemo(() => {
    const pts = detail?.nav.points ?? [];
    return pts
      .filter((p) => (p.adj ?? p.nav) !== null)
      .map((p) => ({ date: p.date, value: (p.adj ?? p.nav) as number }));
  }, [detail]);

  const peerSeries = useMemo(() => {
    const s = detail?.peer?.series ?? [];
    return s.map((p) => ({ date: p.date, value: (p.rank / p.total) * 100 }));
  }, [detail]);

  const grandSeries = useMemo(() => {
    const g = detail?.grand_total ?? [];
    const colors = ["var(--accent)", "var(--ma60)", "#e0a33a"];
    return g.map((it, i) => ({
      name: it.name, color: colors[i % colors.length],
      points: it.points.map((p) => ({ date: p.date, value: p.value * 100 })),
    }));
  }, [detail]);

  /** 费率面板顶部的三个数字。
   *
   * 阶梯表来自费率页（`jjfl_{code}.html`），顶部三个数字原本来自基金详情页的
   * `fund_sourceRate/fund_Rate`——**两个页面**。同一块面板里并列的两组数字不同源，
   * 一旦基金公司调过费率而详情页缓存未更新，就会出现「原申购费 1.5%」正上方
   * 却摆着一张从 1.2% 起跳的阶梯表。所以阶梯在的时候一律以阶梯为准，
   * 详情页只提供它独有的起购金额。
   */
  const feeSummary = useMemo(() => {
    const first = fees?.applicable ? fees.purchase?.[0] : null;
    if (first) {
      const rate = first.rate_pct ?? null;
      const disc = first.discount_pct ?? null;
      return {
        source: rate,
        current: disc ?? rate,
        min: detail?.fees?.min_purchase ?? null,
        fromLadder: true,
      };
    }
    return {
      source: detail?.fees?.source_rate ?? null,
      current: detail?.fees?.current_rate ?? null,
      min: detail?.fees?.min_purchase ?? null,
      fromLadder: false,
    };
  }, [fees, detail]);

  const addWatch = async () => {
    if (!fundKey) return;
    try {
      const r = await api.watchAdd(fundKey);
      notify(r.already ? "已在自选池中" : `已加入自选：${r.name ?? fundKey}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const addPortfolio = async (shares: number, cost: number) => {
    if (!fundKey) return;
    try {
      await api.portfolioUpsert({ code: fundKey, shares, cost });
      notify(`已加入组合：${detail?.name ?? fundKey}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const toggleCompare = (k: string) => {
    setCompareKeys((prev) => prev.includes(k) ? prev.filter((x) => x !== k)
      : prev.length >= 5 ? prev : [...prev, k]);
  };

  const m = detail?.metrics;
  const hd = detail?.holdings_detail;
  const bs = detail?.buy_sell;

  return (
    <div className="stack">
      {fundKey ? (
        loadingDet && !detail ? <Loading text={`正在取 ${fundKey} 的净值与持仓…`} /> :
        detErr ? <ErrorBox error={detErr} onRetry={() => void loadDetail()} /> :
        detail ? (
          <>
            <div className="fund-head">
              <div>
                <div className="fund-id row gap8">
                  <h1>{detail.name ?? detail.key}</h1>
                  <Badge tone="info">{KIND_LABEL[detail.kind] ?? detail.kind}</Badge>
                  <span className="stock-code">{detail.key}</span>
                  {detail.peer?.rank ? (
                    <Badge tone="warn">
                      同类 {detail.peer.rank}/{detail.peer.total}
                    </Badge>
                  ) : null}
                </div>
                <div className="row gap8 mt8">
                  <button className="btn ghost sm" onClick={addWatch}>加入自选</button>
                  <AddPosition onAdd={addPortfolio} />
                  <button className="btn ghost sm" onClick={() => toggleCompare(detail.key)}>
                    {compareKeys.includes(detail.key) ? "移出对比" : "加入对比"}
                  </button>
                  <button className="btn ghost sm" onClick={() => void loadDetail()}>刷新</button>
                </div>
              </div>
              <div className="fund-nav">
                <div>
                  <div className="mini-label">{detail.market === "of" ? "单位净值" : "最新价"}</div>
                  <div className="v num">{fmt(detail.nav.latest, detail.market === "of" ? 4 : 3)}</div>
                </div>
                <div className="tiny muted">
                  {detail.nav.latest_date ?? "—"} · 共 {detail.nav.total} 条净值
                </div>
              </div>
            </div>

            <Panel
              title="风险收益"
              extra={<span className="muted tiny">
                {m?.basis === "adj" ? "复权净值" : "单位净值"} · {m?.samples ?? 0} 个交易日
              </span>}
            >
              <div className="mini-grid">
                <Stat label="年化收益" value={m?.annual_return === null ? "—" : pct((m?.annual_return ?? 0) * 100)}
                  tone={(m?.annual_return ?? 0) >= 0 ? "up" : "down"} hint="几何年化" />
                <Stat label="最大回撤" value={m?.max_drawdown === null ? "—" : pct((m?.max_drawdown ?? 0) * 100)}
                  tone="down" />
                <Stat label="年化波动" value={m?.volatility === null ? "—" : pct((m?.volatility ?? 0) * 100)} />
                <Stat label="夏普" value={fmt(m?.sharpe)} hint="rf 2%" />
                <Stat label="索提诺" value={fmt(m?.sortino)} />
                <Stat label="卡玛" value={fmt(m?.calmar)} />
                <Stat label="日胜率" value={m?.win_rate === null ? "—" : pctPlain((m?.win_rate ?? 0) * 100, 1)} />
                <Stat label="近1年" value={m?.period?.["1y"] === null ? "—" : pct((m?.period?.["1y"] ?? 0) * 100)}
                  tone={(m?.period?.["1y"] ?? 0) >= 0 ? "up" : "down"} />
              </div>
            </Panel>

            <Panel title="净值走势" extra={
              <span className="muted tiny">源 {detail.source} · {points.length} 个点</span>
            }>
              <LineChart points={points} height={230} fmtY={(v) => v.toFixed(3)} />
            </Panel>

            {est?.applicable ? (
              <Panel title="重仓股盘中测算" className="span-6"
                extra={<Badge tone={est.confidence === "low" ? "warn" : "info"}>
                  {est.confidence === "high" ? "覆盖充分"
                    : est.confidence === "medium" ? "覆盖中等" : "仅作方向参考"}
                </Badge>}>
                <div className="row between">
                  <div>
                    <div className="mini-label">前十大重仓加权涨跌</div>
                    <div className={`v num ${(est.est_change_pct ?? 0) >= 0 ? "up" : "down"}`}>
                      {est.est_change_pct === null ? "—" : pct(est.est_change_pct)}
                    </div>
                  </div>
                  <div className="tiny muted" style={{ textAlign: "right" }}>
                    覆盖净值 {est.coverage === null ? "—" : pctPlain(est.coverage * 100)}<br />
                    季报 {est.report_date ?? "—"}
                  </div>
                </div>
                {est.contributions.length ? (
                  <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                    <thead>
                      <tr><th>股票</th><th>占净值</th><th>今日</th><th>贡献</th></tr>
                    </thead>
                    <tbody>
                      {est.contributions.slice(0, 6).map((c) => (
                        <tr key={c.code}>
                          <td><div className="cell-name">{c.name}</div>
                            <div className="cell-code">{c.code}</div></td>
                          <td className="num muted">
                            {c.weight === null ? "—" : pctPlain(c.weight * 100)}
                          </td>
                          <td><Chg value={c.change_pct} /></td>
                          <td className="num muted">
                            {c.contribution === null ? "—"
                              : pctPlain(c.contribution * 100, 2)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : null}
                <div className="tiny muted mt8">
                  {est.missing?.length
                    ? `${est.missing.length} 只未取到报价，未计入加权。`
                    : null}
                  官方盘中估值已被源方停用，这里是按最近季报前十大重仓测算：
                  未覆盖的净值部分按 0 变动计入，不做外推；季报持仓有时滞。
                </div>
              </Panel>
            ) : est ? (
              <Panel title="重仓股盘中测算" className="span-6">
                <Empty>{est.reason ?? "该基金没有可测算的持仓"}</Empty>
              </Panel>
            ) : estErr ? (
              <Panel title="重仓股盘中测算" className="span-6">
                <div className="note-bar">测算取数失败：{estErr}</div>
              </Panel>
            ) : null}

            {grandSeries.length ? (
              <Panel title="业绩对比" className="span-6"
                extra={<span className="muted tiny">起点归一，近半年</span>}>
                <MultiLineChart series={grandSeries} baseline={0} height={220}
                  fmtY={(v) => pct(v)} />
              </Panel>
            ) : null}

            {detail.peer?.rank ? (
              <Panel title="同类排名走势" className="span-6"
                extra={<span className="muted tiny">
                  {detail.peer.date ?? "—"} · {detail.peer.rank}/{detail.peer.total}
                </span>}>
                <LineChart points={peerSeries} height={220} yMin={0} yMax={100}
                  baseline={50} fmtY={(v) => `${v.toFixed(0)}%`} area={false}
                  color="var(--ma60)" />
                <div className="tiny muted mt8">
                  纵轴为同类百分位，越低越靠前；虚线是中位（50%）。
                </div>
              </Panel>
            ) : null}

            <Panel title="阶段收益" className="span-6">
              <PeriodGrid period={(m?.period ?? undefined) as Record<string, number | null>} />
            </Panel>

            <Panel title="阶段收益（源方口径）" className="span-6">
              {detail.source_period ? (
                <div className="kv-grid">
                  {(["1m", "3m", "6m", "1y"] as const).map((k) => (
                    <div key={k}>
                      <span className="muted tiny">{k === "1m" ? "近1月" : k === "3m" ? "近3月" : k === "6m" ? "近6月" : "近1年"}</span>
                      <b className={`num ${(detail.source_period?.[k] ?? 0) >= 0 ? "up" : "down"}`}>
                        {detail.source_period?.[k] === null || detail.source_period?.[k] === undefined
                          ? "—" : pct((detail.source_period?.[k] as number) * 100)}
                      </b>
                    </div>
                  ))}
                </div>
              ) : <Empty>该源未提供阶段收益</Empty>}
            </Panel>

            {detail.evaluation?.items?.length ? (
              <Panel title="能力评分" className="span-6"
                extra={<Badge tone="info">综合 {fmt(detail.evaluation.avg, 1)}</Badge>}>
                {detail.evaluation.items.map((it) => (
                  <div className="score-row" key={it.name}>
                    <div className="score-top">
                      <span>{it.name}</span>
                      <span className="num muted">{fmt(it.score, 1)}</span>
                    </div>
                    <div className="score-bar">
                      <div className="score-fill" style={{ width: `${Math.max(0, Math.min(100, it.score))}%` }} />
                    </div>
                    {it.desc ? <div className="muted tiny">{it.desc}</div> : null}
                  </div>
                ))}
              </Panel>
            ) : null}

            {detail.managers?.length ? (
              <Panel title="基金经理" className="span-6">
                {detail.managers.map((mg) => (
                  <div key={mg.name} className="signal-item" style={{ marginBottom: 8 }}>
                    <div className="signal-top">
                      <span className="signal-name">{mg.name}</span>
                      <span className="row gap8">
                        <Badge tone="warn">{mg.star ?? "—"} 星</Badge>
                        <span className="muted tiny">从业 {mg.work_time ?? "—"}</span>
                      </span>
                    </div>
                    <div className="tiny muted mt8">
                      在管规模 {typeof mg.fund_size === "number"
                        ? `${fmt(mg.fund_size)} 亿${mg.fund_count ? `（${mg.fund_count} 只）` : ""}`
                        : (mg.fund_size_text || "—")}
                      {mg.score !== null ? ` · 评分 ${fmt(mg.score, 1)}` : ""}
                    </div>
                    {mg.tenure_vs?.length ? (
                      <table className="tbl metric-tbl" style={{ marginTop: 6 }}>
                        <tbody>
                          <tr>
                            {mg.tenure_vs.map((t) => (
                              <td key={t.name} style={{ textAlign: "left" }}>
                                <div className="muted tiny">{t.name}</div>
                                <Chg value={t.ret === null ? null : t.ret * 100} />
                              </td>
                            ))}
                          </tr>
                        </tbody>
                      </table>
                    ) : null}
                  </div>
                ))}
              </Panel>
            ) : null}

            {hd?.stocks?.length ? (
              <Panel title="重仓持股" className="span-6"
                extra={<span className="muted tiny">
                  {hd.report_date ?? "—"} · 前十占净值 {pctPlain((hd.coverage ?? 0) * 100)}
                </span>}>
                <table className="tbl metric-tbl">
                  <thead><tr><th>#</th><th>股票</th><th>占净值</th><th>持仓市值(万)</th></tr></thead>
                  <tbody>
                    {hd.stocks.map((s) => (
                      <tr key={s.code} className={s.a_share === false ? undefined : "clickable"}
                        onClick={() => {
                          // QDII 的持仓是境外标的：点进 A 股详情页只会得到一页空白
                          if (s.a_share === false) return;
                          onPick(`${s.code.startsWith("6") ? "sh" : "sz"}${s.code}`);
                        }}>
                        <td className="num muted">{s.rank}</td>
                        <td>
                          <div className="cell-name">{s.name}</div>
                          <div className="cell-code">{s.code}</div>
                        </td>
                        <td style={{ minWidth: 92 }}>
                          <div className="wbar">
                            <span className="num" style={{ width: 44 }}>
                              {s.weight === null ? "—" : pctPlain(s.weight * 100)}
                            </span>
                            <span className="wbar-track">
                              <span className="wbar-fill"
                                style={{ width: `${Math.min(100, (s.weight ?? 0) * 100 * 8)}%` }} />
                            </span>
                          </div>
                        </td>
                        <td className="num muted">{fmt(s.value, 0)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Panel>
            ) : detail.holdings?.length ? (
              <Panel title="前十大持仓" className="span-6">
                <div className="chips" style={{ justifyContent: "flex-start", gap: 6 }}>
                  {detail.holdings.map((h) => (
                    <button key={h.key} className="badge info" style={{ cursor: "pointer", border: 0 }}
                      onClick={() => onPick(h.key)}>
                      {h.name ?? h.code}
                    </button>
                  ))}
                </div>
              </Panel>
            ) : null}

            {industry?.applicable && industry.latest ? (
              <Panel title="行业配置" className="span-6"
                extra={<span className="muted tiny">
                  {industry.latest.period ?? "—"} · 占净值 {pctPlain(industry.latest.stock_weight * 100)}
                </span>}>
                <table className="tbl metric-tbl">
                  <thead>
                    <tr>
                      <th>行业</th><th>占净值</th>
                      {industry.latest.has_peer ? <th>同类平均</th> : null}
                      {industry.latest.has_peer ? <th>较上期</th> : null}
                    </tr>
                  </thead>
                  <tbody>
                    {industry.latest.items.slice(0, 8).map((it) => (
                      <tr key={it.name}>
                        <td>{it.name}</td>
                        <td className="num">
                          {it.weight === null ? "—" : pctPlain(it.weight * 100, 2)}
                        </td>
                        {industry.latest!.has_peer ? (
                          <td className="num muted">
                            {it.peer_weight === null ? "—" : pctPlain(it.peer_weight * 100, 2)}
                          </td>
                        ) : null}
                        {industry.latest!.has_peer ? (
                          <td className="num">
                            {it.change_pp === null ? "—" : (
                              <span className={it.change_pp >= 0 ? "up" : "down"}
                                style={{ fontSize: 12 }}>
                                {it.change_pp >= 0 ? "+" : ""}{it.change_pp.toFixed(2)}pp
                              </span>
                            )}
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="tiny muted mt8">
                  前三大 {industry.concentration?.top3 === null
                    ? "—" : pctPlain((industry.concentration?.top3 ?? 0) * 100)}
                  {industry.concentration?.single_industry_dominant
                    ? ` · 单一行业已占 ${pctPlain((industry.concentration?.top1 ?? 0) * 100)}，属押注单一赛道`
                    : " · 行业相对分散"}
                  。「较上期」是百分点差，不是收益率。
                </div>
              </Panel>
            ) : industry && !industry.applicable ? (
              <Panel title="行业配置" className="span-6">
                <Empty>{industry.reason ?? "该基金不披露行业配置"}</Empty>
              </Panel>
            ) : indErr ? (
              <Panel title="行业配置" className="span-6">
                <div className="note-bar">行业配置取数失败：{indErr}</div>
              </Panel>
            ) : null}

            {hd?.bonds?.length ? (
              <Panel title="重仓债券" className="span-6"
                extra={<span className="muted tiny">{hd.report_date ?? "—"}</span>}>
                <table className="tbl metric-tbl">
                  <thead><tr><th>#</th><th>债券</th><th>占净值</th></tr></thead>
                  <tbody>
                    {hd.bonds.map((b) => (
                      <tr key={b.code}>
                        <td className="num muted">{b.rank}</td>
                        <td>
                          <div className="cell-name">{b.name}</div>
                          <div className="cell-code">{b.code}</div>
                        </td>
                        <td className="num">{b.weight === null ? "—" : pctPlain(b.weight * 100)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Panel>
            ) : null}

            {bs && bs.categories?.length ? (
              <Panel title="申购赎回" className="span-6"
                extra={<span className="muted tiny">单位 亿份</span>}>
                <table className="tbl metric-tbl">
                  <thead>
                    <tr><th>报告期</th><th>申购</th><th>赎回</th><th>净申赎</th><th>总份额</th></tr>
                  </thead>
                  <tbody>
                    {bs.categories.map((c, i) => {
                      const p = bs.purchase[i], r = bs.redeem[i];
                      const net = p === null || r === null || p === undefined || r === undefined
                        ? null : p - r;
                      return (
                        <tr key={c}>
                          <td>{c}</td>
                          <td className="num muted">{fmt(p)}</td>
                          <td className="num muted">{fmt(r)}</td>
                          <td><Chg value={net} suffix="" digits={2} /></td>
                          <td className="num muted">{fmt(bs.shares[i])}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </Panel>
            ) : null}

            {detail.asset_allocation?.categories?.length ? (
              <Panel title="资产配置与规模" className="span-6">
                <table className="tbl metric-tbl">
                  <thead>
                    <tr><th>报告期</th><th>股票</th><th>债券</th><th>现金</th><th>净资产(亿)</th></tr>
                  </thead>
                  <tbody>
                    {detail.asset_allocation.categories.slice(-6).reverse().map((c, i) => {
                      const idx = detail.asset_allocation!.categories.length - 1 - i;
                      return (
                        <tr key={c}>
                          <td>{c}</td>
                          <td><Chg value={detail.asset_allocation!.stock[idx]} /></td>
                          <td><Chg value={detail.asset_allocation!.bond[idx]} /></td>
                          <td><Chg value={detail.asset_allocation!.cash[idx]} /></td>
                          <td className="num muted">{fmt(detail.asset_allocation!.net_assets[idx])}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {detail.holder?.categories?.length ? (
                  <div className="muted tiny mt8">
                    持有人结构（{detail.holder.categories.slice(-1)[0]}）：
                    机构 {fmt(detail.holder.institution.slice(-1)[0])}% ·
                    个人 {fmt(detail.holder.individual.slice(-1)[0])}%
                    {detail.holder.internal?.slice(-1)[0] ? ` · 内部 ${fmt(detail.holder.internal.slice(-1)[0])}%` : ""}
                  </div>
                ) : null}
              </Panel>
            ) : null}

            {detail.dividends?.length ? (
              <Panel title="分红与折算" className="span-6"
                extra={<span className="muted tiny">{detail.dividends.length} 次</span>}>
                <div className="scroll-y" style={{ maxHeight: 240 }}>
                  <table className="tbl metric-tbl">
                    <thead><tr><th>除权日</th><th>类型</th><th>每份(元)</th><th>占净值</th></tr></thead>
                    <tbody>
                      {detail.dividends.slice(-14).reverse().map((d) => (
                        <tr key={`${d.date}-${d.kind}`}>
                          <td>{d.date}</td>
                          <td>
                            <Badge tone={d.kind === "cash" ? "" : "info"}>
                              {d.kind === "cash" ? "现金分红" : "份额折算"}
                            </Badge>
                          </td>
                          <td className="num">{fmt(d.per_share, 4)}</td>
                          <td className="num muted">
                            {d.ratio === null ? "—" : pctPlain(d.ratio * 100)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            ) : null}

            <Panel title="费率与交易" className="span-6"
              extra={fees?.applicable ? <span className="muted tiny">逐档费率</span> : null}>
              {/* 场内 ETF 没有场外申购费率，三个数字会全是「—」；这种情况下
                  不摆三个空槽，信息由下面的认购阶梯与注脚承担。 */}
              {feeSummary.source !== null || feeSummary.current !== null || feeSummary.min !== null ? (
                <div className="mini-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
                  <Stat label="原申购费" value={feeSummary.source === null ? "—" : pctPlain(feeSummary.source)} />
                  <Stat label="当前申购费" value={feeSummary.current === null ? "—" : pctPlain(feeSummary.current)} />
                  <Stat label="起购金额" value={feeSummary.min === null ? "—" : `¥${fmt(feeSummary.min, 0)}`} />
                </div>
              ) : null}
              {detail.quote ? (
                <div className="muted tiny mt8">
                  场内行情：{fmt(detail.quote.price, 3)}（{pct(detail.quote.change_pct)}）·
                  成交额 {money(detail.quote.amount)}
                </div>
              ) : null}

              {fees?.applicable ? (
                <>
                  {fees.examples?.purchase_10000 || fees.examples?.redeem_30d ? (
                    <div className="note-bar mt8" style={{ lineHeight: 1.7 }}>
                      {fees.examples?.purchase_10000 ? (
                        <>
                          买 <b>1 万元</b>：申购费 <b>{money(fees.examples.purchase_10000.fee)}</b>
                          （优惠 {pctPlain(fees.examples.purchase_10000.rate_pct ?? 0)}，
                          原 {pctPlain(fees.examples.purchase_10000.source_rate_pct ?? 0)}），
                          实际到账 <b>{money(fees.examples.purchase_10000.net)}</b>。
                        </>
                      ) : null}
                      {fees.examples?.redeem_30d ? (
                        <> 持有 30 天赎回：费率 {pctPlain(fees.examples.redeem_30d.rate_pct)}，
                          1 万元约 {money(fees.examples.redeem_30d.fee_on_10000)}。</>
                      ) : null}
                    </div>
                  ) : null}

                  {fees.subscribe.length ? (
                    <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                      <thead><tr><th>认购金额（募集期）</th><th>认购费率</th></tr></thead>
                      <tbody>
                        {fees.subscribe.map((r) => (
                          <tr key={r.label}>
                            <td>{r.label}</td>
                            <td className="num">
                              {r.fixed !== null ? `每笔 ${money(r.fixed)}`
                                : r.rate_pct === null ? "—" : pctPlain(r.rate_pct)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : null}

                  {fees.purchase.length ? (
                    <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                      <thead><tr><th>申购金额</th><th>原费率</th><th>优惠费率</th></tr></thead>
                      <tbody>
                        {fees.purchase.map((r) => (
                          <tr key={r.label}>
                            <td>{r.label}</td>
                            <td className="num muted">
                              {r.fixed !== null ? `每笔 ${money(r.fixed)}`
                                : r.rate_pct === null ? "—" : pctPlain(r.rate_pct)}
                            </td>
                            <td className="num">
                              {r.discount_pct === null ? "—" : pctPlain(r.discount_pct)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : null}

                  {fees.redeem.length ? (
                    <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                      <thead><tr><th>持有期限</th><th>赎回费率</th></tr></thead>
                      <tbody>
                        {fees.redeem.map((r) => (
                          <tr key={r.label}>
                            <td>{r.label}</td>
                            <td className="num">
                              {r.rate_pct === null ? "—" : pctPlain(r.rate_pct)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : null}
                  {fees.notes?.length ? (
                    <div className="tiny muted mt8">{fees.notes.join("；")}。</div>
                  ) : null}
                </>
              ) : fees ? (
                <div className="tiny muted mt8">{fees.reason ?? "该基金未披露逐档费率"}</div>
              ) : feeErr ? (
                <div className="tiny muted mt8">费率表取数失败：{feeErr}</div>
              ) : null}
            </Panel>
          </>
        ) : null
      ) : (
        <div className="note-bar">
          在右上角搜索框输入基金代码或名称（如 <b>510300</b> / <b>创新药</b> / <b>华夏成长</b>），
          或点下方排行里的任意一只，查看净值、风险指标、经理、持仓、分红与费率。
        </div>
      )}

      <div className="row between" style={{ marginTop: 4 }}>
        <Segmented
          options={[
            { value: "rank", label: "排行" },
            { value: "screen", label: "4433 筛选" },
            { value: "compare", label: `对比${compareKeys.length ? ` (${compareKeys.length})` : ""}` },
            { value: "dca", label: "定投回测" },
          ]}
          value={tab} onChange={setTab}
        />
        <span className="tiny muted">
          {tab === "rank" ? "按所选区间涨幅排序，点任意一行进入详情。"
            : tab === "screen" ? "近 1/2/3/5 年同类前 1/4，近 6/3 月同类前 1/3。"
              : tab === "compare" ? "共同交易日对齐后归一比较，最多 5 只。"
                : "按月或按周固定投入，止盈触发后全部赎回转为现金。"}
        </span>
      </div>

      {tab === "rank" ? (
        <RankPanel onPickFund={onPickFund} compareKeys={compareKeys}
          onAddCompare={toggleCompare} />
      ) : null}
      {tab === "screen" ? <ScreenPanel onPickFund={onPickFund} /> : null}
      {tab === "compare" ? (
        <ComparePanel keys={compareKeys} onRemove={toggleCompare}
          onNeedPick={() => setTab("rank")} />
      ) : null}
      {tab === "dca" ? <DcaPanel fundKey={fundKey} /> : null}
    </div>
  );
}
