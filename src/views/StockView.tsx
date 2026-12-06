import { useCallback, useEffect, useState } from "react";
import {
  api, type Financials, type HolderResult, type MarginData, type MinuteData,
  type PerformanceForecast, type QualityReport, type StockDetail,
  type StockFlow, type StockTicks, type StockValuation, type StrategyEvents,
} from "../api";
import { CandleChart, IntradayChart } from "../components/Charts";
import {
  AddPosition, Badge, Chg, ErrorBox, Loading, Panel, Segmented, Stat,
} from "../components/ui";
import { dateOnly, fmt, hands, money, pctPlain, trendClass } from "../lib/format";

const RANGES = [
  { value: "60", label: "60日" },
  { value: "120", label: "120日" },
  { value: "250", label: "250日" },
  { value: "500", label: "500日" },
];

export function StockView({
  symbol, onPick, onBacktest, onPickFund, notify,
}: {
  symbol: string;
  onPick: (s: string) => void;
  onBacktest: (s: string) => void;
  onPickFund: (key: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [limit, setLimit] = useState("250");
  const [data, setData] = useState<StockDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // 估值分位与资金流**独立容错**：任一源挂了不该让 K 线也消失
  const [val, setVal] = useState<StockValuation | null>(null);
  const [valErr, setValErr] = useState<string | null>(null);
  const [flow, setFlow] = useState<StockFlow | null>(null);
  const [flowErr, setFlowErr] = useState<string | null>(null);
  const [holders, setHolders] = useState<HolderResult | null>(null);
  const [holdersErr, setHoldersErr] = useState<string | null>(null);
  const [minute, setMinute] = useState<MinuteData | null>(null);
  const [minuteErr, setMinuteErr] = useState<string | null>(null);
  const [fin, setFin] = useState<Financials | null>(null);
  const [finErr, setFinErr] = useState<string | null>(null);
  const [fc, setFc] = useState<PerformanceForecast | null>(null);
  const [fcErr, setFcErr] = useState<string | null>(null);
  const [mg, setMg] = useState<MarginData | null>(null);
  const [mgErr, setMgErr] = useState<string | null>(null);
  const [qa, setQa] = useState<QualityReport | null>(null);
  const [qaErr, setQaErr] = useState<string | null>(null);
  // 逐笔只保留当日，且盘中变化快：进入页面取一次，用户可手动重取。
  const [ticks, setTicks] = useState<StockTicks | null>(null);
  const [ticksErr, setTicksErr] = useState<string | null>(null);
  // 策略历史触发：只在用户点开时取，一次一只策略，避免一进页面就打 11 个请求
  const [openStrat, setOpenStrat] = useState<string | null>(null);
  const [evMap, setEvMap] = useState<Record<string, StrategyEvents | string>>({});

  const toggleEvents = async (key: string) => {
    if (openStrat === key) { setOpenStrat(null); return; }
    setOpenStrat(key);
    if (evMap[key] && evMap[key] !== "loading") return;
    setEvMap((m) => ({ ...m, [key]: "loading" }));
    try {
      const r = await api.strategyEvents(symbol, key);
      setEvMap((m) => ({ ...m, [key]: r }));
    } catch (e) {
      setEvMap((m) => ({ ...m, [key]: e instanceof Error ? e.message : String(e) }));
    }
  };

  const load = useCallback(async (refresh = false) => {
    setLoading(true);
    try {
      const d = await api.stock(symbol, Number(limit), refresh);
      setData(d);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [symbol, limit]);

  useEffect(() => { void load(); }, [load]);

  // 换标的：展开的策略和它的触发记录都属于上一只股票，必须一起清掉
  useEffect(() => {
    setOpenStrat(null);
    setEvMap({});
  }, [symbol]);

  useEffect(() => {
    let alive = true;
    setVal(null); setValErr(null); setFlow(null); setFlowErr(null);
    setMinute(null); setMinuteErr(null);
    void (async () => {
      try {
        const v = await api.valStock(symbol);
        if (alive) setVal(v);
      } catch (e) {
        if (alive) setValErr(e instanceof Error ? e.message : String(e));
      }
    })();
    void (async () => {
      try {
        const f = await api.flowStock(symbol, 20);
        if (alive) setFlow(f);
      } catch (e) {
        if (alive) setFlowErr(e instanceof Error ? e.message : String(e));
      }
    })();
    // 十大股东：季报口径，一天更不了几次，但仍然独立容错 ——
    // datacenter 偶发拒连，不能因为这块挂了让整页 K 线消失。
    void (async () => {
      try {
        const h = await api.flowHolders(symbol, 10);
        if (alive) setHolders(h);
      } catch (e) {
        if (alive) setHoldersErr(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => { alive = false; };
  }, [symbol]);

  // 分时单独取、单独容错：盘中高频刷新，源挂了也只该这一块空
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const m = await api.minute(symbol);
        if (alive) setMinute(m);
      } catch (e) {
        if (alive) setMinuteErr(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => { alive = false; };
  }, [symbol]);

  // 财报另一条源（F10），与行情互不牵连：财报挂了不该让 K 线跟着空
  useEffect(() => {
    let alive = true;
    setFin(null); setFinErr(null);
    void (async () => {
      try {
        const f = await api.financials(symbol);
        if (alive) setFin(f);
      } catch (e) {
        if (alive) setFinErr(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => { alive = false; };
  }, [symbol]);

  // 预告 / 两融 / 异常信号：三个互不相关的端点，各自容错。
  // 两融对非两融标的是 applicable=false（不是错），所以这里只接错误、不拦内容。
  useEffect(() => {
    let alive = true;
    setFc(null); setFcErr(null);
    setMg(null); setMgErr(null);
    setQa(null); setQaErr(null);
    void (async () => {
      try {
        const v = await api.forecast(symbol);
        if (alive) setFc(v);
      } catch (e) {
        if (alive) setFcErr(e instanceof Error ? e.message : String(e));
      }
    })();
    void (async () => {
      try {
        const v = await api.margin(symbol, 20);
        if (alive) setMg(v);
      } catch (e) {
        if (alive) setMgErr(e instanceof Error ? e.message : String(e));
      }
    })();
    void (async () => {
      try {
        const v = await api.quality(symbol);
        if (alive) setQa(v);
      } catch (e) {
        if (alive) setQaErr(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => { alive = false; };
  }, [symbol]);

  const loadTicks = useCallback(async () => {
    setTicks(null); setTicksErr(null);
    try {
      setTicks(await api.stockTicks(symbol, 400));
    } catch (e) {
      setTicksErr(e instanceof Error ? e.message : String(e));
    }
  }, [symbol]);

  useEffect(() => { void loadTicks(); }, [loadTicks]);

  const addWatch = async () => {
    try {
      const r = await api.watchAdd(symbol);
      notify(r.already ? "已在自选池中" : `已加入自选：${r.name ?? symbol}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const addPortfolio = async (shares: number, cost: number) => {
    try {
      await api.portfolioUpsert({ code: symbol, shares, cost });
      notify(`已加入组合：${shares} 股 @ ${cost}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  if (loading && !data) return <Loading text={`正在取 ${symbol} 的行情与指标…`} />;
  if (!data) {
    // 6 位代码撞进场外基金（008764 之类）时，这里必然拿不到日 K。
    // 与其只报"取不到"，不如直接给一条去基金页的路——用户要的是那只基金。
    const maybeFund = /^\d{6}$/.test(symbol);
    return (
      <div className="stack">
        <ErrorBox error={err} onRetry={() => void load()} />
        {maybeFund ? (
          <div className="note-bar row between">
            <span>{symbol} 若无股票/场内行情，可能是一只场外基金。</span>
            <button className="btn sm" onClick={() => onPickFund(`of${symbol}`)}>
              按场外基金查看
            </button>
          </div>
        ) : null}
      </div>
    );
  }

  const q = data.quote;
  const c = q?.change_pct ?? null;
  const tone = c === null ? "flat" : c > 0 ? "up" : c < 0 ? "down" : "flat";
  const last = data.indicators_last;

  return (
    <div className="stack">
      <div className="stock-head">
        <div className="stock-id">
          <h1>{data.name ?? q?.name ?? symbol}</h1>
          <span className="stock-code">{data.symbol}.{data.market.toUpperCase()}</span>
          {q?.industry ? <Badge tone="info">{q.industry}</Badge> : null}
          <div className="stock-actions">
            <button className="btn ghost sm" onClick={addWatch}>加入自选</button>
            <AddPosition onAdd={addPortfolio} defaultShares={100} />
            {/* 场内 ETF/LOF 的净值/规模/持仓在基金页，这里给直达入口 */}
            {/^(sh5|sz1[568])/.test(`${data.market}${data.symbol}`) ? (
              <button className="btn ghost sm"
                onClick={() => onPickFund(`${data.market}${data.symbol}`)}>看基金详情</button>
            ) : null}
            <button className="btn ghost sm" onClick={() => onBacktest(symbol)}>回测此股</button>
            <button className="btn ghost sm" onClick={() => void load(true)}>刷新</button>
          </div>
        </div>
        <div className={`stock-price ${tone}`}>
          <span className="price num">{fmt(q?.price)}</span>
          <span className="price-chg num">
            {q?.change === null || q?.change === undefined ? "—"
              : `${q.change > 0 ? "+" : ""}${fmt(q.change)}`}
            {"  "}
            <Chg value={c} />
          </span>
        </div>
      </div>

      {data.quote_error ? (
        <div className="warn-bar">
          实时报价取不到（{data.quote_error}）；下方 K 线与指标来自日线数据，仍可用。
        </div>
      ) : null}

      <div className="stat-strip">
        <Stat label="今开" value={fmt(q?.open)} />
        <Stat label="最高" value={fmt(q?.high)} />
        <Stat label="最低" value={fmt(q?.low)} />
        <Stat label="昨收" value={fmt(q?.prev_close)} />
        <Stat label="成交量" value={hands(q?.volume)} />
        <Stat label="成交额" value={money(q?.amount)} />
        <Stat label="换手率" value={q?.turnover === null ? "—" : `${fmt(q?.turnover)}%`} />
        <Stat label="量比" value={fmt(q?.volume_ratio)} />
        <Stat label="市盈率" value={fmt(q?.pe)} />
        <Stat label="市净率" value={fmt(q?.pb)} />
        <Stat label="总市值" value={money(q?.market_cap)} />
        <Stat label="流通市值" value={money(q?.float_cap)} />
      </div>

      <Panel
        title="分时"
        extra={
          <span className="muted tiny">
            {minute?.date ?? "—"}
            {minute ? ` · 源 ${minute.source}` : ""}
          </span>
        }
      >
        {minuteErr ? <ErrorBox error={minuteErr} /> : !minute ? <Loading text="正在取分时…" /> : (
          <IntradayChart points={minute.points} prevClose={q?.prev_close ?? null} />
        )}
      </Panel>

      <Panel
        title="日K"
        extra={
          <div className="row gap8">
            <span className="muted tiny">
              {data.kline.source ?? "—"} · 共 {data.kline.total} 根
              {/* 复权口径跟着源走：新浪未复权，东财/腾讯前复权 */}
              {data.kline.fqt === "none" ? " · 未复权"
                : data.kline.fqt === "qfq" ? " · 前复权" : ""}
              {data.kline.truncated
                ? `（显示最近 ${data.kline.returned} 根）` : ""}
              {data.kline.dropped_missing_close
                ? ` · 丢弃缺失收盘 ${data.kline.dropped_missing_close} 根` : ""}
            </span>
            <Segmented options={RANGES} value={limit}
              onChange={(v) => setLimit(v)} />
          </div>
        }
      >
        <CandleChart
          rows={data.kline.rows}
          indicators={data.indicators}
          height={430}
        />
      </Panel>

      <Panel title="技术指标（最新一根）" className="span-6">
        <div className="ind-grid">
          <Stat label="MA5" value={fmt(last.ma5)} />
          <Stat label="MA10" value={fmt(last.ma10)} />
          <Stat label="MA20" value={fmt(last.ma20)} />
          <Stat label="MA60" value={fmt(last.ma60)} />
          <Stat label="MA120" value={fmt(last.ma120)} />
          <Stat label="MA250" value={fmt(last.ma250)} />
          <Stat label="DIF" value={fmt(last.dif, 3)} />
          <Stat label="DEA" value={fmt(last.dea, 3)} />
          <Stat label="MACD柱" value={fmt(last.macd_hist, 3)}
            tone={(last.macd_hist ?? 0) >= 0 ? "up" : "down"} />
          <Stat label="RSI6" value={fmt(last.rsi6, 1)} />
          <Stat label="RSI14" value={fmt(last.rsi14, 1)} />
          <Stat label="KDJ · K" value={fmt(last.k, 1)} />
          <Stat label="KDJ · D" value={fmt(last.d, 1)} />
          <Stat label="KDJ · J" value={fmt(last.j, 1)} />
          <Stat label="BOLL 上" value={fmt(last.boll_upper)} />
          <Stat label="BOLL 中" value={fmt(last.boll_mid)} />
          <Stat label="BOLL 下" value={fmt(last.boll_lower)} />
          <Stat label="ATR14" value={fmt(last.atr14)} />
          <Stat label="量比(20日)" value={fmt(
            (last.vol_ma20 && last.vol_ma5)
              ? (last.vol_ma5 / last.vol_ma20) : null
          )} />
          <Stat label="最新收盘" value={fmt(
            data.kline.rows.length
              ? data.kline.rows[data.kline.rows.length - 1].close : null
          )} />
        </div>
        <div className="muted tiny mt8">
          MA250 需要 250 根历史，不足时显示"—"而不是 0。
        </div>
      </Panel>

      <Panel title="估值分位（自身历史 · 近5年）" className="span-6"
        extra={val?.grade ? <Badge tone={val.grade === "低估" || val.grade === "偏低" ? "down"
          : val.grade === "高估" || val.grade === "偏高" ? "up" : "info"}>{val.grade}</Badge> : null}>
        {valErr ? <ErrorBox error={valErr} /> : !val ? <Loading text="正在算 PE/PB 分位…" /> : (
          <>
            <div className="mini-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
              <Stat label="PE" value={fmt(val.pe)} hint={`中位 ${fmt(val.pe_median)}`} />
              <Stat label="PE 分位" value={val.pe_percentile === null ? "—" : pctPlain(val.pe_percentile * 100, 0)}
                hint={`区间 ${fmt(val.pe_min)} ~ ${fmt(val.pe_max)}`} />
              <Stat label="PB" value={fmt(val.pb)} hint={`中位 ${fmt(val.pb_median)}`} />
            </div>
            <div className="pct-track mt12">
              <div className="pct-pin" style={{ left: `${Math.max(0, Math.min(100, (val.pe_percentile ?? 0) * 100))}%` }} />
            </div>
            <div className="pct-scale"><span>低估</span><span>中性</span><span>高估</span></div>
            <div className="muted tiny mt8">
              {val.sufficient
                ? `样本 ${val.samples} 个交易日 · 源 ${val.source}`
                : val.note ?? "历史样本不足，不提供分位"}
            </div>
          </>
        )}
      </Panel>

      <Panel
        title="财务（按报告期 · 年初至今累计）"
        className="span-6"
        extra={fin?.applicable ? (
          <span className="muted tiny">
            {fin.degraded ? "降级口径 · " : ""}
            {fin.source === "eastmoney-f10" ? "主要指标" : "业绩报表"}
          </span>
        ) : null}
      >
        {finErr ? <ErrorBox error={finErr} /> : !fin ? <Loading text="正在取财报…" /> :
          !fin.applicable ? <div className="empty">{fin.reason}</div> :
          !fin.periods.length ? <div className="empty">该标的没有可用报告期</div> : (
            <>
              {fin.degraded ? (
                <div className="warn-bar tiny mb8">
                  当前为降级口径（业绩报表）：扣非、资产负债率、单季同比源里没有，
                  对应格显示「—」。
                </div>
              ) : null}
              <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
                <Stat label="最新报告期" value={fin.latest?.period_label ?? "—"}
                  hint={fin.latest?.notice_date ? `披露 ${fin.latest.notice_date}` : undefined} />
                <Stat label="ROE（加权）" value={pctPlain(fin.latest?.roe_pct ?? null)} />
                <Stat label="毛利率" value={pctPlain(fin.latest?.gross_margin_pct ?? null)} />
                <Stat label="资产负债率" value={pctPlain(fin.latest?.debt_ratio_pct ?? null)} />
              </div>
              <div className="scroll-x mt12">
                <table className="tbl metric-tbl">
                  <thead>
                    <tr>
                      <th>报告期</th><th>营收</th><th>同比</th>
                      <th>归母净利</th><th>同比</th>
                      <th>ROE</th><th>毛利率</th><th>负债率</th>
                    </tr>
                  </thead>
                  <tbody>
                    {fin.periods.slice(0, 6).map((p) => (
                      <tr key={`${p.period}-${p.report_type}`}>
                        <td style={{ textAlign: "left" }}>
                          {p.period_label ?? p.period ?? "—"}
                        </td>
                        <td className="num">{money(p.revenue)}</td>
                        <td><Chg value={p.revenue_yoy_pct} /></td>
                        <td className="num">{money(p.net_profit)}</td>
                        <td><Chg value={p.net_profit_yoy_pct} /></td>
                        <td className="num">{pctPlain(p.roe_pct)}</td>
                        <td className="num">{pctPlain(p.gross_margin_pct)}</td>
                        <td className="num">{pctPlain(p.debt_ratio_pct)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="honest mt8">{fin.notes.join("；")}。近 6 期，新→旧。</div>
            </>
        )}
      </Panel>

      <Panel
        title="财报异常信号"
        className="span-6"
        extra={qa?.applicable && qa.counts ? (
          <Badge tone={qa.counts.red > 0 ? "warn" : qa.counts.amber > 0 ? "warn" : "info"}>
            {qa.summary}
          </Badge>
        ) : null}
      >
        {qaErr ? <ErrorBox error={qaErr} /> : !qa ? <Loading text="正在核对财报口径…" /> :
          !qa.applicable ? <div className="empty">{qa.reason}</div> : (
            <>
              {qa.period_label ? (
                <div className="tiny muted mb8">
                  判定口径：{qa.period_label}
                  {qa.year_ago_period ? `，同比基期 ${qa.year_ago_period}` : ""}
                  {qa.degraded ? "（降级源，含金量类判据不适用）" : ""}
                </div>
              ) : null}
              <table className="tbl metric-tbl">
                <thead><tr><th>判据</th><th>结论</th><th>依据</th></tr></thead>
                <tbody>
                  {qa.flags.map((f) => (
                    <tr key={f.key}>
                      <td style={{ textAlign: "left", whiteSpace: "nowrap" }}>{f.name}</td>
                      <td style={{ whiteSpace: "nowrap" }}>
                        <Badge tone={f.level === "red" ? "down"
                          : f.level === "amber" ? "warn"
                            : f.level === "ok" ? "up" : ""}>
                          {f.level === "red" ? "红" : f.level === "amber" ? "留意"
                            : f.level === "ok" ? "正常" : "不适用"}
                        </Badge>
                      </td>
                      <td style={{ textAlign: "left" }} className="muted tiny">{f.text}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="honest mt8">{qa.notes?.join("；")}。</div>
            </>
          )}
      </Panel>

      <Panel
        title="业绩预告与快报"
        className="span-6"
        extra={fc?.applicable ? (
          <span className="muted tiny">
            {fc.forecasts.length} 条预告 · {fc.expresses.length} 份快报
          </span>
        ) : null}
      >
        {fcErr ? <ErrorBox error={fcErr} /> : !fc ? <Loading text="正在取业绩预告…" /> :
          !fc.applicable ? <div className="empty">{fc.reason}</div> : (
            <>
              {fc.errors.length ? (
                <div className="warn-bar tiny mb8">{fc.errors.join("；")}</div>
              ) : null}
              {fc.latest_forecast ? (
                <div className="note-bar mb8" style={{ lineHeight: 1.7 }}>
                  <div className="row between">
                    <b>{fc.latest_forecast.period ?? "—"} · {fc.latest_forecast.type ?? "预告"}</b>
                    {fc.latest_forecast.express_available
                      ? <Badge tone="info">已有快报</Badge> : null}
                  </div>
                  <div className="tiny mt8">
                    {fc.latest_forecast.subject === "营业收入" ? "营业收入" : "归母净利润"}
                    {fc.latest_forecast.amount_lower === null ? "—" : (
                      fc.latest_forecast.amount_upper !== null
                      && fc.latest_forecast.amount_upper !== fc.latest_forecast.amount_lower
                        ? ` ${money(fc.latest_forecast.amount_lower)} ~ ${money(fc.latest_forecast.amount_upper)}`
                        : ` 约 ${money(fc.latest_forecast.amount_lower)}`
                    )}
                    {fc.latest_forecast.yoy_lower_pct === null ? "" :
                      `（同比 ${fc.latest_forecast.yoy_lower_pct >= 0 ? "+" : ""}${fc.latest_forecast.yoy_lower_pct.toFixed(2)}%`
                      + (fc.latest_forecast.yoy_upper_pct !== null
                        && fc.latest_forecast.yoy_upper_pct !== fc.latest_forecast.yoy_lower_pct
                        ? ` ~ ${fc.latest_forecast.yoy_upper_pct.toFixed(2)}%` : "") + "）"}
                    {" · "}公告日 {fc.latest_forecast.notice_date ?? "—"}
                  </div>
                  {fc.latest_forecast.reason ? (
                    <div className="tiny muted mt8">变动原因：{fc.latest_forecast.reason}</div>
                  ) : null}
                </div>
              ) : (
                <div className="empty">该标的近期没有业绩预告</div>
              )}

              {fc.expresses.length ? (
                <table className="tbl metric-tbl">
                  <thead>
                    <tr><th>报告期</th><th>营收</th><th>同比</th><th>净利</th><th>同比</th></tr>
                  </thead>
                  <tbody>
                    {fc.expresses.slice(0, 4).map((e) => (
                      <tr key={e.period ?? ""}>
                        <td style={{ whiteSpace: "nowrap" }}>
                          {e.period ?? "—"}
                          <div className="cell-code">{e.notice_date ?? ""}</div>
                        </td>
                        <td className="num">{money(e.revenue)}</td>
                        <td><Chg value={e.revenue_yoy_pct} suffix="%" /></td>
                        <td className="num">{money(e.net_profit)}</td>
                        <td><Chg value={e.net_profit_yoy_pct} suffix="%" /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <div className="tiny muted">没有业绩快报（不是每家公司每期都发）。</div>
              )}
              <div className="honest mt8">{fc.notes?.join("；")}。</div>
            </>
          )}
      </Panel>

      <Panel title="资金流（近 8 个交易日 · 元）" className="span-6"
        extra={<span className="muted tiny">主力 = 超大单 + 大单</span>}>
        {flowErr ? <ErrorBox error={flowErr} /> : !flow ? <Loading text="正在取资金流…" /> :
          !flow.rows?.length ? <div className="empty">该标的没有资金流数据</div> : (
            <>
              {/* 降级时只给主力与超大单，大/中/小单为 —，必须显式说明 */}
              {flow.degraded ? (
                <div className="warn-bar tiny mb8">{flow.degraded}</div>
              ) : null}
              <table className="tbl metric-tbl">
                <thead><tr><th>日期</th><th>主力</th><th>超大单</th><th>大单</th><th>中单</th><th>小单</th></tr></thead>
                <tbody>
                  {flow.rows.slice(-8).reverse().map((r) => (
                    <tr key={r.date}>
                      <td>{r.date}</td>
                      {/* 后端一律回**元**，直接用 `toFixed` 会打出 10 位数；
                          `money()` 降到亿/万，且 null 显示 "—" 而不是 0。 */}
                      <td className={`num ${trendClass(r.main)}`}>{money(r.main)}</td>
                      <td className={`num ${trendClass(r.super)}`}>{money(r.super)}</td>
                      <td className={`num ${trendClass(r.large)}`}>{money(r.large)}</td>
                      <td className="num muted">{money(r.medium)}</td>
                      <td className="num muted">{money(r.small)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="muted tiny mt8">{flow.note ?? "单位元；正=净流入"}</div>
              {flow.main_total != null ? (
                <div className="muted tiny mt8">
                  近 {flow.days} 日主力累计：
                  <span className={`num ${trendClass(flow.main_total)}`}>{money(flow.main_total)}</span>
                </div>
              ) : null}
            </>
          )}
      </Panel>

      <Panel
        title="融资融券（杠杆资金）"
        className="span-6"
        extra={mg?.applicable && mg.latest ? (
          <span className="muted tiny">最新 {mg.latest.date}</span>
        ) : null}
      >
        {mgErr ? <ErrorBox error={mgErr} /> : !mg ? <Loading text="正在取两融数据…" /> :
          !mg.applicable ? <div className="empty">{mg.reason}</div> : (
            <>
              <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
                <Stat label="融资余额" value={money(mg.latest?.fin_balance)}
                  hint="元" />
                <Stat label="占流通市值" tone="flat"
                  value={pctPlain(mg.latest?.fin_balance_pct_cap ?? null)} />
                <Stat label={`近 ${mg.trend?.window ?? 0} 日融资净买入`}
                  value={money(mg.trend?.fin_net_sum)}
                  tone={(mg.trend?.fin_net_sum ?? 0) >= 0 ? "up" : "down"} />
                <Stat label="连续净买入"
                  value={mg.trend?.streak === null || mg.trend?.streak === undefined ? "—"
                    : mg.trend.streak === 0 ? "方向不稳"
                      : `${Math.abs(mg.trend.streak)} 天${mg.trend.streak > 0 ? "净买入" : "净卖出"}`}
                  tone={(mg.trend?.streak ?? 0) > 0 ? "up" : (mg.trend?.streak ?? 0) < 0 ? "down" : "flat"} />
              </div>
              <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                <thead>
                  <tr><th>日期</th><th>融资余额</th><th>净买入</th><th>融券余额</th><th>涨跌</th></tr>
                </thead>
                <tbody>
                  {mg.rows.slice(0, 8).map((r) => (
                    <tr key={r.date}>
                      <td>{r.date}</td>
                      <td className="num muted">{money(r.fin_balance)}</td>
                      <td className={`num ${trendClass(r.fin_net)}`}>{money(r.fin_net)}</td>
                      <td className="num muted">{money(r.short_balance)}</td>
                      <td><Chg value={r.change_pct} suffix="%" /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="honest mt8">
                融资余额{mg.trend?.fin_balance_change === null ? "" :
                  `近 ${mg.trend?.window} 日${(mg.trend?.fin_balance_change ?? 0) >= 0 ? "增加" : "减少"} ${money(Math.abs(mg.trend?.fin_balance_change ?? 0))}（${pctPlain(mg.trend?.fin_balance_change_pct ?? null)}）`}
                ；净买入天数 {mg.trend?.net_positive_days ?? "—"} 天 / 净卖出 {mg.trend?.net_negative_days ?? "—"} 天。
                {mg.returned < mg.requested
                  ? `只取到 ${mg.returned}/${mg.requested} 个交易日，趋势按已取到的算。`
                  : ""}
                {mg.notes?.join("；")}。
              </div>
            </>
          )}
      </Panel>

      <Panel title={`策略信号（${data.signals.length} 个策略对最新一根的判断）`} className="span-6"
        extra={<span className="muted tiny">点策略名看历史触发点</span>}>
        <div className="signal-grid">
          {data.signals.map((s) => (
            <div className="signal-item" key={s.key}>
              <div className="signal-top">
                <button className="link-btn signal-title" onClick={() => void toggleEvents(s.key)}>
                  {s.name}
                </button>
                {s.signal === "持有" ? <Badge tone="up">持有</Badge>
                  : s.signal === "空仓" ? <Badge tone="down">空仓</Badge>
                  : <Badge tone="warn" title={s.error ?? ""}>无法判定</Badge>}
              </div>
              <div className="signal-desc">{s.desc}</div>
              {s.error ? <div className="signal-err">{s.error}</div> : null}
              {openStrat === s.key ? (
                <div className="mt8">
                  <EventList data={evMap[s.key]} />
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </Panel>

      {/* ---------------- 当日逐笔 ---------------- */}
      <Panel title="当日逐笔成交" className="span-6"
        extra={
          <span className="row" style={{ gap: 8 }}>
            {ticks?.stats?.window ? (
              <span className="muted tiny">
                {ticks.stats.window.from} ~ {ticks.stats.window.to} · 最近 {ticks.returned} 笔
              </span>
            ) : null}
            <button className="btn ghost sm" onClick={() => void loadTicks()}>重取</button>
          </span>
        }>
        {ticksErr ? <ErrorBox error={ticksErr} onRetry={() => void loadTicks()} /> :
          !ticks ? <Loading text="正在取当日逐笔…" /> : (
            <>
              <div className="stat-row">
                <Stat label="主动买占比" value={pctPlain(
                  ticks.stats.buy_ratio === null ? null : ticks.stats.buy_ratio * 100)}
                  tone={ticks.stats.buy_ratio === null ? "" : ticks.stats.buy_ratio >= 0.5 ? "up" : "down"} />
                <Stat label="主动净额" value={money(ticks.stats.net_amount)}
                  tone={ticks.stats.net_amount === null ? "" : ticks.stats.net_amount > 0 ? "up" : ticks.stats.net_amount < 0 ? "down" : ""} />
                <Stat label="大单笔数" value={fmt(ticks.stats.big_count, 0)}
                  hint={`≥ ${fmt(ticks.stats.big_threshold_lots, 0)} 手`} />
                <Stat label="大单主动买/卖" mono={false}
                  value={`${fmt(ticks.stats.big_buy_lots, 0)} / ${fmt(ticks.stats.big_sell_lots, 0)} 手`} />
              </div>
              <table className="tbl metric-tbl" style={{ marginTop: 8 }}>
                <thead>
                  <tr><th>时间</th><th>价格</th><th>方向</th><th>手数</th><th>笔数</th><th>金额(估)</th></tr>
                </thead>
                <tbody>
                  {[...ticks.rows].reverse().slice(0, 30).map((t, i) => (
                    <tr key={`${t.time}-${i}`}>
                      <td className="num muted">{t.time}</td>
                      <td className="num">{fmt(t.price, 2)}</td>
                      <td className={t.side === "buy" ? "up" : t.side === "sell" ? "down" : "muted"}>
                        {t.side === "buy" ? "主动买" : t.side === "sell" ? "主动卖" : "中性"}
                      </td>
                      <td className="num">{fmt(t.lots, 0)}</td>
                      <td className="num muted">{t.deals === null ? "—" : fmt(t.deals, 0)}</td>
                      <td className="num">{t.amount === null ? "—" : money(t.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="honest mt8">
                {(ticks.notes ?? []).map((n, i) => <div key={i}>{n}</div>)}
              </div>
            </>
          )}
      </Panel>

      {/* ---------------- 股东与国家队 ---------------- */}
      <Panel title="十大流通股东 · 国家队标记" className="span-6"
        extra={holders?.end_date ? (
          <span className="muted tiny">报告期 {holders.end_date}</span>
        ) : null}>
        {holdersErr ? <ErrorBox error={holdersErr} /> : !holders ? <Loading text="正在取股东名册…" /> :
          !holders.rows.length ? <div className="empty">该标的没有可用的股东名册</div> : (
            <>
              {/* 有没有国家队席位，要一句话说清，不能只在表格里藏个标签 ——
                  用户问的就是"国家队在不在"，让他自己去 10 行里找是刁难。 */}
              <div className="note-bar mb8">
                {holders.has_national_team
                  ? "本期十大流通股东中出现国家队席位（下方已标出）"
                  : "本期十大流通股东中没有识别到国家队席位 —— 这是「这家公司没有」，不是「取不到」"}
              </div>
              <table className="tbl metric-tbl">
                <thead><tr><th>#</th><th>股东</th><th>占流通股</th><th>较上期</th></tr></thead>
                <tbody>
                  {holders.rows.map((r, i) => (
                    <tr key={`${r.rank}-${i}`}>
                      <td className="muted tiny">{r.rank ?? i + 1}</td>
                      <td style={{ textAlign: "left" }}>
                        <div className="cell-name" style={{ fontWeight: r.national_team ? 600 : 400 }}>
                          {r.holder}
                        </div>
                        {r.national_team ? (
                          <span className="hit-kind" title="按席位名称关键词识别，不代表其当前持仓意图">
                            国家队 · {r.national_team}
                          </span>
                        ) : null}
                      </td>
                      <td className="num">{r.ratio === null ? "—" : pctPlain(r.ratio, 2)}</td>
                      <td><Chg value={r.change == null ? null : r.change / 1e4}
                        suffix="万股" digits={0} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="honest mt8">
                定期报告口径，滞后一个季度（{holders.end_date ?? "—"}）。{holders.note ?? ""}
              </div>
            </>
          )}
      </Panel>

      <div className="muted tiny">
        数据时间 {dateOnly(data.as_of)} {data.as_of.slice(11, 19)} ·
        日K 源 {data.kline.source ?? "—"} ·
        指标在完整历史上计算后再截取，尾部长均线不会因截断而变 null
      </div>

      <div className="quick-links">
        <span className="muted tiny">快捷：</span>
        {["600519", "000001", "300750", "510300", "sh000001"].map((s) => (
          <button key={s} className="link-btn" onClick={() => onPick(s)}>{s}</button>
        ))}
      </div>
    </div>
  );
}

/** 策略的历史触发点。
 *
 * 只显示"当前持有/空仓"等于让用户每天来盯——他要看的是上次买点在哪天、
 * 当时什么价、之后涨没涨。没有已到期样本时不给胜率，写"样本不足"。
 */
function EventList({ data }: { data: StrategyEvents | string | undefined }) {
  if (data === "loading" || data === undefined) {
    return <div className="tiny muted">正在回溯触发点…</div>;
  }
  if (typeof data === "string") {
    return <div className="signal-err">{data}</div>;
  }
  if (data.total === 0) {
    return (
      <div className="tiny muted">
        近 {data.bars} 根内没有触发。这条策略挑的是极值，本来就不常出。
      </div>
    );
  }
  return (
    <div>
      <div className="tiny muted">
        近 {data.bars} 根内触发 {data.total} 次 ·{" "}
        {data.hit_rate === null
          ? "买点样本不足，暂不给胜率"
          : `买点 ${data.lookahead} 日内上涨占比 ${pctPlain(data.hit_rate * 100, 0)}`}
      </div>
      <table className="tbl metric-tbl" style={{ marginTop: 6 }}>
        <thead>
          <tr><th>日期</th><th>方向</th><th>价格</th><th>{data.lookahead}日后</th></tr>
        </thead>
        <tbody>
          {data.events.map((e) => (
            <tr key={`${e.date}-${e.side}`}>
              <td>{e.date}</td>
              <td className={e.side === "buy" ? "up" : "down"}>
                {e.side === "buy" ? "买点" : "卖点"}
              </td>
              <td className="num">{fmt(e.price)}</td>
              <td><Chg value={e.after === null ? null : e.after * 100} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
