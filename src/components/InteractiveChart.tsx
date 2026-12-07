import { useMemo, useState } from "react";

export interface ChartPoint {
  date: string;
  close: number | null;
  ma5?: number | null;
  ma20?: number | null;
  ma60?: number | null;
  flow?: number | null;
}

/** 桌面端交互式双轴图表（时间预设 + 双滑块缩放 + 鼠标十字准星 Tooltip）。 */
export function InteractiveChart({
  points,
  title,
  flowLabel = "主力净流(亿)",
  height = 240,
}: {
  points: ChartPoint[];
  title?: string;
  flowLabel?: string;
  height?: number;
}) {
  const n = points.length;
  const [range, setRange] = useState<[number, number]>([Math.max(0, n - 60), Math.max(0, n - 1)]);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const start = Math.max(0, Math.min(range[0], Math.max(0, n - 2)));
  const end = Math.max(start + 1, Math.min(range[1], Math.max(0, n - 1)));
  const slice = useMemo(() => points.slice(start, end + 1), [points, start, end]);

  const W = 760;
  const H = height;
  const padL = 48;
  const padR = 14;
  const padT = 14;
  const mainH = Math.round(H * 0.62);
  const gap = 14;
  const subTop = padT + mainH + gap;
  const subH = H - subTop - 22;

  const { minP, maxP, maxF } = useMemo(() => {
    const vals: number[] = [];
    const flows: number[] = [];
    for (const p of slice) {
      if (p.close != null) vals.push(p.close);
      if (p.ma5 != null) vals.push(p.ma5);
      if (p.ma20 != null) vals.push(p.ma20);
      if (p.ma60 != null) vals.push(p.ma60);
      if (p.flow != null) flows.push(Math.abs(p.flow));
    }
    const lo = vals.length ? Math.min(...vals) : 0;
    const hi = vals.length ? Math.max(...vals) : 1;
    const pad = (hi - lo) * 0.06 || 0.01;
    return { minP: lo - pad, maxP: hi + pad, maxF: Math.max(0.01, ...flows) };
  }, [slice]);

  if (n < 2) return null;

  const xOf = (i: number) =>
    padL + (slice.length <= 1 ? 0 : (i / (slice.length - 1)) * (W - padL - padR));
  const yOf = (v: number) =>
    padT + mainH - ((v - minP) / (maxP - minP || 1)) * mainH;

  const buildPath = (getter: (p: ChartPoint) => number | null | undefined) => {
    let d = "";
    let pen = false;
    slice.forEach((p, i) => {
      const v = getter(p);
      if (v == null) {
        pen = false;
        return;
      }
      const x = xOf(i).toFixed(1);
      const y = yOf(v).toFixed(1);
      d += `${pen ? "L" : "M"}${x},${y}`;
      pen = true;
    });
    return d;
  };

  const active = hoverIdx != null && slice[hoverIdx] ? slice[hoverIdx] : slice[slice.length - 1];
  const activeX = hoverIdx != null && slice[hoverIdx] ? xOf(hoverIdx) : null;

  const applyPreset = (days: number) => {
    if (days >= n) setRange([0, n - 1]);
    else setRange([Math.max(0, n - days), n - 1]);
  };

  return (
    <div style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 10, padding: "10px 12px" }}>
      <div className="row between gap8 mb8" style={{ flexWrap: "wrap" }}>
        <div className="row gap8">
          {title ? <b style={{ fontSize: 12.5 }}>{title}</b> : null}
          <span className="tiny mono muted">
            {active.date} · 收 {active.close?.toFixed(4) ?? "—"}
            {active.ma5 != null ? ` · MA5 ${active.ma5.toFixed(4)}` : ""}
            {active.ma20 != null ? ` · MA20 ${active.ma20.toFixed(4)}` : ""}
            {active.flow != null ? ` · ${flowLabel} ${active.flow >= 0 ? "+" : ""}${active.flow.toFixed(3)}` : ""}
          </span>
        </div>
        <div className="pick-list">
          {([
            [20, "近20日"],
            [60, "近60日"],
            [120, "近120日"],
            [n, "全部"],
          ] as const).map(([d, lbl]) => (
            <button
              key={lbl}
              className={`pick-chip${end === n - 1 && end - start + 1 === Math.min(n, d) ? " on" : ""}`}
              onClick={() => applyPreset(d)}
            >
              {lbl}
            </button>
          ))}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: "100%", height: "auto", display: "block", cursor: "crosshair" }}
        onMouseLeave={() => setHoverIdx(null)}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const rx = ((e.clientX - rect.left) / rect.width) * W;
          const idx = Math.round(((rx - padL) / (W - padL - padR)) * (slice.length - 1));
          if (idx >= 0 && idx < slice.length) setHoverIdx(idx);
        }}
      >
        {/* 网格与价格轴 */}
        {[0, 0.5, 1].map((t) => {
          const y = padT + mainH * t;
          const val = maxP - (maxP - minP) * t;
          return (
            <g key={t}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="var(--border)" strokeDasharray="3 3" />
              <text x={padL - 5} y={y + 3} textAnchor="end" fontSize="10" fill="var(--muted)">
                {val.toFixed(3)}
              </text>
            </g>
          );
        })}

        {/* 主图：MA20 / MA5 / 收盘 */}
        <path d={buildPath((p) => p.ma20)} fill="none" stroke="var(--ma20)" strokeWidth="1.2" opacity="0.85" />
        <path d={buildPath((p) => p.ma5)} fill="none" stroke="var(--ma5)" strokeWidth="1.2" opacity="0.9" />
        <path d={buildPath((p) => p.close)} fill="none" stroke="var(--accent)" strokeWidth="1.8" />

        {/* 副图：主力资金柱 */}
        <line x1={padL} y1={subTop + subH / 2} x2={W - padR} y2={subTop + subH / 2} stroke="var(--border)" />
        {slice.map((p, i) => {
          if (p.flow == null) return null;
          const cx = xOf(i);
          const bw = Math.max(2, Math.min(8, (W - padL - padR) / slice.length - 1));
          const bh = (Math.abs(p.flow) / maxF) * (subH / 2);
          const y = p.flow >= 0 ? subTop + subH / 2 - bh : subTop + subH / 2;
          return (
            <rect
              key={p.date}
              x={cx - bw / 2}
              y={y}
              width={bw}
              height={Math.max(1, bh)}
              fill={p.flow >= 0 ? "var(--up)" : "var(--down)"}
              opacity="0.82"
            />
          );
        })}

        {/* 十字准星 */}
        {activeX != null ? (
          <line x1={activeX} y1={padT} x2={activeX} y2={H - 18} stroke="var(--text-2)" strokeDasharray="3 3" />
        ) : null}

        {/* 首尾日期 */}
        <text x={padL} y={H - 4} fontSize="10" fill="var(--muted)">{slice[0]?.date}</text>
        <text x={W - padR} y={H - 4} textAnchor="end" fontSize="10" fill="var(--muted)">{slice[slice.length - 1]?.date}</text>
      </svg>

      {/* 底部时间滑动块 */}
      <div className="row gap8 mt8">
        <span className="tiny muted">窗口滑块</span>
        <input
          type="range"
          min={0}
          max={Math.max(0, n - 2)}
          value={start}
          onChange={(e) => {
            const v = Number(e.target.value);
            setRange([v, Math.max(v + 1, end)]);
          }}
          style={{ flex: 1 }}
        />
        <input
          type="range"
          min={1}
          max={Math.max(1, n - 1)}
          value={end}
          onChange={(e) => {
            const v = Number(e.target.value);
            setRange([Math.min(start, v - 1), v]);
          }}
          style={{ flex: 1 }}
        />
        <span className="tiny mono muted">{slice.length} 根</span>
      </div>
    </div>
  );
}
