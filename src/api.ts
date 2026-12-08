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
 * sidecar 启动需要解包，窗口却是立刻显示的，首屏会短暂连不上。
 * 只对连不上（status 0）重试；服务真返回 4xx/5xx 就照实抛。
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

export interface MinutePoint {
  date: string | null;
  time: string;
  price: number | null;
  /** 该分钟增量成交量（手） */
  volume: number | null;
  /** 当日累计均价 */
  avg: number | null;
}

export interface MinuteData {
  symbol: string;
  market: string;
  points: MinutePoint[];
  source: string;
  date: string | null;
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
  etfs?: { code: string; name: string }[];
}

export interface FundRow {
  code: string; name: string;
  /** 交易所市场；后端由 `market_of_fund_code` 统一给出，前端不许自己按前缀猜。 */
  market?: string | null;
  kind?: string | null;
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

export interface GreedPart {
  name: string; score: number | null; weight: number;
  counted: boolean; evidence: string;
}

export interface GreedTemp {
  score: number | null; state: string;
  counted_parts: number; total_parts: number;
  title: string; parts: GreedPart[];
}

export interface CalendarStatus {
  date: string; time: string; weekday: string;
  is_trading_day: boolean; session: string; detail: string;
  upcoming_holidays: { date: string; name: string }[];
}

export interface Overview {
  as_of: string;
  indices: IndexRow[] | null;
  indices_error: string | null;
  breadth: Breadth | null;
  breadth_error: string | null;
  greed?: GreedTemp | null;
  calendar?: CalendarStatus | null;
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
  /** 后端 `market_of_code` 推断（sh/sz/bj）—— 快照源本身不回市场字段。 */
  market?: string | null;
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
  /** 因"买不起一手"而未成交的信号次数，以及观察到的一手成本（元）。 */
  lot?: LotInfo;
  config: Record<string, number | null>;
  as_of: string;
}

export interface StrategyMeta {
  key: string; name: string; desc: string;
  params: Record<string, number>;
  /** 出自哪套体系（如"洞见财富 App · 情绪模块"），非内置来源为 null */
  origin?: string | null;
}

export interface StrategyEvent {
  date: string; side: "buy" | "sell"; price: number;
  /** 触发后 N 根的涨跌幅；不足 N 根为 null，不拿"至今涨幅"冒充 */
  after: number | null; lookahead: number;
}

export interface StrategyEvents {
  symbol: string; strategy: string; name: string;
  params: Record<string, number>;
  bars: number; total: number; lookahead: number;
  /** 触发后上涨的买点占比；没有已到期的买点为 null */
  hit_rate: number | null;
  events: StrategyEvent[];
}

export interface BacktestBatchRow {
  strategy: string;
  strategy_name: string;
  params: Record<string, number>;
  stats: BacktestStats | null;
  oos_stats: BacktestStats | null;
  warnings: string[];
  /** 因"买不起一手"而未成交的信号次数，以及观察到的一手成本（元）。 */
  lot?: LotInfo;
  equity: { date: string; equity: number }[];
  error?: string;
}

/** 一手成本。只给一句告警文字，用户只能读完再自己改输入框；
 *  结构化之后界面才能直接给「把本金调到够一手」的按钮。
 *
 *  `cost` 是一手多少钱，`cash` 是**要买得起这一手所需的初始本金** ——
 *  策略按权重下单时这两者差好几倍，按钮必须用后者，否则点了仍然零成交。 */
export interface LotInfo {
  blocked: number;
  cost: number;
  cash: number;
}

export interface BacktestBatchResult {
  symbol: string;
  market: string;
  bars: number;
  range: { start: string; end: string };
  split_date: string | null;
  source: string | null;
  benchmark: { buy_hold_return: number | null; buy_hold_max_dd: number | null };
  strategies: BacktestBatchRow[];
  config: Record<string, number | null>;
  as_of: string;
}

export interface BacktestRunRow {
  id: number;
  code: string;
  strategy: string;
  strategy_name: string;
  stats: BacktestStats | null;
  oos_stats: BacktestStats | null;
  created_at: string;
  warnings: string | null;
  params: Record<string, number>;
  config: Record<string, number | null>;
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
  /** 统一 key：`sh600519` / `sh510300` / `of000001` —— 增删都用它 */
  key: string;
  code: string; market: string; kind: string;
  name: string | null; note: string | null;
  added_at: string; group_name: string;
  /** 四笔钱标签：活钱 / 稳钱 / 长钱 / 进攻钱 / "" */
  bucket?: string;
  price: number | null; change_pct: number | null; change: number | null;
  turnover: number | null; volume_ratio: number | null; pe: number | null;
  amount: number | null; main_inflow: number | null;
  /** `最新价` 或 `净值` —— 基金没有"现价"，标错口径会被当成行情 */
  price_label: string;
  quoted: boolean;
}

/** 统一搜索结果。kind 决定点进去是哪一个详情页，key 是唯一入口。 */
export interface SearchHit {
  key: string; code: string; market: string;
  kind: "stock" | "etf" | "lof" | "index" | "fund_otc";
  name: string | null;
  type_label: string;
  price: number | null;
  change_pct: number | null;
  price_label: string;
  change?: number | null; amount?: number | null;
  turnover?: number | null; pe?: number | null;
  market_cap?: number | null; industry?: string | null;
  exact?: boolean;
}

export interface SearchResult {
  query: string; total: number;
  rows: SearchHit[]; stocks: SearchHit[]; funds: SearchHit[];
  exact: string | null;
  snapshot: SnapshotInfo;
}

// ---------------- 基金 ----------------

export interface NavPoint {
  date: string; nav: number | null; adj: number | null; acc_nav?: number | null;
  ret: number | null;
}

export interface PeriodReturns {
  "1w"?: number | null; "1m"?: number | null; "3m"?: number | null;
  "6m"?: number | null; "1y"?: number | null; "3y"?: number | null;
  since?: number | null;
}

export interface FundMetrics {
  annual_return: number | null; max_drawdown: number | null;
  volatility: number | null; sharpe: number | null;
  sortino?: number | null; calmar?: number | null;
  win_rate: number | null; period?: PeriodReturns;
  samples: number;
  /** `adj` = 复权净值（分红再投）；`nav` = 单位净值。口径必须上屏。 */
  basis?: string;
}

export interface FundDetail {
  key: string; code: string; market: string; kind: string;
  name: string | null;
  nav: {
    points: NavPoint[]; total: number;
    latest: number | null; latest_date: string | null;
  };
  metrics: FundMetrics;
  /** 源方口径的阶段收益，与本地口径不同源，单独标注不混用 */
  source_period?: PeriodReturns | null;
  evaluation?: {
    avg: number | null;
    items: { name: string; score: number; desc?: string }[];
  } | null;
  managers?: {
    name: string; star: number | null; work_time: string | null;
    /** 在管规模，单位**亿元**。源里是 "399.10亿(23只基金)" 这种带单位的句子，
     *  后端已拆成数字；解析不出为 null。 */
    fund_size: number | null;
    fund_count: number | null;
    fund_size_text: string | null;
    score: number | null;
    tenure_vs?: { name: string; ret: number | null }[];
  }[];
  asset_allocation?: {
    categories: string[]; stock: (number | null)[]; bond: (number | null)[];
    cash: (number | null)[]; net_assets: (number | null)[];
  } | null;
  scale?: { categories: string[]; values: (number | null)[]; mom: (number | null)[] } | null;
  holder?: {
    categories: string[];
    institution: (number | null)[]; individual: (number | null)[];
    internal: (number | null)[];
  } | null;
  stock_position?: { date: string; ratio: number | null }[];
  holdings?: { code: string; market: string; key: string; name?: string | null }[];
  /** 季报前十只的**权重**（`holdings` 只有名字，无法算集中度）。 */
  holdings_detail?: HoldingsDetail | null;
  peer?: PeerRank | null;
  /** 本基金 / 同类平均 / 沪深300 三条累计收益，同起点归一。 */
  grand_total?: { name: string; points: { date: string; value: number }[] }[];
  buy_sell?: BuySell | null;
  bond_codes?: { code: string; market: string }[];
  dividends?: DividendRow[];
  fees?: { source_rate: number | null; current_rate: number | null; min_purchase: number | null } | null;
  quote?: Quote | null;
  source: string;
}

export interface RankRow {
  code: string; name: string; date: string;
  nav: number | null; acc_nav: number | null;
  ret_1d: number | null; ret_1w: number | null; ret_1m: number | null;
  ret_3m: number | null; ret_6m: number | null; ret_1y: number | null;
  ret_2y: number | null; ret_3y: number | null;
  ret_ytd: number | null; ret_since: number | null;
  established: string | null; score: number | null;
  fee_original: number | null; fee_current: number | null;
  scale: number | null; kind: string; market: string;
}

/** 同类排名：`rank / total` 是**同类型基金内**的名次，不是全市场。 */
export interface PeerRank {
  rank: number | null; total: number | null; percentile: number | null;
  date: string | null;
  series: { date: string; rank: number; total: number }[];
}

/** 持仓权重（季报口径）。`coverage` 是前十只占净值比，不足 100% 是正常的。
 *  `a_share=false` 表示境外标的（QDII）：不能点进 A 股详情页，也没有实时报价。 */
export interface HoldingsDetail {
  report_date: string | null;
  stocks: { rank: number; code: string; name: string; weight: number | null;
    shares: number | null; value: number | null; a_share?: boolean }[];
  bonds: { rank: number; code: string; name: string; weight: number | null }[];
  coverage: number | null;
  source: string | null;
}

/** 行业配置（穿透到行业）。`weight` 是小数，`change_pp` 是百分点差。 */
export interface IndustryItem {
  name: string; weight: number | null;
  /** 同类基金该行业的平均占比。QDII 源方不提供。 */
  peer_weight: number | null;
  /** 较上期变动，单位是百分点（+31.59 即多配 31.59pp），不是收益率。 */
  change_pp: number | null;
  value_wan: number | null;
}
export interface IndustryQuarter {
  period: string | null; quarter: string | null;
  items: IndustryItem[]; stock_weight: number; has_peer: boolean;
}
export interface IndustryAllocation {
  applicable: boolean; reason: string | null; name?: string | null;
  quarters: IndustryQuarter[]; latest: IndustryQuarter | null;
  concentration: { top1: number | null; top3: number | null;
    top5: number | null; single_industry_dominant: boolean } | null;
  source: string; notes?: string[];
}

/** 费率阶梯。`fixed` 与 `rate_pct` 互斥：1000 万以上是「每笔 1000 元」。 */
export interface FeeTier {
  label: string;
  amount_from?: number | null; amount_to?: number | null;
  days_from?: number | null; days_to?: number | null;
  rate_pct: number | null; discount_pct: number | null; fixed: number | null;
}
export interface FeeLadder {
  applicable: boolean; reason: string | null;
  purchase: FeeTier[]; subscribe: FeeTier[]; redeem: FeeTier[];
  examples: {
    purchase_10000?: { amount: number; fee: number; net: number;
      rate_pct: number | null; source_rate_pct: number | null };
    redeem_30d?: { days: number; rate_pct: number; fee_on_10000: number };
  };
  source: string; notes?: string[];
}

/** 场外基金的「重仓股加权涨跌」。**不是**官方净值估算。 */
export interface FundEstimate {
  applicable: boolean; reason: string | null;
  report_date?: string | null;
  holdings_coverage?: number | null;
  coverage: number | null;
  est_change_pct: number | null;
  confidence?: "high" | "medium" | "low";
  contributions: { code: string; name: string; weight: number | null;
    change_pct: number | null; contribution: number | null;
    price: number | null }[];
  missing?: string[];
  quote_error?: string | null;
  notes?: string[];
  source: string;
}

/** 业绩预告：区间估计，不是已实现利润。 */
export interface ForecastRow {
  period: string | null; notice_date: string | null;
  type: string | null; bad: boolean; subject: string | null;
  amount_lower: number | null; amount_upper: number | null;
  yoy_lower_pct: number | null; yoy_upper_pct: number | null;
  prev_year: number | null;
  content: string | null; reason: string | null;
  is_latest: boolean;
  /** 同一报告期已有快报 ⇒ 预告已被实际值兑现。 */
  express_available?: boolean;
}
/** 业绩快报：已披露、未审计的实际值。 */
export interface ExpressRow {
  period: string | null; notice_date: string | null;
  revenue: number | null; revenue_yoy_pct: number | null;
  net_profit: number | null; net_profit_yoy_pct: number | null;
  eps: number | null; bps: number | null; roe_pct: number | null;
  q_revenue_yoy_pct: number | null; q_profit_yoy_pct: number | null;
}
export interface PerformanceForecast {
  applicable: boolean; reason: string | null;
  forecasts: ForecastRow[]; expresses: ExpressRow[];
  latest_forecast: ForecastRow | null; latest_express: ExpressRow | null;
  source: string; errors: string[]; notes?: string[];
}

/** 个股两融。金额单位元，`fin_balance_pct_cap` 是百分数。 */
export interface MarginRow {
  date: string; close: number | null; change_pct: number | null;
  fin_balance: number | null; fin_buy: number | null; fin_repay: number | null;
  fin_net: number | null; fin_net_3d: number | null; fin_net_5d: number | null;
  fin_net_10d: number | null;
  short_volume: number | null; short_balance: number | null;
  short_net_volume: number | null; total_balance: number | null;
  fin_balance_pct_cap: number | null; float_cap: number | null;
}
export interface MarginData {
  applicable: boolean; reason: string | null;
  rows: MarginRow[]; latest: MarginRow | null;
  trend: {
    window: number; from: string; to: string;
    fin_balance_change: number | null; fin_balance_change_pct: number | null;
    fin_net_sum: number | null;
    net_positive_days: number | null; net_negative_days: number | null;
    streak: number | null;
  } | null;
  requested: number; returned: number; source: string; notes?: string[];
}

/** 财报异常信号。`level`：红/黄/正常/不适用。 */
export interface QualityFlag {
  key: string; name: string;
  level: "red" | "amber" | "ok" | "na";
  text: string; value: number | null; basis: string | null;
}
export interface QualityReport {
  applicable: boolean; reason: string | null;
  period?: string | null; period_label?: string | null;
  year_ago_period?: string | null;
  flags: QualityFlag[];
  counts: { red: number; amber: number; ok: number; na: number } | null;
  score?: number; summary: string | null;
  source?: string; degraded?: boolean; notes?: string[];
}

export interface DividendRow {
  date: string; per_share: number; kind: "cash" | "split";
  /** 每份派现占前一日净值的比例。`split` 时是份额折算，不是分红。 */
  ratio: number | null;
}

export interface BuySell {
  categories: string[];
  purchase: (number | null)[];
  redeem: (number | null)[];
  shares: (number | null)[];
}

export interface Screen4433Row extends RankRow {
  ranks: Record<string, { rank: number; total: number; pct: number; pass: boolean }>;
}

export interface Screen4433 {
  rule: string; fund_type: string;
  universe: number; matched: number;
  rows: Screen4433Row[];
  funnel: Record<string, number>;
  note: string;
  as_of: string;
}

export interface CompareItem {
  key: string; name: string | null; kind: string; market: string;
  metrics: FundMetrics | null;
  peer: PeerRank | null;
  start: string; end: string;
  nav?: { date: string; value: number }[];
  window?: {
    start: string; end: string; return: number;
    max_drawdown: number | null; volatility: number | null; sharpe: number | null;
  };
}

export interface CompareResult {
  items: CompareItem[];
  errors: string[];
  window: { start: string; end: string } | null;
}

export interface DcaResult {
  key: string; name: string | null;
  window: { start: string; end: string; points: number };
  params: Record<string, number | string | null>;
  invested: number; value: number; pnl: number;
  pnl_pct: number | null;
  /** 资金加权年化。定投必须用它 —— 简单年化会把分批投入的收益率算高。 */
  irr: number | null;
  max_drawdown: number | null;
  trades: number;
  records: { date: string; action: string; price: number; amount: number; ret?: number }[];
  curve: { date: string; value: number; cost: number }[];
  basis: string;
}

// ---------------- 市场位置 ----------------

export interface BottomLight {
  key: string; name: string; group: string;
  unit: string; rule: string; threshold: number;
  value: number | null;
  percentile?: number | null;
  available: boolean;
  on: boolean;
  note?: string | null;
}

export interface BottomLights {
  lights: BottomLight[];
  lit: number; available: number; total: number;
  tier?: { level: string; tone: string; desc: string };
  resonance?: {
    golden_pit_lit: number; golden_pit_ready: boolean;
    im_basis_deep: boolean; summary: string;
    tier?: { level: string; tone: string; desc: string };
  };
  errors: string[];
}

export interface EquityBond {
  base_date: string | null; as_of: string | null;
  ratio: number | null;
  percentile: number | null;
  percentile_5y: number | null;
  samples: number;
  q05: number | null; q15: number | null; q50: number | null;
  /** 当前比值跌到 15% 分位线还要跌多少（正数=还有空间）。 */
  distance_to_q15: number | null;
  triggers: { date: string; ratio: number }[];
  forward: Record<string, { n: number; win_rate: number; avg: number }>;
  series: { date: string; value: number }[];
  tr_series: [string, number][];
  bond_series: [string, number][];
  note: string;
}

export interface StyleRotation {
  start: string | null; as_of: string | null;
  ratio: number | null; percentile: number | null;
  q15: number | null; q50: number | null; q85: number | null;
  zone: string;
  samples: number;
  high_triggers: { date: string; ratio: number }[];
  low_triggers: { date: string; ratio: number }[];
  high_forward: { n: number; win_rate: number; avg: number };
  low_forward: { n: number; win_rate: number; avg: number };
  series: { date: string; value: number }[];
  note: string;
}

export interface EquityBondFund {
  base_date?: string | null; as_of?: string | null;
  ratio?: number | null; percentile?: number | null;
  samples?: number; q15?: number | null; q50?: number | null; q85?: number | null;
  series?: { date: string; value: number }[];
  note?: string; error?: string;
}

export interface RegimePosition {
  as_of: string;
  lights: BottomLights;
  equity_bond: EquityBond;
  equity_bond_fund?: EquityBondFund;
  style: StyleRotation;
}

export interface LongTermRow {
  code: string; market: string; name: string;
  close: number; low: number; high: number;
  pos_pct: number | null; rank_pct: number | null;
  ret_window_pct: number | null; samples: number;
  zone: string; as_of: string; source: string;
}

export interface LongTermPercentile {
  window: number; rows: LongTermRow[]; errors: string[]; note: string;
}

export interface EtfSentimentCycle {
  code: string; market: string; name: string; source: string;
  presets: { code: string; market: string; name: string }[];
  days: number; sum_5d_yi: number | null; sum_20d_yi: number | null;
  flow_error: string | null; note: string;
  series: {
    date: string; close: number | null; volume: number | null; amount: number | null;
    ma5: number | null; ma20: number | null; ma60: number | null;
    main_net_yi: number | null;
  }[];
}

export interface EtfShareFlow {
  bucket: string;
  rows: {
    code: string; name: string; price: number | null; change_pct: number | null;
    amount_yi: number | null; turnover_rate: number | null;
    main_net_yi: number | null; shares_yi: number | null; scale_yi: number | null;
  }[];
  total_scale_yi: number | null; total_main_net_yi: number | null;
  error: string | null; note: string;
}

export interface FundScanRow {
  code: string; market: string; key: string; name: string;
  price: number | null; change_pct: number | null; amount: number | null;
  as_of: string; source: string;
  signal: string; reason: string; score: number;
  strategy_key: string; ret20_pct: number | null; metric: string;
  run_days?: number;
}

export interface FundScanResult {
  mode: string; scope: string; scanned: number; failed: number;
  matched: number; returned: number; truncated: boolean;
  rows: FundScanRow[];
}

export interface ActiveFundRow {
  code: string; market: string; key: string; name: string;
  price: number | null; change_pct: number | null;
  amount: number | null; turnover_rate: number | null; main_net: number | null;
}

export interface PremiumFundRow {
  code: string; market: string; key: string; name: string;
  price: number | null; iopv: number | null; premium_pct: number | null;
  change_pct: number | null; amount: number | null; turnover_rate: number | null;
  basis: string;
}

export interface QuotaRow {
  code: string; name: string; region: string;
  status: "open" | "limited" | "suspended" | "unknown";
  status_text: string; max_amount: number | null;
  return_1y: number | null; fetched_at: string;
}

export interface QuotaBaoResult {
  snap_date: string; prev_date: string | null;
  counts: { total: number; limited: number; suspended: number; open: number };
  changes: { code: string; name: string; region: string; kind: string; detail: string }[];
  returned: number; rows: QuotaRow[]; note: string;
}

export interface SignalLogRow {
  id: number; created_at: string; code: string; market: string;
  key: string; kind: string | null; name: string | null;
  strategy: string; action: string; price: number | null;
  reason: string | null; is_read: boolean;
}

export interface V300Tool {
  id: string; name: string; cat: string; desc: string;
}

export interface V300ChainGroup {
  phase: string; label: string;
  chains: { id: number; name: string; industry_group?: string; description?: string }[];
}

export interface V300NewsItem {
  id: string; time: string; title: string; summary: string; is_breakfast: boolean;
}

export interface WorkbenchSummary {
  as_of: string;
  calendar: CalendarStatus;
  breadth: Breadth | null;
  greed: GreedTemp | null;
  kpi: {
    watchlist_count: number; portfolio_count: number;
    strategy_count: number; unread_signals: number; quota_cached_today: number;
  };
  recent_signals: SignalLogRow[];
}

// ---------------- 资金面 ----------------

export interface FlowBoard {
  northbound?: {
    rows: { key: string; label: string; net_in: number | null;
      remain: number | null; threshold: number | null;
      date: string | null; status: number | null; pending: boolean }[];
    north_total: number | null; note: string | null; source: string | null;
    error?: string;
  };
  billboard?: {
    rows: { date: string; code: string; name: string; close: number | null;
      change_pct: number | null; net_buy: number | null; deal_amt: number | null;
      amount_ratio: number | null; reason: string | null; explain: string | null;
      institution: boolean | null; turnover: number | null }[];
    date?: string; source: string | null; error?: string;
  };
  block_trade?: {
    rows: { date: string; code: string; name: string; price: number | null;
      premium: number | null; volume: number | null; amount: number | null;
      buyer: string | null; seller: string | null;
      institution_buy: boolean | null }[];
    source: string | null; error?: string;
  };
  org_survey?: {
    rows: { date: string; code: string; name: string; org: string | null;
      org_type: string | null; receive_way: string | null }[];
    /** 最新一条调研的日期（表头显示"截至哪天"，避免把半月前的记录当今天）。 */
    date?: string | null;
    source: string | null; error?: string;
  };
}

export interface StockFlow {
  code: string; days: number; source?: string | null;
  /** 主力净流入累计（元）。只累加有值的行，源给 null 的日子不进总和。 */
  main_total?: number | null;
  rows: { date: string; main: number | null; super: number | null;
    large: number | null; medium: number | null; small: number | null;
    close?: number | null; change_pct?: number | null }[];
  /** 走兜底源时的原因（东财不可用 → 新浪）。有值就必须上屏，
   *  否则无法区分"缺数据"与"真的是 0"。 */
  degraded?: string | null;
  note?: string | null;
}

/** 十大流通股东。`end_date` 是**报告期**（不是抓取日）—— 必须上屏，
 *  否则会把三个月前的持仓当成最新披露。 */
export interface HolderResult {
  code: string; symbol?: string;
  end_date: string | null;
  has_national_team: boolean;
  rows: {
    holder: string; shares: number | null; ratio: number | null;
    change: number | null; rank: number | null;
    /** 命中的国家队关键词（如「中央汇金」）；未命中为 null。 */
    national_team: string | null;
  }[];
  source: string; note?: string | null;
}

// ---------------- 估值 ----------------
export interface BondYield {
  date: string;
  cn: { "2y": number | null; "5y": number | null; "10y": number | null; "30y": number | null };
  us: { "2y": number | null; "5y": number | null; "10y": number | null; "30y": number | null };
  cn_10y_minus_2y: number | null;
  us_10y_minus_2y: number | null;
  cn_us_10y_spread: number | null;
  history: { date: string; "2y": number | null; "5y": number | null;
    "10y": number | null; "30y": number | null }[];
  source: string;
}

export interface IndexValuation {
  code: string; name: string | null;
  pe: number | null; pb: number | null;
  pe_percentile: number | null; pb_percentile: number | null;
  pe_valid?: boolean;
  grade: string | null;
  roe?: number | null; dividend_yield?: number | null;
  date: string | null; source: string;
}

export interface IndexValuationList {
  items: IndexValuation[]; total: number; truncated: boolean;
  distribution: Record<string, number>; source: string;
}

export interface SpreadRow {
  code: string; name: string | null; pe: number | null;
  earnings_yield?: number | null; erp: number | null;
  pe_percentile: number | null; grade: string | null;
  source: string | null; error?: string | null;
}

export interface SpreadResult {
  bond_10y: number | null; bond_date: string; rows: SpreadRow[];
  note: string; source: string;
}

export interface StockValuation {
  code: string; market: string; symbol: string;
  pe: number | null; pb: number | null;
  pe_percentile: number | null; pb_percentile: number | null;
  grade: string | null;
  pe_median: number | null; pb_median: number | null;
  pe_min: number | null; pe_max: number | null;
  samples: number; window_days: number; sufficient: boolean;
  note: string | null; source: string;
}

// ---------------- 组合 ----------------

export interface PortfolioPosition {
  code: string; market: string; kind: string; key: string; name: string;
  shares: number; cost: number;
  price: number | null; price_date: string | null;
  market_value: number | null; cost_basis: number;
  pnl: number | null; pnl_pct: number | null;
  weight: number | null;
  priced: boolean; source: string | null;
  industry: string | null; error: string | null;
}

export interface PortfolioResult {
  positions: PortfolioPosition[];
  total_value: number | null; total_cost: number | null;
  pnl: number | null; pnl_pct: number | null;
  concentration: {
    hhi: number | null; grade: string | null;
    top5: number | null; count: number;
    max_weight: number | null; alerts: string[];
  };
  industry: { name: string; value: number; weight: number | null }[];
  correlation: {
    keys: string[]; names: string[];
    matrix: (number | null)[][];
    high_pairs: { a: string; b: string; corr: number }[];
  };
  curve: { date: string; value: number }[];
  /** 基准对比（沪深300）。`error` 有值表示基准取不到 —— 组合自身指标仍然有效，
   *  此时界面只显示组合曲线，**不能**把缺失的基准画成一条 0 线。 */
  benchmark?: {
    code: string; name: string; source?: string | null;
    curve?: { date: string; value: number }[];
    return?: number | null; portfolio_return?: number | null;
    excess?: number | null; max_drawdown?: number | null;
    note?: string | null; error?: string;
  };
  metrics: FundMetrics & { basis?: string; error?: string };
  attribution: { code: string; name: string; weight: number | null;
    pnl: number | null; pnl_pct: number | null; contrib: number | null }[];
  valuation?: {
    weighted_percentile: number | null; grade: string | null;
    coverage: number; rows: { key: string; name: string; weight: number | null;
      pe: number | null; pe_percentile: number | null;
      grade: string | null; error: string | null }[];
    note?: string; error?: string;
  };
  warnings: string[];
  priced_count: number; unpriced_count: number;
  holdings_count?: number;
  as_of: string;
}

// ---------------- 交易账本 ----------------

/** 一笔记录。
 *
 * `buy` / `sell` 是成交；`dividend` 是**现金分红**（`price` = 每股派息，`fee` = 红利税）；
 * `split` 是**送转股**（`shares` = 新增份额，`price` 存 0）。
 */
export interface Trade {
  id: number;
  book: "real" | "paper";
  trade_date: string;
  code: string; market: string; kind: string; name: string | null;
  side: "buy" | "sell" | "dividend" | "split";
  price: number; shares: number; fee: number;
  strategy: string | null; note: string | null;
  created_at: string;
}

/** 账本持仓：成本按**移动加权平均**结转，不是 FIFO。 */
export interface LedgerPosition {
  key: string; code: string; market: string; kind: string; name: string;
  shares: number;
  avg_cost: number | null; cost_total: number;
  price: number | null; price_date: string | null;
  market_value: number | null;
  pnl: number | null; pnl_pct: number | null;
  strategy: string | null;
  /** 该标的累计收到的现金分红（元） */
  dividend: number;
  priced: boolean;
}

export interface ClosedLot {
  code: string; market: string; kind: string; name: string;
  sell_date: string; shares: number;
  avg_cost: number; sell_price: number;
  pnl: number; pnl_pct: number | null;
  hold_days: number | null;
  strategy: string | null;
}

export interface LedgerSummary {
  trades: number; buys: number; sells: number;
  dividends: number; splits: number;
  open_count: number; closed_count: number;
  market_value: number | null; open_cost: number | null;
  unrealized: number | null;
  /** 已实现 = 卖出结转盈亏 + 现金分红 */
  realized: number;
  /** 其中卖出结转的部分；`realized − realized_trade` 就是分红 */
  realized_trade: number;
  dividend_income: number;
  invested: number; gross_buys: number;
  total_pnl: number | null; total_pnl_pct: number | null;
  win_count: number; lose_count: number;
  win_rate: number | null; avg_hold_days: number | null;
  /** 总盈利 / 总亏损。没有亏损笔时为 null（∞ 不能当数字上屏） */
  profit_factor: number | null;
}

export interface Journal {
  book: "real" | "paper";
  trades: Trade[];
  positions: LedgerPosition[];
  closed: ClosedLot[];
  /** 回放时无法执行的成交（例如卖出数量超过持仓） */
  problems: { id: number; trade_date: string; code: string; market: string;
    reason: string }[];
  summary: LedgerSummary;
  /** 时间加权收益率曲线（已剔除入金/出金） */
  curve: { date: string; value: number; market_value: number; cash_flow: number }[];
  benchmark?: PortfolioResult["benchmark"];
  metrics: FundMetrics & { basis?: string; error?: string };
  by_strategy: {
    strategy: string; closed: number; open_count: number;
    win_rate: number | null; realized: number;
    avg_hold_days: number | null; open_value: number;
  }[];
  failures: { key: string; reason: string }[];
  gaps: { date: string; missing: string[]; reason: string }[];
  as_of: string;
  note: string;
}

export interface DiagnosticCheck {
  name: string; ok: boolean; ms: number;
  detail: Record<string, unknown> | null; error: string | null;
}

// ---------------- 财务 ----------------

/** 一期财务指标。
 *
 * 口径两条：`*_pct` 字段**本身就是百分数**（ROE 24.47 即 24.47%，别再乘 100）；
 * `revenue` / `net_profit` 单位元，且是**年初至今累计**而非单季。
 * 单季同比看 `q_*_yoy_pct`。
 */
export interface FinPeriod {
  period: string | null;
  period_label: string | null;
  report_type: string | null;
  notice_date: string | null;
  revenue: number | null;
  revenue_yoy_pct: number | null;
  net_profit: number | null;
  net_profit_yoy_pct: number | null;
  net_profit_deduct: number | null;
  net_profit_deduct_yoy_pct: number | null;
  roe_pct: number | null;
  roic_pct: number | null;
  gross_margin_pct: number | null;
  net_margin_pct: number | null;
  debt_ratio_pct: number | null;
  eps: number | null;
  bps: number | null;
  ocfps: number | null;
  /** 经营现金流 / 净利润（倍） */
  ocf_to_profit: number | null;
  /** 上面那个数是「源口径」还是「每股推算」 */
  ocf_to_profit_basis: string | null;
  /** 扣非 / 归母（倍） */
  profit_quality: number | null;
  q_revenue_yoy_pct: number | null;
  q_profit_yoy_pct: number | null;
}

export interface Financials {
  symbol: string;
  market: string;
  /** 指数/基金没有财报口径时为 false，`reason` 说明原因 */
  applicable: boolean;
  reason: string | null;
  periods: FinPeriod[];
  latest: FinPeriod | null;
  source: string | null;
  /** 降级口径（缺扣非/负债率/单季同比） */
  degraded: boolean;
  notes: string[];
  as_of: string;
}

// ---------------- 逐笔 / 期权 / 多标的回测 ----------------

/** 当日逐笔的一笔。方向来自源方主动买卖标记，不是按涨跌反推。 */
export interface TickRow {
  time: string;
  price: number | null;
  lots: number | null;
  deals: number | null;
  side: "buy" | "sell" | "neutral";
  /** 科创板为 null（交易单位特殊，不按 1 手 = 100 股估金额）。 */
  amount: number | null;
}
export interface TickStats {
  window: { from: string; to: string };
  buy_lots: number; sell_lots: number; neutral_lots: number;
  buy_amount: number | null; sell_amount: number | null;
  net_amount: number | null;
  buy_ratio: number | null;
  big_threshold_lots: number; big_count: number; big_lots: number;
  big_buy_lots: number; big_sell_lots: number; median_lots: number;
}
export interface StockTicks {
  symbol: string; market: string;
  rows: TickRow[]; stats: TickStats;
  requested: number; returned: number;
  source: string; notes: string[]; as_of: string;
}

/** 期权链里一行的一侧合约。moneyness 只有拿到标的价时才标。 */
export interface OptionLeg {
  code: string; name: string; month: string | null;
  price: number | null; change_pct: number | null; change: number | null;
  volume: number | null; open_interest: number | null;
  strike: number;
  moneyness?: "itm" | "otm" | "atm";
}
export interface OptionChainRow {
  month: string | null; strike: number;
  call: OptionLeg | null; put: OptionLeg | null;
}
export interface OptionChain {
  underlying: string; underlying_name: string;
  spot: number | null;
  chain: OptionChainRow[];
  months: string[]; front_month: string | null;
  stats: {
    call_oi: number; put_oi: number;
    call_volume: number; put_volume: number;
    pcr_oi: number | null; pcr_volume: number | null;
    atm_strike: number | null; max_pain: number | null;
    max_pain_month: string | null; contracts: number;
  };
  source: string; notes: string[]; as_of: string;
}

/** 多标的 × 单策略的一行。所有标的共用参数/成本/区间。 */
export interface BacktestMultiRow {
  symbol: string; code: string; market: string;
  bars: number; range: { start: string; end: string };
  split_date: string | null; source: string | null;
  stats: BacktestStats | null;
  oos_stats: BacktestStats | null;
  benchmark: { buy_hold_return: number | null; buy_hold_max_dd: number | null };
  warnings: string[];
  lot?: LotInfo;
  equity: { date: string; equity: number }[];
}
export interface BacktestMultiResult {
  strategy: string; strategy_name: string;
  params: Record<string, number>;
  rows: BacktestMultiRow[];
  errors: { symbol: string; error: string }[];
  aligned: boolean;
  window: { start: string; end: string } | null;
  config: Record<string, number | null>;
  notes: string[];
  as_of: string;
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

  minute: (symbol: string) =>
    req<MinuteData>(`/api/minute/${encodeURIComponent(symbol)}`),

  financials: (symbol: string, periods = 9) =>
    req<Financials>(`/api/stock/${encodeURIComponent(symbol)}/financials` +
      qs({ periods })),

  /** 业绩预告 + 快报。两块各自容错，`errors` 里写明哪块没取到。 */
  forecast: (symbol: string) =>
    req<PerformanceForecast>(`/api/stock/${encodeURIComponent(symbol)}/forecast`),

  /** 个股两融。非两融标的返回 `applicable=false`，不是错误。 */
  margin: (symbol: string, days = 20) =>
    req<MarginData>(`/api/stock/${encodeURIComponent(symbol)}/margin` + qs({ days })),

  /** 财报异常信号。名字就是边界：异常组合 ≠ 造假认定。 */
  quality: (symbol: string) =>
    req<QualityReport>(`/api/stock/${encodeURIComponent(symbol)}/quality`),

  /** 当日逐笔。非交易时段源方返回空，界面照实显示原因。 */
  stockTicks: (symbol: string, limit = 400) =>
    req<StockTicks>(`/api/stock/${encodeURIComponent(symbol)}/ticks` + qs({ limit })),

  optionUnderlyings: () =>
    req<{ rows: { code: string; name: string }[] }>("/api/options/underlyings"),

  /** ETF 期权 T 型报价。标的须是交易所已挂期权的产品。 */
  optionChain: (underlying: string) =>
    req<OptionChain>("/api/options/chain" + qs({ underlying })),

  backtest: (body: Record<string, unknown>) =>
    req<BacktestResult>("/api/backtest", {
      method: "POST", body: JSON.stringify(body),
    }),

  backtestBatch: (body: Record<string, unknown>) =>
    req<BacktestBatchResult>("/api/backtest/batch", {
      method: "POST", body: JSON.stringify(body),
    }),

  /** 多标的 × 单策略：对齐区间、共用参数与成本，按收益排序。 */
  backtestMulti: (body: Record<string, unknown>) =>
    req<BacktestMultiResult>("/api/backtest/multi", {
      method: "POST", body: JSON.stringify(body),
    }),

  backtestRuns: (limit = 20) =>
    req<{ rows: BacktestRunRow[] }>("/api/backtest/runs" + qs({ limit })),

  strategies: () => req<{ rows: StrategyMeta[] }>("/api/strategies"),
  strategyEvents: (symbol: string, strategy: string, lookahead = 5, limit = 12) =>
    req<StrategyEvents>("/api/strategy/events" +
      qs({ symbol, strategy, lookahead, limit })),

  search: (q: string, limit = 20) =>
    req<SearchResult>("/api/search" + qs({ q, limit })),

  timingIndex: (symbol = "sh000001") =>
    req<TimingIndex>("/api/timing/index" + qs({ symbol })),

  timingMarket: () => req<{ breadth: Breadth; as_of: string }>("/api/timing/market"),

  watchlist: () =>
    req<{ rows: WatchRow[]; quote_error: string | null;
      quote_note?: string | null; missing: string[];
      as_of: string }>("/api/watchlist"),

  watchAdd: (key: string, note?: string) =>
    req<{ ok: boolean; key: string; code: string; market: string;
      kind?: string; name?: string; already: boolean }>(
      "/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ code: key, note, group_name: "默认" }),
      }),

  watchDel: (key: string) =>
    req<{ ok: boolean; key: string }>(`/api/watchlist/${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),

  fund: (key: string) => req<FundDetail>(`/api/fund/${encodeURIComponent(key)}`),

  /** 基金行业配置（穿透）。债券基金返回 `applicable=false`。 */
  fundIndustry: (key: string, quarters = 4) =>
    req<IndustryAllocation>(`/api/fund/${encodeURIComponent(key)}/industry` +
      qs({ quarters })),

  /** 申购/赎回费率阶梯 + 「买 1 万扣多少」。 */
  fundFees: (key: string) =>
    req<FeeLadder>(`/api/fund/${encodeURIComponent(key)}/fees`),

  /** 重仓股加权涨跌。**不是**官方净值估算，覆盖度与边界都在返回里。 */
  fundEstimate: (key: string) =>
    req<FundEstimate>(`/api/fund/${encodeURIComponent(key)}/estimate`),

  fundRank: (fundType = "all", sort = "1nzf", order = "desc", page = 1, size = 50) =>
    req<{ fund_type: string; rows: RankRow[]; page: number; returned: number; as_of: string }>(
      "/api/funds/rank" + qs({ fund_type: fundType, sort, order, page, size })),

  flowBoard: (limit = 20) => req<FlowBoard>("/api/flow/board" + qs({ limit })),

  flowStock: (symbol: string, days = 20) =>
    req<StockFlow>(`/api/flow/stock/${encodeURIComponent(symbol)}` + qs({ days })),

  flowEtf: () => req<{ rows: Record<string, unknown>[]; source: string; note: string }>(
    "/api/flow/etf"),

  /** 十大流通股东（定期报告口径，滞后一个季度）。场外基金会 400。 */
  flowHolders: (symbol: string, size = 10) =>
    req<HolderResult>(`/api/flow/holders/${encodeURIComponent(symbol)}` + qs({ size })),

  bondYield: (days = 60) => req<BondYield>("/api/valuation/yield" + qs({ days })),

  valIndices: (limit = 100) =>
    req<IndexValuationList>("/api/valuation/indices" + qs({ limit })),

  valIndex: (code: string) =>
    req<IndexValuation>(`/api/valuation/index/${encodeURIComponent(code)}`),

  valSpread: () => req<SpreadResult>("/api/valuation/spread"),

  valStock: (symbol: string, days = 1250) =>
    req<StockValuation>(`/api/valuation/stock/${encodeURIComponent(symbol)}` + qs({ days })),

  portfolio: (days = 150) => req<PortfolioResult>("/api/portfolio" + qs({ days })),

  portfolioUpsert: (h: { code: string; shares: number; cost: number;
    name?: string; note?: string }) =>
    req<{ ok: boolean; key: string; name: string | null }>("/api/portfolio", {
      method: "POST", body: JSON.stringify(h),
    }),

  portfolioDel: (key: string) =>
    req<{ ok: boolean; key: string }>(`/api/portfolio/${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),

  portfolioEval: (holdings: { code: string; shares: number; cost: number }[], days = 150) =>
    req<PortfolioResult>("/api/portfolio/evaluate", {
      method: "POST", body: JSON.stringify({ holdings, days }),
    }),

  diagnostics: () =>
    req<{
      version: string; db: string; as_of: string; all_ok: boolean;
      checks: DiagnosticCheck[];
    }>("/api/diagnostics"),

  // ---------------- 交易账本 ----------------
  journal: (book: "real" | "paper" = "real", days = 420) =>
    req<Journal>("/api/journal" + qs({ book, days })),

  journalTrades: (book: "real" | "paper" = "real") =>
    req<{ book: string; trades: Trade[]; count: number }>(
      "/api/journal/trades" + qs({ book })),

  journalAdd: (t: {
    book: "real" | "paper"; trade_date: string; code: string;
    side: "buy" | "sell" | "dividend" | "split";
    price: number; shares: number;
    fee?: number; strategy?: string | null; note?: string | null;
  }) => req<{ ok: boolean; trade: Trade }>("/api/journal/trades", {
    method: "POST", body: JSON.stringify(t),
  }),

  /** 对账单导入：整段 CSV 文本。逐行入库，坏行只跳过自己不连累别人。 */
  journalImport: (text: string, book: "real" | "paper" = "real") =>
    req<{
      book: string; imported: number; failed: number; rows: number;
      errors: { line: number | null; reason: string; raw: string }[];
      note: string;
    }>("/api/journal/import", {
      method: "POST", body: JSON.stringify({ text, book }),
    }),

  journalDelete: (id: number, book: "real" | "paper" = "real") =>
    req<{ ok: boolean; deleted: number }>(
      `/api/journal/trades/${id}` + qs({ book }), { method: "DELETE" }),

  // ---------------- 市场位置 ----------------
  regime: () => req<RegimePosition>("/api/regime/position"),
  regimeLights: () => req<BottomLights>("/api/regime/lights"),

  // ---------------- 基金筛选 / 对比 / 定投 ----------------
  screen4433: (fundType = "gp", limit = 60) =>
    req<Screen4433>("/api/funds/screen4433" + qs({ fund_type: fundType, limit })),

  compareFunds: (keys: string[]) =>
    req<CompareResult>("/api/funds/compare", {
      method: "POST", body: JSON.stringify({ keys }),
    }),

  dca: (body: {
    key: string; start: string; end: string; amount?: number;
    freq?: "monthly" | "weekly" | "daily"; mode?: "fixed" | "value_avg";
    take_profit?: number | null; add_on_drop?: number | null;
    add_amount?: number | null;
  }) => req<DcaResult>("/api/fund/dca", {
    method: "POST", body: JSON.stringify(body),
  }),

  // ---------------- P15 App 融合：市场 / 基金雷达 / 自选增强 / 工作台 ----------------
  watchPatch: (key: string, body: { group_name?: string; bucket?: string; note?: string }) =>
    req<{ ok: boolean; key?: string }>(`/api/watchlist/${encodeURIComponent(key)}`, {
      method: "PATCH", body: JSON.stringify(body),
    }),

  marketCalendar: () => req<CalendarStatus>("/api/market/calendar"),

  longTermPercentile: (window = 250) =>
    req<LongTermPercentile>("/api/market/long-term" + qs({ window })),

  etfSentimentCycle: (code = "510300", days = 120) =>
    req<EtfSentimentCycle>("/api/etf/sentiment-cycle" + qs({ code, days })),

  etfShareFlow: (bucket = "broad") =>
    req<EtfShareFlow>("/api/etf/share-flow" + qs({ bucket })),

  fundRadarScan: (params: { mode: string; scope?: string; min_run?: number; limit?: number }) =>
    req<FundScanResult>("/api/funds/radar/scan" + qs(params)),

  fundRadarActive: (sortBy = "amount", limit = 60) =>
    req<{ sort_by: string; total: number; returned: number; rows: ActiveFundRow[]; source: string }>(
      "/api/funds/radar/active" + qs({ sort_by: sortBy, limit })),

  fundRadarPremium: (limit = 60) =>
    req<{ returned: number; total_eligible: number; rows: PremiumFundRow[]; source: string; note: string }>(
      "/api/funds/radar/premium" + qs({ limit })),

  fundRadarQuota: (params?: { region?: string; status?: string; sort_by?: string; refresh?: boolean; limit?: number }) =>
    req<QuotaBaoResult>("/api/funds/radar/quota" + qs(params ?? {})),

  workbenchSummary: () => req<WorkbenchSummary>("/api/workbench/summary"),

  workbenchSignals: (limit = 50) =>
    req<{ rows: SignalLogRow[] }>("/api/workbench/signals" + qs({ limit })),

  workbenchScanSignals: () =>
    req<{ ok: boolean; scanned: number; generated: number; rows: unknown[] }>(
      "/api/workbench/signals/scan", { method: "POST" }),

  workbenchReadSignals: () =>
    req<{ ok: boolean }>("/api/workbench/signals/read", { method: "POST" }),

  // ---------------- Value300 全量移植 ----------------
  v300Toolbox: () => req<{ tools: V300Tool[] }>("/api/v300/toolbox"),
  v300IndustryBreadth: () => req<{
    source: string; degraded: boolean; updated_at?: string;
    history_dates?: string[];
    kpi?: { total: number; high_score: number; risk_alert: number };
    rows: Record<string, unknown>[]; note: string;
  }>("/api/v300/industry-breadth"),
  v300LofArbitrage: (limit = 100) => req<{
    source: string; degraded: boolean; total?: number; opportunity_count?: number;
    rows: (PremiumFundRow & { volume_wan?: number | null; daily_limit?: unknown; status?: string; update_time?: string; is_opportunity?: boolean })[];
    note: string;
  }>("/api/v300/lof-arbitrage" + qs({ limit })),
  v300ConvertibleBonds: (limit = 120) => req<{
    source: string; degraded: boolean; total?: number;
    rows: Record<string, unknown>[]; note?: string; error?: string;
  }>("/api/v300/convertible-bonds" + qs({ limit })),
  v300Macro: () => req<{ as_of: string; items: { id: string; name: string; desc: string }[] }>("/api/v300/macro"),
  v300MacroDetail: (item = "a_stock", years = 10, metric = "pe") =>
    req<Record<string, unknown>>("/api/v300/macro/detail" + qs({ item, years, metric })),
  v300Tool: (toolId: string, opts?: { symbol?: string; org_type?: string }) =>
    req<Record<string, unknown>>(`/api/v300/tool/${encodeURIComponent(toolId)}` + qs(opts ?? {})),
  v300Chains: () => req<{
    source: string;
    groups: (V300ChainGroup & { sectors?: { key: string; label: string; chains: Record<string, unknown>[] }[] })[];
    note: string;
  }>("/api/v300/chains"),
  v300ChainDetail: (chainId: number) =>
    req<Record<string, unknown>>("/api/v300/chains/detail" + qs({ chain_id: chainId })),
  v300Heatmap: (kind: "stock" | "etf" | "hk" | "us" = "stock", limit = 80) =>
    req<{
      source: string; kind: string;
      stats?: { total: number; up: number; down: number; flat: number; total_amount: number };
      rows: { code: string; name: string; change_pct: number | null; amount: number; price?: number | null; industry?: string }[];
    }>("/api/v300/heatmap" + qs({ kind, limit })),
  v300QuotesEtfs: (params?: { category_1?: string; category_2?: string; q?: string; limit?: number }) =>
    req<{ source: string; categories_1: string[]; categories_2: string[]; total: number; rows: Record<string, unknown>[] }>(
      "/api/v300/quotes/etfs" + qs(params ?? {})),
  v300QuotesStocks: (params?: { market?: string; q?: string; level1?: string; limit?: number }) =>
    req<{ source: string; market: string; level1_list?: string[]; total: number; rows: Record<string, unknown>[] }>(
      "/api/v300/quotes/stocks" + qs(params ?? {})),
  v300QuotesFunds: (params?: { fund_type?: string; q?: string; limit?: number }) =>
    req<{ source: string; total_universe: number; fund_types: string[]; total: number; rows: Record<string, unknown>[] }>(
      "/api/v300/quotes/funds" + qs(params ?? {})),
  v300Breakfast: () => req<Record<string, unknown>>("/api/v300/breakfast"),
  v300Articles: (limit = 30) => req<{ source: string; articles: Record<string, unknown>[]; blogs: Record<string, unknown>[] }>(
    "/api/v300/articles" + qs({ limit })),
  resilienceHealth: () => req<{
    providers: Record<string, { label?: string; healthy: boolean; cooldown_remaining_s: number; avg_ms: number | null; ok_count: number; fails: number; last_ok_at?: string; last_error?: string }>;
    cache?: { cached_entries: number; latest_updated_at: string | null };
  }>("/api/resilience/health"),
  resilienceClearCache: () => req<{ ok: boolean; removed: number }>("/api/resilience/cache/clear", { method: "POST" }),
  v300News: (limit = 30) => req<{ source: string; breakfast: V300NewsItem[]; items: V300NewsItem[]; count: number }>("/api/v300/news" + qs({ limit })),
};
