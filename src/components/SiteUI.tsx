import { type ReactNode, useEffect, useState } from "react";

/** 站点 MetricCardBar：顶部指标条（label value suffix），colorClass: up/down */
export function MetricBar({ metrics }: { metrics: { label: string; value: ReactNode; suffix?: ReactNode; colorClass?: string }[] }) {
  return (
    <div className="site-metric-bar">
      {metrics.map((m, i) => (
        <span key={i} className="site-metric">
          <span className="site-metric-label">{m.label}</span>
          <span className={`site-metric-value ${m.colorClass ?? ""}`}>{m.value}</span>
          {m.suffix ? <span className={`site-metric-suffix ${m.colorClass ?? ""}`}>{m.suffix}</span> : null}
        </span>
      ))}
    </div>
  );
}

/** 站点 ToolbarCard：左右两栏工具条 */
export function Toolbar({ left, right }: { left?: ReactNode; right?: ReactNode }) {
  return (
    <div className="site-toolbar">
      <div className="site-toolbar-left">{left}</div>
      <div className="site-toolbar-right">{right}</div>
    </div>
  );
}

/** element-plus radio-group(button 样式) */
export function RadioBtns<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="site-radio-group">
      {options.map((o) => (
        <button key={o.value} className={`site-radio${value === o.value ? " on" : ""}`} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

/** element-plus checkbox-group（多选，保持原站"可全部取消"的行为由调用方决定） */
export function CheckGroup({ value, options, onChange }: { value: string[]; options: { value: string; label: string }[]; onChange: (v: string[]) => void }) {
  return (
    <div className="site-check-group">
      {options.map((o) => {
        const on = value.includes(o.value);
        return (
          <label key={o.value} className={`site-check${on ? " on" : ""}`}>
            <input type="checkbox" checked={on} onChange={() => onChange(on ? value.filter((x) => x !== o.value) : [...value, o.value])} />
            <span>{o.label}</span>
          </label>
        );
      })}
    </div>
  );
}

/** element-plus pagination：total, sizes, prev, pager, next, jumper */
export function Pager({ total, page, size, onPage, onSize, sizes = [12, 20, 50, 100] }: {
  total: number; page: number; size: number; onPage: (p: number) => void; onSize: (s: number) => void; sizes?: number[];
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  const [jump, setJump] = useState(String(page));
  useEffect(() => setJump(String(page)), [page]);
  const nums: (number | "…")[] = [];
  for (let i = 1; i <= pages; i++) {
    if (i === 1 || i === pages || Math.abs(i - page) <= 2) nums.push(i);
    else if (nums[nums.length - 1] !== "…") nums.push("…");
  }
  return (
    <div className="site-pager">
      <span className="muted tiny">共 {total} 条</span>
      <select className="input" value={size} onChange={(e) => onSize(Number(e.target.value))} style={{ width: 92 }}>
        {sizes.map((s) => <option key={s} value={s}>{s}条/页</option>)}
      </select>
      <button className="btn ghost sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>‹</button>
      {nums.map((n, i) => n === "…" ? <span key={i} className="muted">…</span> :
        <button key={i} className={`btn sm${n === page ? "" : " ghost"}`} onClick={() => onPage(n)}>{n}</button>)}
      <button className="btn ghost sm" disabled={page >= pages} onClick={() => onPage(page + 1)}>›</button>
      <span className="muted tiny">前往</span>
      <input className="input" style={{ width: 52 }} value={jump} onChange={(e) => setJump(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") { const n = Math.min(pages, Math.max(1, parseInt(jump) || 1)); onPage(n); } }} />
      <span className="muted tiny">页</span>
    </div>
  );
}

/** 站点式表格壳（stripe + 固定表头滚动） */
export function SiteCard({ title, extra, children }: { title?: ReactNode; extra?: ReactNode; children: ReactNode }) {
  return (
    <div className="site-card">
      {title ? <div className="site-card-head"><span>{title}</span>{extra}</div> : null}
      <div className="site-card-body">{children}</div>
    </div>
  );
}
