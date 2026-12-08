import { useCallback, useEffect, useState } from "react";
import {
  api,
  type EtfSentimentCycle,
  type EtfShareFlow,
  type LongTermPercentile,
  type SectorRow,
} from "../api";
import { InteractiveChart } from "../components/InteractiveChart";
import { SubTabBar, type TabDef } from "../components/SubTabBar";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pctPlain } from "../lib/format";
import { FlowView } from "./Flow";
import { OptionsView } from "./Options";
import { OverviewView } from "./Overview";
import {
  CbScreenerPanel,
  EtfQuotePanel,
  HeatmapPanel,
  LofArbitragePanel,
  OtcFundsPanel,
  StocksQuotePanel,
} from "./QuotesV300Panels";
import { RegimeView } from "./Regime";
import { ValuationView } from "./Valuation";

export type MarketTabId =
  | "temperature"
  | "etfs"
  | "stocks"
  | "funds"
  | "heatmap"
  | "lof"
  | "cb"
  | "etf_flow"
  | "sector"
  | "valuation"
  | "golden_pit"
  | "long_term"
  | "options";

const MARKET_TABS: TabDef[] = [
  { id: "temperature", label: "当日温度", hint: "情绪温度 + 贪婪温度 6 分项 + 指数总览" },
  { id: "etfs", label: "ETF行情", hint: "全市场 ETF 一级/二级分类与实时行情" },
  { id: "stocks", label: "股票行情", hint: "A股行业估值聚合 / A股实时 / 港股 / 美股" },
  { id: "funds", label: "场外基金", hint: "全量场外基金 1/3/5 年收益、回撤与夏普排名" },
  { id: "heatmap", label: "行情热力图", hint: "A股 / ETF / 港股 / 美股 矩形树图热力分布" },
  { id: "lof", label: "LOF溢价套利", hint: "LOF 实时折溢价与一键套利筛选（溢价>3%且成交>300万）" },
  { id: "cb", label: "可转债", hint: "可转债双低值、转股价值、溢价率、评分与强赎/下修条款" },
  { id: "etf_flow", label: "ETF与资金面", hint: "北向 / 龙虎榜 / 大宗 / ETF 情绪周期 / 一级份额申赎" },
  { id: "sector", label: "板块资金", hint: "行业/概念资金流 + 板块→ETF 映射" },
  { id: "valuation", label: "指数估值", hint: "63 只指数 PE/PB 分位 + 股债性价比" },
  { id: "golden_pit", label: "黄金坑", hint: "8 盏底部灯 + 三线共振" },
  { id: "long_term", label: "长周期分位", hint: "主要宽基 250 日价格位置分位" },
  { id: "options", label: "ETF期权", hint: "T型报价 / 持仓量 PCR / 最痛点位" },
];

/** 长周期 250 日价格分位（对齐 App 市场 · 长周期分位） */
function LongTermPanel() {
  const [win, setWin] = useState(250);
  const [data, setData] = useState<LongTermPercentile | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (w: number) => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api.longTermPercentile(w));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { void load(win); }, [load, win]);

  if (busy && !data) return <Loading text="正在计算宽基长周期价格分位…" />;
  if (err) return <ErrorBox error={err} onRetry={() => void load(win)} />;
  if (!data) return null;

  return (
    <div className="stack">
      <div className="note-bar">
        {data.note}
        <span style={{ marginLeft: 12, display: "inline-flex", gap: 6 }}>
          {[120, 250, 500].map((w) => (
            <button
              key={w}
              className={`pick-chip${win === w ? " on" : ""}`}
              onClick={() => setWin(w)}
            >
              近 {w} 日
            </button>
          ))}
        </span>
      </div>
      <Panel title={`宽基指数价格位置（近 ${data.window} 个交易日）`}>
        {data.rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>指数</th>
                <th className="num">最新收盘</th>
                <th className="num">区间最低</th>
                <th className="num">区间最高</th>
                <th style={{ width: 200 }}>历史分位位置</th>
                <th className="num">区间涨跌</th>
                <th>档位</th>
                <th className="muted">日期</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.code}>
                  <td><b>{r.name}</b> <span className="muted tiny">{r.code}</span></td>
                  <td className="num">{fmt(r.close, 2)}</td>
                  <td className="num muted">{fmt(r.low, 2)}</td>
                  <td className="num muted">{fmt(r.high, 2)}</td>
                  <td>
                    <div className="row gap8">
                      <div className="pct-bar-track">
                        <div
                          className={`pct-bar-fill ${(r.rank_pct ?? 50) <= 25 ? "low" : (r.rank_pct ?? 50) >= 75 ? "high" : ""}`}
                          style={{ width: `${Math.min(100, r.rank_pct ?? 0)}%` }}
                        />
                      </div>
                      <span className="num" style={{ width: 46, textAlign: "right" }}>
                        {r.rank_pct !== null ? `${r.rank_pct.toFixed(1)}%` : "—"}
                      </span>
                    </div>
                  </td>
                  <td className="num"><Chg value={r.ret_window_pct} /></td>
                  <td>
                    <Badge tone={r.zone === "低位区" ? "down" : r.zone === "高位区" ? "warn" : ""}>
                      {r.zone}
                    </Badge>
                  </td>
                  <td className="muted tiny">{r.as_of}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>暂无指数长周期分位数据</Empty>}
      </Panel>
    </div>
  );
}

/** 板块资金 + 行业↔ETF 映射 */
function SectorCapitalPanel({ onPickFund }: { onPickFund: (key: string) => void }) {
  const [kind, setKind] = useState<"industry" | "concept">("industry");
  const [rows, setRows] = useState<SectorRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      const ov = await api.overview();
      const blk = kind === "industry" ? ov.sectors_industry : ov.sectors_concept;
      setRows(blk?.rows ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [kind]);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      <Panel
        title="板块资金与场内 ETF 映射"
        extra={
          <span className="row gap8">
            <button className={`pick-chip${kind === "industry" ? " on" : ""}`} onClick={() => setKind("industry")}>
              行业板块
            </button>
            <button className={`pick-chip${kind === "concept" ? " on" : ""}`} onClick={() => setKind("concept")}>
              概念板块
            </button>
            <button className="btn ghost sm" onClick={() => void load()} disabled={busy}>
              刷新
            </button>
          </span>
        }
      >
        {err ? <ErrorBox error={err} onRetry={load} /> : null}
        {!rows && busy ? <Loading text="正在加载板块资金…" /> : null}
        {rows && rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>板块</th>
                <th className="num">涨跌幅</th>
                <th className="num">主力净流入</th>
                <th>领涨股</th>
                <th>关联场内 ETF（一键直达）</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.code}>
                  <td><b>{r.name}</b></td>
                  <td className="num"><Chg value={r.change_pct} /></td>
                  <td className={`num ${(r.main_inflow ?? 0) >= 0 ? "up" : "down"}`}>
                    {r.main_inflow != null ? money(r.main_inflow) : "—"}
                  </td>
                  <td>
                    {r.leader ?? "—"} <Chg value={r.leader_pct} />
                  </td>
                  <td>
                    {r.etfs && r.etfs.length ? (
                      <span className="row gap8" style={{ flexWrap: "wrap" }}>
                        {r.etfs.map((e) => (
                          <button
                            key={e.code}
                            className="pick-chip"
                            onClick={() => onPickFund(`${e.code.startsWith("5") ? "sh" : "sz"}${e.code}`)}
                          >
                            {e.name} ({e.code})
                          </button>
                        ))}
                      </span>
                    ) : <span className="muted tiny">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </Panel>
    </div>
  );
}

/** ETF 资金：ETF 情绪周期 + ETF 一级申赎 + 原资金面全景 */
function EtfCapitalPanel({ onPick, onPickFund }: { onPick: (code: string) => void; onPickFund: (key: string) => void }) {
  const [sub, setSub] = useState<"cycle" | "share" | "flow">("flow");
  const [etfCode, setEtfCode] = useState("510300");
  const [days, setDays] = useState(120);
  const [cycle, setCycle] = useState<EtfSentimentCycle | null>(null);
  const [cycleErr, setCycleErr] = useState<string | null>(null);
  const [bucket, setBucket] = useState<"broad" | "huijin_watch">("broad");
  const [share, setShare] = useState<EtfShareFlow | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (sub !== "cycle") return;
    let alive = true;
    setBusy(true);
    setCycleErr(null);
    api.etfSentimentCycle(etfCode, days)
      .then((d) => { if (alive) setCycle(d); })
      .catch((e) => { if (alive) setCycleErr(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (alive) setBusy(false); });
    return () => { alive = false; };
  }, [sub, etfCode, days]);

  useEffect(() => {
    if (sub !== "share") return;
    let alive = true;
    setBusy(true);
    api.etfShareFlow(bucket)
      .then((d) => { if (alive) setShare(d); })
      .catch(() => {})
      .finally(() => { if (alive) setBusy(false); });
    return () => { alive = false; };
  }, [sub, bucket]);

  return (
    <div className="stack">
      <div className="row gap8">
        <button className={`pick-chip${sub === "flow" ? " on" : ""}`} onClick={() => setSub("flow")}>
          资金面全景（北向 / 龙虎榜 / 大宗 / 调研 / 国家队）
        </button>
        <button className={`pick-chip${sub === "cycle" ? " on" : ""}`} onClick={() => setSub("cycle")}>
          ETF 情绪周期（二级价格 + 主力资金）
        </button>
        <button className={`pick-chip${sub === "share" ? " on" : ""}`} onClick={() => setSub("share")}>
          ETF 一级申赎（宽基 / 汇金观察篮子）
        </button>
      </div>

      {sub === "flow" ? <FlowView onPick={onPick} /> : null}

      {sub === "cycle" ? (
        <Panel
          title="ETF 情绪周期"
          extra={
            <span className="row gap8">
              {[60, 120, 240].map((d) => (
                <button key={d} className={`pick-chip${days === d ? " on" : ""}`} onClick={() => setDays(d)}>
                  近{d}日
                </button>
              ))}
            </span>
          }
        >
          <div className="pick-list mb8">
            {(cycle?.presets ?? [
              { code: "510300", name: "沪深300ETF" },
              { code: "588000", name: "科创50ETF" },
              { code: "159941", name: "纳指ETF" },
              { code: "518880", name: "黄金ETF" },
              { code: "510050", name: "上证50ETF" },
              { code: "510500", name: "中证500ETF" },
            ]).map((p) => (
              <button
                key={p.code}
                className={`pick-chip${etfCode === p.code ? " on" : ""}`}
                onClick={() => setEtfCode(p.code)}
              >
                {p.name}
              </button>
            ))}
          </div>
          {cycleErr ? <ErrorBox error={cycleErr} /> : null}
          {busy && !cycle ? <Loading text="正在加载 ETF 情绪周期…" /> : null}
          {cycle ? (
            <>
              <div className="kpi-row mb8">
                <Stat label="标的" value={`${cycle.name} (${cycle.code})`} />
                <Stat label="近 5 日主力净流" value={cycle.sum_5d_yi != null ? `${cycle.sum_5d_yi >= 0 ? "+" : ""}${cycle.sum_5d_yi.toFixed(2)} 亿` : "—"}
                  tone={(cycle.sum_5d_yi ?? 0) >= 0 ? "up" : "down"} />
                <Stat label="近 20 日主力净流" value={cycle.sum_20d_yi != null ? `${cycle.sum_20d_yi >= 0 ? "+" : ""}${cycle.sum_20d_yi.toFixed(2)} 亿` : "—"}
                  tone={(cycle.sum_20d_yi ?? 0) >= 0 ? "up" : "down"} />
                <Stat label="详情入口" value={
                  <button className="btn ghost sm" onClick={() => onPickFund(`${cycle.market}${cycle.code}`)}>
                    打开基金详情 →
                  </button>
                } />
              </div>
              {cycle.flow_error ? <div className="warn-bar mb8">{cycle.flow_error}</div> : null}
              <div className="mb8">
                <InteractiveChart
                  title={`${cycle.name} 价格与二级主力资金联动图`}
                  points={cycle.series.map((r) => ({
                    date: r.date,
                    close: r.close,
                    ma5: r.ma5,
                    ma20: r.ma20,
                    ma60: r.ma60,
                    flow: r.main_net_yi,
                  }))}
                />
              </div>
              <table className="tbl compact">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th className="num">收盘</th>
                    <th className="num">MA5</th>
                    <th className="num">MA20</th>
                    <th className="num">MA60</th>
                    <th className="num">二级主力净流（亿）</th>
                  </tr>
                </thead>
                <tbody>
                  {cycle.series.slice(-20).reverse().map((r) => (
                    <tr key={r.date}>
                      <td className="muted">{r.date}</td>
                      <td className="num">{fmt(r.close, 4)}</td>
                      <td className="num muted">{fmt(r.ma5, 4)}</td>
                      <td className="num muted">{fmt(r.ma20, 4)}</td>
                      <td className="num muted">{fmt(r.ma60, 4)}</td>
                      <td className={`num ${(r.main_net_yi ?? 0) >= 0 ? "up" : "down"}`}>
                        {r.main_net_yi != null ? `${r.main_net_yi >= 0 ? "+" : ""}${r.main_net_yi.toFixed(3)}` : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="muted tiny mt8">{cycle.note}</div>
            </>
          ) : null}
        </Panel>
      ) : null}

      {sub === "share" ? (
        <Panel
          title="ETF 一级市场规模与份额概览"
          extra={
            <span className="row gap8">
              <button className={`pick-chip${bucket === "broad" ? " on" : ""}`} onClick={() => setBucket("broad")}>
                核心宽基篮子
              </button>
              <button className={`pick-chip${bucket === "huijin_watch" ? " on" : ""}`} onClick={() => setBucket("huijin_watch")}>
                汇金重点观察（4只300ETF）
              </button>
            </span>
          }
        >
          {busy && !share ? <Loading text="正在拉取 ETF 份额与规模…" /> : null}
          {share ? (
            <>
              <div className="note-bar mb8">{share.note}</div>
              <div className="kpi-row mb8">
                <Stat label="篮子合计规模" value={share.total_scale_yi != null ? `${share.total_scale_yi.toFixed(1)} 亿` : "—"} />
                <Stat label="当日二级主力净流" value={share.total_main_net_yi != null ? `${share.total_main_net_yi >= 0 ? "+" : ""}${share.total_main_net_yi.toFixed(2)} 亿` : "—"}
                  tone={(share.total_main_net_yi ?? 0) >= 0 ? "up" : "down"} />
                <Stat label="篮子标的数" value={share.rows.length} />
                <Stat label="口径" value="交易所 T+1 份额" />
              </div>
              {share.error ? <div className="warn-bar mb8">{share.error}</div> : null}
              <table className="tbl">
                <thead>
                  <tr>
                    <th>ETF</th>
                    <th className="num">现价</th>
                    <th className="num">涨跌</th>
                    <th className="num">总份额（亿份）</th>
                    <th className="num">总规模（亿）</th>
                    <th className="num">成交额（亿）</th>
                    <th className="num">二级主力净流（亿）</th>
                  </tr>
                </thead>
                <tbody>
                  {share.rows.map((r) => (
                    <tr key={r.code} className="clickable"
                      onClick={() => onPickFund(`${r.code.startsWith("5") ? "sh" : "sz"}${r.code}`)}>
                      <td><b>{r.name}</b> <span className="muted tiny">{r.code}</span></td>
                      <td className="num">{fmt(r.price, 3)}</td>
                      <td className="num"><Chg value={r.change_pct} /></td>
                      <td className="num">{fmt(r.shares_yi, 2)}</td>
                      <td className="num">{fmt(r.scale_yi, 1)}</td>
                      <td className="num">{fmt(r.amount_yi, 2)}</td>
                      <td className={`num ${(r.main_net_yi ?? 0) >= 0 ? "up" : "down"}`}>
                        {r.main_net_yi != null ? `${r.main_net_yi >= 0 ? "+" : ""}${r.main_net_yi.toFixed(3)}` : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
        </Panel>
      ) : null}
    </div>
  );
}

export function MarketHub({
  activeTab,
  onSelectTab,
  onPick,
  onPickFund,
  onBacktest,
  notify,
  onGotoLegacy,
  legacyRegimeAll,
}: {
  activeTab: MarketTabId;
  onSelectTab: (tab: MarketTabId) => void;
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
  onGotoLegacy: (v: "valuation" | "flow" | "portfolio" | "fund") => void;
  legacyRegimeAll?: boolean;
}) {
  return (
    <div>
      <SubTabBar
        tabs={MARKET_TABS}
        activeId={activeTab}
        onSelect={(id) => onSelectTab(id as MarketTabId)}
        storageKey="insight.tabOrder.market.v3"
      />
      {activeTab === "temperature" ? (
        <OverviewView onPick={onPick} onPickFund={onPickFund} onGoto={onGotoLegacy} />
      ) : null}
      {activeTab === "etfs" ? (
        <EtfQuotePanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "stocks" ? (
        <StocksQuotePanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "funds" ? (
        <OtcFundsPanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "heatmap" ? (
        <HeatmapPanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "lof" ? (
        <LofArbitragePanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "cb" ? (
        <CbScreenerPanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "long_term" ? <LongTermPanel /> : null}
      {activeTab === "sector" ? <SectorCapitalPanel onPickFund={onPickFund} /> : null}
      {activeTab === "etf_flow" ? <EtfCapitalPanel onPick={onPick} onPickFund={onPickFund} /> : null}
      {activeTab === "valuation" ? <ValuationView /> : null}
      {activeTab === "golden_pit" ? <RegimeView section={legacyRegimeAll ? "all" : "golden_pit"} /> : null}
      {activeTab === "options" ? <OptionsView onPick={onPick} /> : null}
    </div>
  );
}
