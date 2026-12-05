import { useCallback, useEffect, useState } from "react";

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

export default function App() {
  const [health, setHealth] = useState<string>("连接服务中…");
  const [symbol, setSymbol] = useState("600519");
  const [data, setData] = useState<KlineResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    fetch(`${SERVER}/health`)
      .then((r) => r.json())
      .then((h) => setHealth(`服务正常 · v${h.version}`))
      .catch(() => setHealth("本机服务未启动（insight-server sidecar）"));
  }, []);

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
        <span className={health.startsWith("服务正常") ? "ok" : "bad"}>{health}</span>
      </header>

      <section className="bar">
        <input
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          placeholder="代码，如 600519 / sh600519"
          onKeyDown={(e) => e.key === "Enter" && load(symbol)}
        />
        <button disabled={loading} onClick={() => load(symbol)}>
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
