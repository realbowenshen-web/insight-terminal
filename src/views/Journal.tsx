import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Journal, type Trade } from "../api";
import { LineChart } from "../components/Charts";
import {
  Badge, Empty, ErrorBox, Loading, Panel, Segmented, Stat,
} from "../components/ui";
import { fmt, money, pct, pctPlain } from "../lib/format";

type Book = "real" | "paper";

const STRATEGY_HINTS = ["手动", "质量成长", "情绪底", "多策略投票", "定投"];

function todayLocal(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
}

const BLANK = {
  trade_date: todayLocal(), code: "", side: "buy" as "buy" | "sell",
  price: "", shares: "", fee: "", strategy: "", note: "",
};

/** 交易账本：从每一笔成交推出持仓、已实现盈亏与时间加权业绩曲线。 */
export function JournalPanel({
  onPick, onPickFund, notify,
}: {
  onPick: (symbol: string) => void;
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [book, setBook] = useState<Book>("real");
  const [data, setData] = useState<Journal | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState({ ...BLANK });
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (b: Book) => {
    setLoading(true);
    try {
      setData(await api.journal(b));
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(book); }, [book, load]);

  const add = async () => {
    const price = Number(form.price), shares = Number(form.shares);
    if (!form.code.trim() || !(price > 0) || !(shares > 0)) return;
    setBusy(true);
    try {
      await api.journalAdd({
        book, trade_date: form.trade_date, code: form.code.trim(),
        side: form.side, price, shares,
        fee: form.fee === "" ? 0 : Number(form.fee),
        strategy: form.strategy.trim() || null,
        note: form.note.trim() || null,
      });
      notify(`已记录 ${form.side === "buy" ? "买入" : "卖出"} ${form.code.trim()} ${shares}`,
        "ok");
      setForm({ ...BLANK, trade_date: form.trade_date });
      await load(book);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    } finally {
      setBusy(false);
    }
  };

  const del = async (t: Trade) => {
    try {
      await api.journalDelete(t.id, book);
      await load(book);
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const curve = useMemo(
    () => (data?.curve ?? []).map((c) => ({ date: c.date, value: c.value })), [data]);
  const bench = data?.benchmark;
  const hasBench = !bench?.error && (bench?.curve?.length ?? 0) > 1;
  const s = data?.summary;
  const canAdd = Boolean(form.code.trim()) && Number(form.price) > 0
    && Number(form.shares) > 0 && Boolean(form.trade_date);

  const head = (
    <div className="row between" style={{ marginBottom: 12 }}>
      <div>
        <div style={{ fontSize: 15, fontWeight: 600 }}>交易账本</div>
        <div className="muted tiny">
          每一笔成交决定持仓与成本；业绩曲线按时间加权计算，加仓不会把收益率摊薄。
        </div>
      </div>
      <Segmented
        options={[{ value: "real", label: "实盘" }, { value: "paper", label: "模拟" }]}
        value={book}
        onChange={(v) => setBook(v)}
      />
    </div>
  );

  return (
    <div className="stack">
      {head}

      <Panel
        title="记一笔成交"
        extra={<span className="muted tiny">卖出数量超过持仓会被当场拒绝，并说明差多少</span>}
      >
        <div className="add-row" style={{ flexWrap: "wrap" }}>
          <input style={{ flex: "0 1 130px" }} type="date" value={form.trade_date}
            onChange={(e) => setForm({ ...form, trade_date: e.target.value })} />
          <input style={{ flex: "2 1 200px" }} value={form.code}
            placeholder="代码：600519 / sh510300 / of000001"
            onChange={(e) => setForm({ ...form, code: e.target.value })} />
          <select className="minput" style={{ width: 82 }} value={form.side}
            onChange={(e) => setForm({ ...form, side: e.target.value as "buy" | "sell" })}>
            <option value="buy">买入</option>
            <option value="sell">卖出</option>
          </select>
          <input style={{ flex: "1 1 90px" }} value={form.price} placeholder="成交价"
            onChange={(e) => setForm({ ...form, price: e.target.value })} />
          <input style={{ flex: "1 1 90px" }} value={form.shares} placeholder="股数/份额"
            onChange={(e) => setForm({ ...form, shares: e.target.value })} />
          <input style={{ flex: "1 1 80px" }} value={form.fee} placeholder="费用"
            onChange={(e) => setForm({ ...form, fee: e.target.value })} />
          <input style={{ flex: "1 1 110px" }} value={form.strategy} placeholder="策略标签"
            list="journal-strategies"
            onChange={(e) => setForm({ ...form, strategy: e.target.value })} />
          <datalist id="journal-strategies">
            {STRATEGY_HINTS.map((x) => <option key={x} value={x} />)}
          </datalist>
          <button className="btn" onClick={add} disabled={busy || !canAdd}>
            记录
          </button>
        </div>
        <div className="muted tiny mt8">
          场外基金必须带 <b>of</b> 前缀（000001 是平安银行，of000001 是华夏成长混合）。
          费用填佣金 + 印花税合计，买入时计入成本、卖出时从收入里扣。
          策略标签用于统计「照这个做法到底赚不赚」，留空也行，会归到「未标注」。
        </div>
      </Panel>

      {loading && !data ? <Loading text="正在按成交流水重算账本…" /> : null}
      {!loading && !data ? <ErrorBox error={err} onRetry={() => void load(book)} /> : null}

      {data && data.trades.length === 0 ? (
        <Empty>
          {book === "real" ? "实盘" : "模拟"}账本还没有成交记录。记第一笔之后，
          这里会出现持仓成本、已实现盈亏和业绩曲线。
        </Empty>
      ) : null}

      {data && data.trades.length > 0 && s ? (
        <>
          <Panel
            title="账本总览"
            extra={<span className="muted tiny">
              {s.trades} 笔成交（买 {s.buys} / 卖 {s.sells}）· {data.as_of.slice(0, 19).replace("T", " ")}
            </span>}
          >
            <div className="mini-grid">
              <div className="mini">
                <div className="mini-label">总盈亏</div>
                <div className={`mini-value num ${(s.total_pnl ?? 0) >= 0 ? "up" : "down"}`}>
                  {s.total_pnl === null ? "—"
                    : `${s.total_pnl >= 0 ? "+" : ""}${money(s.total_pnl)}`}
                </div>
              </div>
              <div className="mini">
                <div className="mini-label">已实现</div>
                <div className={`mini-value num ${s.realized >= 0 ? "up" : "down"}`}>
                  {`${s.realized >= 0 ? "+" : ""}${money(s.realized)}`}
                </div>
              </div>
              <div className="mini">
                <div className="mini-label">浮动盈亏</div>
                <div className={`mini-value num ${(s.unrealized ?? 0) >= 0 ? "up" : "down"}`}>
                  {s.unrealized === null ? "—"
                    : `${s.unrealized >= 0 ? "+" : ""}${money(s.unrealized)}`}
                </div>
              </div>
              <div className="mini">
                <div className="mini-label">累计买入</div>
                <div className="mini-value num muted">{money(s.gross_buys)}</div>
              </div>
              <div className="mini">
                <div className="mini-label">平仓胜率</div>
                <div className="mini-value num">
                  {s.win_rate === null ? "—" : pctPlain(s.win_rate * 100, 0)}
                </div>
              </div>
              <div className="mini">
                <div className="mini-label">盈亏比</div>
                <div className="mini-value num">
                  {s.profit_factor === null ? "—" : `${fmt(s.profit_factor, 2)} : 1`}
                </div>
              </div>
            </div>
            <div className="muted tiny mt8">
              已平仓 {s.closed_count} 笔（赚 {s.win_count} / 亏 {s.lose_count}），
              持有 {s.open_count} 只，平均持有
              {s.avg_hold_days === null ? "—" : ` ${fmt(s.avg_hold_days, 0)} 天`}。
              总盈亏 = 已实现 + 浮动，占总买入额
              {s.total_pnl_pct === null ? "—" : ` ${pct(s.total_pnl_pct * 100)}`}；
              当前净投入（买入 − 卖出回收）{money(s.invested)}。
            </div>
            {s.profit_factor === null && s.closed_count > 0 ? (
              <div className="muted tiny mt8">
                还没有亏损平仓记录 —— 盈亏比是无穷大，这里不给数字，避免把「没输过」
                误读成「很能赢」。
              </div>
            ) : null}
          </Panel>

          <Panel
            title="业绩曲线（时间加权）"
            className="span-12"
            extra={<span className="muted tiny">{data.metrics.basis ?? ""}</span>}
          >
            {data.metrics.error ? <Empty>{data.metrics.error}</Empty> : (
              <>
                <div className="mini-grid" style={{ gridTemplateColumns: "repeat(5, 1fr)" }}>
                  <Stat label="区间收益" value={
                    curve.length > 1 ? pct((curve[curve.length - 1].value - 1) * 100) : "—"
                  } tone={(curve.length > 1 ? curve[curve.length - 1].value - 1 : 0) >= 0 ? "up" : "down"} />
                  <Stat label="年化" value={data.metrics.annual_return == null ? "—"
                    : pct(data.metrics.annual_return * 100)}
                    tone={(data.metrics.annual_return ?? 0) >= 0 ? "up" : "down"} />
                  <Stat label="最大回撤" value={data.metrics.max_drawdown == null ? "—"
                    : pct(data.metrics.max_drawdown * 100)} tone="down" />
                  <Stat label="年化波动" value={data.metrics.volatility == null ? "—"
                    : pct(data.metrics.volatility * 100)} />
                  <Stat label="夏普" value={fmt(data.metrics.sharpe)} />
                </div>
                {curve.length > 1 ? (
                  <div className="mt12">
                    <LineChart points={curve} height={200} baseline={1}
                      compare={hasBench ? bench!.curve : null}
                      compareLabel={hasBench ? bench!.name : undefined}
                      fmtY={(v) => v.toFixed(3)} />
                  </div>
                ) : <Empty>成交日不足两天，还画不出曲线</Empty>}
                {hasBench ? (
                  <div className="mini-grid mt12" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
                    <Stat label="基准区间收益" value={bench!.return == null ? "—"
                      : pct(bench!.return * 100)}
                      tone={(bench!.return ?? 0) >= 0 ? "up" : "down"} />
                    <Stat label="超额收益" value={bench!.excess == null ? "—"
                      : pct(bench!.excess * 100)}
                      tone={(bench!.excess ?? 0) >= 0 ? "up" : "down"}
                      hint="账本 − 基准；正=跑赢" />
                    <Stat label="基准最大回撤" value={bench!.max_drawdown == null ? "—"
                      : pct(bench!.max_drawdown * 100)} tone="down" />
                  </div>
                ) : (
                  <div className="note-bar mt12">
                    基准（沪深300）本次取不到：{bench?.error ?? "未返回"}。
                    账本自身指标仍然有效，但没有参照系，不能据此判断跑赢还是跑输。
                  </div>
                )}
                {data.gaps.length ? (
                  <div className="warn-bar mt12">
                    <b>曲线上有 {data.gaps.length} 处数据缺口：</b>
                    {data.gaps.slice(0, 5).map((g) => (
                      <div key={g.date}>· {g.date} {g.reason}
                        {g.missing.length ? `（${g.missing.join("、")}）` : ""}</div>
                    ))}
                    <div className="mt8">
                      缺口没有被补成 0 —— 补 0 会在曲线上造出一次假暴跌。
                    </div>
                  </div>
                ) : null}
              </>
            )}
          </Panel>

          <Panel title="当前持仓（成本按移动加权平均）" className="span-12" dense>
            {data.positions.length ? (
              <div className="scroll-x">
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>标的</th><th>份额</th><th>加权成本</th><th>现价</th>
                      <th>成本金额</th><th>市值</th><th>浮动盈亏</th><th>收益率</th>
                      <th>策略</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.positions.map((p) => (
                      <tr key={p.key} className={p.priced ? "clickable" : ""}
                        onClick={() => {
                          if (!p.priced) return;
                          if (p.kind === "fund_otc") onPickFund(p.key); else onPick(p.key);
                        }}>
                        <td>
                          <div className="cell-name">{p.name}</div>
                          <div className="cell-code">{p.key}</div>
                        </td>
                        <td className="num">{fmt(p.shares, 0)}</td>
                        <td className="num">{fmt(p.avg_cost, 3)}</td>
                        <td className="num">
                          {p.priced ? fmt(p.price, p.kind === "fund_otc" ? 4 : 2)
                            : <span className="warn-text">无价</span>}
                        </td>
                        <td className="num muted">{money(p.cost_total)}</td>
                        <td className="num">{money(p.market_value)}</td>
                        <td className={`num ${(p.pnl ?? 0) >= 0 ? "up" : "down"}`}>
                          {p.pnl === null ? "—"
                            : `${p.pnl >= 0 ? "+" : ""}${money(p.pnl)}`}
                        </td>
                        <td><span className={`num ${(p.pnl_pct ?? 0) >= 0 ? "up" : "down"}`}>
                          {p.pnl_pct === null ? "—" : pct(p.pnl_pct * 100)}</span></td>
                        <td className="muted tiny">{p.strategy ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <Empty>当前没有持仓（已全部平仓）</Empty>}
          </Panel>

          <Panel
            title="已平仓明细"
            className="span-7"
            extra={<span className="muted tiny">成本结转用加权平均，与券商对账单口径一致</span>}
            dense
          >
            {data.closed.length ? (
              <div className="scroll-y" style={{ maxHeight: 320 }}>
                <table className="tbl metric-tbl">
                  <thead>
                    <tr>
                      <th>标的</th><th>卖出日</th><th>平均成本</th><th>卖价</th>
                      <th>盈亏</th><th>收益率</th><th>持有</th><th>策略</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.closed.map((c, i) => (
                      <tr key={`${c.code}-${c.sell_date}-${i}`}>
                        <td>{c.name}</td>
                        <td className="muted tiny">{c.sell_date}</td>
                        <td className="num">{fmt(c.avg_cost, 3)}</td>
                        <td className="num">{fmt(c.sell_price, 3)}</td>
                        <td className={`num ${c.pnl >= 0 ? "up" : "down"}`}>
                          {`${c.pnl >= 0 ? "+" : ""}${money(c.pnl)}`}
                        </td>
                        <td><span className={`num ${(c.pnl_pct ?? 0) >= 0 ? "up" : "down"}`}>
                          {c.pnl_pct === null ? "—" : pct(c.pnl_pct * 100)}</span></td>
                        <td className="num muted">
                          {c.hold_days === null ? "—" : `${fmt(c.hold_days, 0)} 天`}
                        </td>
                        <td className="muted tiny">{c.strategy ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <Empty>还没有平仓记录</Empty>}
          </Panel>

          <Panel title="按策略看成绩" className="span-5"
            extra={<span className="muted tiny">实盘与模拟分开统计</span>}>
            {data.by_strategy.length ? (
              <table className="tbl metric-tbl">
                <thead>
                  <tr><th>策略</th><th>平仓</th><th>胜率</th><th>已实现</th><th>在手</th></tr>
                </thead>
                <tbody>
                  {data.by_strategy.map((b) => (
                    <tr key={b.strategy}>
                      <td><Badge tone={b.strategy === "未标注" ? "warn" : "info"}>
                        {b.strategy}</Badge></td>
                      <td className="num">{b.closed}</td>
                      <td className="num">{b.win_rate === null ? "—"
                        : pctPlain(b.win_rate * 100, 0)}</td>
                      <td className={`num ${b.realized >= 0 ? "up" : "down"}`}>
                        {`${b.realized >= 0 ? "+" : ""}${money(b.realized)}`}
                      </td>
                      <td className="num muted">{b.open_count} 只</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <Empty>还没有可归因的平仓</Empty>}
            <div className="muted tiny mt8">
              同一策略的样本太少时，胜率说明不了什么 —— 小于 5 笔先看金额，别急着结论。
            </div>
          </Panel>

          {data.problems.length ? (
            <Panel title="无法执行的成交" className="span-12">
              <div className="warn-bar">
                {data.problems.map((p) => (
                  <div key={p.id}>· 第 {p.id} 笔：{p.reason}</div>
                ))}
              </div>
              <div className="muted tiny mt8">
                这些记录仍在流水里（不替你删），但不会进入持仓与盈亏计算。
                多半是中途删了买入记录，或补记了更早的卖出。
              </div>
            </Panel>
          ) : null}

          {data.failures.length ? (
            <Panel title="取不到价格的标的" className="span-12">
              <div className="warn-bar">
                {data.failures.map((f) => <div key={f.key}>· {f.key}：{f.reason}</div>)}
              </div>
              <div className="muted tiny mt8">
                这些标的留在持仓表里标「无价」，不参与市值合计 —— 不计入不等于没有，
                直接丢掉会让总资产凭空少一块。
              </div>
            </Panel>
          ) : null}

          <Panel title="成交流水" className="span-12" dense
            extra={<span className="muted tiny">
              按成交日排序 · 共 {data.trades.length} 笔
            </span>}>
            <div className="scroll-y" style={{ maxHeight: 360 }}>
              <table className="tbl metric-tbl">
                <thead>
                  <tr>
                    <th>成交日</th><th>标的</th><th>方向</th><th>价格</th>
                    <th>数量</th><th>费用</th><th>金额</th><th>策略</th><th></th>
                  </tr>
                </thead>
                <tbody>
                  {[...data.trades].reverse().map((t) => (
                    <tr key={t.id}>
                      <td className="muted tiny">{t.trade_date}</td>
                      <td>
                        <div className="cell-name">{t.name ?? t.code}</div>
                        <div className="cell-code">{t.market}{t.code}</div>
                      </td>
                      <td>
                        <span className={t.side === "buy" ? "up" : "down"}>
                          {t.side === "buy" ? "买入" : "卖出"}
                        </span>
                      </td>
                      <td className="num">{fmt(t.price, 3)}</td>
                      <td className="num">{fmt(t.shares, 0)}</td>
                      <td className="num muted">{t.fee ? money(t.fee) : "—"}</td>
                      <td className="num muted">{money(t.price * t.shares)}</td>
                      <td className="muted tiny">{t.strategy ?? "—"}</td>
                      <td>
                        <button className="link-btn danger"
                          onClick={() => void del(t)}>删除</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          <div className="note-bar">{data.note}</div>
        </>
      ) : null}
    </div>
  );
}
