import { useCallback, useEffect, useState } from "react";
import { api, type SignalLogRow, type WorkbenchSummary } from "../api";
import { SubTabBar, type TabDef } from "../components/SubTabBar";
import { Badge, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt } from "../lib/format";

export type WorkbenchTabId = "monitor" | "signals" | "radar" | "recap";

export function WorkbenchHub({
  activeTab,
  onSelectTab,
  onNavigate,
  onPick,
  onPickFund,
  notify,
}: {
  activeTab: WorkbenchTabId;
  onSelectTab: (tab: WorkbenchTabId) => void;
  onNavigate: (domain: string, subTab?: string) => void;
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [summary, setSummary] = useState<WorkbenchSummary | null>(null);
  const [signals, setSignals] = useState<SignalLogRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);

  const loadSummary = useCallback(async () => {
    try {
      const s = await api.workbenchSummary();
      setSummary(s);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const loadSignals = useCallback(async () => {
    try {
      const r = await api.workbenchSignals(60);
      setSignals(r.rows);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void loadSummary();
    void loadSignals();
  }, [loadSummary, loadSignals]);

  const runWatchScan = async () => {
    setScanning(true);
    try {
      const r = await api.workbenchScanSignals();
      notify(`自选扫描完成：扫描 ${r.scanned} 只，生成 ${r.generated} 条信号`, "ok");
      await loadSummary();
      await loadSignals();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    } finally {
      setScanning(false);
    }
  };

  const markRead = async () => {
    try {
      await api.workbenchReadSignals();
      await loadSummary();
      await loadSignals();
      notify("已全部标记为已读", "ok");
    } catch {
      // ignore
    }
  };

  const tabs: TabDef[] = [
    { id: "monitor", label: "监控", hint: "全局驾驶舱：双温度 / KPI / 快捷行动入口" },
    {
      id: "signals",
      label: "信号",
      badge: summary && summary.kpi.unread_signals > 0 ? summary.kpi.unread_signals : null,
      hint: "自选池策略触发历史流",
    },
    { id: "radar", label: "异动", hint: "盘中机会与雷达聚合入口" },
    { id: "recap", label: "复盘", hint: "盘后复盘清单与交易账本联动" },
  ];

  const openSignalRow = (r: SignalLogRow) => {
    if (r.kind === "etf" || r.kind === "lof" || r.kind === "fund_otc" || r.market === "of") {
      onPickFund(r.key);
    } else {
      onPick(r.key);
    }
  };

  return (
    <div>
      <SubTabBar
        tabs={tabs}
        activeId={activeTab}
        onSelect={(id) => onSelectTab(id as WorkbenchTabId)}
        rightSlot={
          <button className="btn sm" onClick={() => void runWatchScan()} disabled={scanning}>
            {scanning ? "扫描自选池…" : "立即扫描自选信号"}
          </button>
        }
      />

      {err ? <ErrorBox error={err} onRetry={loadSummary} /> : null}
      {!summary && !err ? <Loading text="正在装配工作台驾驶舱…" /> : null}

      {summary && activeTab === "monitor" ? (
        <div className="stack">
          <div className="note-bar">
            <b>{summary.calendar.date} {summary.calendar.weekday}</b> ·
            <Badge tone={summary.calendar.is_trading_day ? "info" : ""}>{summary.calendar.session}</Badge>
            <span className="muted" style={{ marginLeft: 8 }}>{summary.calendar.detail}</span>
          </div>

          {/* KPI 四格（对齐 App 工作台可点 KPI 带） */}
          <div className="kpi-row">
            <div className="clickable" onClick={() => onNavigate("watchlist", "pool")}>
              <Panel title="在监控自选">
                <Stat label="点击进入我的池" value={summary.kpi.watchlist_count} />
              </Panel>
            </div>
            <div className="clickable" onClick={() => onNavigate("strategy", "pool")}>
              <Panel title="内置策略引擎">
                <Stat label="A股约束 + App判据" value={summary.kpi.strategy_count} />
              </Panel>
            </div>
            <div className="clickable" onClick={() => onNavigate("holdings")}>
              <Panel title="组合持仓">
                <Stat label="持仓评估 + 交易账本" value={summary.kpi.portfolio_count} />
              </Panel>
            </div>
            <div className="clickable" onClick={() => onSelectTab("signals")}>
              <Panel title="未读信号">
                <Stat
                  label="点击查看信号流"
                  value={summary.kpi.unread_signals}
                  tone={summary.kpi.unread_signals > 0 ? "up" : undefined}
                />
              </Panel>
            </div>
          </div>

          {/* 双温度快报 */}
          <Panel
            title="今日市场双温度"
            className="span-6"
            extra={
              <button className="linkbtn" onClick={() => onNavigate("market", "temperature")}>
                展开市场总览 →
              </button>
            }
          >
            {summary.breadth ? (
              <div className="mini-grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
                <Stat
                  label="情绪温度（全市场快照）"
                  value={`${summary.breadth.temperature.toFixed(1)} · ${summary.breadth.state}`}
                  hint={`涨 ${summary.breadth.breadth.up} / 跌 ${summary.breadth.breadth.down} · 成交 ${summary.breadth.amount_in_yi.toFixed(0)} 亿`}
                />
                <Stat
                  label={summary.greed?.title ?? "贪婪温度"}
                  value={summary.greed?.score != null ? `${summary.greed.score.toFixed(1)} · ${summary.greed.state}` : "—"}
                  hint={`在场分项 ${summary.greed?.counted_parts ?? 0}/${summary.greed?.total_parts ?? 6}`}
                />
              </div>
            ) : <Empty>暂未获取到全市场快照</Empty>}
          </Panel>

          {/* 核心决策动线（对齐 App「今天做什么」+「一键选基」） */}
          <Panel title="核心决策动线（择时 → 选基选股 → 验真 → 落地）" className="span-6">
            <div className="pick-list" style={{ gap: 8 }}>
              <button className="btn ghost sm" onClick={() => onNavigate("market", "golden_pit")}>
                ① 看黄金坑 8 盏灯（定仓位）
              </button>
              <button className="btn ghost sm" onClick={() => onNavigate("market", "etf_flow")}>
                ② 看 ETF 资金与申赎（找方向）
              </button>
              <button className="btn ghost sm" onClick={() => onNavigate("watchlist", "inflection")}>
                ③ 基金四大扫描（拐点/趋势/量势/背离）
              </button>
              <button className="btn ghost sm" onClick={() => onNavigate("watchlist", "quota")}>
                ④ QDII 额度宝（抓放开额度）
              </button>
              <button className="btn ghost sm" onClick={() => onNavigate("watchlist", "scanner")}>
                ⑤ 基本面选股器（选强势股）
              </button>
              <button className="btn ghost sm" onClick={() => onNavigate("strategy", "backtest")}>
                ⑥ A股约束策略回测（做验真）
              </button>
            </div>
          </Panel>

          {/* 最新信号 */}
          <Panel
            title="最近触发信号"
            extra={
              <button className="linkbtn" onClick={() => onSelectTab("signals")}>
                查看全部信号 →
              </button>
            }
          >
            {summary.recent_signals.length ? (
              <table className="tbl compact">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>标的</th>
                    <th>策略</th>
                    <th>动作</th>
                    <th className="num">触发价</th>
                    <th>依据</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.recent_signals.slice(0, 8).map((r) => (
                    <tr key={r.id} className="clickable" onClick={() => openSignalRow(r)}>
                      <td className="muted tiny">{r.created_at.slice(5, 16)}</td>
                      <td><b>{r.name ?? r.code}</b> <span className="muted tiny mono">{r.code}</span></td>
                      <td><Badge>{r.strategy}</Badge></td>
                      <td><Badge tone="warn">{r.action}</Badge></td>
                      <td className="num">{fmt(r.price, 4)}</td>
                      <td className="muted tiny">{r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>暂无触发记录。点击右上角「立即扫描自选信号」对自选池跑一次拐点/趋势/背离扫描。</Empty>
            )}
          </Panel>
        </div>
      ) : null}

      {activeTab === "signals" ? (
        <Panel
          title="信号历史流"
          extra={
            <span className="row gap8">
              <button className="btn ghost sm" onClick={() => void markRead()}>全部标为已读</button>
              <button className="btn sm" onClick={() => void runWatchScan()} disabled={scanning}>
                {scanning ? "扫描中…" : "重新扫描自选池"}
              </button>
            </span>
          }
        >
          {signals && signals.length ? (
            <table className="tbl">
              <thead>
                <tr>
                  <th>状态</th>
                  <th>时间</th>
                  <th>标的</th>
                  <th>策略</th>
                  <th>信号</th>
                  <th className="num">价格</th>
                  <th>触发依据</th>
                </tr>
              </thead>
              <tbody>
                {signals.map((r) => (
                  <tr key={r.id} className="clickable" onClick={() => openSignalRow(r)}>
                    <td>{r.is_read ? <span className="muted tiny">已读</span> : <Badge tone="warn">新</Badge>}</td>
                    <td className="muted tiny">{r.created_at.slice(0, 16)}</td>
                    <td><b>{r.name ?? r.code}</b> <span className="muted tiny mono">{r.code}</span></td>
                    <td><Badge>{r.strategy}</Badge></td>
                    <td><Badge tone="warn">{r.action}</Badge></td>
                    <td className="num">{fmt(r.price, 4)}</td>
                    <td className="muted tiny">{r.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <Empty>暂无信号记录，点击右上角对自选池执行扫描即可生成。</Empty>}
        </Panel>
      ) : null}

      {activeTab === "radar" ? (
        <div className="stack">
          <Panel title="盘中异动与机会雷达">
            <div className="muted tiny mb8">
              桌面端将高频异动拆分为四个专业通道，支持直接下钻个股逐笔大单或基金溢价/额度异动：
            </div>
            <div className="kpi-row">
              <div className="clickable" onClick={() => onNavigate("watchlist", "premium")}>
                <Panel title="场内折溢价异动">
                  <div className="tiny muted">按 IOPV 实时扫描 ETF/LOF/QDII 溢价机会</div>
                </Panel>
              </div>
              <div className="clickable" onClick={() => onNavigate("watchlist", "quota")}>
                <Panel title="QDII 额度放开异动">
                  <div className="tiny muted">比对本地历史快照，捕获暂停→放开/提额基金</div>
                </Panel>
              </div>
              <div className="clickable" onClick={() => onNavigate("watchlist", "volume")}>
                <Panel title="连续放量紫柱异动">
                  <div className="tiny muted">量势扫描：捕获连续多日放量资金介入基金</div>
                </Panel>
              </div>
              <div className="clickable" onClick={() => onNavigate("market", "sector")}>
                <Panel title="板块资金突发异动">
                  <div className="tiny muted">行业/概念资金净流入并直达对应场内 ETF</div>
                </Panel>
              </div>
            </div>
          </Panel>
        </div>
      ) : null}

      {activeTab === "recap" ? (
        <div className="stack">
          <Panel title="盘后复盘与归因闭环">
            <div className="muted tiny mb8">
              收盘后建议按「位置 → 信号 → 账本 → 策略」四步完成复盘：
            </div>
            <div className="stack" style={{ gap: 10 }}>
              <div className="group-summary-bar">
                <b>1. 市场位置核验：</b>
                <span className="muted">检查黄金坑 8 盏灯与长周期 250 日分位是否发生档位切换。</span>
                <button className="linkbtn" onClick={() => onNavigate("market", "golden_pit")}>前往黄金坑 →</button>
              </div>
              <div className="group-summary-bar">
                <b>2. 持仓与 TWR 收益归因：</b>
                <span className="muted">核对交易账本实盘/模拟盘时间加权曲线（叠沪深300）与相关性矩阵。</span>
                <button className="linkbtn" onClick={() => onNavigate("holdings")}>前往持仓账本 →</button>
              </div>
              <div className="group-summary-bar">
                <b>3. 全市场基金收盘批扫：</b>
                <span className="muted">收盘后对全市场基金执行拐点/背离扫描，将高胜率候选加入自选池。</span>
                <button className="linkbtn" onClick={() => onNavigate("watchlist", "macd")}>前往背离扫描 →</button>
              </div>
              <div className="group-summary-bar">
                <b>4. 策略样本外健康度：</b>
                <span className="muted">在策略回测中对比多策略表现，淘汰失效参数。</span>
                <button className="linkbtn" onClick={() => onNavigate("strategy", "backtest")}>前往策略回测 →</button>
              </div>
            </div>
          </Panel>
        </div>
      ) : null}
    </div>
  );
}
