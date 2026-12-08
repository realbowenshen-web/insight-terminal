import { useMemo, useState } from "react";

export interface ChartSeriesSpec {
  key: string;
  label: string;
  type: "line" | "area" | "bar" | "posneg_bar";
  color: string;
  dashed?: boolean;
  unit?: string;
  digits?: number;
  values: (number | null | undefined)[];
}

export interface RefLineSpec {
  value: number;
  label: string;
  color?: string;
}

function fmtAxis(v: number, unit = "", digits = 2): string {
  if (!Number.isFinite(v)) return "—";
  if (unit === "%") return `${v.toFixed(digits)}%`;
  if (Math.abs(v) >= 10000) return v.toLocaleString("en-US", { maximumFractionDigits: 0 });
  if (Math.abs(v) >= 100) return v.toFixed(Math.min(digits, 1));
  return v.toFixed(digits);
}

/** 通用桌面级交互图表（支持折线 / 面积 / 虚线预测 / 柱状 / 正红负绿柱 / 参考线 / 十字准星联动）。 */
export function SeriesChart({
  dates,
  series,
  height = 240,
  unit = "",
  digits = 2,
  refLines = [],
  includeZero = false,
  showXAxis = true,
  hoverIdx,
  onHoverIdx,
  title,
}: {
  dates: string[];
  series: ChartSeriesSpec[];
  height?: number;
  unit?: string;
  digits?: number;
  refLines?: RefLineSpec[];
  includeZero?: boolean;
  showXAxis?: boolean;
  hoverIdx?: number | null;
  onHoverIdx?: (idx: number | null) => void;
  title?: string;
}) {
  const [localHover, setLocalHover] = useState<number | null>(null);
  const hIdx = hoverIdx !== undefined ? hoverIdx : localHover;
  const setHover = onHoverIdx ?? setLocalHover;

  const n = dates.length;
  const W = 820;
  const H = height;
  const padL = 56;
  const padR = 16;
  const padT = 16;
  const padB = showXAxis ? 24 : 10;
  const plotW = W - padL - padR;
  const plotH = Math.max(40, H - padT - padB);

  const { minV, maxV } = useMemo(() => {
    const vals: number[] = [];
    for (const s of series) {
      for (const v of s.values) {
        if (v != null && Number.isFinite(v)) vals.push(v);
      }
    }
    for (const r of refLines) {
      if (Number.isFinite(r.value)) vals.push(r.value);
    }
    if (includeZero) vals.push(0);
    if (!vals.length) return { minV: 0, maxV: 1 };
    let lo = Math.min(...vals);
    let hi = Math.max(...vals);
    if (hi === lo) {
      hi = lo + 1;
      lo = lo - 1;
    }
    const pad = (hi - lo) * 0.08;
    return { minV: lo - pad, maxV: hi + pad };
  }, [series, refLines, includeZero]);

  if (n === 0) return <div className="muted tiny" style={{ padding: 16 }}>暂无图表数据</div>;

  const xOf = (i: number) =>
    n <= 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW;
  const yOf = (v: number) =>
    padT + plotH - ((v - minV) / (maxV - minV || 1)) * plotH;

  const barSeries = series.filter((s) => s.type === "bar" || s.type === "posneg_bar");
  const numBarGroups = Math.max(1, barSeries.length);
  const groupW = Math.max(2, Math.min(18, (plotW / Math.max(1, n)) * 0.72));
  const singleBarW = Math.max(1.5, groupW / numBarGroups - (numBarGroups > 1 ? 1 : 0));

  const ticksY = [0, 0.25, 0.5, 0.75, 1];
  const tickCountX = Math.min(6, n);
  const ticksX = Array.from({ length: tickCountX }, (_, k) =>
    tickCountX <= 1 ? 0 : Math.round((k / (tickCountX - 1)) * (n - 1))
  );

  const activeIdx = hIdx != null && hIdx >= 0 && hIdx < n ? hIdx : n - 1;
  const activeX = hIdx != null && hIdx >= 0 && hIdx < n ? xOf(hIdx) : null;

  return (
    <div style={{ position: "relative" }}>
      {/* 顶部图例与当前读数条 */}
      <div className="row between gap8 mb4" style={{ flexWrap: "wrap", padding: "0 4px" }}>
        <div className="row gap8" style={{ flexWrap: "wrap" }}>
          {title ? <b style={{ fontSize: 12.5 }}>{title}</b> : null}
          <span className="tiny mono muted">{dates[activeIdx] ?? ""}</span>
          {series.map((s) => {
            const v = s.values[activeIdx];
            return (
              <span key={s.key} className="tiny mono" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                <span style={{
                  width: 8, height: s.dashed ? 2 : 8, borderRadius: s.dashed ? 0 : 2,
                  background: s.color, display: "inline-block",
                  borderTop: s.dashed ? `2px dashed ${s.color}` : undefined,
                }} />
                <span className="muted">{s.label}</span>
                <b style={{ color: s.type === "posneg_bar" && v != null ? (v >= 0 ? "var(--up)" : "var(--down)") : "var(--text)" }}>
                  {v != null && Number.isFinite(v) ? fmtAxis(v, s.unit ?? unit, s.digits ?? digits) : "—"}
                </b>
              </span>
            );
          })}
        </div>
      </div>

      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: "100%", height: "auto", display: "block", cursor: "crosshair", userSelect: "none" }}
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const rx = ((e.clientX - rect.left) / rect.width) * W;
          const idx = Math.round(((rx - padL) / plotW) * (n - 1));
          if (idx >= 0 && idx < n) setHover(idx);
        }}
      >
        <defs>
          {series.filter((s) => s.type === "area").map((s) => (
            <linearGradient key={s.key} id={`grad-${s.key}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={s.color} stopOpacity="0.28" />
              <stop offset="100%" stopColor={s.color} stopOpacity="0.02" />
            </linearGradient>
          ))}
        </defs>

        {/* 水平网格与 Y 轴 */}
        {ticksY.map((t) => {
          const y = padT + plotH * t;
          const val = maxV - (maxV - minV) * t;
          return (
            <g key={t}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke="var(--border)" strokeDasharray="3 3" opacity="0.7" />
              <text x={padL - 6} y={y + 3.5} textAnchor="end" fontSize="10" fill="var(--muted)">
                {fmtAxis(val, unit, digits)}
              </text>
            </g>
          );
        })}

        {/* 零轴线 */}
        {minV < 0 && maxV > 0 ? (
          <line x1={padL} y1={yOf(0)} x2={W - padR} y2={yOf(0)} stroke="var(--text-2)" strokeWidth="1" opacity="0.5" />
        ) : null}

        {/* 参考线（如 荣枯线:50、目标:2%、零利率） */}
        {refLines.map((rl) => {
          if (rl.value < minV || rl.value > maxV) return null;
          const y = yOf(rl.value);
          return (
            <g key={rl.label}>
              <line x1={padL} y1={y} x2={W - padR} y2={y} stroke={rl.color ?? "#f59e0b"} strokeDasharray="5 4" strokeWidth="1.2" />
              <text x={W - padR - 4} y={y - 4} textAnchor="end" fontSize="10" fill={rl.color ?? "#f59e0b"}>
                {rl.label}
              </text>
            </g>
          );
        })}

        {/* 柱状图序列 */}
        {barSeries.map((s, bIdx) => {
          const baseVal = s.type === "posneg_bar" ? 0 : Math.max(minV, 0);
          const yBase = yOf(Math.max(minV, Math.min(maxV, baseVal)));
          return (
            <g key={s.key}>
              {s.values.map((v, i) => {
                if (v == null || !Number.isFinite(v)) return null;
                const cx = xOf(i) - groupW / 2 + bIdx * (singleBarW + 1);
                const yv = yOf(v);
                const yTop = Math.min(yv, yBase);
                const bh = Math.max(1.5, Math.abs(yBase - yv));
                const fill = s.type === "posneg_bar" && barSeries.length === 1
                  ? (v >= 0 ? "#ef4444" : "#10b981")
                  : s.color;
                return (
                  <rect
                    key={i}
                    x={cx}
                    y={yTop}
                    width={singleBarW}
                    height={bh}
                    rx="1"
                    fill={fill}
                    opacity={hIdx === i ? 1 : 0.85}
                  />
                );
              })}
            </g>
          );
        })}

        {/* 面积图与折线图序列 */}
        {series.filter((s) => s.type === "line" || s.type === "area").map((s) => {
          let lineD = "";
          let areaD = "";
          let pen = false;
          let firstX = 0;
          let lastX = 0;
          s.values.forEach((v, i) => {
            if (v == null || !Number.isFinite(v)) {
              pen = false;
              return;
            }
            const x = xOf(i);
            const y = yOf(v);
            if (!pen) {
              firstX = x;
              lineD += `M${x.toFixed(1)},${y.toFixed(1)}`;
              pen = true;
            } else {
              lineD += `L${x.toFixed(1)},${y.toFixed(1)}`;
            }
            lastX = x;
          });
          if (s.type === "area" && lineD) {
            areaD = `${lineD}L${lastX.toFixed(1)},${(padT + plotH).toFixed(1)}L${firstX.toFixed(1)},${(padT + plotH).toFixed(1)}Z`;
          }
          return (
            <g key={s.key}>
              {areaD ? <path d={areaD} fill={`url(#grad-${s.key})`} /> : null}
              {lineD ? (
                <path
                  d={lineD}
                  fill="none"
                  stroke={s.color}
                  strokeWidth={s.dashed ? 1.8 : 1.9}
                  strokeDasharray={s.dashed ? "5 4" : undefined}
                />
              ) : null}
            </g>
          );
        })}

        {/* 悬停十字准星与圆点 */}
        {activeX != null ? (
          <g>
            <line x1={activeX} y1={padT} x2={activeX} y2={padT + plotH} stroke="var(--text-2)" strokeDasharray="3 3" opacity="0.8" />
            {series.filter((s) => s.type === "line" || s.type === "area").map((s) => {
              const v = s.values[activeIdx];
              if (v == null || !Number.isFinite(v)) return null;
              return <circle key={s.key} cx={activeX} cy={yOf(v)} r="3.5" fill={s.color} stroke="var(--panel)" strokeWidth="1.5" />;
            })}
          </g>
        ) : null}

        {/* X 轴日期刻度 */}
        {showXAxis ? ticksX.map((idx, k) => (
          <text
            key={`${idx}-${k}`}
            x={xOf(idx)}
            y={H - 6}
            textAnchor={k === 0 ? "start" : k === ticksX.length - 1 ? "end" : "middle"}
            fontSize="10"
            fill="var(--muted)"
          >
            {dates[idx]}
          </text>
        )) : null}
      </svg>
    </div>
  );
}

/** 上下联动双图 + 底部交互式时间区间双滑块（完整复刻多多量化宏观与工具箱图表体验）。 */
export function DualStackedChart({
  dates,
  upperSeries,
  lowerSeries,
  upperTitle,
  lowerTitle,
  upperUnit = "",
  lowerUnit = "",
  upperDigits = 2,
  lowerDigits = 2,
  upperRefLines = [],
  lowerRefLines = [],
  upperHeight = 230,
  lowerHeight = 160,
  showSlider = true,
}: {
  dates: string[];
  upperSeries: ChartSeriesSpec[];
  lowerSeries?: ChartSeriesSpec[];
  upperTitle?: string;
  lowerTitle?: string;
  upperUnit?: string;
  lowerUnit?: string;
  upperDigits?: number;
  lowerDigits?: number;
  upperRefLines?: RefLineSpec[];
  lowerRefLines?: RefLineSpec[];
  upperHeight?: number;
  lowerHeight?: number;
  showSlider?: boolean;
}) {
  const n = dates.length;
  const [startPct, setStartPct] = useState(0);
  const [endPct, setEndPct] = useState(100);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const sIdx = Math.max(0, Math.min(Math.floor((startPct / 100) * Math.max(0, n - 1)), Math.max(0, n - 2)));
  const eIdx = Math.max(sIdx + 1, Math.min(Math.ceil((endPct / 100) * Math.max(0, n - 1)), Math.max(0, n - 1)));

  const slicedDates = useMemo(() => dates.slice(sIdx, eIdx + 1), [dates, sIdx, eIdx]);
  const slicedUpper = useMemo(
    () => upperSeries.map((s) => ({ ...s, values: s.values.slice(sIdx, eIdx + 1) })),
    [upperSeries, sIdx, eIdx]
  );
  const slicedLower = useMemo(
    () => (lowerSeries ?? []).map((s) => ({ ...s, values: s.values.slice(sIdx, eIdx + 1) })),
    [lowerSeries, sIdx, eIdx]
  );

  if (n < 2) return <div className="muted tiny" style={{ padding: 16 }}>数据点不足，暂无法绘制图表</div>;

  return (
    <div style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 10, padding: "12px 14px" }}>
      <SeriesChart
        dates={slicedDates}
        series={slicedUpper}
        title={upperTitle}
        unit={upperUnit}
        digits={upperDigits}
        refLines={upperRefLines}
        height={upperHeight}
        showXAxis={!slicedLower.length}
        hoverIdx={hoverIdx}
        onHoverIdx={setHoverIdx}
      />

      {slicedLower.length > 0 ? (
        <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px dashed var(--border)" }}>
          <SeriesChart
            dates={slicedDates}
            series={slicedLower}
            title={lowerTitle}
            unit={lowerUnit}
            digits={lowerDigits}
            refLines={lowerRefLines}
            height={lowerHeight}
            includeZero
            showXAxis
            hoverIdx={hoverIdx}
            onHoverIdx={setHoverIdx}
          />
        </div>
      ) : null}

      {showSlider && n > 10 ? (
        <div className="row gap8 mt8" style={{ paddingTop: 6, borderTop: "1px solid var(--border)" }}>
          <span className="tiny muted">时间滑块</span>
          <input
            type="range"
            min={0}
            max={Math.max(0, endPct - 5)}
            value={startPct}
            onChange={(e) => setStartPct(Number(e.target.value))}
            style={{ flex: 1 }}
          />
          <input
            type="range"
            min={Math.min(100, startPct + 5)}
            max={100}
            value={endPct}
            onChange={(e) => setEndPct(Number(e.target.value))}
            style={{ flex: 1 }}
          />
          <span className="tiny mono muted">
            {slicedDates[0]} ~ {slicedDates[slicedDates.length - 1]} ({slicedDates.length}点)
          </span>
          {startPct > 0 || endPct < 100 ? (
            <button className="btn ghost sm" onClick={() => { setStartPct(0); setEndPct(100); }}>重置</button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/** 矩形树图热力图（面积=成交额/市值，颜色=涨跌幅，1:1 复刻行情热力图）。 */
export function TreemapChart({
  items,
  height = 460,
  onClickItem,
  onContextItem,
}: {
  items: { code: string; name: string; change_pct: number | null; amount: number; industry?: string }[];
  height?: number;
  onClickItem?: (item: { code: string; name: string }) => void;
  onContextItem?: (e: React.MouseEvent, item: { code: string; name: string }) => void;
}) {
  const [hover, setHover] = useState<(typeof items)[number] | null>(null);

  const rects = useMemo(() => {
    const sorted = [...items]
      .filter((x) => x.amount > 0)
      .sort((a, b) => b.amount - a.amount)
      .slice(0, 64);
    const total = sorted.reduce((s, x) => s + x.amount, 0) || 1;
    // 简明二分支撑切分算法，确保矩形接近正方形且 100% 铺满画布
    const out: { x: number; y: number; w: number; h: number; item: (typeof items)[number] }[] = [];
    const layout = (list: typeof sorted, x: number, y: number, w: number, h: number) => {
      if (!list.length || w <= 0 || h <= 0) return;
      if (list.length === 1) {
        out.push({ x, y, w, h, item: list[0] });
        return;
      }
      const sum = list.reduce((s, a) => s + a.amount, 0) || 1;
      let acc = 0;
      let split = 1;
      for (let i = 0; i < list.length - 1; i++) {
        acc += list[i].amount;
        if (acc >= sum * 0.48) {
          split = i + 1;
          break;
        }
      }
      const left = list.slice(0, split);
      const right = list.slice(split);
      const leftRatio = left.reduce((s, a) => s + a.amount, 0) / sum;
      if (w >= h) {
        const lw = w * leftRatio;
        layout(left, x, y, lw, h);
        layout(right, x + lw, y, w - lw, h);
      } else {
        const lh = h * leftRatio;
        layout(left, x, y, w, lh);
        layout(right, x, y + lh, w, h - lh);
      }
    };
    layout(sorted, 0, 0, 1000, height);
    return { out, total };
  }, [items, height]);

  const colorOf = (pct: number | null) => {
    if (pct == null) return "#334155";
    if (pct >= 5) return "#b91c1c";
    if (pct >= 2) return "#dc2626";
    if (pct > 0.2) return "#ef4444";
    if (pct <= -5) return "#047857";
    if (pct <= -2) return "#059669";
    if (pct < -0.2) return "#10b981";
    return "#475569";
  };

  return (
    <div style={{ position: "relative" }}>
      {hover ? (
        <div className="tiny mono mb8" style={{ padding: "6px 10px", background: "var(--panel-2)", borderRadius: 6, border: "1px solid var(--border)" }}>
          <b>{hover.name}</b> ({hover.code}) {hover.industry ? `· ${hover.industry}` : ""} ·
          涨跌幅 <b className={(hover.change_pct ?? 0) >= 0 ? "up" : "down"}>
            {hover.change_pct != null ? `${hover.change_pct >= 0 ? "+" : ""}${hover.change_pct.toFixed(2)}%` : "—"}
          </b> · 成交/规模 {(hover.amount / 1e8).toFixed(2)} 亿
        </div>
      ) : null}
      <svg viewBox={`0 0 1000 ${height}`} style={{ width: "100%", height: "auto", display: "block", borderRadius: 8, overflow: "hidden" }}>
        {rects.out.map((r) => {
          const chg = r.item.change_pct;
          const showLabel = r.w > 54 && r.h > 30;
          const showSub = r.w > 64 && r.h > 48;
          return (
            <g
              key={r.item.code + r.item.name}
              style={{ cursor: "pointer" }}
              onMouseEnter={() => setHover(r.item)}
              onMouseLeave={() => setHover(null)}
              onClick={() => onClickItem?.(r.item)}
              onContextMenu={(e) => onContextItem?.(e, r.item)}
            >
              <rect
                x={r.x + 1}
                y={r.y + 1}
                width={Math.max(1, r.w - 2)}
                height={Math.max(1, r.h - 2)}
                rx="3"
                fill={colorOf(chg)}
                stroke="var(--bg)"
                strokeWidth="1"
              />
              {showLabel ? (
                <text
                  x={r.x + r.w / 2}
                  y={r.y + r.h / 2 - (showSub ? 4 : -4)}
                  textAnchor="middle"
                  fontSize={Math.min(14, Math.max(10, r.w / 8))}
                  fontWeight="600"
                  fill="#ffffff"
                >
                  {r.item.name.slice(0, 7)}
                </text>
              ) : null}
              {showSub ? (
                <text
                  x={r.x + r.w / 2}
                  y={r.y + r.h / 2 + 13}
                  textAnchor="middle"
                  fontSize="11"
                  fill="rgba(255,255,255,0.9)"
                >
                  {chg != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/** 产业链交互式 SVG 思维导图（根节点 → 环节分类 → 龙头个股实时涨跌节点）。 */
export function ChainMindmapGraph({
  title,
  nodes,
  edges,
  onPickStock,
  onContextStock,
}: {
  title: string;
  nodes: Record<string, unknown>[];
  edges: Record<string, unknown>[];
  onPickStock: (code: string) => void;
  onContextStock: (e: React.MouseEvent, code: string, name: string) => void;
}) {
  const [zoom, setZoom] = useState(1);

  const layout = useMemo(() => {
    const byId = new Map<number, Record<string, unknown>>();
    const children = new Map<number, number[]>();
    const hasParent = new Set<number>();

    nodes.forEach((n, idx) => {
      const id = Number(n.id ?? idx + 1);
      byId.set(id, { ...n, _id: id });
    });
    edges.forEach((e) => {
      const s = Number(e.source_node_id);
      const t = Number(e.target_node_id);
      if (byId.has(s) && byId.has(t)) {
        const arr = children.get(s) ?? [];
        if (!arr.includes(t)) arr.push(t);
        children.set(s, arr);
        hasParent.add(t);
      }
    });
    nodes.forEach((n, idx) => {
      const id = Number(n.id ?? idx + 1);
      const pid = n.parent_id != null ? Number(n.parent_id) : null;
      if (pid && byId.has(pid) && !hasParent.has(id)) {
        const arr = children.get(pid) ?? [];
        if (!arr.includes(id)) arr.push(id);
        children.set(pid, arr);
        hasParent.add(id);
      }
    });

    const roots = Array.from(byId.keys()).filter((id) => !hasParent.has(id));
    if (!roots.length && byId.size) roots.push(Array.from(byId.keys())[0]);

    const positioned = new Map<number, { x: number; y: number; depth: number; node: Record<string, unknown> }>();
    const links: { from: number; to: number }[] = [];
    let cursorY = 36;
    const colW = 240;
    const rowH = 44;

    const visit = (id: number, depth: number, visited: Set<number>): number => {
      if (visited.has(id)) return cursorY;
      visited.add(id);
      const kids = children.get(id) ?? [];
      if (!kids.length) {
        const y = cursorY;
        cursorY += rowH;
        positioned.set(id, { x: 24 + depth * colW, y, depth, node: byId.get(id)! });
        return y;
      }
      const ys: number[] = [];
      for (const k of kids) {
        links.push({ from: id, to: k });
        ys.push(visit(k, depth + 1, visited));
      }
      const midY = (ys[0] + ys[ys.length - 1]) / 2;
      positioned.set(id, { x: 24 + depth * colW, y: midY, depth, node: byId.get(id)! });
      return midY;
    };

    const visited = new Set<number>();
    roots.forEach((r) => visit(r, 0, visited));
    // 兜底任何未连通节点
    for (const id of byId.keys()) {
      if (!visited.has(id)) visit(id, 1, visited);
    }

    const maxX = Math.max(760, ...Array.from(positioned.values()).map((p) => p.x + 220));
    const maxY = Math.max(240, cursorY + 24);
    return { positioned, links, width: maxX, height: maxY };
  }, [nodes, edges]);

  return (
    <div style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 10, padding: 10 }}>
      <div className="row between mb8">
        <b style={{ fontSize: 13 }}>{title} · 产业链上下游思维导图（共 {nodes.length} 节点）</b>
        <div className="row gap6">
          <button className="btn ghost sm" onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.15).toFixed(2)))}>缩小 -</button>
          <span className="tiny mono muted">{Math.round(zoom * 100)}%</span>
          <button className="btn ghost sm" onClick={() => setZoom((z) => Math.min(1.5, +(z + 0.15).toFixed(2)))}>放大 +</button>
          <button className="btn ghost sm" onClick={() => setZoom(1)}>重置</button>
        </div>
      </div>
      <div style={{ overflow: "auto", maxHeight: 520, borderRadius: 8, background: "var(--bg)" }}>
        <svg
          width={Math.round(layout.width * zoom)}
          height={Math.round(layout.height * zoom)}
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          style={{ display: "block" }}
        >
          {layout.links.map((lk, i) => {
            const a = layout.positioned.get(lk.from);
            const b = layout.positioned.get(lk.to);
            if (!a || !b) return null;
            const x1 = a.x + 178;
            const y1 = a.y;
            const x2 = b.x;
            const y2 = b.y;
            const mx = (x1 + x2) / 2;
            return (
              <path
                key={i}
                d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`}
                fill="none"
                stroke="var(--border-strong, #334155)"
                strokeWidth="1.5"
              />
            );
          })}
          {Array.from(layout.positioned.values()).map((p) => {
            const sc = p.node.stock_code ? String(p.node.stock_code) : "";
            const name = String(p.node.node_name ?? p.node.name ?? "");
            const chg = typeof p.node.change_pct === "number" ? p.node.change_pct : null;
            const isStock = Boolean(sc);
            const fill = p.depth === 0 ? "#1e3a8a" : isStock ? "var(--panel)" : "var(--panel-2)";
            const stroke = isStock ? (chg != null ? (chg >= 0 ? "#ef4444" : "#10b981") : "var(--accent)") : "var(--border)";
            return (
              <g
                key={Number(p.node._id)}
                transform={`translate(${p.x}, ${p.y - 16})`}
                style={{ cursor: isStock ? "pointer" : "default" }}
                onClick={() => { if (isStock) onPickStock(sc); }}
                onContextMenu={(e) => { if (isStock) onContextStock(e, sc, name); }}
              >
                <rect width="178" height="32" rx="6" fill={fill} stroke={stroke} strokeWidth="1.3" />
                <text x="10" y="20" fontSize="11.5" fontWeight={p.depth === 0 ? "700" : "500"} fill={p.depth === 0 ? "#fff" : "var(--text)"}>
                  {name.slice(0, 11)}
                </text>
                {isStock ? (
                  <text x="170" y="20" textAnchor="end" fontSize="10.5" fontWeight="600" fill={chg == null ? "var(--muted)" : chg >= 0 ? "#ef4444" : "#10b981"}>
                    {chg != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : sc}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
