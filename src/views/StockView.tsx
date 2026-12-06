import { useCallback, useEffect, useState } from "react";
import { api, type StockDetail } from "../api";
import { CandleChart } from "../components/Charts";
import { Badge, Chg, ErrorBox, Loading, Panel, Segmented, Stat } from "../components/ui";
import { dateOnly, fmt, hands, money } from "../lib/format";

const RANGES = [
  { value: "60", label: "60日" },
  { value: "120", label: "120日" },
  { value: "250", label: "250日" },
  { value: "500", label: "500日" },
];

export function StockView({
  symbol, onPick, onBacktest, notify,
}: {
  symbol: string;
  onPick: (s: string) => void;
  onBacktest: (s: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [limit, setLimit] = useState("250");
  const [data, setData] = useState<StockDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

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

  const addWatch = async () => {
    try {
      const r = await api.watchAdd(symbol);
      notify(r.already ? "已在自选池中" : `已加入自选：${r.name ?? symbol}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  if (loading && !data) return <Loading text={`正在取 ${symbol} 的行情与指标…`} />;
  if (!data) return <ErrorBox error={err} onRetry={() => void load()} />;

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
        title="日K"
        extra={
          <div className="row gap8">
            <span className="muted tiny">
              {data.kline.source ?? "—"} · 共 {data.kline.total} 根
              {/* 复权口径跟着源走：新浪日K未复权，东财/腾讯前复权。
                  不标出来，用户会把两套口径的价格当成同一套。 */}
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

      <Panel title="策略信号（8 个策略对最新一根的判断）" className="span-6">
        <div className="signal-grid">
          {data.signals.map((s) => (
            <div className="signal-item" key={s.key}>
              <div className="signal-top">
                <span className="signal-name">{s.name}</span>
                {s.signal === "持有" ? <Badge tone="up">持有</Badge>
                  : s.signal === "空仓" ? <Badge tone="down">空仓</Badge>
                  : <Badge tone="warn" title={s.error ?? ""}>无法判定</Badge>}
              </div>
              <div className="signal-desc">{s.desc}</div>
              {s.error ? <div className="signal-err">{s.error}</div> : null}
            </div>
          ))}
        </div>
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
