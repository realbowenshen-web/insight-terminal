import { useCallback, useEffect, useState } from "react";
import { api, API_BASE, type DiagnosticCheck } from "../api";
import { Badge, Empty, ErrorBox, Loading, Panel } from "../components/ui";
import { clock } from "../lib/format";

export function DiagnosticsView({
  appVersion, updateSlot,
}: {
  appVersion: string | null;
  updateSlot?: React.ReactNode;
}) {
  const [checks, setChecks] = useState<DiagnosticCheck[] | null>(null);
  const [meta, setMeta] = useState<{ version: string; db: string; as_of: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);

  const run = useCallback(async () => {
    setBusy(true);
    try {
      const d = await api.diagnostics();
      setChecks(d.checks);
      setMeta({ version: d.version, db: d.db, as_of: d.as_of });
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setChecks(null);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { void run(); }, [run]);

  return (
    <div className="stack">
      <Panel title="版本与数据位置">
        <div className="kv-grid">
          <div><span className="muted">本机服务</span><b className="num">{API_BASE}</b></div>
          <div><span className="muted">服务版本</span><b className="num">{meta?.version ?? "—"}</b></div>
          <div><span className="muted">应用版本</span><b className="num">{appVersion ?? "—"}</b></div>
          <div className="wide"><span className="muted">数据文件</span>
            <b className="num mono">{meta?.db ?? "—"}</b></div>
          <div><span className="muted">自检时间</span><b className="num">{clock(meta?.as_of)}</b></div>
        </div>
        <div className="form-actions">
          <button className="btn" onClick={run} disabled={busy}>
            {busy ? "自检中…（全市场一次要拉几十页，约 1~3 秒）" : "重新自检"}
          </button>
        </div>
        {updateSlot}
      </Panel>

      <Panel title="数据源连通性">
        {err ? <ErrorBox error={err} onRetry={run} /> : null}
        {!checks && busy ? <Loading text="正在逐项打数据源…" /> : null}
        {checks ? (
          <table className="tbl">
            <thead>
              <tr><th>检查项</th><th>结果</th><th>耗时</th><th>详情</th><th>错误</th></tr>
            </thead>
            <tbody>
              {checks.map((c) => (
                <tr key={c.name}>
                  <td>{c.name}</td>
                  <td>{c.ok ? <Badge tone="up">正常</Badge> : <Badge tone="down">失败</Badge>}</td>
                  <td className="num muted">{c.ms} ms</td>
                  <td className="muted">
                    {c.detail
                      ? Object.entries(c.detail).map(([k, v]) => `${k} ${String(v)}`).join(" · ")
                      : "—"}
                  </td>
                  <td className="err-cell">{c.error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        {checks && checks.length === 0 ? <Empty>没有可执行的检查项。</Empty> : null}
      </Panel>

      <Panel title="口径与边界（写死在这里，免得以后又忘）">
        <ul className="notes">
          <li><b>缺数据就是缺</b>：取不到一律显示「—」，绝不补 0。</li>
          <li><b>同屏同源</b>：总览页的涨跌家数与涨跌幅榜来自同一份全市场快照，不各拉一次。</li>
          <li><b>截断可见</b>：日K 只显示最近 N 根时，会写明"库中共 M 根"。</li>
          <li><b>回测保守</b>：信号收盘产生、次日开盘成交；一字板不成交；T+1；
            佣金/印花税/过户费/滑点全部计入；同时给样本外成绩。</li>
          <li><b>指标不猜</b>：窗口不足一律 null，图上断开。</li>
          <li><b>板块兜底</b>：东财列表端点被拒时自动切新浪；此时量比/主力净流入/行业为空，
            选股页会标出被跳过的条件。</li>
        </ul>
      </Panel>
    </div>
  );
}
