import { useCallback, useEffect, useState } from "react";
import { api, type FlowBoard } from "../api";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pctPlain } from "../lib/format";

function SideCard({
  label, net, pending, remain, threshold, date,
}: {
  label: string; net: number | null; pending: boolean;
  remain: number | null; threshold: number | null; date: string | null;
}) {
  return (
    <div className="mini">
      <div className="mini-label">{label}</div>
      <div className={`mini-value num ${net === null ? "null" : net > 0 ? "up" : "down"}`}>
        {/* 单位换算：源给的是万元 */}
        {net === null ? "未更新" : money(net * 1e4)}
      </div>
      <div className="tiny muted">
        {pending ? "该时段无数据（休市/未开盘）"
          : remain !== null && threshold ? `余额 ${fmt(remain / 1e4, 1)} 亿 / 额度 ${fmt(threshold / 1e4, 0)} 亿`
          : date ?? ""}
      </div>
    </div>
  );
}

export function FlowView({ onPick }: { onPick: (s: string) => void }) {
  const [data, setData] = useState<FlowBoard | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [etf, setEtf] = useState<{ rows: Record<string, unknown>[]; note: string } | null>(null);

  const load = useCallback(async () => {
    setErr(null);
    try {
      setData(await api.flowBoard(20));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
    try {
      setEtf(await api.flowEtf());
    } catch {
      setEtf(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (err && !data) return <ErrorBox error={err} onRetry={load} />;
  if (!data) return <Loading text="正在取北向 / 龙虎榜 / 大宗 / 调研…" />;

  const nb = data.northbound;
  const bb = data.billboard;
  const bt = data.block_trade;
  const os = data.org_survey;

  return (
    <div className="stack">
      <div className="note-bar">
        资金面回答「谁在买」。四块都是<b>可验证的公开数据</b>：
        沪深股通净流入、龙虎榜机构席位、大宗交易折溢价、机构调研记录。
        点任意一行进个股详情。
      </div>

      {/* ---------------- 北向 ---------------- */}
      <Panel title="沪深股通（北向）" extra={
        nb?.error ? <Badge tone="warn">取数失败</Badge>
          : <span className="muted tiny">{nb?.source ?? "—"} · {nb?.rows?.[0]?.date ?? ""}</span>
      }>
        {nb?.error ? <ErrorBox error={nb.error} onRetry={load} /> : (
          <>
            <div className="mini-grid">
              {(nb?.rows ?? []).map((r) => (
                <SideCard key={r.key} label={r.label} net={r.net_in} pending={r.pending}
                  remain={r.remain} threshold={r.threshold} date={r.date} />
              ))}
              <div className="mini">
                <div className="mini-label">北向合计</div>
                <div className={`mini-value num ${nb?.north_total === null || nb?.north_total === undefined
                  ? "null" : nb.north_total > 0 ? "up" : "down"}`}>
                  {nb?.north_total === null || nb?.north_total === undefined
                    ? "未更新" : money(nb.north_total * 1e4)}
                </div>
                <div className="tiny muted">沪股通 + 深股通</div>
              </div>
            </div>
            <div className="honest mt12">{nb?.note ?? ""}</div>
          </>
        )}
      </Panel>

      {/* ---------------- 龙虎榜 ---------------- */}
      <Panel title="龙虎榜（机构席位）" className="span-7" dense extra={
        <span className="muted tiny">{bb?.date ?? ""} · 净买额降序</span>
      }>
        {bb?.error ? <div style={{ padding: 12 }}><ErrorBox error={bb.error} /></div> :
          !bb?.rows?.length ? <Empty>当日无龙虎榜数据</Empty> : (
            <div className="scroll-y">
              <table className="tbl">
                <thead>
                  <tr><th>标的</th><th>收盘</th><th>涨幅</th><th>净买额</th>
                    <th>成交额</th><th>占成交</th><th>换手</th><th>机构</th></tr>
                </thead>
                <tbody>
                  {bb.rows.map((r) => (
                    <tr key={`${r.code}-${r.date}`} className="clickable"
                      onClick={() => onPick(r.code)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code}</div>
                      </td>
                      <td className="num">{fmt(r.close)}</td>
                      <td><Chg value={r.change_pct} /></td>
                      <td className={`num ${(r.net_buy ?? 0) >= 0 ? "up" : "down"}`}>{money(r.net_buy)}</td>
                      <td className="num muted">{money(r.deal_amt)}</td>
                      <td className="num muted">{r.amount_ratio === null ? "—" : pctPlain(r.amount_ratio, 1)}</td>
                      <td className="num muted">{r.turnover === null ? "—" : pctPlain(r.turnover, 1)}</td>
                      <td>{r.institution ? <Badge tone="warn">有</Badge> : <span className="muted">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Panel>

      {/* ---------------- 大宗 ---------------- */}
      <Panel title="大宗交易（折溢价）" className="span-5" dense extra={
        <span className="muted tiny">折价多为减持，溢价多为抢筹</span>
      }>
        {bt?.error ? <div style={{ padding: 12 }}><ErrorBox error={bt.error} /></div> :
          !bt?.rows?.length ? <Empty>当日无大宗交易</Empty> : (
            <div className="scroll-y">
              <table className="tbl">
                <thead><tr><th>标的</th><th>成交价</th><th>折溢价</th><th>金额</th></tr></thead>
                <tbody>
                  {bt.rows.map((r, i) => (
                    <tr key={`${r.code}-${r.date}-${i}`} className="clickable" onClick={() => onPick(r.code)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code}</div>
                      </td>
                      <td className="num">{fmt(r.price, 3)}</td>
                      <td><Chg value={r.premium === null ? null : r.premium * 100} /></td>
                      <td className="num muted">{money(r.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Panel>

      {/* ---------------- 机构调研 ---------------- */}
      <Panel title="机构调研" className="span-6" dense extra={
        <span className="muted tiny">{os?.date ?? ""}</span>
      }>
        {os?.error ? <div style={{ padding: 12 }}><ErrorBox error={os.error} /></div> :
          !os?.rows?.length ? <Empty>近期无调研记录</Empty> : (
            <div className="scroll-y">
              <table className="tbl">
                <thead><tr><th>标的</th><th>调研机构</th><th>日期</th></tr></thead>
                <tbody>
                  {os.rows.map((r, i) => (
                    <tr key={`${r.code}-${r.org}-${i}`} className="clickable" onClick={() => onPick(r.code)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code}</div>
                      </td>
                      <td className="muted" style={{ textAlign: "left" }}>{r.org ?? "—"}</td>
                      <td className="muted tiny">{r.date}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Panel>

      {/* ---------------- 国家队（诚实边界） ---------------- */}
      <Panel title="国家队资金：能看什么、不能看什么" className="span-6">
        <div className="honest">
          <b>没有实时公开接口。</b>汇金、证金、社保的持仓只能在<b>定期报告</b>的十大股东里看到，
          滞后一个季度。市场上所谓的「国家队今日净流入 XX 亿」，绝大多数是拿宽基 ETF
          份额变动做的推测，不是官方数据。
        </div>
        <div className="mt12">
          <div className="muted tiny" style={{ marginBottom: 6 }}>
            可验证的两条路径：
          </div>
          <ol className="notes">
            <li><b>宽基 ETF 的规模/成交变化</b> —— 汇金增持的公开路径就是申购 510300 / 510050 / 159919，
              份额变化会在 T+1 反映到基金规模上（下方代理指标）。</li>
            <li><b>十大股东里的国家队席位</b> —— 个股详情页可查最近一期披露，
              含「中央汇金 / 中国证券金融 / 社保基金 / 国新投资」等关键词的席位会被标出。</li>
          </ol>
        </div>
        {etf?.rows?.length ? (
          <table className="tbl metric-tbl mt12">
            <thead><tr><th>宽基 ETF</th><th>最新价</th><th>近1月</th><th>近3月</th><th>成交额</th></tr></thead>
            <tbody>
              {etf.rows.map((r, i) => (
                <tr key={i}>
                  <td>{String(r.name ?? r.code ?? "—")}</td>
                  <td className="num">{fmt(r.latest as number | null, 3)}</td>
                  <td><Chg value={r.ret_1m === null || r.ret_1m === undefined ? null : (r.ret_1m as number) * 100} /></td>
                  <td><Chg value={r.ret_3m === null || r.ret_3m === undefined ? null : (r.ret_3m as number) * 100} /></td>
                  <td className="num muted">{money(r.amount as number | null)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        <div className="muted tiny mt8">{etf?.note ?? ""}</div>
      </Panel>

      {/* ---------------- 使用提示 ---------------- */}
      <Panel title="怎么用这页" className="span-12">
        <div className="mini-grid">
          <Stat label="龙虎榜" value="看谁在被抢" hint="机构专用席位买入 = 有真实资金，不是游资对倒" />
          <Stat label="大宗折价" value="看谁在出货" hint="连续大幅折价成交，多半是大股东减持通道" />
          <Stat label="机构调研" value="看谁被关注" hint="调研不等于买入，但密集调研往往先于建仓" />
          <Stat label="北向" value="看外资方向" hint="2024 年起无盘中实时值，只有收盘值" />
        </div>
      </Panel>
    </div>
  );
}
