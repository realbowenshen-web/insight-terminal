import { useCallback, useEffect, useRef, useState } from "react";
import { api, type SearchHit } from "./api";
import { ErrorBoundary } from "./components/ui";
import { fmt, pct, trendClass } from "./lib/format";
import { OverviewView } from "./views/Overview";
import { WatchlistView } from "./views/Watchlist";
import { StockView } from "./views/StockView";
import { ScannerView } from "./views/Scanner";
import { BacktestView } from "./views/Backtest";
import { TimingView } from "./views/Timing";
import { DiagnosticsView } from "./views/Diagnostics";
import { FundView } from "./views/Fund";
import { PortfolioView } from "./views/Portfolio";
import { FlowView } from "./views/Flow";
import { ValuationView } from "./views/Valuation";
import { RegimeView } from "./views/Regime";
import { OptionsView } from "./views/Options";

type ViewKey =
  | "overview" | "watchlist" | "stock" | "fund" | "portfolio"
  | "flow" | "valuation" | "regime" | "options" | "scanner" | "backtest" | "timing" | "diag";

/** 分组导航：看市场 / 管钱 / 找机会 / 工具 */
const NAV: { key: ViewKey; label: string; hint: string; icon: string; group?: string }[] = [
  { key: "overview", label: "市场总览", hint: "指数 / 情绪 / 板块 / 估值", icon: "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z", group: "看市场" },
  { key: "valuation", label: "估值与性价比", hint: "PE 分位 / 股债性价比", icon: "M3 17l6-6 4 4 7-7M14 8h7v7", group: "看市场" },
  { key: "regime", label: "市场位置", hint: "底部信号 / 股债 / 风格轮动", icon: "M4 18h16M6 18V9m6 9V5m6 13v-6", group: "看市场" },
  { key: "flow", label: "资金面", hint: "北向 / 龙虎榜 / 大宗 / 调研", icon: "M12 2v20M17 6l-5-4-5 4M7 18l5 4 5-4", group: "看市场" },
  { key: "options", label: "ETF 期权", hint: "T型报价 / PCR / 最痛点位", icon: "M4 19h16M6 15l4-6 4 4 4-7", group: "看市场" },
  { key: "watchlist", label: "自选池", hint: "股票 + 基金同池", icon: "M12 3l2.7 5.9 6.3.7-4.7 4.3 1.3 6.3L12 17l-5.6 3.2 1.3-6.3L3 9.6l6.3-.7z", group: "管钱" },
  { key: "portfolio", label: "我的组合", hint: "盈亏 / 集中度 / 相关性", icon: "M4 7h16v13H4zM8 7V4h8v3M4 12h16", group: "管钱" },
  { key: "fund", label: "基金", hint: "场内 ETF/LOF + 场外", icon: "M3 19h18M6 19V9m5 10V5m5 14v-7", group: "管钱" },
  { key: "stock", label: "个股详情", hint: "K线 / 指标 / 资金 / 估值", icon: "M4 19V9m4 10V5m4 14v-7m4 7V8m4 11v-4", group: "找机会" },
  { key: "scanner", label: "选股器", hint: "条件筛选 + 形态确认", icon: "M3 5h18l-7 8v6l-4 2v-8z", group: "找机会" },
  { key: "backtest", label: "策略回测", hint: "A股约束 + 样本外", icon: "M3 12a9 9 0 1 1 3 6.7M3 12l4 3M12 7v5l3 2", group: "找机会" },
  { key: "timing", label: "择时", hint: "情绪温度 / 多策略", icon: "M12 21a9 9 0 1 1 9-9M12 12l5-5", group: "找机会" },
  { key: "diag", label: "诊断", hint: "数据源 / 版本 / 边界", icon: "M12 8v5m0 3.5v.5M10.3 3.9L2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z", group: "工具" },
];

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none"
      stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

/** sidecar 启动需要 1~2 秒：轮询直到就绪，超时如实报未就绪，不假装正常。 */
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
          setHealth("本机服务未启动（sidecar 未就绪，请到诊断页查看）");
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

/** 更新检查：启动后查一次，有新版给出明确按钮，不静默改用户机器。
 *
 * 远端客户的网络到 GitHub 未必通，所以"检查失败"必须说人话并给下一步动作 ——
 * 只把原始异常摆在角落里，用户会以为软件坏了，然后一直用旧版。
 */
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
      // 插件只给 available，不给"差多少"。装的就是最新版却弹"有更新"，
      // 用户点进去又被告知"已是最新" —— 这种横幅比不弹更糟，所以自己再比一次版本号。
      if (upd?.available && upd.version !== cur) {
        setInfo({ version: upd.version });
        setMsg(null);
      } else {
        setInfo(null);
        if (manual) setMsg("已是最新版本。");
      }
    } catch (e) {
      setInfo(null);
      setMsg(`连不上更新源（GitHub），自动升级不可用。请联系维护者要新安装包，`
        + `双击覆盖安装即可，数据不会丢。原始错误：${String(e)}`);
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

export default function App() {
  const { health, ready, version } = useServerHealth();
  const { info, busy, msg, install, checked, recheck } = useUpdater();
  // 支持 ?view=stock&symbol=600519 直达（截图验收 / 排障用）
  const boot = (() => {
    const p = new URLSearchParams(window.location.search);
    const v = p.get("view") as ViewKey | null;
    return {
      view: (v && NAV.some((n) => n.key === v) ? v : "overview") as ViewKey,
      symbol: p.get("symbol") || "600519",
      fund: p.get("fund") || null,
    };
  })();
  const [view, setView] = useState<ViewKey>(boot.view);
  const [symbol, setSymbol] = useState(boot.symbol);
  const [fundKey, setFundKey] = useState<string | null>(boot.fund);
  const [toast, setToast] = useState<{ text: string; tone: "ok" | "warn" } | null>(null);

  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [openSearch, setOpenSearch] = useState(false);
  const [activeHit, setActiveHit] = useState(0);
  const [resolving, setResolving] = useState(false);
  const [appVersion, setAppVersion] = useState<string | null>(null);

  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) { setAppVersion("dev"); return; }
    void import("@tauri-apps/api/app")
      .then((m) => m.getVersion())
      .then(setAppVersion)
      .catch(() => setAppVersion(null));
  }, []);

  const notify = (text: string, tone: "ok" | "warn" = "ok") => {
    setToast({ text, tone });
    window.setTimeout(() => setToast(null), 3200);
  };

  const goStock = (code: string) => {
    setSymbol(code);
    setView("stock");
    setQ("");
    setHits([]);
    setOpenSearch(false);
  };

  /** 基金与个股是**两个详情页**（一个看净值/经理/持仓，一个看K线/指标/信号），
   *  但入口只有一个：搜索结果里的 `kind` 决定去哪。用户不必知道这个区别。 */
  const goFund = (key: string) => {
    setFundKey(key);
    setView("fund");
    setQ("");
    setHits([]);
    setOpenSearch(false);
  };

  const goHit = (h: SearchHit) => {
    if (h.kind === "fund_otc" || h.kind === "etf" || h.kind === "lof") goFund(h.key);
    else goStock(h.key);
  };

  /** 回车提交。
   *
   * 6 位数字**不是**股票的同义词：`510300` 是 ETF、`008764` 是场外基金、
   * `600519` 才是股票。旧版把 6 位一律当股票，搜基金就会撞进个股页，
   * 个股页拿不到日 K 只能报错——用户看到的就是"搜了没反应"。
   * 现在先问一次搜索结果，按 `exact` 命中的 `kind` 决定去哪个详情页。
   */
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
        // 源里没有精确命中：只有一条就认它，多条则把下拉打开让用户自己选。
        if (r.rows.length === 1) { goHit(r.rows[0]); return; }
        if (r.rows.length === 0) {
          notify(`没有找到「${t}」对应的股票、ETF 或基金`, "warn");
          return;
        }
        setHits(r.rows);
        setOpenSearch(true);
      } catch {
        // 搜索接口本身失败时按股票打开：个股页会把"取不到"的原因写出来，
        // 比停在搜索框里什么都不发生要好。
        goStock(t);
      } finally {
        setResolving(false);
      }
      return;
    }
    // 文字搜索（名称/拼音）：下拉里已经排好序，回车取高亮那一行。
    // 键盘上下键能改高亮，所以不能固定取 hits[0]——否则用户按了三下↓，
    // 回车却打开第一行，比不支持键盘还糟。
    if (openSearch && hits[activeHit]) { goHit(hits[activeHit]); return; }
    if (hits[0]) goHit(hits[0]);
  };

  // 搜索防抖：1 个字符起搜，避免每敲一下就拉全市场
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
          {NAV.map((n, i) => (
            <div key={n.key}>
              {n.group && n.group !== NAV[i - 1]?.group ? (
                <div className="nav-group">{n.group}</div>
              ) : null}
              <button
                className={view === n.key ? "nav-item active" : "nav-item"}
                onClick={() => setView(n.key)}
                title={n.hint}
              >
                <Icon d={n.icon} />
                <span>{n.label}</span>
              </button>
            </div>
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
              className="search"
              value={q}
              placeholder={resolving
                ? "正在识别代码所属品种…"
                : "搜股票、ETF、场外基金（600519 / 茅台 / 510300 / 创新药 / of000001）"}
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
                    // 到头回卷：自选池动辄几十条，按到第 40 行再想回第 1 行
                    // 不该逼用户重新敲一遍搜索词。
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
            {info ? (
              <button className="btn sm" onClick={install} disabled={busy}>
                {busy ? "更新中…" : `更新到 v${info.version}`}
              </button>
            ) : null}
            {msg ? <span className="tiny muted">{msg}</span> : null}
          </div>
        </header>

        <main className="content">
          <ErrorBoundary scope={view} resetKey={`${view}:${symbol}:${fundKey ?? ""}`}>
          {view === "overview" ? (
            <OverviewView onPick={goStock} onPickFund={goFund}
              onGoto={(v) => setView(v)} />
          ) : null}
          {view === "watchlist" ? (
            <WatchlistView onPick={goStock} onPickFund={goFund} notify={notify} />
          ) : null}
          {view === "portfolio" ? (
            <PortfolioView onPick={goStock} onPickFund={goFund} notify={notify} />
          ) : null}
          {view === "fund" ? (
            <FundView fundKey={fundKey} onPickFund={goFund} onPick={goStock} notify={notify} />
          ) : null}
          {view === "flow" ? <FlowView onPick={goStock} /> : null}
          {view === "options" ? <OptionsView onPick={goStock} /> : null}
          {view === "valuation" ? <ValuationView /> : null}
          {view === "regime" ? <RegimeView /> : null}
          {view === "stock" ? (
            <StockView
              symbol={symbol}
              onPick={goStock}
              onPickFund={goFund}
              onBacktest={(s) => { setSymbol(s); setView("backtest"); }}
              notify={notify}
            />
          ) : null}
          {view === "scanner" ? <ScannerView onPick={goStock} /> : null}
          {view === "backtest" ? <BacktestView symbol={symbol} onPick={goStock} /> : null}
          {view === "timing" ? <TimingView /> : null}
          {view === "diag" ? (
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
          ) : null}
          </ErrorBoundary>
        </main>
      </div>

      {toast ? <div className={`toast ${toast.tone}`}>{toast.text}</div> : null}
    </div>
  );
}
