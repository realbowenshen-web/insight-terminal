import { useCallback, useEffect, useState } from "react";
import { api, type Overview, type SectorRow } from "../api";
import { Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pctPlain } from "../lib/format";

function tempTone(t: number): string {
  if (t >= 75) return "up";
  if (t >= 60) return "warm";
  if (t >= 40) return "flat";
  if (t >= 25) return "cool";
  return "down";
}

/** 数据来源标签。兜底到新浪时字段会缺，必须让用户看见"这份数从哪来、缺了什么"，
 *  否则一串 "—" 只会被当成平台坏了。 */
function SrcTag({ blk }: { blk: { source: string | null; note: string | null } }) {
  const name = blk.source === "sina" ? "新浪"
    : blk.source === "eastmoney" ? "东财"
    : "未知";
  return (
    <span className={blk.source === "eastmoney" ? "muted tiny" : "warn tiny"}
      title={blk.note ?? ""}>
      源 {name}{blk.note ? " · 已降级" : ""}
    </span>
  );
}

function SectorList({ rows }: { rows: SectorRow[] }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.change_pct ?? 0)));
  return (
    <div className="sector-list">
      {rows.map((r) => {
        const v = r.change_pct ?? 0;
        return (
          <div className="sector-row" key={r.code}>
            <div className="sector-name" title={r.name}>{r.name}</div>
            <div className="sector-bar">
              <div
                className={`sector-fill ${v >= 0 ? "up-bg" : "down-bg"}`}
                style={{ width: `${Math.min(100, (Math.abs(v) / max) * 100)}%` }}
              />
            </div>
            <div className="sector-pct"><Chg value={r.change_pct} /></div>
            <div className="sector-leader" title={r.leader ?? ""}>
              {r.leader ?? "—"}
              <Chg value={r.leader_pct} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function OverviewView({
  onPick, onRefresh,
}: {
  onPick: (code: string) => void;
  onRefresh?: () => void;
}) {
  const [data, setData] = useState<Overview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const d = await api.overview();
      setData(d);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(() => void load(), 60_000);
    return () => clearInterval(t);
  }, [load]);

  if (!data && loading) return <Loading text="正在拉取全市场行情…" />;
  if (!data) return <ErrorBox error={err} onRetry={load} />;

  const b = data.breadth;
  const snap = data.snapshot;

  return (
    <div className="stack">
      <div className="toolbar">
        <div className="toolbar-left">
          <span className={`dot ${snap.complete ? "ok" : "warn"}`} />
          全市场 <b className="num">{snap.fetched}</b> 只
          <span className="muted">
            （源 {snap.source ?? "—"}，{snap.age_seconds ?? "—"} 秒前）
          </span>
          {!snap.complete ? (
            <span className="warn-text">
              快照不完整：源报 {snap.total} 只，缺 {snap.missing} 只
            </span>
          ) : null}
        </div>
        <div className="toolbar-right">
          <span className="muted">更新 {data.as_of.slice(11, 19)}</span>
          <button className="btn ghost sm" onClick={() => { void load(); onRefresh?.(); }}>
            刷新
          </button>
        </div>
      </div>

      {data.warning ? <div className="warn-bar">{data.warning}</div> : null}
      {snap.note ? <div className="note-bar">{snap.note}</div> : null}

      <Panel title="指数" className="span-12">
        {data.indices_error ? (
          <ErrorBox error={data.indices_error} onRetry={load} />
        ) : (
          <div className="index-strip">
            {(data.indices ?? []).map((x) => (
              <div className="index-card" key={x.code}>
                <div className="index-name">{x.name}</div>
                <div className={`index-price num ${(x.change_pct ?? 0) >= 0 ? "up" : "down"}`}>
                  {fmt(x.price)}
                </div>
                <div className="index-chg">
                  <Chg value={x.change_pct} />
                  <span className="muted num">
                    {x.change === null ? "" : (x.change > 0 ? "+" : "") + fmt(x.change)}
                  </span>
                </div>
                <div className="index-amt muted">成交 {money(x.amount)}</div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel
        title="市场情绪"
        className="span-5"
        extra={<span className="muted tiny">全市场快照实算，非第三方情绪值</span>}
      >
        {b ? (
          <>
            <div className="temp-head">
              <div className={`temp-value ${tempTone(b.temperature)}`}>
                {b.temperature.toFixed(1)}
              </div>
              <div className="temp-meta">
                <div className={`temp-state ${tempTone(b.temperature)}`}>{b.state}</div>
                <div className="muted tiny">0 冰点 · 50 中性 · 100 过热</div>
              </div>
            </div>
            <div className="temp-track">
              <div className="temp-zone z1" /><div className="temp-zone z2" />
              <div className="temp-zone z3" /><div className="temp-zone z4" />
              <div className="temp-zone z5" />
              <div className="temp-marker" style={{ left: `${Math.min(100, b.temperature)}%` }} />
            </div>
            <div className="temp-advice">{b.advice}</div>

            <div className="breadth-grid">
              <Stat label="上涨" value={b.breadth.up} tone="up" />
              <Stat label="下跌" value={b.breadth.down} tone="down" />
              <Stat label="平盘" value={b.breadth.flat} />
              <Stat label="涨停" value={b.breadth.limit_up} tone="up" />
              <Stat label="跌停" value={b.breadth.limit_down} tone="down" />
              <Stat label="两市成交" value={`${b.amount_in_yi.toFixed(0)} 亿`} />
            </div>

            <div className="ratio-bar" title={`上涨 ${b.breadth.up} / 有效 ${b.breadth.valid}`}>
              <div className="ratio-up"
                style={{ width: `${b.breadth.up_ratio * 100}%` }} />
            </div>
            <div className="ratio-legend">
              <span className="up">涨 {pctPlain(b.breadth.up_ratio * 100)}</span>
              <span className="down">跌 {pctPlain((1 - b.breadth.up_ratio) * 100)}</span>
              <span className="muted tiny">
                有效报价 {b.breadth.valid} 只（跌超 5% {b.breadth.down_5pct}）
              </span>
            </div>
          </>
        ) : (
          <ErrorBox error={data.breadth_error} onRetry={load} />
        )}
      </Panel>

      <Panel
        title="行业板块"
        className="span-7"
        extra={data.sectors_industry
          ? <SrcTag blk={data.sectors_industry} />
          : <span className="muted tiny">按涨跌幅排序</span>}
      >
        {data.sectors_industry ? (
          <SectorList rows={data.sectors_industry.rows} />
        ) : (
          <ErrorBox error={data.sectors_industry_error} onRetry={load} />
        )}
      </Panel>

      <Panel title="涨幅榜" className="span-6" dense>
        {data.gainers ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>涨幅</th><th>成交额</th><th>换手</th></tr>
            </thead>
            <tbody>
              {data.gainers.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => onPick(r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="num muted">{pctPlain(r.turnover)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.breadth_error} onRetry={load} />}
      </Panel>

      <Panel title="跌幅榜" className="span-6" dense>
        {data.losers ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>跌幅</th><th>成交额</th><th>换手</th></tr>
            </thead>
            <tbody>
              {data.losers.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => onPick(r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="num muted">{pctPlain(r.turnover)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.breadth_error} onRetry={load} />}
      </Panel>

      <Panel
        title="概念板块"
        className="span-6"
        extra={data.sectors_concept ? <SrcTag blk={data.sectors_concept} /> : null}
      >
        {data.sectors_concept ? (
          <SectorList rows={data.sectors_concept.rows} />
        ) : (
          <ErrorBox error={data.sectors_concept_error} onRetry={load} />
        )}
      </Panel>

      <Panel title="场内基金（ETF/LOF）" className="span-6" dense
        extra={data.funds ? <SrcTag blk={data.funds} /> : null}>
        {data.funds ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>涨幅</th><th>成交额</th></tr>
            </thead>
            <tbody>
              {data.funds.rows.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => onPick(r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price, 3)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.funds_error} onRetry={load} />}
      </Panel>

      {!data.gainers && !data.sectors_industry && !data.funds ? (
        <Empty>所有行情分块都取不到，请到「诊断」页逐项自检数据源。</Empty>
      ) : null}
    </div>
  );
}
