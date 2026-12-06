import { useCallback, useEffect, useState } from "react";
import {
  api, type OptionChain, type OptionChainRow, type OptionLeg,
} from "../api";
import { Badge, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pct, trendClass } from "../lib/format";

/** 期权 T 型报价。
 *
 * 源方那几列是定点整数：价格 ÷10000、行权价 ÷1000、涨跌幅 ÷100，
 * 后端已换算好，这里只负责显示。IV 与希腊字母源方没给，表里明确写
 * 「源方未提供」，不自己反解一个看起来专业的数出来。
 */
export function OptionsView({ onPick }: { onPick: (s: string) => void }) {
  const [underlyings, setUnderlyings] = useState<{ code: string; name: string }[]>([]);
  const [code, setCode] = useState("510050");
  const [data, setData] = useState<OptionChain | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [month, setMonth] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.optionUnderlyings();
        setUnderlyings(r.rows);
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    })();
  }, []);

  const load = useCallback(async (c: string) => {
    setBusy(true); setErr(null); setData(null);
    try {
      const r = await api.optionChain(c);
      setData(r);
      setMonth(r.front_month ?? r.months[0] ?? null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { void load(code); }, [code, load]);

  const st = data?.stats;
  const rows: OptionChainRow[] = (data?.chain ?? []).filter(
    (r) => !month || r.month === month);

  return (
    <div className="stack">
      <Panel title="ETF 期权" extra={
        <span className="muted tiny">认沽认购比 / 最痛点位 / T 型报价</span>
      }>
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          {underlyings.map((u) => (
            <button key={u.code}
              className={u.code === code ? "btn sm" : "btn ghost sm"}
              onClick={() => setCode(u.code)}>
              {u.name} <span className="muted tiny">{u.code}</span>
            </button>
          ))}
          <button className="btn ghost sm" onClick={() => void load(code)} disabled={busy}>
            {busy ? "取数中…" : "刷新"}
          </button>
        </div>
        <div className="tiny muted mt8">
          标的均为交易所已挂期权的产品；点标的名可进基金详情看净值与持仓。
          <button className="link-btn" onClick={() => onPick(code)}>看 {code} 详情</button>
        </div>
        {err ? <ErrorBox error={err} onRetry={() => void load(code)} /> : null}
      </Panel>

      {busy && !data ? <Loading text="正在取认购/认沽两条链…" /> : null}

      {data && st ? (
        <>
          <Panel title={`${data.underlying_name} · 期权概览`} extra={
            <span className="muted tiny">源 {data.source} · {data.as_of?.slice(11, 19)}</span>
          }>
            <div className="stat-row">
              <Stat label="标的现价" value={fmt(data.spot, 3)} />
              <Stat label="PCR（持仓量）" value={fmt(st.pcr_oi, 3)}
                tone={st.pcr_oi === null ? "" : st.pcr_oi > 1 ? "down" : "up"}
                hint="认沽持仓 ÷ 认购持仓，>1 看跌头寸更重" />
              <Stat label="平值行权价" value={fmt(st.atm_strike, 3)} />
              <Stat label={`最痛点位（${st.max_pain_month ?? "近月"}）`}
                value={fmt(st.max_pain, 3)} hint="持仓加权的买方总内在价值最小处" />
              <Stat label="合约数" value={fmt(st.contracts, 0)} />
            </div>
            <div className="honest mt8">
              {(data.notes ?? []).map((n, i) => <div key={i}>{n}</div>)}
            </div>
          </Panel>

          <Panel title="T 型报价" extra={
            <div className="row" style={{ gap: 6 }}>
              {data.months.map((m) => (
                <button key={m}
                  className={m === month ? "btn sm" : "btn ghost sm"}
                  onClick={() => setMonth(m)}>{m}</button>
              ))}
            </div>
          }>
            {rows.length === 0 ? <Empty>这个月份没有合约。</Empty> : (
              <div className="tbl-scroll">
                <table className="tbl">
                  <thead>
                    <tr>
                      <th colSpan={5} style={{ textAlign: "center" }}>认购</th>
                      <th style={{ textAlign: "center" }}>行权价</th>
                      <th colSpan={5} style={{ textAlign: "center" }}>认沽</th>
                    </tr>
                    <tr>
                      <th>代码</th><th>最新</th><th>涨跌</th><th>持仓</th><th>虚实</th>
                      <th>K</th>
                      <th>虚实</th><th>持仓</th><th>涨跌</th><th>最新</th><th>代码</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={`${r.month}-${r.strike}`}>
                        <LegCells leg={r.call} side="call" />
                        <td className="num"
                          style={{ fontWeight: st.atm_strike === r.strike ? 700 : 400 }}>
                          {fmt(r.strike, 3)}
                          {st.atm_strike === r.strike ? <Badge tone="info">平值</Badge> : null}
                          {st.max_pain === r.strike ? <Badge tone="warn">痛点</Badge> : null}
                        </td>
                        <LegCells leg={r.put} side="put" />
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="honest mt8">
              隐含波动率与希腊字母源方未提供，本平台不自行反解。
              认购 <code>spt=9</code> / 认沽 <code>spt=10</code> 两条链分别取，
              价格/行权价/涨跌幅三种定点除数已分别换算。
            </div>
          </Panel>
        </>
      ) : null}
    </div>
  );
}

/** T 型报价一侧的 5 列。认购与认沽的排列顺序相反，让行权价居中对齐。 */
function LegCells({ leg, side }: { leg: OptionLeg | null; side: "call" | "put" }) {
  if (!leg) {
    return <><td className="null">—</td><td className="null">—</td><td className="null">—</td>
      <td className="null">—</td><td className="null">—</td></>;
  }
  const mny = leg.moneyness === "itm" ? "实值" : leg.moneyness === "otm" ? "虚值"
    : leg.moneyness === "atm" ? "平值" : "—";
  const cells = [
    <td key="code" className="num muted tiny">{leg.code}</td>,
    <td key="price" className="num">{fmt(leg.price, 4)}</td>,
    <td key="chg" className={`num ${trendClass(leg.change_pct)}`}>{pct(leg.change_pct, 2)}</td>,
    <td key="oi" className="num">{leg.open_interest === null ? "—" : fmt(leg.open_interest, 0)}</td>,
    <td key="mny" className="tiny muted">{mny}</td>,
  ];
  return <>{side === "call" ? cells : [...cells].reverse()}</>;
}
