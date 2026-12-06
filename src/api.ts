/**
 * 本机服务客户端。
 *
 * 所有接口都来自同机 sidecar（127.0.0.1:17877），不走外网。
 * 错误一律抛出后端原文（含源名与原因），界面上照实显示 ——
 * 不把"取不到"糊成"暂无数据"。
 */

export const API_BASE = "http://127.0.0.1:17877";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** 带重试的请求。
 *
 * 为什么必须重试：sidecar 是 PyInstaller onefile，启动要解包（本机实测 1~4 秒），
 * 而窗口是立刻显示的。不重试的话首屏必然报一次"本机服务未响应"，
 * 用户看到的是"装好了但坏了"——即使 2 秒后服务已就绪（血证 2026-12-06）。
 * 只对**连不上**（status 0）重试；服务真返回 4xx/5xx 就照实抛，不要拿重试掩盖错误。
 */
async function req<T>(path: string, init?: RequestInit): Promise<T> {
  let lastErr: unknown = null;
  for (let attempt = 0; attempt < 6; attempt++) {
    let resp: Response;
    try {
      resp = await fetch(API_BASE + path, {
        ...init,
        headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      });
    } catch (e) {
      lastErr = e;
      await sleep(300 * (attempt + 1));   // 0.3s / 0.6s / 0.9s …累计约 6s
      continue;
    }
    const text = await resp.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = { detail: text.slice(0, 500) };
    }
    if (!resp.ok) {
      const d = (body as { detail?: unknown })?.detail;
      const msg = typeof d === "string" ? d : JSON.stringify(d ?? body);
      throw new ApiError(resp.status, msg);
    }
    return body as T;
  }
  throw new ApiError(0, `本机服务未响应（${API_BASE}）。${
    lastErr instanceof Error ? lastErr.message : String(lastErr)}`);
}

// ---------------- 类型 ----------------

export interface Quote {
  code: string | null;
  name: string | null;
  price: number | null;
  high: number | null;
  low: number | null;
  open: number | null;
  prev_close: number | null;
  volume: number | null;
  amount: number | null;
  volume_ratio: number | null;
  turnover: number | null;
  change: number | null;
  change_pct: number | null;
  pe: number | null;
  pb: number | null;
  market_cap: number | null;
  float_cap: number | null;
  industry: string | null;
}

export interface Bar {
  date: string;
  open: number;
  close: number;
  high: number;
  low: number;
  volume: number | null;
}

export interface KlineBlock {
  total: number;
  returned: number;
  truncated: boolean;
  source: string | null;
  /** qfq 前复权 / none 未复权（新浪日K无复权参数）；null = 库内未知 */
  fqt?: "qfq" | "none" | null;
  fetched: number | null;
  dropped_missing_close?: number;
  rows: Bar[];
}

export interface Signal {
  key: string;
  name: string;
  desc: string;
  params: Record<string, number>;
  signal: "持有" | "空仓" | null;
  error: string | null;
}

export interface StockDetail {
  symbol: string;
  market: string;
  name: string | null;
  quote: Quote | null;
  quote_error: string | null;
  kline: KlineBlock;
  indicators: Record<string, (number | null)[]>;
  indicators_last: Record<string, number | null>;
  signals: Signal[];
  as_of: string;
}

export interface IndexRow {
  code: string; name: string;
  price: number | null; change_pct: number | null;
  change: number | null; amount: number | null;
}

export interface SectorRow {
  code: string; name: string;
  change_pct: number | null;
  main_inflow: number | null;
  up_count: number | null; down_count: number | null;
  leader: string | null; leader_pct: number | null;
  count?: number | null; amount?: number | null;
}

export interface FundRow {
  code: string; name: string;
  price: number | null; change_pct: number | null;
  change: number | null; volume: number | null;
  amount: number | null; high: number | null; low: number | null;
}

export interface Breadth {
  temperature: number;
  state: string;
  advice: string;
  breadth: {
    up: number; down: number; flat: number; valid: number;
    up_ratio: number; up_5pct: number; down_5pct: number;
    limit_up: number; limit_down: number;
  };
  total_amount: number;
  amount_in_yi: number;
  source_note: string;
}

export interface SnapshotInfo {
  total: number; fetched: number; complete: boolean;
  age_seconds: number | null; missing: number;
  source: string | null; note: string | null;
}

/** 带来源的块。source 必须显示出来：兜底到新浪时字段会缺，
 *  不写明来源与缺什么，用户只会以为平台坏了。 */
export interface Block<T> {
  rows: T[];
  source: string | null;
  note: string | null;
}

export interface Overview {
  as_of: string;
  indices: IndexRow[] | null;
  indices_error: string | null;
  breadth: Breadth | null;
  breadth_error: string | null;
  gainers: SnapshotRow[] | null;
  losers: SnapshotRow[] | null;
  universe: { total: number; with_change: number } | null;
  sectors_industry: Block<SectorRow> | null;
  sectors_industry_error: string | null;
  sectors_concept: Block<SectorRow> | null;
  sectors_concept_error: string | null;
  funds: Block<FundRow> | null;
  funds_error: string | null;
  snapshot: SnapshotInfo;
  warning?: string;
}

export interface SnapshotRow {
  code: string; name: string;
  price: number | null; change_pct: number | null;
  change?: number | null; amount?: number | null;
  volume_ratio?: number | null; turnover?: number | null;
  pe?: number | null; pb?: number | null;
  market_cap?: number | null; main_inflow?: number | null;
  industry?: string | null;
}

export interface ScanResult {
  total_scanned: number;
  matched_snapshot: number;
  pattern_checked: number;
  pattern_errors: number;
  results: {
    code: string; name: string;
    price: number | null; change_pct: number | null;
    patterns: string[]; score: number;
    detail: Record<string, unknown>;
  }[];
  diagnostics: { skipped_conditions: string[]; snapshot: SnapshotInfo; note: string };
  cost_ms: Record<string, number>;
  as_of: string;
}

export interface BacktestStats {
  total_return: number | null;
  annual_return: number | null;
  max_drawdown: number | null;
  sharpe: number | null;
  volatility: number | null;
  trade_count: number;
  round_trips: number;
  win_rate: number | null;
  avg_win: number | null;
  avg_loss: number | null;
  profit_factor: number | null;
  final_equity: number | null;
  days: number;
  excess_return?: number | null;
}

export interface BacktestResult {
  run_id: number;
  symbol: string;
  strategy: string;
  strategy_name: string;
  params: Record<string, number>;
  bars: number;
  range: { start: string; end: string };
  split_date: string | null;
  source: string | null;
  stats: BacktestStats;
  oos_stats: BacktestStats | null;
  benchmark: { buy_hold_return: number | null; buy_hold_max_dd: number | null };
  equity_curve: {
    date: string; equity: number; cash: number;
    position_value: number; shares: number; in_oos: boolean;
  }[];
  trades: {
    date: string; action: string; price: number; shares: number;
    amount: number; fee: number; reason: string; pnl: number | null;
  }[];
  warnings: string[];
  config: Record<string, number | null>;
  as_of: string;
}

export interface StrategyMeta {
  key: string; name: string; desc: string;
  params: Record<string, number>;
}

export interface TimingIndex {
  index: string; source: string | null; bars: number;
  /** 复权口径：qfq 前复权 / none 未复权（新浪日K无复权参数）。null = 未知。 */
  fqt?: "qfq" | "none" | null;
  last_close: number; ma20: number | null; ma60: number | null;
  above_ma20: boolean | null; above_ma60: boolean | null;
  bullish_count: number; total_strategies: number;
  bullish_ratio: number | null; stance: string;
  views: { key: string; name: string; bullish: boolean | null }[];
}

export interface WatchRow {
  code: string; name: string | null; note: string | null;
  added_at: string; group_name: string;
  price: number | null; change_pct: number | null; change: number | null;
  turnover: number | null; volume_ratio: number | null; pe: number | null;
  amount: number | null; main_inflow: number | null; quoted: boolean;
}

export interface DiagnosticCheck {
  name: string; ok: boolean; ms: number;
  detail: Record<string, unknown> | null; error: string | null;
}

// ---------------- 接口 ----------------

type Q = Record<string, string | number | boolean | undefined>;

function qs(params: Q): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const api = {
  health: () => req<{ ok: boolean; version: string; db: string }>("/health"),

  overview: () => req<Overview>("/api/market/overview"),

  stock: (symbol: string, limit = 250, refresh = false) =>
    req<StockDetail>(`/api/stock/${encodeURIComponent(symbol)}` +
      qs({ limit, refresh })),

  kline: (symbol: string, limit = 250, refresh = false) =>
    req<{ symbol: string; total: number; returned: number; truncated: boolean;
      source: string | null; rows: Bar[] }>(
      "/api/kline/daily" + qs({ symbol, limit, refresh })),

  scan: (body: Record<string, unknown>) =>
    req<ScanResult>("/api/scan", { method: "POST", body: JSON.stringify(body) }),

  backtest: (body: Record<string, unknown>) =>
    req<BacktestResult>("/api/backtest", {
      method: "POST", body: JSON.stringify(body),
    }),

  strategies: () => req<{ rows: StrategyMeta[] }>("/api/strategies"),

  search: (q: string, limit = 20) =>
    req<{ query: string; total: number; rows: SnapshotRow[]; snapshot: SnapshotInfo }>(
      "/api/search" + qs({ q, limit })),

  timingIndex: (symbol = "sh000001") =>
    req<TimingIndex>("/api/timing/index" + qs({ symbol })),

  timingMarket: () => req<{ breadth: Breadth; as_of: string }>("/api/timing/market"),

  watchlist: () =>
    req<{ rows: WatchRow[]; quote_error: string | null; missing: string[];
      as_of: string }>("/api/watchlist"),

  watchAdd: (code: string, note?: string) =>
    req<{ ok: boolean; code: string; name?: string; already: boolean }>(
      "/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ code, note, group_name: "默认" }),
      }),

  watchDel: (code: string) =>
    req<{ ok: boolean; code: string }>(`/api/watchlist/${code}`, {
      method: "DELETE",
    }),

  diagnostics: () =>
    req<{
      version: string; db: string; as_of: string; all_ok: boolean;
      checks: DiagnosticCheck[];
    }>("/api/diagnostics"),
};
