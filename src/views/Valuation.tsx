import { useCallback, useEffect, useState } from "react";
import {
  api, type BondYield, type IndexValuationList, type SpreadResult,
} from "../api";
import { LineChart } from "../components/Charts";
import { Badge, Empty, ErrorBox, Loading, Panel, Segmented, Stat } from "../components/ui";
import { fmt, pctPlain } from "../lib/format";

function gradeTone(g: string | null): "up" | "down" | "warn" | "info" | "" {
  if (!g) return "";
  if (g === "低估") return "down";      // 绿=便宜（与"跌绿"一致的方向感）
  if (g === "偏低") return "down";
  if (g === "中性") return "info";
  if (g === "偏高") return "warn";
  return "up";
}

const GRADES = [
  { value: "all", label: "全部" },
  { value: "低估", label: "低估" },
  { value: "偏低", label: "偏低" },
  { value: "中性", label: "中性" },
  { value: "偏高", label: "偏高" },
  { value: "高估", label: "高估" },
];

export function ValuationView() {
  const [idx, setIdx] = useState<IndexValuationList | null>(null);
  const [idxErr, setIdxErr] = useState<string | null>(null);
  const [spread, setSpread] = useState<SpreadResult | null>(null);
  const [spreadErr, setSpreadErr] = useState<string | null>(null);
  const [yield_, setYield] = useState<BondYield | null>(null);
  const [yieldErr, setYieldErr] = useState<string | null>(null);
  const [grade, setGrade] = useState("all");

  const load = useCallback(async () => {
    setIdxErr(null); setSpreadErr(null); setYieldErr(null);
    try { setIdx(await api.valIndices(120)); }
    catch (e) { setIdxErr(e instanceof Error ? e.message : String(e)); }
    try { setSpread(await api.valSpread()); }
    catch (e) { setSpreadErr(e instanceof Error ? e.message : String(e)); }
    try { setYield(await api.bondYield(120)); }
    catch (e) { setYieldErr(e instanceof Error ? e.message : String(e)); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const items = (idx?.items ?? []).filter((x) => grade === "all" || x.grade === grade);

  return (
    <div className="stack">
      <div className="note-bar">
        估值分位回答「现在贵不贵」：<b>同一只指数在自己历史里的位置</b>，
        比 PE 绝对值可比得多（PE 15 对银行是贵、对科技是白菜）。
        0% = 历史最便宜，100% = 历史最贵。
      </div>

      {/* ---------------- 股债性价比 ---------------- */}
      <Panel title="股债性价比（ERP = 1/PE − 10Y 国债）" className="span-7"
        extra={spread ? <span className="muted tiny">
          10Y 国债 {spread.bond_10y === null ? "—" : pctPlain(spread.bond_10y)} · {spread.bond_date}
        </span> : null}>
        {spreadErr ? <ErrorBox error={spreadErr} onRetry={load} /> :
          !spread ? <Loading /> : (
            <>
              <table className="tbl metric-tbl">
                <thead>
                  <tr><th>指数</th><th>PE</th><th>盈利收益率</th><th>ERP</th><th>PE 分位</th><th>判定</th></tr>
                </thead>
                <tbody>
                  {spread.rows.map((r) => (
                    <tr key={r.code}>
                      <td>{r.name ?? r.code}</td>
                      <td className="num">{fmt(r.pe)}</td>
                      <td className="num muted">
                        {r.earnings_yield === null || r.earnings_yield === undefined
                          ? "—" : pctPlain(r.earnings_yield * 100)}
                      </td>
                      <td className={`num ${(r.erp ?? 0) > 0 ? "up" : "down"}`}>
                        {r.erp === null ? "—" : pctPlain(r.erp * 100)}
                      </td>
                      <td className="num muted">
                        {r.pe_percentile === null ? "—" : pctPlain(r.pe_percentile * 100, 0)}
                      </td>
                      <td><Badge tone={gradeTone(r.grade)}>{r.grade ?? "—"}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="honest mt12">
                ERP 越高，股票相对债券越便宜。它<b>不是择时信号</b>，是仓位倾向的参考：
                ERP 处于历史高位时，长期资金往股票偏的胜率更高。
                亏损股（PE≤0）不给 ERP —— 负的盈利收益率算出来的数没有经济含义。
              </div>
            </>
          )}
      </Panel>

      {/* ---------------- 国债 ---------------- */}
      <Panel title="国债收益率曲线" className="span-5"
        extra={yield_ ? <span className="muted tiny">{yield_.date}</span> : null}>
        {yieldErr ? <ErrorBox error={yieldErr} onRetry={load} /> :
          !yield_ ? <Loading /> : (
            <>
              <table className="tbl metric-tbl">
                <thead><tr><th>期限</th><th>中国</th><th>美国</th><th>中美利差</th></tr></thead>
                <tbody>
                  {(["2y", "5y", "10y", "30y"] as const).map((k) => (
                    <tr key={k}>
                      <td>{k.toUpperCase()}</td>
                      <td className="num">{yield_.cn[k] === null ? "—" : pctPlain(yield_.cn[k])}</td>
                      <td className="num muted">{yield_.us[k] === null ? "—" : pctPlain(yield_.us[k])}</td>
                      <td className="num muted">
                        {yield_.cn[k] === null || yield_.us[k] === null
                          ? "—" : `${((yield_.cn[k] as number) - (yield_.us[k] as number)).toFixed(2)} pp`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="mini-grid mt12" style={{ gridTemplateColumns: "repeat(2, 1fr)" }}>
                <Stat label="中国 10Y-2Y 期限利差"
                  value={yield_.cn_10y_minus_2y === null ? "—" : `${yield_.cn_10y_minus_2y.toFixed(2)} pp`}
                  hint="负值=倒挂，通常预示宽松" />
                <Stat label="中美 10Y 利差"
                  value={yield_.cn_us_10y_spread === null ? "—" : `${yield_.cn_us_10y_spread.toFixed(2)} pp`}
                  hint="负值=中国利率更低" />
              </div>
              <div className="mt12">
                <LineChart
                  points={yield_.history
                    .filter((h) => h["10y"] !== null)
                    .map((h) => ({ date: h.date, value: h["10y"] as number }))}
                  height={150} fmtY={(v) => `${v.toFixed(2)}%`} color="var(--warn)"
                />
              </div>
              <div className="muted tiny mt8">中国 10 年期国债收益率（近 120 个交易日）。</div>
            </>
          )}
      </Panel>

      {/* ---------------- 指数估值全景 ---------------- */}
      <Panel
        title="指数估值分位全景"
        extra={
          <div className="row gap8">
            {idx ? (
              <span className="muted tiny">
                {idx.total} 只 · 低估 {idx.distribution["低估"] ?? 0} ·
                高估 {idx.distribution["高估"] ?? 0}
              </span>
            ) : null}
            <Segmented options={GRADES} value={grade} onChange={setGrade} />
          </div>
        }
        dense
      >
        {idxErr ? <div style={{ padding: 12 }}><ErrorBox error={idxErr} onRetry={load} /></div> :
          !idx ? <div style={{ padding: 12 }}><Loading /></div> :
          items.length === 0 ? <Empty>该分档下没有指数</Empty> : (
            <div className="scroll-y" style={{ maxHeight: 460 }}>
              <table className="tbl">
                <thead>
                  <tr><th>指数</th><th>PE</th><th>PE 分位</th><th>PB</th>
                    <th>PB 分位</th><th>股息率</th><th>判定</th></tr>
                </thead>
                <tbody>
                  {items.map((x) => (
                    <tr key={x.code}>
                      <td>
                        <div className="cell-name">{x.name}</div>
                        <div className="cell-code">{x.code}</div>
                      </td>
                      <td className="num">{fmt(x.pe)}</td>
                      <td className="num">
                        <div className="row gap8" style={{ justifyContent: "flex-end" }}>
                          <span>{x.pe_percentile === null ? "—" : pctPlain(x.pe_percentile * 100, 0)}</span>
                          <span className="pct-track" style={{ width: 54, margin: 0 }}>
                            <span className="pct-pin"
                              style={{ left: `${Math.max(0, Math.min(100, (x.pe_percentile ?? 0) * 100))}%` }} />
                          </span>
                        </div>
                      </td>
                      <td className="num muted">{fmt(x.pb)}</td>
                      <td className="num muted">
                        {x.pb_percentile === null ? "—" : pctPlain(x.pb_percentile * 100, 0)}
                      </td>
                      <td className="num muted">
                        {x.dividend_yield === null || x.dividend_yield === undefined
                          ? "—" : pctPlain(x.dividend_yield * 100)}
                      </td>
                      <td><Badge tone={gradeTone(x.grade)}>{x.grade ?? "—"}</Badge></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Panel>

      <div className="muted tiny">
        指数估值来自蛋卷（雪球）指数估值接口，分位口径是该指数<b>全部历史</b>；
        个股估值分位在个股详情页，用雪球 PE/PB 日序列算近 5 年分位。
        两套口径不同源，<b>不混算</b>。
      </div>

    </div>
  );
}
