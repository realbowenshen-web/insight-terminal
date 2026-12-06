import { useCallback, useEffect, useState } from "react";
import { api, type Breadth, type TimingIndex } from "../api";
import { Badge, Empty, ErrorBox, Loading, Panel, Segmented, Stat } from "../components/ui";
import { fmt, pctPlain } from "../lib/format";

const INDICES = [
  { value: "sh000001", label: "上证指数" },
  { value: "sz399001", label: "深证成指" },
  { value: "sz399006", label: "创业板指" },
  { value: "sh000300", label: "沪深300" },
  { value: "sh000905", label: "中证500" },
  { value: "sh000688", label: "科创50" },
];

function stanceTone(s: string): "up" | "down" | "warn" | "" {
  if (s.includes("多数策略看多")) return "up";
  if (s.includes("偏多")) return "up";
  if (s.includes("多数策略看空")) return "down";
  if (s.includes("偏空")) return "down";
  return "warn";
}

export function TimingView() {
  const [breadth, setBreadth] = useState<Breadth | null>(null);
  const [breadthErr, setBreadthErr] = useState<string | null>(null);
  const [idx, setIdx] = useState("sh000001");
  const [timing, setTiming] = useState<TimingIndex | null>(null);
  const [timingErr, setTimingErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadBreadth = useCallback(async () => {
    try {
      const d = await api.timingMarket();
      setBreadth(d.breadth);
      setBreadthErr(null);
    } catch (e) {
      setBreadthErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const loadTiming = useCallback(async (code: string) => {
    setLoading(true);
    try {
      setTiming(await api.timingIndex(code));
      setTimingErr(null);
    } catch (e) {
      setTimingErr(e instanceof Error ? e.message : String(e));
      setTiming(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadBreadth(); }, [loadBreadth]);
  useEffect(() => { void loadTiming(idx); }, [idx, loadTiming]);

  const b = breadth;

  return (
    <div className="stack">
      <Panel
        title="市场情绪温度"
        extra={<span className="muted tiny">加权：涨家数占比 50 + 涨跌停净值 30 + 大涨大跌净值 20</span>}
      >
        {breadthErr ? <ErrorBox error={breadthErr} onRetry={loadBreadth} /> : null}
        {b ? (
          <>
            <div className="temp-head">
              <div className={`temp-value ${b.temperature >= 60 ? "up" : b.temperature >= 40 ? "flat" : "down"}`}>
                {b.temperature.toFixed(1)}
              </div>
              <div className="temp-meta">
                <div className={`temp-state ${b.temperature >= 60 ? "up" : b.temperature >= 40 ? "flat" : "down"}`}>
                  {b.state}
                </div>
                <div className="muted tiny">{b.advice}</div>
              </div>
            </div>
            <div className="temp-track">
              <div className="temp-zone z1" /><div className="temp-zone z2" />
              <div className="temp-zone z3" /><div className="temp-zone z4" />
              <div className="temp-zone z5" />
              <div className="temp-marker" style={{ left: `${Math.min(100, b.temperature)}%` }} />
            </div>
            <div className="breadth-grid">
              <Stat label="上涨家数" value={b.breadth.up} tone="up" />
              <Stat label="下跌家数" value={b.breadth.down} tone="down" />
              <Stat label="涨停" value={b.breadth.limit_up} tone="up" />
              <Stat label="跌停" value={b.breadth.limit_down} tone="down" />
              <Stat label="涨超5%" value={b.breadth.up_5pct} tone="up" />
              <Stat label="跌超5%" value={b.breadth.down_5pct} tone="down" />
            </div>
            <div className="muted tiny mt8">
              上涨占比 {pctPlain(b.breadth.up_ratio * 100)} · 有效报价 {b.breadth.valid} 只 ·
              两市成交 {b.amount_in_yi.toFixed(0)} 亿 · {b.source_note}
            </div>
          </>
        ) : !breadthErr ? <Loading /> : null}
      </Panel>

      <Panel
        title="指数多策略择时"
        extra={<Segmented options={INDICES} value={idx} onChange={setIdx} />}
      >
        {timingErr ? <ErrorBox error={timingErr} onRetry={() => void loadTiming(idx)} /> : null}
        {loading && !timing ? (
          <Loading text="正在跑全部策略…" />
        ) : null}
        {timing ? (
          <>
            <div className="timing-head">
              <div>
                <div className="muted tiny">最新收盘</div>
                <div className="timing-price num">{fmt(timing.last_close)}</div>
              </div>
              <div>
                <div className="muted tiny">MA20</div>
                <div className={`num ${timing.above_ma20 ? "up" : "down"}`}>
                  {fmt(timing.ma20)}
                  <span className="tiny"> {timing.above_ma20 ? "价在上方" : "价在下方"}</span>
                </div>
              </div>
              <div>
                <div className="muted tiny">MA60</div>
                <div className={`num ${timing.above_ma60 ? "up" : "down"}`}>
                  {fmt(timing.ma60)}
                  <span className="tiny"> {timing.above_ma60 ? "价在上方" : "价在下方"}</span>
                </div>
              </div>
              <div>
                <div className="muted tiny">看多策略</div>
                <div className="num">
                  {timing.bullish_count} / {timing.total_strategies}
                </div>
              </div>
              <div>
                <div className="muted tiny">结论</div>
                <Badge tone={stanceTone(timing.stance)}>{timing.stance}</Badge>
              </div>
            </div>

            <div className="ratio-bar tall">
              <div className="ratio-up"
                style={{ width: `${(timing.bullish_ratio ?? 0) * 100}%` }} />
            </div>
            <div className="ratio-legend">
              <span className="up">看多 {pctPlain((timing.bullish_ratio ?? 0) * 100)}</span>
              <span className="down">看空 {pctPlain((1 - (timing.bullish_ratio ?? 0)) * 100)}</span>
              {/* 复权口径随源变化，必须标注 */}
              <span className="muted tiny">
                {timing.bars} 根日K · 源 {timing.source ?? "—"}
                {timing.fqt === "none" ? " · 未复权" : timing.fqt === "qfq" ? " · 前复权" : ""}
              </span>
            </div>

            <div className="signal-grid mt12">
              {timing.views.map((v) => (
                <div className="signal-item" key={v.key}>
                  <div className="signal-top">
                    <span className="signal-name">{v.name}</span>
                    {v.bullish === null ? <Badge tone="warn">无法判定</Badge>
                      : v.bullish ? <Badge tone="up">看多</Badge>
                      : <Badge tone="down">看空</Badge>}
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : null}
        {!timing && !loading && !timingErr ? <Empty>选一个指数开始择时。</Empty> : null}
      </Panel>

      <div className="muted tiny">
        方法说明：把 {timing ? `${timing.total_strategies} 个` : "各个"}策略分别喂给该指数日K，
        统计"当前判断为持有"的比例。
        比例高不代表一定涨，只说明多个独立规则同时站在同一边 —— 这是择时的参考，不是买卖指令。
      </div>
    </div>
  );
}
