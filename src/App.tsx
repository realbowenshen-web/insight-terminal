import { useCallback, useEffect, useRef, useState } from "react";

const SERVER = "http://127.0.0.1:17877";

type KlineResp = {
  symbol: string;
  total: number;
  returned: number;
  truncated: boolean;
  source: string | null;
  fetched: number | null;
  rows: {
    date: string;
    open: number | null;
    close: number | null;
    high: number | null;
    low: number | null;
    volume: number | null;
    amount: number | null;
  }[];
};

function Cell({ v }: { v: number | null }) {
  // 缺失如实显示 —，绝不补 0
  if (v === null || v === undefined) return <td className="null">—</td>;
  return <td>{v.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}</td>;
}

/** sidecar 启动需要 1~2 秒：轮询直到就绪，超时如实报未就绪，不假装正常。 */
function useServerHealth() {
  const [health, setHealth] = useState<string>("连接本机服务…");
  const [ready, setReady] = useState(false);
  const tries = useRef(0);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const r = await fetch(`${SERVER}/health`, { cache: "no-store" });
        const h = await r.json();
        if (!alive) return;
        setHealth(`服务正常 · v${h.version}`);
        setReady(true);
        return;
      } catch {
        if (!alive) return;
        tries.current += 1;
        if (tries.current >= 20) {
          setHealth("本机服务未启动（sidecar 未就绪，请查日志）");
          return;
        }
        setTimeout(tick, 500);
      }
    };
    void tick();
    return () => {
      alive = false;
    };
  }, []);

  return { health, ready };
}

/** 更新检查：启动后查一次，有新版给出明确按钮，不静默改用户机器。 */
function useUpdater() {
  const [info, setInfo] = useState<{ version: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    // 浏览器里跑（npm run dev 无 Tauri 环境）直接跳过
    if (!("__TAURI_INTERNALS__" in window)) return;
    (async () => {
      try {
        const { check } = await import("@tauri-apps/plugin-updater");
        const upd = await check();
        if (upd?.available) setInfo({ version: upd.version });
      } catch (e) {
        // 更新检查失败不该阻断主流程，但要让用户看得见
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
  const { health, ready } = useServerHealth();
  const { info, busy, msg, install } = useUpdater();
  const [symbol, setSymbol] = useState("600519");
  const [data, setData] = useState<KlineResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (sym: string) => {
    setLoading(true);
    setErr(null);
    try {
      const r = await fetch(
        `${SERVER}/api/kline/daily?symbol=${encodeURIComponent(sym)}&limit=250`,
      );
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `HTTP ${r.status}`);
      }
      setData(await r.json());
    } catch (e) {
      setErr(String(e));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  return (
    <main className="wrap">
      <header>
        <h1>洞见终端</h1>
        <span className={ready ? "ok" : "bad"}>{health}</span>
      </header>

      {info && (
        <div className="update">
          发现新版本 v{info.version}
          <button disabled={busy} onClick={install}>
            {busy ? "处理中…" : "下载并重启更新"}
          </button>
        </div>
      )}
      {msg && <p className="meta">{msg}</p>}

      <section className="bar">
        <input
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          placeholder="代码，如 600519 / sh600519"
          onKeyDown={(e) => e.key === "Enter" && load(symbol)}
        />
        <button disabled={loading || !ready} onClick={() => load(symbol)}>
          {loading ? "取数中…" : "查日K"}
        </button>
      </section>

      {err && <p className="err">{err}</p>}

      {data && (
        <section>
          <p className="meta">
            {data.symbol} · 来源 {data.source ?? "—"} · 共 {data.total} 根，
            本页显示最近 {data.returned} 根
            {data.truncated && <b>（已截断）</b>}
          </p>
          <table>
            <thead>
              <tr>
                <th>日期</th><th>开</th><th>收</th><th>高</th><th>低</th>
                <th>量</th><th>额</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.date}>
                  <td>{r.date}</td>
                  <Cell v={r.open} /><Cell v={r.close} /><Cell v={r.high} />
                  <Cell v={r.low} /><Cell v={r.volume} /><Cell v={r.amount} />
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </main>
  );
}
