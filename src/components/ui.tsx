import type { ReactNode } from "react";

export function Panel({
  title, extra, children, className, dense,
}: {
  title?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
  dense?: boolean;
}) {
  return (
    <section className={`panel ${className ?? ""}`}>
      {title ? (
        <header className="panel-head">
          <h2>{title}</h2>
          {extra ? <div className="panel-extra">{extra}</div> : null}
        </header>
      ) : null}
      <div className={dense ? "panel-body dense" : "panel-body"}>{children}</div>
    </section>
  );
}

export function Stat({
  label, value, tone, hint, mono = true,
}: {
  label: string;
  value: ReactNode;
  tone?: "up" | "down" | "flat" | "";
  hint?: string;
  mono?: boolean;
}) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className={`stat-value ${tone ?? ""} ${mono ? "num" : ""}`}>{value}</div>
      {hint ? <div className="stat-hint">{hint}</div> : null}
    </div>
  );
}

export function Badge({
  children, tone, title,
}: {
  children: ReactNode;
  tone?: "up" | "down" | "warn" | "info" | "";
  title?: string;
}) {
  return <span className={`badge ${tone ?? ""}`} title={title}>{children}</span>;
}

export function Loading({ text = "加载中…" }: { text?: string }) {
  return <div className="loading"><span className="spinner" />{text}</div>;
}

export function ErrorBox({
  error, onRetry,
}: {
  error: string | null | undefined;
  onRetry?: () => void;
}) {
  if (!error) return null;
  return (
    <div className="error-box">
      <div className="error-text">{error}</div>
      {onRetry ? <button className="btn ghost sm" onClick={onRetry}>重试</button> : null}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Segmented<T extends string>({
  options, value, onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="segmented">
      {options.map((o) => (
        <button
          key={o.value}
          className={o.value === value ? "seg active" : "seg"}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** 有符号涨跌单元格。 */
export function Chg({
  value, digits = 2, suffix = "%",
}: {
  value: number | null | undefined;
  digits?: number;
  suffix?: string;
}) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return <span className="null">—</span>;
  }
  const cls = value > 0 ? "up" : value < 0 ? "down" : "flat";
  return (
    <span className={`num ${cls}`}>
      {value > 0 ? "+" : ""}{value.toFixed(digits)}{suffix}
    </span>
  );
}
