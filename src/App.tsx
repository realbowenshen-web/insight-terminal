import { useCallback, useEffect, useRef, useState } from "react";
import { api, type CalendarStatus, type SearchHit } from "./api";
import { Badge, ErrorBoundary } from "./components/ui";
import { fmt, pct, trendClass } from "./lib/format";
import { DataToolbox13View } from "./views/DataToolbox13View";
import { DiagnosticsView } from "./views/Diagnostics";
import { FundView } from "./views/Fund";
import { Macro8View } from "./views/Macro8View";
import { MarketHub, type MarketTabId } from "./views/MarketHub";
import { PortfolioView } from "./views/Portfolio";
import { StockView } from "./views/StockView";
import { StrategyHub, type StrategyTabId } from "./views/StrategyHub";
import { Chains5Panel, NewsView, VipAndResiliencePanel } from "./views/V300Panels";
import { WatchlistHub, type WatchlistTabId } from "./views/WatchlistHub";
import { WorkbenchHub, type WorkbenchTabId } from "./views/WorkbenchHub";

/** 10 大零跳转清晰主域 + 2 个下钻详情页（每个分类内部二级内容 100% 原地展示）。 */
type DomainKey = "workbench" | "market" | "data" | "macro" | "chains" | "watchlist" | "news" | "strategy" | "holdings" | "system";
type RouteKey = DomainKey | "stock" | "fund";

const NAV: { key: DomainKey; label: string; hint: string; icon: string }[] = [
  { key: "workbench", label: "工作台", hint: "监控 / 信号 / 异动 / 复盘总览", icon: "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z" },
  { key: "market", label: "行情", hint: "温度 / ETF / 股票(A港美) / 场外基金 / 热力图 / LOF套利 / 可转债 / 估值 / 期权", icon: "M3 17l6-6 4 4 7-7M14 8h7v7" },
  { key: "data", label: "数据", hint: "13 个投研工具箱（情绪周期/大盘资金/行业宽度/个股资金/热度/机构/全天候/大模型/地图）", icon: "M4 6h16M4 12h10M4 18h14M18 11v8M15 15h6" },
  { key: "macro", label: "宏观", hint: "8 类宏观经济数据（A股/美股/黄金/经济周期/运行/三驾马车/AI宏观/AI房价）", icon: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20" },
  { key: "chains", label: "产业链", hint: "5 大经济周期 × 8 大行业产业链思维导图与龙头行情", icon: "M6 6h4v4H6zM14 6h4v4h-4zM10 14h4v4h-4zM10 8h4M8 10v4h2M16 10v4h-2" },
  { key: "watchlist", label: "自选", hint: "我的池(四笔钱) / 4大基金扫描 / 选股器 / 活跃榜 / 折溢价 / 额度宝", icon: "M12 3l2.7 5.9 6.3.7-4.7 4.3 1.3 6.3L12 17l-5.6 3.2 1.3-6.3L3 9.6l6.3-.7z" },
  { key: "news", label: "资讯", hint: "财经早餐（涨跌分布/涨停趋势/明日主线/投资日历）/ 7×24快讯 / 投研专栏", icon: "M4 5h16M4 12h16M4 19h10" },
  { key: "strategy", label: "策略", hint: "策略池 / A股约束回测 / 择时矩阵", icon: "M3 12a9 9 0 1 1 3 6.7M3 12l4 3M12 7v5l3 2" },
  { key: "holdings", label: "持仓", hint: "持仓评估 / 相关性 / 交易账本 / CSV导入", icon: "M4 7h16v13H4zM8 7V4h8v3M4 12h16" },
  { key: "system", label: "会员与系统", hint: "会员中心(Lite/Pro/Ultra) / 全平台数据源备灾监控 / 自检与更新", icon: "M12 8v5m0 3.5v.5M10.3 3.9L2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" },
];

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none"
      stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

function useServerHealth() {
  const [health, setHealth] = useState("连接本机服务…");
  const [ready, setReady] = useState(false);
  const [version, setVersion] = useState<string | null>(null);
  const tries = useRef(0);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const h = await api.health();
        if (!alive) return;
        setHealth("服务正常");
        setVersion(h.version);
        setReady(true);
        return;
      } catch {
        if (!alive) return;
        tries.current += 1;
        if (tries.current >= 20) {
          setHealth("本机服务未启动（sidecar 未就绪，请到系统页诊断）");
          return;
        }
        setTimeout(tick, 500);
      }
    };
    void tick();
    return () => { alive = false; };
  }, []);

  return { health, ready, version };
}

function useUpdater() {
  const [info, setInfo] = useState<{ version: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);

  const run = useCallback(async (manual: boolean) => {
    if (!("__TAURI_INTERNALS__" in window)) {
      setChecked(true);
      if (manual) setMsg("浏览器里没有更新通道，请在桌面客户端里检查。");
      return;
    }
    setBusy(true);
    try {
      const { check } = await import("@tauri-apps/plugin-updater");
      const { getVersion } = await import("@tauri-apps/api/app");
      const cur = await getVersion();
      const upd = await check();
      if (upd?.available && upd.version !== cur) {
        setInfo({ version: upd.version });
        setMsg(null);
      } else {
        setInfo(null);
        if (manual) setMsg("已是最新版本。");
      }
    } catch (e) {
      setInfo(null);
      setMsg(`连不上更新源（GitHub），自动升级不可用。请联系维护者要新安装包，双击覆盖安装即可，数据不会丢。原始错误：${String(e)}`);
    } finally {
      setBusy(false);
      setChecked(true);
    }
  }, []);

  useEffect(() => { void run(false); }, [run]);

  const install = useCallback(async () => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    setBusy(true);
    setMsg("下载更新中…");
    try {
      const { check } = await import("@tauri-apps/plugin-updater");
      const { relaunch } = await import("@tauri-apps/plugin-process");
      const upd = await check();
      if (!upd?.available) {
        setMsg("当前已是最新版本");
        setInfo(null);
        return;
      }
      await upd.downloadAndInstall();
      setMsg("安装完成，正在重启…");
      await relaunch();
    } catch (e) {
      setMsg(`更新失败：${String(e)}。可让维护者发新安装包，覆盖安装不会丢数据。`);
    } finally {
      setBusy(false);
    }
  }, []);

  return { info, busy, msg, install, checked, recheck: () => void run(true) };
}

/** 启动路由解析：同时支持新 6 域 `?domain=...&tab=...` 与旧 `?view=...` 兼容。 */
function parseBootRoute() {
  const p = new URLSearchParams(window.location.search);
  const v = p.get("view");
  const d = p.get("domain") as DomainKey | null;
  const tab = p.get("tab");
  let route: RouteKey = "market";
  let marketTab: MarketTabId = "temperature";
  let watchlistTab: WatchlistTabId = "pool";
  let strategyTab: StrategyTabId = "backtest";
  let workbenchTab: WorkbenchTabId = "monitor";
  let legacyRegimeAll = false;

  if (d && NAV.some((n) => n.key === d)) {
    route = d;
    if (d === "market" && tab) marketTab = tab as MarketTabId;
    if (d === "watchlist" && tab) watchlistTab = tab as WatchlistTabId;
    if (d === "strategy" && tab) strategyTab = tab as StrategyTabId;
    if (d === "workbench" && tab) workbenchTab = tab as WorkbenchTabId;
  } else if (v) {
    switch (v) {
      case "overview": route = "market"; marketTab = "temperature"; break;
      case "valuation": route = "market"; marketTab = "valuation"; break;
      case "regime": route = "market"; marketTab = "golden_pit"; legacyRegimeAll = true; break;
      case "flow": route = "market"; marketTab = "etf_flow"; break;
      case "options": route = "market"; marketTab = "options"; break;
      case "watchlist": route = "watchlist"; watchlistTab = "pool"; break;
      case "scanner": route = "watchlist"; watchlistTab = "scanner"; break;
      case "backtest": route = "strategy"; strategyTab = "backtest"; break;
      case "timing": route = "strategy"; strategyTab = "timing"; break;
      case "portfolio": route = "holdings"; break;
      case "diag": route = "system"; break;
      case "stock": route = "stock"; break;
      case "fund": route = "fund"; break;
      case "workbench": route = "workbench"; break;
      default: route = "market"; break;
    }
  }
  return {
    route,
    marketTab,
    watchlistTab,
    strategyTab,
    workbenchTab,
    legacyRegimeAll,
    symbol: p.get("symbol") || "600519",
    fund: p.get("fund") || null,
  };
}

export default function App() {
  const { health, ready, version } = useServerHealth();
  const { info, busy, msg, install, checked, recheck } = useUpdater();
  const boot = useRef(parseBootRoute()).current;

  const [route, setRoute] = useState<RouteKey>(boot.route);
  const [lastDomain, setLastDomain] = useState<DomainKey>(
    boot.route === "stock" || boot.route === "fund" ? "market" : boot.route
  );
  const [workbenchTab, setWorkbenchTab] = useState<WorkbenchTabId>(boot.workbenchTab);
  const [marketTab, setMarketTab] = useState<MarketTabId>(boot.marketTab);
  const [watchlistTab, setWatchlistTab] = useState<WatchlistTabId>(boot.watchlistTab);
  const [strategyTab, setStrategyTab] = useState<StrategyTabId>(boot.strategyTab);
  const [legacyRegimeAll, setLegacyRegimeAll] = useState<boolean>(boot.legacyRegimeAll);

  const [symbol, setSymbol] = useState(boot.symbol);
  const [fundKey, setFundKey] = useState<string | null>(boot.fund);
  const [toast, setToast] = useState<{ text: string; tone: "ok" | "warn" } | null>(null);

  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [openSearch, setOpenSearch] = useState(false);
  const [activeHit, setActiveHit] = useState(0);
  const [resolving, setResolving] = useState(false);
  const [appVersion, setAppVersion] = useState<string | null>(null);
  const [cal, setCal] = useState<CalendarStatus | null>(null);
  const [showCal, setShowCal] = useState(false);
  const searchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) { setAppVersion("dev"); return; }
    void import("@tauri-apps/api/app")
      .then((m) => m.getVersion())
      .then(setAppVersion)
      .catch(() => setAppVersion(null));
  }, []);

  useEffect(() => {
    api.marketCalendar().then(setCal).catch(() => {});
  }, []);

  // 全局 Cmd+K / Ctrl+K 聚焦搜索框
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const notify = (text: string, tone: "ok" | "warn" = "ok") => {
    setToast({ text, tone });
    window.setTimeout(() => setToast(null), 3200);
  };

  const openDomain = (d: DomainKey, subTab?: string) => {
    setLastDomain(d);
    setRoute(d);
    if (d === "market" && subTab) {
      setMarketTab(subTab as MarketTabId);
      setLegacyRegimeAll(false);
    }
    if (d === "watchlist" && subTab) setWatchlistTab(subTab as WatchlistTabId);
    if (d === "strategy" && subTab) setStrategyTab(subTab as StrategyTabId);
    if (d === "workbench" && subTab) setWorkbenchTab(subTab as WorkbenchTabId);
  };

  const goStock = (code: string) => {
    if (route !== "stock" && route !== "fund") setLastDomain(route);
    setSymbol(code);
    setRoute("stock");
    setQ("");
    setHits([]);
    setOpenSearch(false);
  };

  const goFund = (key: string) => {
    if (route !== "stock" && route !== "fund") setLastDomain(route);
    setFundKey(key);
    setRoute("fund");
    setQ("");
    setHits([]);
    setOpenSearch(false);
  };

  const goBacktest = (code: string) => {
    setSymbol(code);
    openDomain("strategy", "backtest");
  };

  const goHit = (h: SearchHit) => {
    if (h.kind === "fund_otc" || h.kind === "etf" || h.kind === "lof") goFund(h.key);
    else goStock(h.key);
  };

  const submitSearch = async () => {
    const t = q.trim();
    if (!t) return;
    if (/^of\d{6}$/i.test(t)) { goFund(t.toLowerCase()); return; }
    if (/^(sh|sz|bj)\d{6}$/i.test(t)) { goStock(t); return; }
    if (/^\d{6}$/.test(t)) {
      setResolving(true);
      try {
        const r = await api.search(t, 12);
        const key = r.exact;
        if (key) {
          const hit = r.rows.find((h) => h.key === key);
          if (hit) { goHit(hit); return; }
          if (key.toLowerCase().startsWith("of")) { goFund(key.toLowerCase()); return; }
          goStock(key);
          return;
        }
        if (r.rows.length === 1) { goHit(r.rows[0]); return; }
        if (r.rows.length === 0) {
          notify(`没有找到「${t}」对应的股票、ETF 或基金`, "warn");
          return;
        }
        setHits(r.rows);
        setOpenSearch(true);
      } catch {
        goStock(t);
      } finally {
        setResolving(false);
      }
      return;
    }
    if (openSearch && hits[activeHit]) { goHit(hits[activeHit]); return; }
    if (hits[0]) goHit(hits[0]);
  };

  useEffect(() => {
    const t = q.trim();
    if (!t) { setHits([]); return; }
    const id = window.setTimeout(async () => {
      try {
        const r = await api.search(t, 12);
        setHits(r.rows);
        setActiveHit(0);
        setOpenSearch(true);
      } catch {
        setHits([]);
      }
    }, 260);
    return () => window.clearTimeout(id);
  }, [q]);

  const activeNavKey: DomainKey = route === "stock" || route === "fund" ? lastDomain : route;

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">洞</div>
          <div>
            <div className="brand-name">洞见终端</div>
            <div className="brand-sub">Insight Terminal</div>
          </div>
        </div>

        <nav className="nav">
          {NAV.map((n) => (
            <button
              key={n.key}
              className={activeNavKey === n.key ? "nav-item active" : "nav-item"}
              onClick={() => openDomain(n.key)}
              title={n.hint}
            >
              <Icon d={n.icon} />
              <span>{n.label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-foot">
          <div className="row between">
            <span className={`dot ${ready ? "ok" : "warn"}`} />
            <span className="tiny muted">{health}</span>
          </div>
          <div className="tiny muted">服务 v{version ?? "—"}</div>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div className="search-wrap">
            <input
              ref={searchRef}
              className="search"
              value={q}
              placeholder={resolving
                ? "正在识别代码所属品种…"
                : "搜股票 / ETF / 场外基金（⌘K · 600519 / 茅台 / 510300 / of000001）"}
              onChange={(e) => setQ(e.target.value)}
              onFocus={() => hits.length && setOpenSearch(true)}
              onBlur={() => window.setTimeout(() => setOpenSearch(false), 150)}
              onKeyDown={(e) => {
                if (e.key === "Escape") { setOpenSearch(false); return; }
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  if (!hits.length) return;
                  e.preventDefault();
                  setOpenSearch(true);
                  setActiveHit((i) => {
                    const next = e.key === "ArrowDown" ? i + 1 : i - 1;
                    if (next < 0) return hits.length - 1;
                    if (next >= hits.length) return 0;
                    return next;
                  });
                  return;
                }
                if (e.key !== "Enter") return;
                void submitSearch();
              }}
            />
            {openSearch && hits.length ? (
              <div className="search-drop">
                {hits.map((h, i) => (
                  <button
                    key={h.key}
                    className={i === activeHit ? "search-hit active" : "search-hit"}
                    onMouseEnter={() => setActiveHit(i)}
                    onMouseDown={() => goHit(h)}
                  >
                    <span className="hit-name">
                      {h.name}
                      <span className="hit-kind">{h.type_label}</span>
                    </span>
                    <span className="hit-code">{h.code}</span>
                    <span className={`hit-pct ${trendClass(h.change_pct)}`}>
                      {pct(h.change_pct)}
                    </span>
                    <span className="hit-price">{fmt(h.price, 3)}</span>
                  </button>
                ))}
              </div>
            ) : null}
            {openSearch && !hits.length && q.trim() ? (
              <div className="search-drop">
                <div className="search-empty">没有匹配「{q}」的股票或基金</div>
              </div>
            ) : null}
          </div>

          <div className="topbar-right">
            {cal ? (
              <button className="cal-pill" onClick={() => setShowCal(true)} title="点击查看 A 股交易日历">
                <span className={`dot ${cal.is_trading_day ? "ok" : "warn"}`} />
                <span>{cal.session}</span>
                <span className="muted">{cal.date.slice(5)} {cal.weekday}</span>
              </button>
            ) : null}
            {info ? (
              <button className="btn sm" onClick={install} disabled={busy}>
                {busy ? "更新中…" : `更新到 v${info.version}`}
              </button>
            ) : null}
            {msg ? <span className="tiny muted">{msg}</span> : null}
          </div>
        </header>

        <main className="content">
          {route === "stock" || route === "fund" ? (
            <div className="detail-crumb">
              <button className="btn ghost sm" onClick={() => setRoute(lastDomain)}>
                ← 返回{NAV.find((n) => n.key === lastDomain)?.label ?? "主页"}
              </button>
              <span className="muted">
                {route === "stock" ? `个股详情 · ${symbol}` : `基金详情 · ${fundKey ?? "精选"}`}
              </span>
            </div>
          ) : null}

          <ErrorBoundary scope={route} resetKey={`${route}:${marketTab}:${watchlistTab}:${strategyTab}:${workbenchTab}:${symbol}:${fundKey ?? ""}`}>
            {route === "workbench" ? (
              <WorkbenchHub
                activeTab={workbenchTab}
                onSelectTab={setWorkbenchTab}
                onNavigate={(dom: string, sub?: string) => openDomain(dom as DomainKey, sub)}
                onPick={goStock}
                onPickFund={goFund}
                notify={notify}
              />
            ) : null}

            {route === "market" ? (
              <MarketHub
                activeTab={marketTab}
                onSelectTab={(t) => { setMarketTab(t); setLegacyRegimeAll(false); }}
                onPick={goStock}
                onPickFund={goFund}
                onBacktest={goBacktest}
                notify={notify}
                legacyRegimeAll={legacyRegimeAll}
                onGotoLegacy={(v) => {
                  if (v === "valuation") openDomain("market", "valuation");
                  else if (v === "flow") openDomain("market", "etf_flow");
                  else if (v === "portfolio") openDomain("holdings");
                  else if (v === "fund") goFund(fundKey ?? "of110022");
                }}
              />
            ) : null}

            {route === "data" ? (
              <DataToolbox13View
                onPick={goStock}
                onPickFund={goFund}
                onBacktest={goBacktest}
                notify={notify}
              />
            ) : null}

            {route === "macro" ? <Macro8View /> : null}

            {route === "chains" ? (
              <Chains5Panel
                onPick={goStock}
                onPickFund={goFund}
                onBacktest={goBacktest}
                notify={notify}
              />
            ) : null}

            {route === "watchlist" ? (
              <WatchlistHub
                activeTab={watchlistTab}
                onSelectTab={setWatchlistTab}
                onPick={goStock}
                onPickFund={goFund}
                onBacktest={goBacktest}
                notify={notify}
              />
            ) : null}

            {route === "news" ? <NewsView /> : null}

            {route === "strategy" ? (
              <StrategyHub
                activeTab={strategyTab}
                onSelectTab={setStrategyTab}
                symbol={symbol}
                onPick={goStock}
              />
            ) : null}

            {route === "holdings" ? (
              <PortfolioView onPick={goStock} onPickFund={goFund} notify={notify} />
            ) : null}

            {route === "stock" ? (
              <StockView
                symbol={symbol}
                onPick={goStock}
                onPickFund={goFund}
                onBacktest={goBacktest}
                notify={notify}
              />
            ) : null}

            {route === "fund" ? (
              <FundView fundKey={fundKey} onPickFund={goFund} onPick={goStock} notify={notify} />
            ) : null}

            {route === "system" ? (
              <div className="stack">
                <VipAndResiliencePanel notify={notify} />
                <DiagnosticsView appVersion={appVersion} updateSlot={
                  <div className="stack" style={{ gap: 8 }}>
                    {info ? (
                      <div className="note-bar">
                        发现新版本 v{info.version}
                        <button className="btn sm" onClick={install} disabled={busy}>
                          {busy ? "处理中…" : "下载并重启更新"}
                        </button>
                      </div>
                    ) : (
                      <div className="tiny muted">
                        {checked ? (msg ?? "已是最新版本。") : "正在检查更新…"}
                      </div>
                    )}
                    <div className="row" style={{ gap: 8 }}>
                      <button className="btn sm" onClick={recheck} disabled={busy}>
                        重新检查更新
                      </button>
                      <span className="tiny muted">
                        更新源：GitHub Releases（自动升级需要能访问 github.com）
                      </span>
                    </div>
                    <div className="tiny muted">
                      若这里一直显示「连不上更新源」：让维护者把新的
                      <b> InsightTerminal_x.y.z_x64-setup.exe </b>
                      发过来，双击覆盖安装即可 —— 程序装在用户目录，数据在
                      <b> %APPDATA%\InsightTerminal </b>，覆盖安装与升级都不会动它。
                    </div>
                  </div>
                } />
              </div>
            ) : null}
          </ErrorBoundary>
        </main>
      </div>

      {showCal && cal ? (
        <div className="modal-mask" onClick={() => setShowCal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="row between mb8">
              <b>A 股交易日历（北京墙钟）</b>
              <button className="btn ghost sm" onClick={() => setShowCal(false)}>关闭</button>
            </div>
            <div className="group-summary-bar mb8">
              <span>{cal.date} {cal.weekday} {cal.time}</span>
              <Badge tone={cal.is_trading_day ? "info" : "warn"}>{cal.session}</Badge>
            </div>
            <div className="tiny muted mb8">{cal.detail}</div>
            {cal.upcoming_holidays.length ? (
              <table className="tbl compact">
                <thead>
                  <tr><th>休市日期</th><th>节日</th></tr>
                </thead>
                <tbody>
                  {cal.upcoming_holidays.map((h) => (
                    <tr key={h.date}>
                      <td className="mono">{h.date}</td>
                      <td>{h.name}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <div className="tiny muted">本年度剩余法定休市日已全部结束。</div>}
          </div>
        </div>
      ) : null}

      {toast ? <div className={`toast ${toast.tone}`}>{toast.text}</div> : null}
    </div>
  );
}
