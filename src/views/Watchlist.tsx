import { useCallback, useEffect, useState } from "react";
import { api, type WatchRow } from "../api";
import { Chg, Empty, ErrorBox, Loading, Panel } from "../components/ui";
import { fmt, money } from "../lib/format";

export function WatchlistView({
  onPick, notify,
}: {
  onPick: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [rows, setRows] = useState<WatchRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [quoteErr, setQuoteErr] = useState<string | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await api.watchlist();
      setRows(d.rows);
      setQuoteErr(d.quote_error);
      setMissing(d.missing);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(() => void load(), 30_000);
    return () => clearInterval(t);
  }, [load]);

  const add = async () => {
    const v = code.trim();
    if (!v) return;
    setBusy(true);
    try {
      const r = await api.watchAdd(v);
      notify(r.already ? `${v} 已在自选池` : `已加入 ${r.name ?? v}`, "ok");
      setCode("");
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    } finally {
      setBusy(false);
    }
  };

  const del = async (c: string) => {
    try {
      await api.watchDel(c);
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  return (
    <div className="stack">
      <Panel
        title="自选池"
        extra={<span className="muted tiny">每 30 秒自动刷新报价</span>}
      >
        <div className="add-row">
          <input
            value={code}
            placeholder="输入 6 位代码，如 600519 / 000001 / 510300"
            onChange={(e) => setCode(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void add(); }}
          />
          <button className="btn" onClick={add} disabled={busy || !code.trim()}>
            加入
          </button>
          <button className="btn ghost" onClick={() => void load()}>刷新报价</button>
        </div>
        <ErrorBox error={err} onRetry={load} />
        {quoteErr ? (
          <div className="warn-bar">
            批量报价取不到（{quoteErr}）。列表仍显示已保存的标的，价格列留空 —— 不补 0。
          </div>
        ) : null}
        {missing.length ? (
          <div className="warn-bar">
            源未返回这些代码的报价：{missing.join("、")}
          </div>
        ) : null}
      </Panel>

      {rows === null ? <Loading /> : rows.length === 0 ? (
        <Empty>
          自选池是空的。在上面输入代码加入，或在「总览 / 选股 / 个股」页点任意一行进来后加入。
        </Empty>
      ) : (
        <Panel dense>
          <table className="tbl">
            <thead>
              <tr>
                <th>股票</th><th>现价</th><th>涨跌</th><th>涨幅</th>
                <th>换手</th><th>量比</th><th>市盈率</th>
                <th>成交额</th><th>主力净流入</th><th>加入时间</th><th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => onPick(r.code)}>
                  <td>
                    <div className="cell-name">{r.name ?? r.code}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price)}</td>
                  <td className={`num ${(r.change ?? 0) > 0 ? "up" : (r.change ?? 0) < 0 ? "down" : ""}`}>
                    {r.change === null ? "—" : `${r.change > 0 ? "+" : ""}${fmt(r.change)}`}
                  </td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">
                    {r.turnover === null ? "—" : `${fmt(r.turnover)}%`}</td>
                  <td className="num muted">{fmt(r.volume_ratio)}</td>
                  <td className="num muted">{fmt(r.pe)}</td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="num muted">{money(r.main_inflow)}</td>
                  <td className="muted tiny">{r.added_at.slice(0, 10)}</td>
                  <td>
                    <button
                      className="link-btn danger"
                      onClick={(e) => { e.stopPropagation(); void del(r.code); }}
                    >
                      移除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}

      <div className="muted tiny">
        自选池存在本机 DuckDB（不联网、不上传）；点任意一行进入个股详情。
      </div>
    </div>
  );
}
