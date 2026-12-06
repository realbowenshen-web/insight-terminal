import { useCallback, useEffect, useState } from "react";
import { api, type PortfolioResult } from "../api";
import { LineChart } from "../components/Charts";
import {
  Badge, Empty, ErrorBox, Loading, Panel, Segmented, Stat,
} from "../components/ui";
import { fmt, money, pct, pctPlain } from "../lib/format";
import { JournalPanel } from "./Journal";

const KIND_LABEL: Record<string, string> = {
  stock: "股票", etf: "ETF", lof: "LOF", index: "指数", fund_otc: "场外基金",
};

/** 集中度分档配色：高度集中不是"错"，但必须一眼看见。 */
function concTone(grade: string | null): "up" | "warn" | "down" | "" {
  if (!grade) return "";
  if (grade.includes("高度")) return "up";
  if (grade.includes("偏")) return "warn";
  return "down";
}

export function PortfolioView({
  onPick, onPickFund, notify,
}: {
  onPick: (symbol: string) => void;
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [data, setData] = useState<PortfolioResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"eval" | "journal">("eval");
  const [code, setCode] = useState("");
  const [shares, setShares] = useState("");
  const [cost, setCost] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.portfolio());
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const add = async () => {
    const c = code.trim();
    const s = Number(shares), p = Number(cost);
    if (!c || !(s > 0) || !(p >= 0)) return;
    setBusy(true);
    try {
      const r = await api.portfolioUpsert({ code: c, shares: s, cost: p });
      notify(`已记录 ${r.name ?? c}：${s} 份 @ ${p}`, "ok");
      setCode(""); setShares(""); setCost("");
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    } finally {
      setBusy(false);
    }
  };

  const del = async (key: string) => {
    try {
      await api.portfolioDel(key);
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const tabBar = (
    <div className="row between">
      <Segmented
        options={[
          { value: "eval", label: "持仓评估" },
          { value: "journal", label: "交易账本" },
        ]}
        value={tab}
        onChange={(v) => setTab(v)}
      />
      <span className="muted tiny">
        {tab === "eval"
          ? "按当前填写的份额与成本评估，回答「这套配置怎么样」"
          : "按每一笔成交回放，回答「我做过什么、实际赚了多少」"}
      </span>
    </div>
  );

  if (tab === "journal") {
    return (
      <div className="stack">
        {tabBar}
        <JournalPanel onPick={onPick} onPickFund={onPickFund} notify={notify} />
      </div>
    );
  }

  if (loading && !data) {
    return <div className="stack">{tabBar}<Loading text="正在按最新价格重算组合…" /></div>;
  }
  if (!data) {
    return <div className="stack">{tabBar}<ErrorBox error={err} onRetry={load} /></div>;
  }

  const conc = data.concentration;
  const m = data.metrics;
  const hasPositions = data.positions.length > 0;
  // 后端旧版本在空组合时回的是骨架不全的对象；这里再兜一层，
  // 免得一次 sidecar 没跟上就把整页打成白屏。
  const curve = (data.curve ?? []).map((c) => ({ date: c.date, value: c.value }));
  // 基准取不到时只画组合线 —— 绝不拿 0 或平线顶替，那会让人以为"基准没动"
  const bench = data.benchmark;
  const hasBench = !bench?.error && (bench?.curve?.length ?? 0) > 1;

  return (
    <div className="stack">
      {tabBar}
      {/* ---------------- 总览 ---------------- */}
      <Panel
        title="组合总览"
        extra={<span className="muted tiny">
          {data.priced_count} 只有价 / {data.unpriced_count} 只无价 · {data.as_of.slice(0, 19).replace("T", " ")}
        </span>}
      >
        <div className="mini-grid">
          <div className="mini">
            <div className="mini-label">总市值</div>
            <div className="mini-value num">{money(data.total_value)}</div>
          </div>
          <div className="mini">
            <div className="mini-label">总成本</div>
            <div className="mini-value num muted">{money(data.total_cost)}</div>
          </div>
          <div className="mini">
            <div className="mini-label">浮动盈亏</div>
            <div className={`mini-value num ${(data.pnl ?? 0) >= 0 ? "up" : "down"}`}>
              {data.pnl === null ? "—" : `${data.pnl >= 0 ? "+" : ""}${money(data.pnl)}`}
            </div>
          </div>
          <div className="mini">
            <div className="mini-label">收益率</div>
            <div className={`mini-value num ${(data.pnl_pct ?? 0) >= 0 ? "up" : "down"}`}>
              {data.pnl_pct === null ? "—" : pct(data.pnl_pct * 100)}
            </div>
          </div>
        </div>
        {data.warnings.length ? (
          <div className="warn-bar mt12">
            {data.warnings.map((w) => <div key={w}>· {w}</div>)}
          </div>
        ) : null}
        <div className="note-bar mt12">
          无价标的<b>不会被静默丢弃</b>：它们留在持仓表里标「无价」，但不参与市值与权重 ——
          丢一只会让总市值凭空少一块，用户只会以为平台算错。
          <br />
          这一页只需要「现在持有什么」；想知道已实现盈亏、真实调仓路径与策略实际成绩，
          切到<b>「交易账本」</b>记成交。
        </div>
      </Panel>

      {/* ---------------- 录入 ---------------- */}
      <Panel title="记一笔持仓">
        <div className="add-row" style={{ flexWrap: "wrap" }}>
          <input style={{ flex: "2 1 220px" }} value={code} placeholder="代码：600519 / sh510300 / of000001"
            onChange={(e) => setCode(e.target.value)} />
          <input style={{ flex: "1 1 90px" }} value={shares} placeholder="份额/股数"
            onChange={(e) => setShares(e.target.value)} />
          <input style={{ flex: "1 1 90px" }} value={cost} placeholder="成本价"
            onChange={(e) => setCost(e.target.value)} />
          <button className="btn" onClick={add}
            disabled={busy || !code.trim() || !(Number(shares) > 0) || cost === ""}>
            记录
          </button>
          <button className="btn ghost" onClick={() => void load()}>重算</button>
        </div>
        <div className="muted tiny mt8">
          按 <b>代码 + 市场</b> 覆盖同一条持仓。场外基金必须带 <b>of</b> 前缀
          （000001 是平安银行，of000001 是华夏成长混合），也可以从基金页点「加入组合」直接带入。
        </div>
      </Panel>

      {!hasPositions ? (
        <Empty>
          还没有持仓。三种录入方式：上方手填；基金详情页点「加入组合」；个股详情页点「加入组合」。
        </Empty>
      ) : (
        <>
          {/* ---------------- 持仓明细 ---------------- */}
          <Panel title="持仓明细" dense>
            <table className="tbl">
              <thead>
                <tr>
                  <th>标的</th><th>类型</th><th>份额</th><th>成本价</th><th>现价</th>
                  <th>市值</th><th>权重</th><th>浮动盈亏</th><th>收益率</th><th>行业</th><th></th>
                </tr>
              </thead>
              <tbody>
                {data.positions.map((p) => (
                  <tr key={p.key} className={p.priced ? "clickable" : ""}
                    onClick={() => {
                      if (!p.priced) return;
                      if (p.kind === "fund_otc") onPickFund(p.key); else onPick(p.key);
                    }}>
                    <td>
                      <div className="cell-name">{p.name}</div>
                      <div className="cell-code">{p.key}</div>
                    </td>
                    <td className="muted tiny">{KIND_LABEL[p.kind] ?? p.kind}</td>
                    <td className="num">{fmt(p.shares, 0)}</td>
                    <td className="num">{fmt(p.cost, 3)}</td>
                    <td className="num">{p.priced ? fmt(p.price, p.kind === "fund_otc" ? 4 : 2) : <span className="warn-text">无价</span>}</td>
                    <td className="num">{money(p.market_value)}</td>
                    <td className="num">{p.weight === null ? "—" : pctPlain(p.weight * 100, 1)}</td>
                    <td className={`num ${(p.pnl ?? 0) >= 0 ? "up" : "down"}`}>
                      {p.pnl === null ? "—" : `${p.pnl >= 0 ? "+" : ""}${money(p.pnl)}`}
                    </td>
                    <td><span className={`num ${(p.pnl_pct ?? 0) >= 0 ? "up" : "down"}`}>
                      {p.pnl_pct === null ? "—" : pct(p.pnl_pct * 100)}</span></td>
                    <td className="muted tiny">{p.industry ?? "—"}</td>
                    <td>
                      <button className="link-btn danger"
                        onClick={(e) => { e.stopPropagation(); void del(p.key); }}>删除</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>

          {/* ---------------- 集中度 ---------------- */}
          <Panel title="集中度" className="span-6"
            extra={<Badge tone={concTone(conc.grade)}>{conc.grade ?? "—"}</Badge>}>
            <div className="mini-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
              <Stat label="HHI" value={fmt(conc.hhi, 3)}
                hint="Σw²；满仓=1，均分10只≈0.1" />
              <Stat label="前5大占比" value={conc.top5 === null ? "—" : pctPlain(conc.top5 * 100, 1)} />
              <Stat label="最大单只" value={conc.max_weight === null ? "—" : pctPlain(conc.max_weight * 100, 1)} />
            </div>
            {conc.alerts.length ? (
              <div className="warn-bar mt12">
                {(conc.alerts ?? []).map((a) => <div key={a}>· {a}</div>)}
              </div>
            ) : (
              <div className="muted tiny mt8">未触发集中度告警（单只 ≤30%、前5大 ≤70%）。</div>
            )}
            <div className="honest mt12">
              集中不必然错 —— 真看好就该重仓。平台只负责把「这一只决定你的生死」摆到台面上，
              不替你决定减仓。
            </div>
          </Panel>

          {/* ---------------- 行业暴露 ---------------- */}
          <Panel title="行业 / 类别暴露" className="span-6">
            {data.industry.length ? (
              <div className="sector-list">
                {(data.industry ?? []).map((r) => (
                  <div className="sector-row" key={r.name}>
                    <div className="sector-name" title={r.name}>{r.name}</div>
                    <div className="sector-bar">
                      <div className="sector-fill up-bg"
                        style={{ width: `${Math.min(100, (r.weight ?? 0) * 100)}%` }} />
                    </div>
                    <div className="sector-pct num">{r.weight === null ? "—" : pctPlain(r.weight * 100, 1)}</div>
                    <div className="sector-leader">{money(r.value)}</div>
                  </div>
                ))}
              </div>
            ) : <Empty>没有可分类的持仓</Empty>}
            <div className="muted tiny mt8">
              股票按东财行业分类（ulist 批量补齐，报价端点被拒时仍可取）；
              ETF/场外基金按类别归桶 —— 基金的行业穿透要等季报，不在本层强行拆。
            </div>
          </Panel>

          {/* ---------------- 风险指标 ---------------- */}
          <Panel title="组合风险（按当前权重回溯）" className="span-7"
            extra={<span className="muted tiny">{m.basis ?? ""}</span>}>
            {m.error ? <Empty>{m.error}</Empty> : (
              <>
                <div className="mini-grid">
                  <Stat label="年化收益" value={m.annual_return === null ? "—" : pct(m.annual_return * 100)}
                    tone={(m.annual_return ?? 0) >= 0 ? "up" : "down"} />
                  <Stat label="最大回撤" value={m.max_drawdown === null ? "—" : pct(m.max_drawdown * 100)} tone="down" />
                  <Stat label="年化波动" value={m.volatility === null ? "—" : pct(m.volatility * 100)} />
                  <Stat label="夏普" value={fmt(m.sharpe)} />
                  <Stat label="索提诺" value={fmt(m.sortino)} />
                  <Stat label="卡玛" value={fmt(m.calmar)} />
                  <Stat label="日胜率" value={m.win_rate === null ? "—" : pctPlain(m.win_rate * 100, 1)} />
                  <Stat label="样本" value={`${m.samples} 天`} />
                </div>
                {curve.length > 1 ? (
                  <div className="mt12">
                    <LineChart points={curve} height={190} baseline={1}
                      compare={hasBench ? bench!.curve : null}
                      compareLabel={hasBench ? bench!.name : undefined}
                      fmtY={(v) => v.toFixed(3)} />
                  </div>
                ) : null}
                {/* 有无参照系，是"我的组合好吗"这个问题的全部答案。
                    没有这块时，用户看到年化 12% 只会想"还行吧"，
                    而真相可能是同期沪深300 涨了 25%（跑输 13 个点）。 */}
                {hasBench ? (
                  <div className="mini-grid mt12" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
                    <Stat label="区间收益（组合）"
                      value={bench!.portfolio_return == null ? "—" : pct(bench!.portfolio_return * 100)}
                      tone={(bench!.portfolio_return ?? 0) >= 0 ? "up" : "down"} />
                    <Stat label={bench!.name ?? "基准"}
                      value={bench!.return == null ? "—" : pct(bench!.return * 100)}
                      tone={(bench!.return ?? 0) >= 0 ? "up" : "down"} />
                    <Stat label="超额收益" value={bench!.excess == null ? "—" : pct(bench!.excess * 100)}
                      tone={(bench!.excess ?? 0) >= 0 ? "up" : "down"}
                      hint="组合 − 基准；正=跑赢" />
                    <Stat label="基准最大回撤"
                      value={bench!.max_drawdown == null ? "—" : pct(bench!.max_drawdown * 100)}
                      tone="down" />
                  </div>
                ) : (
                  <div className="note-bar mt12">
                    基准（沪深300）本次取不到：{bench?.error ?? "未返回"}。
                    组合自身指标仍然有效，只是**没有参照系**，请勿据此判断"跑赢/跑输"。
                  </div>
                )}
                {hasBench && bench!.note ? (
                  <div className="muted tiny mt8">{bench!.note}</div>
                ) : null}
                <div className="honest mt12">
                  组合日收益 = Σ(权重 × 标的日收益)，权重用<b>当前权重</b>回溯 ——
                  它回答的是"如果我按现在这套仓位一直持有会怎样"。
                  真实调仓路径（分批建仓、中途加减仓、卖掉的票）在
                  <b>「交易账本」</b>里按每一笔成交逐日盯市算，两者不是同一条线。
                </div>
              </>
            )}
          </Panel>

          {/* ---------------- 归因 ---------------- */}
          <Panel title="收益归因" className="span-5" dense>
            <table className="tbl metric-tbl">
              <thead><tr><th>标的</th><th>权重</th><th>盈亏</th><th>收益率</th></tr></thead>
              <tbody>
                {(data.attribution ?? []).map((a) => (
                  <tr key={a.code}>
                    <td>{a.name}</td>
                    <td className="num muted">{a.weight === null ? "—" : pctPlain(a.weight * 100, 1)}</td>
                    <td className={`num ${(a.pnl ?? 0) >= 0 ? "up" : "down"}`}>
                      {a.pnl === null ? "—" : `${a.pnl >= 0 ? "+" : ""}${money(a.pnl)}`}
                    </td>
                    <td><span className={`num ${(a.pnl_pct ?? 0) >= 0 ? "up" : "down"}`}>
                      {a.pnl_pct === null ? "—" : pct(a.pnl_pct * 100)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>

          {/* ---------------- 相关性 ---------------- */}
          <Panel title="相关性矩阵" className="span-7"
            extra={<span className="muted tiny">&gt;0.8 视为重复下注</span>}>
            {data.correlation.matrix?.length ? (
              <>
                <div className="scroll-y" style={{ maxHeight: 300 }}>
                  <table className="tbl corr-tbl">
                    <thead>
                      <tr>
                        <th style={{ textAlign: "left" }}>标的</th>
                        {(data.correlation?.names ?? []).map((n, i) => (
                          <th key={i} title={n}>{n.length > 6 ? `${n.slice(0, 6)}…` : n}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {(data.correlation?.matrix ?? []).map((row, i) => (
                        <tr key={i}>
                          <td style={{ textAlign: "left" }}>{data.correlation.names[i]}</td>
                          {(row ?? []).map((v, j) => (
                            <td key={j} className={
                              v === null ? "" : i === j ? "muted"
                                : v > 0.8 ? "corr-hot" : v < 0 ? "corr-cold" : ""}>
                              {v === null ? "—" : v.toFixed(2)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {data.correlation.high_pairs.length ? (
                  <div className="warn-bar mt12">
                    <b>你的分散可能是假的：</b>
                    {(data.correlation?.high_pairs ?? []).map((p) => (
                      <div key={`${p.a}-${p.b}`}>· {p.a} 与 {p.b} 相关性 {p.corr.toFixed(2)}
                        —— 看着是两只，实际是同一个赌注下了两次</div>
                    ))}
                  </div>
                ) : (
                  <div className="muted tiny mt8">没有相关性 &gt;0.8 的持仓对。</div>
                )}
              </>
            ) : <Empty>共同交易日不足 30 天，无法计算相关性</Empty>}
          </Panel>

          {/* ---------------- 组合估值 ---------------- */}
          <Panel title="组合整体贵不贵" className="span-6"
            extra={data.valuation?.weighted_percentile !== null && data.valuation?.weighted_percentile !== undefined
              ? <Badge tone="info">{data.valuation.grade}</Badge> : null}>
            {data.valuation?.error ? <ErrorBox error={data.valuation.error} /> : (
              <>
                <div className="mini-grid" style={{ gridTemplateColumns: "repeat(2, 1fr)" }}>
                  <Stat label="加权估值分位"
                    value={data.valuation?.weighted_percentile === null || data.valuation?.weighted_percentile === undefined
                      ? "—" : pctPlain(data.valuation.weighted_percentile * 100, 0)}
                    hint="0%=历史最便宜，100%=最贵" />
                  <Stat label="覆盖仓位"
                    value={data.valuation ? pctPlain(data.valuation.coverage * 100, 0) : "—"}
                    hint="仅股票/指数参与" />
                </div>
                {data.valuation?.rows?.length ? (
                  <table className="tbl metric-tbl mt8">
                    <thead><tr><th>标的</th><th>PE</th><th>分位</th><th>判定</th></tr></thead>
                    <tbody>
                      {(data.valuation?.rows ?? []).map((r) => (
                        <tr key={r.key}>
                          <td>{r.name}</td>
                          <td className="num">{fmt(r.pe)}</td>
                          <td className="num">{r.pe_percentile === null ? "—" : pctPlain(r.pe_percentile * 100, 0)}</td>
                          <td className="muted tiny">{r.error ? "取不到" : r.grade ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : null}
                <div className="muted tiny mt8">{data.valuation?.note ?? ""}</div>
              </>
            )}
          </Panel>
        </>
      )}
    </div>
  );
}
