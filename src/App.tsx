import { useCallback, useEffect, useRef, useState } from "react";
import { api, type SnapshotRow } from "./api";
import { OverviewView } from "./views/Overview";
import { WatchlistView } from "./views/Watchlist";
import { StockView } from "./views/StockView";
import { ScannerView } from "./views/Scanner";
import { BacktestView } from "./views/Backtest";
import { TimingView } from "./views/Timing";
import { DiagnosticsView } from "./views/Diagnostics";

type ViewKey = "overview" | "watchlist" | "stock" | "scanner" | "backtest" | "timing" | "diag";

const NAV: { key: ViewKey; label: string; hint: string; icon: string }[] = [
  { key: "overview", label: "市场总览", hint: "指数 / 情绪 / 板块 / 榜单", icon: "M3 3h7v7H3zM14 3h7v4h-7zM14 10h7v11h-7zM3 13h7v8H3z" },
  { key: "watchlist", label: "自选池", hint: "盯自己的票", icon: "M12 3l2.7 5.9 6.3.7-4.7 4.3 1.3 6.3L12 17l-5.6 3.2 1.3-6.3L3 9.6l6.3-.7z" },
  { key: "stock", label: "个股详情", hint: "K线 / 指标 / 信号", icon: "M4 19V9m4 10V5m4 14v-7m4 7V8m4 11v-4" },
  { key: "scanner", label: "选股器", hint: "条件筛选 + 形态确认", icon: "M3 5h18l-7 8v6l-4 2v-8z" },
  { key: "backtest", label: "策略回测", hint: "A股约束 + 样本外", icon: "M3 12a9 9 0 1 1 3 6.7M3 12l4 3M12 7v5l3 2" },
  { key: "timing", label: "择时", hint: "情绪温度 / 多策略", icon: "M12 21a9 9 0 1 1 9-9M12 12l5-5" },
  { key: "diag", label: "诊断", hint: "数据源 / 版本 / 边界", icon: "M12 8v5m0 3.5v.5M10.3 3.9L2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" },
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

/** 更新检查：启动后查一次，有新版给出明确按钮，不静默改用户机器。 */
function useUpdater() {
  const [info, setInfo] = useState<{ version: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    (async () => {
      try {
        const { check } = await import("@tauri-apps/plugin-updater");
        const { getVersion } = await import("@tauri-apps/api/app");
        const cur = await getVersion();
        const upd = await check();
        // 插件只给 available，不给"差多少"。装的就是最新版却弹"有更新"，
        // 用户点进去又被告知"已是最新" —— 这种横幅比不弹更糟，所以自己再比一次版本号。
        if (upd?.available && upd.version !== cur) setInfo({ version: upd.version });
      } catch (e) {
        setMsg(`更新检查失败：${String(e)}`);
      }
    })();
  }, []);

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
      setMsg(`更新失败：${String(e)}`);
    } finally {
      setBusy(false);
    }
  }, []);

  return { info, busy, msg, install };
}

export default function App() {
  const { health, ready, version } = useServerHealth();
  const { info, busy, msg, install } = useUpdater();
  // 支持 ?view=stock&symbol=600519 直达（截图验收 / 排障用）
  const boot = (() => {
    const p = new URLSearchParams(window.location.search);
    const v = p.get("view") as ViewKey | null;
    return {
      view: (v && NAV.some((n) => n.key === v) ? v : "overview") as ViewKey,
      symbol: p.get("symbol") || "600519",
    };
  })();
  const [view, setView] = useState<ViewKey>(boot.view);
  const [symbol, setSymbol] = useState(boot.symbol);
  const [toast, setToast] = useState<{ text: string; tone: "ok" | "warn" } | null>(null);

  const [q, setQ] = useState("");
  const [hits, setHits] = useState<SnapshotRow[]>([]);
  const [openSearch, setOpenSearch] = useState(false);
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

  // 搜索防抖：1 个字符起搜，避免每敲一下就拉全市场
  useEffect(() => {
    const t = q.trim();
    if (!t) { setHits([]); return; }
    const id = window.setTimeout(async () => {
      try {
        const r = await api.search(t, 12);
        setHits(r.rows);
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
          {NAV.map((n) => (
            <button
              key={n.key}
              className={view === n.key ? "nav-item active" : "nav-item"}
              onClick={() => setView(n.key)}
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
              className="search"
              value={q}
              placeholder="搜索代码或名称，回车直达（如 600519 / 茅台 / 510300）"
              onChange={(e) => setQ(e.target.value)}
              onFocus={() => hits.length && setOpenSearch(true)}
              onBlur={() => window.setTimeout(() => setOpenSearch(false), 150)}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                const t = q.trim();
                if (/^(\d{6}|(sh|sz|bj)\d{6})$/i.test(t)) goStock(t);
                else if (hits[0]) goStock(hits[0].code);
              }}
            />
            {openSearch && hits.length ? (
              <div className="search-drop">
                {hits.map((h) => (
                  <button key={h.code} className="search-hit" onMouseDown={() => goStock(h.code)}>
                    <span className="hit-name">{h.name}</span>
                    <span className="hit-code">{h.code}</span>
                    <span className={`hit-pct ${(h.change_pct ?? 0) >= 0 ? "up" : "down"}`}>
                      {h.change_pct === null ? "—"
                        : `${h.change_pct > 0 ? "+" : ""}${h.change_pct.toFixed(2)}%`}
                    </span>
                    <span className="hit-price">{h.price === null ? "—" : h.price.toFixed(2)}</span>
                  </button>
                ))}
              </div>
            ) : null}
            {openSearch && !hits.length && q.trim() ? (
              <div className="search-drop">
                <div className="search-empty">没有匹配" {q} "的股票</div>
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
          {view === "overview" ? <OverviewView onPick={goStock} /> : null}
          {view === "watchlist" ? <WatchlistView onPick={goStock} notify={notify} /> : null}
          {view === "stock" ? (
            <StockView
              symbol={symbol}
              onPick={goStock}
              onBacktest={(s) => { setSymbol(s); setView("backtest"); }}
              notify={notify}
            />
          ) : null}
          {view === "scanner" ? <ScannerView onPick={goStock} /> : null}
          {view === "backtest" ? <BacktestView symbol={symbol} onPick={goStock} /> : null}
          {view === "timing" ? <TimingView /> : null}
          {view === "diag" ? (
            <DiagnosticsView appVersion={appVersion} updateSlot={
              info ? (
                <div className="note-bar">
                  发现新版本 v{info.version}
                  <button className="btn sm" onClick={install} disabled={busy}>
                    {busy ? "处理中…" : "下载并重启更新"}
                  </button>
                </div>
              ) : null
            } />
          ) : null}
        </main>
      </div>

      {toast ? <div className={`toast ${toast.tone}`}>{toast.text}</div> : null}
    </div>
  );
}
