import { useEffect, useMemo, useRef, useState } from "react";
import type { Bar } from "../api";
import { fmt, pct } from "../lib/format";

/** 监听容器宽度，让 SVG 用真实像素而不是被非等比拉伸。 */
export function useWidth<T extends HTMLElement>():
  [React.MutableRefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const cr = entries[0]?.contentRect;
      if (cr) setW(cr.width);
    });
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

type Series = (number | null)[];

function linePath(
  values: Series, x: (i: number) => number, y: (v: number) => number, n: number,
): string {
  let d = "";
  let pen = false;
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (v === null || v === undefined || Number.isNaN(v)) {
      pen = false; // 缺口就断开，不连直线糊过去
      continue;
    }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)} `;
    pen = true;
  }
  return d.trim();
}

const MA_COLORS: Record<string, string> = {
  ma5: "var(--ma5)", ma10: "var(--ma10)",
  ma20: "var(--ma20)", ma60: "var(--ma60)",
};
const MA_LABEL: Record<string, string> = {
  ma5: "MA5", ma10: "MA10", ma20: "MA20", ma60: "MA60",
};

export function CandleChart({
  rows, indicators, height = 420, showMA = ["ma5", "ma10", "ma20", "ma60"],
}: {
  rows: Bar[];
  indicators: Record<string, Series>;
  height?: number;
  showMA?: string[];
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);

  const padL = 6;
  const padR = 58;
  const padT = 10;
  const axisH = 20;
  const volH = Math.round((height - padT - axisH) * 0.22);
  const gap = 8;
  const priceH = height - padT - axisH - volH - gap;
  const plotW = Math.max(10, width - padL - padR);

  const geo = useMemo(() => {
    const n = rows.length;
    if (!n || plotW <= 0) return null;
    let lo = Infinity, hi = -Infinity, vmax = 0;
    for (const r of rows) {
      if (Number.isFinite(r.low)) lo = Math.min(lo, r.low);
      if (Number.isFinite(r.high)) hi = Math.max(hi, r.high);
      if (r.volume) vmax = Math.max(vmax, r.volume);
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
    const span = hi - lo || hi * 0.02 || 1;
    const top = hi + span * 0.06;
    const bottom = lo - span * 0.06;
    const step = plotW / n;
    const x = (i: number) => padL + step * (i + 0.5);
    const y = (p: number) => padT + ((top - p) / (top - bottom)) * priceH;
    const vy = (v: number) => padT + priceH + gap + volH * (1 - v / (vmax || 1));
    return { n, step, x, y, vy, top, bottom, vmax };
  }, [rows, plotW, priceH, volH, padL, padT, gap]);

  if (!rows.length) {
    return <div className="chart-empty">没有可绘制的日K数据</div>;
  }
  if (!geo) {
    return (
      <div ref={ref} className="chart-empty" style={{ height }}>
        正在计算图表…
      </div>
    );
  }

  const { n, step, x, y, vy, top, bottom } = geo;
  const bodyW = Math.max(1.5, Math.min(step * 0.62, 14));
  const gridLines = 4;
  const ticks = Array.from({ length: gridLines + 1 }, (_, i) =>
    top - ((top - bottom) / gridLines) * i);

  const xTickCount = Math.min(6, n);
  const xTicks = Array.from({ length: xTickCount }, (_, i) =>
    Math.round((n - 1) * (i / Math.max(1, xTickCount - 1))));

  const hv = hover !== null && hover >= 0 && hover < n ? rows[hover] : null;
  const prev = hover !== null && hover > 0 ? rows[hover - 1].close : null;
  const hPct = hv && prev ? (hv.close / prev - 1) * 100 : null;

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    if (mx < padL || mx > padL + plotW) { setHover(null); return; }
    setHover(Math.max(0, Math.min(n - 1, Math.floor((mx - padL) / step))));
  };

  return (
    <div className="chart-wrap" ref={ref} style={{ height }}>
      <svg
        width={width} height={height} className="chart"
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}
      >
        {ticks.map((t, i) => (
          <g key={`g${i}`}>
            <line x1={padL} x2={padL + plotW} y1={y(t)} y2={y(t)} className="grid" />
            <text x={padL + plotW + 6} y={y(t) + 3.5} className="axis-text">
              {t.toFixed(2)}
            </text>
          </g>
        ))}

        {rows.map((r, i) => {
          const up = r.close >= r.open;
          const cls = up ? "candle-up" : "candle-down";
          const cx = x(i);
          const yo = y(r.open), yc = y(r.close);
          const bodyTop = Math.min(yo, yc);
          const bodyH = Math.max(1, Math.abs(yc - yo));
          return (
            <g key={r.date} className={cls}>
              <line x1={cx} x2={cx} y1={y(r.high)} y2={y(r.low)} className="wick" />
              <rect x={cx - bodyW / 2} y={bodyTop} width={bodyW} height={bodyH} />
              {r.volume ? (
                <rect
                  x={cx - bodyW / 2} y={vy(r.volume)}
                  width={bodyW} height={Math.max(0.6, padT + priceH + gap + volH - vy(r.volume))}
                  className="vol-bar"
                />
              ) : null}
            </g>
          );
        })}

        {showMA.map((key) => {
          const arr = indicators[key];
          if (!arr) return null;
          const d = linePath(arr, x, y, Math.min(n, arr.length));
          return d ? (
            <path key={key} d={d} fill="none" stroke={MA_COLORS[key]}
              strokeWidth={1.2} strokeLinejoin="round" />
          ) : null;
        })}

        {xTicks.map((i) => (
          <text key={`x${i}`} x={x(i)} y={height - 5} className="axis-text axis-x"
            textAnchor="middle">
            {rows[i].date.slice(5)}
          </text>
        ))}

        <line x1={padL} x2={padL + plotW} y1={padT + priceH + gap}
          y2={padT + priceH + gap} className="grid" />

        {hv && hover !== null ? (
          <g className="crosshair">
            <line x1={x(hover)} x2={x(hover)} y1={padT}
              y2={padT + priceH + gap + volH} />
            <line x1={padL} x2={padL + plotW} y1={y(hv.close)} y2={y(hv.close)} />
            <text x={padL + plotW + 6} y={y(hv.close) + 3.5} className="axis-text hot">
              {hv.close.toFixed(2)}
            </text>
          </g>
        ) : null}
      </svg>

      <div className="chart-legend">
        {showMA.map((k) => {
          const arr = indicators[k];
          const v = arr && arr.length ? arr[arr.length - 1] : null;
          return (
            <span key={k} style={{ color: MA_COLORS[k] }}>
              {MA_LABEL[k]} {fmt(v)}
            </span>
          );
        })}
      </div>

      {hv ? (
        <div className="chart-tip">
          <b>{hv.date}</b>
          <span>开 {fmt(hv.open)}</span>
          <span>高 {fmt(hv.high)}</span>
          <span>低 {fmt(hv.low)}</span>
          <span>收 {fmt(hv.close)}</span>
          <span className={hPct && hPct > 0 ? "up" : hPct && hPct < 0 ? "down" : ""}>
            {pct(hPct)}
          </span>
        </div>
      ) : null}
    </div>
  );
}

/** 权益曲线：含样本外区间底纹与本金基准线。 */
export function EquityChart({
  curve, initial, height = 260,
}: {
  curve: { date: string; equity: number; in_oos: boolean }[];
  initial: number;
  height?: number;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const padL = 6, padR = 64, padT = 10, padB = 20;

  if (!curve.length) return <div className="chart-empty">没有权益数据</div>;
  const w = Math.max(60, width - padL - padR);
  const h = height - padT - padB;

  const vals = curve.map((c) => c.equity);
  const lo = Math.min(...vals, initial);
  const hi = Math.max(...vals, initial);
  const span = hi - lo || hi * 0.01 || 1;
  const top = hi + span * 0.05, bottom = lo - span * 0.05;
  const x = (i: number) => padL + (i / Math.max(1, curve.length - 1)) * w;
  const y = (v: number) => padT + ((top - v) / (top - bottom)) * h;

  const d = curve.map((c, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(c.equity).toFixed(1)}`).join(" ");
  const area = `${d} L${x(curve.length - 1).toFixed(1)},${(padT + h).toFixed(1)} L${padL},${(padT + h).toFixed(1)} Z`;
  const oosStart = curve.findIndex((c) => c.in_oos);
  const last = vals[vals.length - 1];
  const up = last >= initial;
  const stroke = up ? "var(--up)" : "var(--down)";

  return (
    <div ref={ref} className="chart-wrap" style={{ height }}>
      <svg width={width} height={height} className="chart">
        {oosStart > 0 ? (
          <>
            <rect x={x(oosStart)} y={padT} width={Math.max(0, x(curve.length - 1) - x(oosStart))}
              height={h} className="oos-band" />
            <text x={x(oosStart) + 6} y={padT + 12} className="axis-text">样本外</text>
          </>
        ) : null}
        <line x1={padL} x2={padL + w} y1={y(initial)} y2={y(initial)}
          className="baseline" strokeDasharray="4 4" />
        <text x={padL + w + 6} y={y(initial) + 3.5} className="axis-text">
          {initial.toFixed(0)}
        </text>
        <path d={area} fill={stroke} opacity={0.10} />
        <path d={d} fill="none" stroke={stroke} strokeWidth={1.6} />
        <text x={padL + w + 6} y={y(last) + 3.5} className="axis-text hot">
          {last.toFixed(0)}
        </text>
        <text x={padL} y={height - 4} className="axis-text">{curve[0].date}</text>
        <text x={padL + w} y={height - 4} className="axis-text" textAnchor="end">
          {curve[curve.length - 1].date}
        </text>
      </svg>
    </div>
  );
}

/** 通用折线：净值曲线 / 组合曲线 / 国债收益率都用它。
 *
 * 为什么不复用 EquityChart：那张图是"金额 + 初始资金基线 + 样本外阴影"的专用图，
 * 硬塞净值（起点 1.0）和收益率（可能为负）会得到一条贴边的线。
 * 这里只做一件事：把一串点画出来，并且**缺口断开**（数据缺失不连直线糊过去）。
 */
export function LineChart({
  points, height = 200, color = "var(--accent)", baseline, fmtY, area = true,
  yMin, yMax, compare, compareLabel,
}: {
  points: { date: string; value: number }[];
  height?: number;
  color?: string;
  /** 参考线（如 1.0、0%）。传了就画一条虚线。 */
  baseline?: number | null;
  fmtY?: (v: number) => string;
  area?: boolean;
  yMin?: number | null;
  yMax?: number | null;
  /** 对照序列（如基准指数），画成同轴的灰色虚线。
   *  为什么同轴同起点：分开两张图会被自动缩放骗成"看起来差不多"，
   *  只有叠在一起、共用一套 y 轴，才看得出"我跑输了多少"。 */
  compare?: { date: string; value: number }[] | null;
  compareLabel?: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const padL = 8, padR = 46, padT = 10, padB = 18;
  const h = height - padT - padB;
  const w = Math.max(10, width - padL - padR);
  const vals = points.map((p) => p.value).filter((v) => Number.isFinite(v));
  const cmp = (compare ?? []).filter((p) => Number.isFinite(p.value));
  if (!width || vals.length < 2) {
    return <div ref={ref} className="chart-empty" style={{ height }}>
      {width ? "数据不足，无法画图" : ""}
    </div>;
  }
  const all = cmp.length ? vals.concat(cmp.map((p) => p.value)) : vals;
  const lo0 = yMin ?? Math.min(...all, baseline ?? Infinity);
  const hi0 = yMax ?? Math.max(...all, baseline ?? -Infinity);
  const pad = (hi0 - lo0) * 0.08 || Math.abs(hi0) * 0.02 || 1;
  const lo = lo0 - pad, hi = hi0 + pad;
  const x = (i: number) => padL + (i / Math.max(1, points.length - 1)) * w;
  const y = (v: number) => padT + (1 - (v - lo) / Math.max(1e-9, hi - lo)) * h;
  const d = points
    .map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`)
    .join(" ");
  // 对照序列按**下标**对齐（调用方保证同日期轴同长度），不按日期重排 ——
  // 重排后 x 坐标会与主轴错位，看起来像"基准在某天跳变"。
  const dc = cmp
    .map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`)
    .join(" ");
  const areaD = `${d} L${x(points.length - 1).toFixed(1)},${padT + h} L${padL},${padT + h} Z`;
  const fy = fmtY ?? ((v: number) => v.toFixed(2));
  return (
    <div ref={ref} className="chart-wrap" style={{ height }}>
      <svg width={width} height={height} className="chart">
        {baseline !== null && baseline !== undefined ? (
          <>
            <line x1={padL} x2={padL + w} y1={y(baseline)} y2={y(baseline)}
              className="baseline" strokeDasharray="4 4" />
            <text x={padL + w + 6} y={y(baseline) + 3.5} className="axis-text">
              {fy(baseline)}
            </text>
          </>
        ) : null}
        {area ? <path d={areaD} fill={color} opacity={0.10} /> : null}
        {dc ? <path d={dc} fill="none" stroke="var(--text-3, #8b93a7)"
          strokeWidth={1.3} strokeDasharray="5 3" /> : null}
        <path d={d} fill="none" stroke={color} strokeWidth={1.6} />
        <text x={padL + w + 6} y={y(points[points.length - 1].value) + 3.5}
          className="axis-text hot">
          {fy(points[points.length - 1].value)}
        </text>
        <text x={padL} y={height - 4} className="axis-text">{points[0].date}</text>
        <text x={padL + w} y={height - 4} className="axis-text" textAnchor="end">
          {points[points.length - 1].date}
        </text>
      </svg>
      {dc && compareLabel ? (
        <div className="chart-legend">
          <span className="lg-item"><i style={{ background: color }} />组合</span>
          <span className="lg-item"><i className="dash" />{compareLabel}</span>
        </div>
      ) : null}
    </div>
  );
}
