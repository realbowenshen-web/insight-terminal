import { useCallback, useEffect, useState } from "react";
import {
  api,
  type ActiveFundRow,
  type FundScanResult,
  type PremiumFundRow,
  type QuotaBaoResult,
} from "../api";
import { ContextMenu, type ContextMenuState } from "../components/ContextMenu";
import { SubTabBar, type TabDef } from "../components/SubTabBar";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money } from "../lib/format";
import { ScannerView } from "./Scanner";
import { CbScreenerPanel, LofArbitragePanel } from "./QuotesV300Panels";
import { WatchlistView } from "./Watchlist";

export type WatchlistTabId =
  | "pool"
  | "inflection"
  | "trend"
  | "volume"
  | "macd"
  | "scanner"
  | "active"
  | "premium"
  | "lof_arb"
  | "cb_radar"
  | "quota";

const WATCHLIST_TABS: TabDef[] = [
  { id: "pool", label: "我的池", hint: "股票 + 场内/场外基金同池盯盘与四笔钱分组" },
  { id: "inflection", label: "拐点扫描", hint: "动能超跌企稳 / KD 低位金叉扫描" },
  { id: "trend", label: "趋势扫描", hint: "连续 R 根站上 MA20 多头趋势扫描" },
  { id: "volume", label: "量势扫描", hint: "连续 P 根放量紫柱扫描" },
  { id: "macd", label: "背离扫描", hint: "MACD 底背离 / 零轴金叉 / 绿柱翻红扫描" },
  { id: "scanner", label: "选股器", hint: "全市场基本面 + 形态三段式选股" },
  { id: "active", label: "活跃榜", hint: "场内基金成交额 / 换手 / 主力净流入排行" },
  { id: "premium", label: "溢价机会", hint: "场内 ETF/LOF/QDII 实时 IOPV 折溢价雷达" },
  { id: "lof_arb", label: "LOF溢价套利", hint: "LOF 实时折溢价套利与限购状态" },
  { id: "cb_radar", label: "可转债", hint: "可转债实时行情与备灾雷达" },
  { id: "quota", label: "额度宝", hint: "全量 QDII 单日申购限额监控与放开提醒" },
];

const SCAN_META: Record<"inflection" | "trend" | "volume" | "macd", { title: string; desc: string; defaultRun?: number; runLabel?: string }> = {
  inflection: { title: "拐点扫描（动能企稳 / KD 低位金叉）", desc: "扫描处于中低位且出现 KD 低位金叉或 RSI 动能拐头向上的基金标的。" },
  trend: { title: "趋势扫描（连续多头推进）", desc: "扫描连续 R 个交易日收盘站上 MA20 且 MA5 > MA20 推升的强势基金。", defaultRun: 2, runLabel: "连续天数 R" },
  volume: { title: "量势扫描（连续放量紫柱）", desc: "扫描连续 P 个交易日放量（≥20日均量×1.25）且收阳的资金介入标的。", defaultRun: 3, runLabel: "连续紫柱 P" },
  macd: { title: "背离扫描（通达信经典 MACD）", desc: "扫描价格新低但绿柱缩短的底背离、零轴上金叉及绿柱翻红标的。" },
};

function FundRadarScanPanel({
  mode,
  onPickFund,
  onBacktest,
  notify,
}: {
  mode: "inflection" | "trend" | "volume" | "macd";
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const meta = SCAN_META[mode];
  const [scope, setScope] = useState<"etf_active" | "etf_all" | "watchlist">("etf_active");
  const [minRun, setMinRun] = useState<number>(meta.defaultRun ?? 2);
  const [data, setData] = useState<FundScanResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    setMinRun(meta.defaultRun ?? 2);
    setData(null);
    setErr(null);
  }, [mode, meta.defaultRun]);

  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await api.fundRadarScan({
        mode,
        scope,
        min_run: meta.defaultRun ? minRun : undefined,
        limit: 50,
      });
      setData(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const addWatch = async (key: string, name: string) => {
    try {
      const r = await api.watchAdd(key);
      notify(r.already ? `${name} 已在自选池` : `已将 ${name} 加入自选池`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  return (
    <div className="stack">
      <Panel
        title={meta.title}
        extra={<span className="muted tiny">桌面并发批扫 + 一键送入 A 股约束回测</span>}
      >
        <div className="muted tiny mb8">{meta.desc}</div>
        <div className="form-row mb8">
          <div className="form-field">
            <label>扫描范围（显式选择）</label>
            <div className="pick-list">
              <button className={`pick-chip${scope === "etf_active" ? " on" : ""}`} onClick={() => setScope("etf_active")}>
                场内活跃 Top 80
              </button>
              <button className={`pick-chip${scope === "etf_all" ? " on" : ""}`} onClick={() => setScope("etf_all")}>
                场内扩展 Top 160
              </button>
              <button className={`pick-chip${scope === "watchlist" ? " on" : ""}`} onClick={() => setScope("watchlist")}>
                仅扫我的自选池
              </button>
            </div>
          </div>

          {meta.defaultRun ? (
            <div className="form-field">
              <label>{meta.runLabel}</label>
              <div className="pick-list">
                {[meta.defaultRun, meta.defaultRun + 1, meta.defaultRun + 2].map((n) => (
                  <button key={n} className={`pick-chip${minRun === n ? " on" : ""}`} onClick={() => setMinRun(n)}>
                    ≥ {n} 根
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          <button className="btn" onClick={() => void run()} disabled={busy}>
            {busy ? "并发扫描中…" : "开始扫描"}
          </button>
        </div>

        {err ? <ErrorBox error={err} onRetry={run} /> : null}
        {busy ? <Loading text="正在并发拉取日K并计算信号…" /> : null}

        {data && !busy ? (
          <>
            <div className="group-summary-bar mb8">
              <span>已扫描 <b className="num">{data.scanned}</b> 只</span>
              <span>命中 <b className="num up">{data.matched}</b> 只</span>
              {data.failed > 0 ? <span className="muted">跳过异常 {data.failed} 只</span> : null}
              {data.truncated ? <span className="warn">展示前 {data.returned} 条</span> : null}
            </div>
            {data.rows.length ? (
              <table className="tbl">
                <thead>
                  <tr>
                    <th>基金</th>
                    <th className="num">现价</th>
                    <th className="num">当日涨跌</th>
                    <th className="num">近20日</th>
                    <th>命中信号</th>
                    <th>指标依据</th>
                    <th>操作（闭环验真）</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r) => (
                    <tr key={r.key}>
                      <td>
                        <b>{r.name}</b> <span className="muted tiny mono">{r.code}</span>
                      </td>
                      <td className="num">{fmt(r.price, 4)}</td>
                      <td className="num"><Chg value={r.change_pct} /></td>
                      <td className="num"><Chg value={r.ret20_pct} /></td>
                      <td><Badge tone="warn">{r.signal}</Badge></td>
                      <td className="tiny muted" title={r.reason}>{r.metric} · {r.reason}</td>
                      <td>
                        <span className="row gap8">
                          <button className="linkbtn" onClick={() => onPickFund(r.key)}>详情</button>
                          <button className="linkbtn" onClick={() => onBacktest(r.code)}>一键回测</button>
                          <button className="linkbtn" onClick={() => void addWatch(r.key, r.name)}>+自选</button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Empty>本次扫描未发现符合条件的标的，可尝试扩大范围或调低门槛。</Empty>}
          </>
        ) : !busy ? (
          <Empty>选好范围与参数后，点击「开始扫描」即可秒级筛选。</Empty>
        ) : null}
      </Panel>
    </div>
  );
}

function ActiveFundsPanel({
  onPickFund,
  notify,
}: {
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [sortBy, setSortBy] = useState<"amount" | "turnover" | "change_pct" | "main_net">("amount");
  const [rows, setRows] = useState<ActiveFundRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      const d = await api.fundRadarActive(sortBy, 80);
      setRows(d.rows);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [sortBy]);

  useEffect(() => { void load(); }, [load]);

  return (
    <Panel
      title="场内基金活跃榜"
      extra={
        <span className="row gap8">
          {([
            ["amount", "成交额"],
            ["turnover", "换手率"],
            ["change_pct", "涨跌幅"],
            ["main_net", "主力净流入"],
          ] as const).map(([k, lbl]) => (
            <button key={k} className={`pick-chip${sortBy === k ? " on" : ""}`} onClick={() => setSortBy(k)}>
              {lbl}
            </button>
          ))}
          <button className="btn ghost sm" onClick={() => void load()} disabled={busy}>刷新</button>
        </span>
      }
    >
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {busy && !rows ? <Loading text="正在加载活跃榜…" /> : null}
      {rows ? (
        <table className="tbl">
          <thead>
            <tr>
              <th>基金</th>
              <th className="num">现价</th>
              <th className="num">涨跌幅</th>
              <th className="num">成交额</th>
              <th className="num">换手率</th>
              <th className="num">主力净流入</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key} className="clickable" onClick={() => onPickFund(r.key)}>
                <td><b>{r.name}</b> <span className="muted tiny mono">{r.code}</span></td>
                <td className="num">{fmt(r.price, 3)}</td>
                <td className="num"><Chg value={r.change_pct} /></td>
                <td className="num">{money(r.amount)}</td>
                <td className="num muted">{r.turnover_rate != null ? `${r.turnover_rate.toFixed(2)}%` : "—"}</td>
                <td className={`num ${(r.main_net ?? 0) >= 0 ? "up" : "down"}`}>
                  {r.main_net != null ? money(r.main_net) : "—"}
                </td>
                <td>
                  <button
                    className="linkbtn"
                    onClick={async (e) => {
                      e.stopPropagation();
                      try {
                        const res = await api.watchAdd(r.key);
                        notify(res.already ? "已在自选池" : `已加入 ${r.name}`, "ok");
                      } catch (ex) {
                        notify(ex instanceof Error ? ex.message : String(ex), "warn");
                      }
                    }}
                  >
                    +自选
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </Panel>
  );
}

function PremiumRadarPanel({ onPickFund }: { onPickFund: (key: string) => void }) {
  const [rows, setRows] = useState<PremiumFundRow[] | null>(null);
  const [note, setNote] = useState<string>("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      const d = await api.fundRadarPremium(60);
      setRows(d.rows);
      setNote(d.note);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="stack">
      <Panel
        title="溢价机会 · 场内折溢价套利雷达"
        extra={<button className="btn ghost sm" onClick={() => void load()} disabled={busy}>刷新</button>}
      >
        {note ? <div className="note-bar mb8">{note}</div> : null}
        {err ? <ErrorBox error={err} onRetry={load} /> : null}
        {busy && !rows ? <Loading text="正在计算场内基金折溢价…" /> : null}
        {rows && rows.length ? (
          <table className="tbl">
            <thead>
              <tr>
                <th>基金</th>
                <th className="num">场内现价</th>
                <th className="num">参考净值 IOPV</th>
                <th className="num">溢价率</th>
                <th className="num">当日涨跌</th>
                <th className="num">成交额</th>
                <th className="muted">口径</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className="clickable" onClick={() => onPickFund(r.key)}>
                  <td><b>{r.name}</b> <span className="muted tiny mono">{r.code}</span></td>
                  <td className="num">{fmt(r.price, 4)}</td>
                  <td className="num muted">{fmt(r.iopv, 4)}</td>
                  <td className={`num ${(r.premium_pct ?? 0) >= 1 ? "warn" : (r.premium_pct ?? 0) >= 0 ? "up" : "down"}`} style={{ fontWeight: 600 }}>
                    {r.premium_pct != null ? `${r.premium_pct >= 0 ? "+" : ""}${r.premium_pct.toFixed(2)}%` : "—"}
                  </td>
                  <td className="num"><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="muted tiny">{r.basis}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : rows ? <Empty>暂无满足流动性门槛的折溢价数据（非交易时段 IOPV 可能未更新）</Empty> : null}
      </Panel>
    </div>
  );
}

function QuotaBaoPanel({
  onPickFund,
  notify,
}: {
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [region, setRegion] = useState("全部");
  const [status, setStatus] = useState("all");
  const [sortBy, setSortBy] = useState<"quota_asc" | "quota_desc" | "return_desc">("quota_asc");
  const [data, setData] = useState<QuotaBaoResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (force = false) => {
    setBusy(true);
    setErr(null);
    try {
      const d = await api.fundRadarQuota({
        region: region === "全部" ? undefined : region,
        status: status === "all" ? undefined : status,
        sort_by: sortBy,
        refresh: force,
      });
      setData(d);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [region, status, sortBy]);

  useEffect(() => { void load(false); }, [load]);

  const fmtQuota = (r: QuotaBaoResult["rows"][number]) => {
    if (r.status === "suspended") return <span className="quota-badge paused">{r.status_text || "暂停申购"}</span>;
    if (r.status === "open") return <span className="quota-badge open">不限额</span>;
    if (r.status === "limited") {
      const amt = r.max_amount;
      const txt = amt == null ? "限大额" : amt >= 10000 ? `限 ${(amt / 10000).toFixed(amt % 10000 === 0 ? 0 : 1)} 万` : `限 ${amt.toFixed(0)} 元`;
      return <span className="quota-badge limited">{txt}</span>;
    }
    return <span className="muted tiny">{r.status_text || "未知"}</span>;
  };

  return (
    <div className="stack">
      <Panel
        title="额度宝 · 全量 QDII 单日申购额度监控"
        extra={
          <button className="btn ghost sm" onClick={() => void load(true)} disabled={busy}>
            {busy ? "拉取中…" : "强制重新抓取"}
          </button>
        }
      >
        {data ? (
          <>
            <div className="kpi-row mb8">
              <Stat label="监控 QDII 总数" value={data.counts.total} hint={`快照 ${data.snap_date}`} />
              <Stat label="限大额（紧缺）" value={data.counts.limited} tone="up" />
              <Stat label="暂停申购" value={data.counts.suspended} tone="up" />
              <Stat label="开放不限额" value={data.counts.open} tone="down" />
            </div>

            {data.changes.length > 0 ? (
              <div className="warn-bar mb8">
                <b>额度异动提醒（较 {data.prev_date}）：</b>
                {data.changes.slice(0, 6).map((c) => `${c.name}(${c.code}) ${c.detail}`).join(" ｜ ")}
              </div>
            ) : null}
          </>
        ) : null}

        <div className="row between gap8 mb8" style={{ flexWrap: "wrap" }}>
          <div className="pick-list">
            {["全部", "美国", "亚太", "欧洲", "商品", "其他"].map((r) => (
              <button key={r} className={`pick-chip${region === r ? " on" : ""}`} onClick={() => setRegion(r)}>
                {r}
              </button>
            ))}
          </div>
          <div className="pick-list">
            {([
              ["all", "全部状态"],
              ["limited", "仅看限额"],
              ["open", "不限额"],
              ["suspended", "暂停"],
            ] as const).map(([k, lbl]) => (
              <button key={k} className={`pick-chip${status === k ? " on" : ""}`} onClick={() => setStatus(k)}>
                {lbl}
              </button>
            ))}
          </div>
          <div className="pick-list">
            {([
              ["quota_asc", "额度↑(紧缺优先)"],
              ["return_desc", "近1年收益↓"],
              ["quota_desc", "额度↓"],
            ] as const).map(([k, lbl]) => (
              <button key={k} className={`pick-chip${sortBy === k ? " on" : ""}`} onClick={() => setSortBy(k)}>
                {lbl}
              </button>
            ))}
          </div>
        </div>

        {err ? <ErrorBox error={err} onRetry={() => void load(false)} /> : null}
        {busy && !data ? <Loading text="正在逐只查询 QDII 单日申购限额（按日缓存，首次约 5~10 秒）…" /> : null}

        {data ? (
          <>
            <table className="tbl">
              <thead>
                <tr>
                  <th>QDII 基金</th>
                  <th>区域</th>
                  <th>单日限额</th>
                  <th className="num">近 1 年收益</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.code}>
                    <td>
                      <b>{r.name}</b> <span className="muted tiny mono">{r.code}</span>
                    </td>
                    <td><Badge>{r.region}</Badge></td>
                    <td>{fmtQuota(r)}</td>
                    <td className="num"><Chg value={r.return_1y} /></td>
                    <td>
                      <span className="row gap8">
                        <button className="linkbtn" onClick={() => onPickFund(`of${r.code}`)}>详情/费率</button>
                        <button
                          className="linkbtn"
                          onClick={async () => {
                            try {
                              const res = await api.watchAdd(`of${r.code}`);
                              notify(res.already ? "已在自选池" : `已加入 ${r.name}`, "ok");
                            } catch (ex) {
                              notify(ex instanceof Error ? ex.message : String(ex), "warn");
                            }
                          }}
                        >
                          +自选
                        </button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="muted tiny mt8">{data.note}</div>
          </>
        ) : null}
      </Panel>
    </div>
  );
}

export function WatchlistHub({
  activeTab,
  onSelectTab,
  onPick,
  onPickFund,
  onBacktest,
  notify,
}: {
  activeTab: WatchlistTabId;
  onSelectTab: (tab: WatchlistTabId) => void;
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [menu, setMenu] = useState<ContextMenuState | null>(null);

  return (
    <div>
      <SubTabBar
        tabs={WATCHLIST_TABS}
        activeId={activeTab}
        onSelect={(id) => onSelectTab(id as WatchlistTabId)}
        storageKey="insight.tabOrder.watchlist.v1"
      />
      {activeTab === "pool" ? (
        <WatchlistView onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "inflection" || activeTab === "trend" || activeTab === "volume" || activeTab === "macd" ? (
        <FundRadarScanPanel mode={activeTab} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} />
      ) : null}
      {activeTab === "scanner" ? <ScannerView onPick={onPick} /> : null}
      {activeTab === "active" ? <ActiveFundsPanel onPickFund={onPickFund} notify={notify} /> : null}
      {activeTab === "premium" ? <PremiumRadarPanel onPickFund={onPickFund} /> : null}
      {activeTab === "lof_arb" ? <LofArbitragePanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} /> : null}
      {activeTab === "cb_radar" ? <CbScreenerPanel onPick={onPick} onPickFund={onPickFund} onBacktest={onBacktest} notify={notify} /> : null}
      {activeTab === "quota" ? <QuotaBaoPanel onPickFund={onPickFund} notify={notify} /> : null}
      <ContextMenu
        menu={menu}
        onClose={() => setMenu(null)}
        onAddWatch={async (k, nm) => {
          try {
            const r = await api.watchAdd(k);
            notify(r.already ? `${nm} 已在自选池` : `已将 ${nm} 加入自选池`, "ok");
          } catch (ex) {
            notify(ex instanceof Error ? ex.message : String(ex), "warn");
          }
        }}
        onOpenDetail={(m) => { if (m.kind === "fund") onPickFund(m.key); else onPick(m.key); }}
        onBacktest={onBacktest}
        onCopy={(c) => { void navigator.clipboard?.writeText(c); notify(`已复制代码 ${c}`, "ok"); }}
      />
    </div>
  );
}
