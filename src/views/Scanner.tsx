import { useState } from "react";
import { api, type ScanResult } from "../api";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel } from "../components/ui";
import { fmt, money, pctPlain } from "../lib/format";

type Form = {
  min_change_pct: string;
  max_change_pct: string;
  min_price: string;
  max_price: string;
  min_volume_ratio: string;
  min_turnover: string;
  max_turnover: string;
  min_market_cap: string;
  max_market_cap: string;
  max_pe: string;
  min_main_inflow: string;
  // 基本面（百分数）
  min_roe: string;
  min_revenue_yoy: string;
  min_profit_yoy: string;
  min_gross_margin: string;
  industry: string;
  exclude_st: boolean;
  exclude_new: boolean;
  confirm_patterns: boolean;
  max_candidates: string;
  limit: string;
};

const BLANK: Form = {
  min_change_pct: "", max_change_pct: "", min_price: "", max_price: "",
  min_volume_ratio: "", min_turnover: "", max_turnover: "",
  min_market_cap: "", max_market_cap: "", max_pe: "", min_main_inflow: "",
  min_roe: "", min_revenue_yoy: "", min_profit_yoy: "", min_gross_margin: "",
  industry: "", exclude_st: true, exclude_new: true,
  confirm_patterns: true, max_candidates: "40", limit: "30",
};

const PRESETS: { name: string; desc: string; patch: Partial<Form> }[] = [
  {
    name: "放量突破",
    desc: "涨 2~9%，量比 ≥1.5，市值 ≥50 亿",
    patch: {
      min_change_pct: "2", max_change_pct: "9", min_volume_ratio: "1.5",
      min_market_cap: "50", max_pe: "",
    },
  },
  {
    name: "强势龙头",
    desc: "涨幅 ≥5%，换手 3~20%，市值 ≥100 亿",
    patch: {
      min_change_pct: "5", max_change_pct: "", min_turnover: "3",
      max_turnover: "20", min_market_cap: "100",
    },
  },
  {
    name: "低位启动",
    desc: "涨幅 0~4%，价格 ≤30，市值 30~300 亿",
    patch: {
      min_change_pct: "0", max_change_pct: "4", max_price: "30",
      min_market_cap: "30", max_market_cap: "300", max_pe: "60",
    },
  },
  {
    name: "价值低估",
    desc: "PE ≤15，PB 未设限，市值 ≥200 亿",
    patch: { max_pe: "15", min_market_cap: "200", min_change_pct: "" },
  },
  {
    name: "质量成长",
    desc: "ROE ≥15%，营收增速 ≥10%，毛利率 ≥30%",
    patch: {
      min_roe: "15", min_revenue_yoy: "10", min_gross_margin: "30",
      min_market_cap: "100", min_change_pct: "", max_pe: "",
    },
  },
];

function num(v: string): number | null {
  const t = v.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

export function ScannerView({ onPick }: { onPick: (code: string) => void }) {
  const [form, setForm] = useState<Form>(BLANK);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [applied, setApplied] = useState<string | null>(null);

  const set = (k: keyof Form, v: string | boolean) =>
    setForm((f) => ({ ...f, [k]: v } as Form));

  const run = async () => {
    setBusy(true);
    setErr(null);
    setElapsed(0);
    const t0 = performance.now();
    const timer = setInterval(
      () => setElapsed(Math.round((performance.now() - t0) / 100) / 10), 100);
    try {
      const body: Record<string, unknown> = {
        min_change_pct: num(form.min_change_pct),
        max_change_pct: num(form.max_change_pct),
        min_price: num(form.min_price),
        max_price: num(form.max_price),
        min_volume_ratio: num(form.min_volume_ratio),
        min_turnover: num(form.min_turnover),
        max_turnover: num(form.max_turnover),
        min_market_cap: num(form.min_market_cap),
        max_market_cap: num(form.max_market_cap),
        max_pe: num(form.max_pe),
        min_main_inflow: num(form.min_main_inflow),
        min_roe: num(form.min_roe),
        min_revenue_yoy: num(form.min_revenue_yoy),
        min_profit_yoy: num(form.min_profit_yoy),
        min_gross_margin: num(form.min_gross_margin),
        industry: form.industry.trim() || null,
        exclude_st: form.exclude_st,
        exclude_new: form.exclude_new,
        confirm_patterns: form.confirm_patterns,
        max_candidates: Number(form.max_candidates) || 40,
        limit: Number(form.limit) || 30,
      };
      const r = await api.scan(body);
      setResult(r);
      setApplied(r.as_of.slice(11, 19));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setResult(null);
    } finally {
      clearInterval(timer);
      setBusy(false);
    }
  };

  const activeCount = Object.entries(form).filter(([k, v]) => {
    if (k === "exclude_st" || k === "exclude_new" || k === "confirm_patterns") return false;
    if (k === "max_candidates" || k === "limit") return false;
    return v !== "" && v !== null;
  }).length;

  return (
    <div className="stack">
      <Panel
        title="选股条件"
        extra={<span className="muted tiny">留空 = 不限；条件越多，筛出来的越少</span>}
      >
        <div className="preset-row">
          {PRESETS.map((p) => (
            <button
              key={p.name}
              className="preset"
              title={p.desc}
              onClick={() => setForm({ ...BLANK, ...p.patch })}
            >
              <b>{p.name}</b>
              <span>{p.desc}</span>
            </button>
          ))}
        </div>

        <div className="form-grid">
          <label>涨幅区间 %<div className="range">
            <input value={form.min_change_pct} placeholder="下限"
              onChange={(e) => set("min_change_pct", e.target.value)} />
            <span>~</span>
            <input value={form.max_change_pct} placeholder="上限"
              onChange={(e) => set("max_change_pct", e.target.value)} />
          </div></label>

          <label>价格区间 元<div className="range">
            <input value={form.min_price} placeholder="下限"
              onChange={(e) => set("min_price", e.target.value)} />
            <span>~</span>
            <input value={form.max_price} placeholder="上限"
              onChange={(e) => set("max_price", e.target.value)} />
          </div></label>

          <label>换手率区间 %<div className="range">
            <input value={form.min_turnover} placeholder="下限"
              onChange={(e) => set("min_turnover", e.target.value)} />
            <span>~</span>
            <input value={form.max_turnover} placeholder="上限"
              onChange={(e) => set("max_turnover", e.target.value)} />
          </div></label>

          <label>总市值区间 亿<div className="range">
            <input value={form.min_market_cap} placeholder="下限"
              onChange={(e) => set("min_market_cap", e.target.value)} />
            <span>~</span>
            <input value={form.max_market_cap} placeholder="上限"
              onChange={(e) => set("max_market_cap", e.target.value)} />
          </div></label>

          <label>量比下限<input value={form.min_volume_ratio} placeholder="如 1.5"
            onChange={(e) => set("min_volume_ratio", e.target.value)} /></label>

          <label>市盈率上限<input value={form.max_pe} placeholder="如 30"
            onChange={(e) => set("max_pe", e.target.value)} /></label>

          <label>主力净流入下限 万<input value={form.min_main_inflow} placeholder="如 1000"
            onChange={(e) => set("min_main_inflow", e.target.value)} /></label>

          <label>ROE 下限 %<input value={form.min_roe} placeholder="如 15"
            onChange={(e) => set("min_roe", e.target.value)} /></label>

          <label>营收同比下限 %<input value={form.min_revenue_yoy} placeholder="如 10"
            onChange={(e) => set("min_revenue_yoy", e.target.value)} /></label>

          <label>净利同比下限 %<input value={form.min_profit_yoy} placeholder="如 10"
            onChange={(e) => set("min_profit_yoy", e.target.value)} /></label>

          <label>毛利率下限 %<input value={form.min_gross_margin} placeholder="如 30"
            onChange={(e) => set("min_gross_margin", e.target.value)} /></label>

          <label>行业包含<input value={form.industry} placeholder="如 半导体"
            onChange={(e) => set("industry", e.target.value)} /></label>

          <label>候选池上限<input value={form.max_candidates}
            onChange={(e) => set("max_candidates", e.target.value)} /></label>

          <label>返回条数<input value={form.limit}
            onChange={(e) => set("limit", e.target.value)} /></label>
        </div>

        <div className="check-row">
          <label className="check"><input type="checkbox" checked={form.exclude_st}
            onChange={(e) => set("exclude_st", e.target.checked)} />排除 ST / 退市</label>
          <label className="check"><input type="checkbox" checked={form.exclude_new}
            onChange={(e) => set("exclude_new", e.target.checked)} />排除新股（N/C）</label>
          <label className="check"><input type="checkbox" checked={form.confirm_patterns}
            onChange={(e) => set("confirm_patterns", e.target.checked)} />
            对候选池拉日K做形态确认（慢一点，但结果带形态标签）</label>
        </div>

        <div className="form-actions">
          <button className="btn" onClick={run} disabled={busy}>
            {busy ? `扫描中… ${elapsed.toFixed(1)}s` : `开始扫描${activeCount ? `（${activeCount} 个条件）` : ""}`}
          </button>
          <button className="btn ghost" onClick={() => { setForm(BLANK); setResult(null); }}>
            清空
          </button>
        </div>
        <ErrorBox error={err} onRetry={run} />
      </Panel>

      {busy && !result ? <Loading text="正在拉全市场快照并按条件筛选…" /> : null}

      {result ? (
        <>
          <div className="scan-summary">
            <span>全市场 <b className="num">{result.total_scanned}</b> 只</span>
            <span>快照命中 <b className="num">{result.matched_snapshot}</b></span>
            <span>形态确认 <b className="num">{result.pattern_checked}</b>
              {result.pattern_errors ? `（失败 ${result.pattern_errors}）` : ""}</span>
            <span>结果 <b className="num">{result.results.length}</b></span>
            <span className="muted">
              耗时 {(result.cost_ms.total / 1000).toFixed(2)}s
              （快照 {(result.cost_ms.fetch_all / 1000).toFixed(2)}s /
              {result.cost_ms.fundamentals > 0
                ? ` 财报 ${(result.cost_ms.fundamentals / 1000).toFixed(2)}s /` : ""}
              筛选 {(result.cost_ms.filter / 1000).toFixed(2)}s /
              形态 {(result.cost_ms.patterns / 1000).toFixed(2)}s）
            </span>
            {applied ? <span className="muted">执行于 {applied}</span> : null}
          </div>

          <div className="note-bar">{result.diagnostics.note}</div>

          {result.diagnostics.skipped_conditions.length ? (
            <div className="warn-bar">
              以下条件因数据缺失被跳过（该源不提供这些字段，结果偏保守）：
              {result.diagnostics.skipped_conditions.join("、")}
            </div>
          ) : null}

          <Panel title="扫描结果" dense>
            {result.results.length === 0 ? (
              <Empty>
                没有股票同时满足全部条件。
                {result.diagnostics.skipped_conditions.length
                  ? " 注意上面被跳过的条件 —— 换个源或去掉这些条件再试。"
                  : " 放宽条件再试。"}
              </Empty>
            ) : (
              <div className="scroll-x">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>股票</th><th>现价</th><th>涨幅</th><th>得分</th>
                    <th>ROE</th><th>营收同比</th><th>毛利</th>
                    <th>形态</th><th>行业</th><th>换手</th>
                    <th>量比</th><th>主力净流入</th>
                  </tr>
                </thead>
                <tbody>
                  {result.results.map((r) => (
                    <tr key={r.code} className="clickable" onClick={() => onPick(r.code)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code}</div>
                      </td>
                      <td className="num">{fmt(r.price)}</td>
                      <td><Chg value={r.change_pct} /></td>
                      <td>
                        <span className={`score s${Math.min(5, r.score)}`}>{r.score}</span>
                      </td>
                      {/* 基本面原样上屏：按 ROE≥15 筛出来却看不到 ROE，
                          用户没法判断这条命中是真的还是碰巧 */}
                      <td className="num">
                        {pctPlain(r.detail.roe_pct as number | null, 1)}
                      </td>
                      <td><Chg value={r.detail.revenue_yoy_pct as number | null} /></td>
                      <td className="num muted">
                        {pctPlain(r.detail.gross_margin_pct as number | null, 1)}
                      </td>
                      <td>
                        <div className="chips">
                          {r.patterns.length ? r.patterns.map((p) => (
                            <Badge key={p} tone={
                              p.includes("超买") || p.includes("上轨") ? "warn" : "info"
                            }>{p}</Badge>
                          )) : <span className="muted">仅快照命中</span>}
                        </div>
                      </td>
                      <td className="muted">{String(r.detail.industry ?? "—")}</td>
                      <td className="num muted">{fmt(r.detail.turnover as number)}%</td>
                      <td className="num muted">{fmt(r.detail.volume_ratio as number)}</td>
                      <td className="num muted">
                        {money(r.detail.main_inflow as number)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </Panel>
        </>
      ) : null}

      {!result && !busy ? (
        <Empty>
          上方选一个预设或自定义条件，点「开始扫描」。
          两段式：先用全市场快照（一次拉全）粗筛，再对候选池拉日K做形态确认。
        </Empty>
      ) : null}

      <div className="muted tiny">
        关键口径：涨跌幅为当日 %；市值单位亿元；主力净流入单位万元；
        ROE / 增速 / 毛利率本身就是百分数（15 即 15%），财报为**年初至今累计**口径；
        形态评分排除「RSI超买 / 触上轨」这类风险项。
        {result ? ` 快照源 ${result.diagnostics.snapshot.source ?? "—"}。` : ""}
      </div>
    </div>
  );
}
