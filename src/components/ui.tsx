import { Component, useState, type ErrorInfo, type ReactNode } from "react";

/** 视图级错误边界。
 *
 * React 18 里任何一个组件在渲染期抛错，React 会卸载**整棵树**——用户看到
 * 的是纯白窗口，连导航都没了，还以为程序卡死。真实发生过：一处理不了的
 * 字符串进了 `toFixed`，整页白掉。边界把爆炸关在内容区里，同时把原始报错
 * 原文摆出来（不是"出错了"三个字），用户能直接截图反馈。
 */
export class ErrorBoundary extends Component<
  { children: ReactNode; scope?: string; resetKey?: string },
  { error: Error | null }
> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 控制台留完整栈：打包版用户看不到 DevTools，但日志文件能带上。
    console.error(`[${this.props.scope ?? "view"}] 渲染失败`, error, info.componentStack);
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="error-box" style={{ margin: 16 }}>
        <div className="row between">
          <b>这块界面渲染失败了</b>
          <button className="btn sm" onClick={() => this.setState({ error: null })}>重试</button>
        </div>
        <div className="tiny muted mt8">
          页面其余部分仍可正常使用；切换左侧任意模块即可继续。
        </div>
        <div className="error-text tiny mt8">{this.state.error.message}</div>
      </div>
    );
  }
}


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
  value: unknown;
  digits?: number;
  suffix?: string;
}) {
  const v = typeof value === "number" && Number.isFinite(value)
    ? value
    : typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))
      ? Number(value)
      : null;
  if (v === null) return <span className="null">—</span>;
  const cls = v > 0 ? "up" : v < 0 ? "down" : "flat";
  return (
    <span className={`num ${cls}`}>
      {v > 0 ? "+" : ""}{v.toFixed(digits)}{suffix}
    </span>
  );
}

/** 「加入组合」小表单：份额 + 成本，一次只加一只。
 *
 * 为什么不用 window.prompt：桌面端 WebView 的 prompt 在 macOS 上会被拦截
 * （返回 null），用户点了没反应还以为是按钮坏了。内联表单最稳。
 */
export function AddPosition({
  onAdd, defaultShares = 1000, compact = true,
}: {
  onAdd: (shares: number, cost: number) => Promise<void> | void;
  defaultShares?: number;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [shares, setShares] = useState(String(defaultShares));
  const [cost, setCost] = useState("");
  const [busy, setBusy] = useState(false);
  if (!open) {
    return (
      <button className={`btn ghost ${compact ? "sm" : ""}`} onClick={() => setOpen(true)}>
        加入组合
      </button>
    );
  }
  const s = Number(shares), c = Number(cost);
  const ok = Number.isFinite(s) && s > 0 && Number.isFinite(c) && c >= 0 && cost !== "";
  return (
    <span className="add-pos">
      <input className="minput" value={shares} onChange={(e) => setShares(e.target.value)}
        placeholder="份额" />
      <input className="minput" value={cost} onChange={(e) => setCost(e.target.value)}
        placeholder="成本价" />
      <button className="btn sm" disabled={!ok || busy}
        onClick={async () => {
          setBusy(true);
          try { await onAdd(s, c); setOpen(false); } finally { setBusy(false); }
        }}>确认</button>
      <button className="btn ghost sm" onClick={() => setOpen(false)}>取消</button>
    </span>
  );
}
