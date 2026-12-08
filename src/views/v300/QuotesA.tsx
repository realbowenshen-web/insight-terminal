import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { api } from "../../api";
import { ContextMenu, type MenuItem } from "../../components/ContextMenu";
import { EChart } from "../../components/EChart";
import { MetricBar, Pager, RadioBtns, SiteCard, Toolbar } from "../../components/SiteUI";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { money } from "../../lib/format";
import { chgClass, fnum } from "../../lib/macroCharts";
import { unwrap, v300Get } from "../../lib/v300";

type R = Record<string, any>;

export interface QuoteProps {
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}

function num(v: any): number | null {
  if (v === null || v === undefined || v === "" || v === "-") return null;
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  return Number.isFinite(n) ? n : null;
}

function useQuoteCtx(p: QuoteProps) {
  const [menu, setMenu] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null);
  const open = (e: React.MouseEvent, rawCode: string, name: string, kind: "stock" | "fund" | "otc") => {
    e.preventDefault();
    const code = String(rawCode ?? "").split(".")[0].trim();
    if (!code) return;
    const key = kind === "otc" ? `of${code}` : kind === "fund" ? `${code.startsWith("5") ? "sh" : "sz"}${code}` : code;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: `打开 ${name} (${code}) 详情`, onClick: () => (kind === "stock" ? p.onPick(code) : p.onPickFund(key)) },
        {
          label: "+ 加入自选池",
          onClick: async () => {
            try {
              await api.watchAdd(key);
              p.notify(`已将 ${name} (${code}) 加入自选池`);
            } catch (ex) {
              p.notify(`加入自选失败：${String(ex)}`, "warn");
            }
          },
        },
        ...(kind !== "otc" ? [{ label: "一键策略回测", onClick: () => p.onBacktest(code) }] : []),
        { label: "复制代码", onClick: () => { void navigator.clipboard?.writeText(code); p.notify(`已复制 ${code}`); } },
      ],
    });
  };
  return { menu, setMenu, open };
}

/** 1. ETF 行情（MarketView.C8rN3E9W.js 1:1 移植） */
export function EtfMarketPanel(p: QuoteProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [cat1, setCat1] = useState("");
  const [cat2, setCat2] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useQuoteCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/etfs/list", { page: 1, page_size: 100 });
      const d = unwrap<R>(r);
      setRows(d?.data ?? (Array.isArray(d) ? d : []));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const cats1 = useMemo(() => Array.from(new Set(rows.map((x) => x.category_1).filter(Boolean))), [rows]);
  const cats2 = useMemo(() => Array.from(new Set(rows.filter((x) => !cat1 || x.category_1 === cat1).map((x) => x.category_2).filter(Boolean))), [rows, cat1]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return rows.filter((r) => {
      if (cat1 && r.category_1 !== cat1) return false;
      if (cat2 && r.category_2 !== cat2) return false;
      if (ql && !`${r.code ?? ""} ${r.name ?? ""} ${r.short_name ?? ""}`.toLowerCase().includes(ql)) return false;
      return true;
    });
  }, [rows, cat1, cat2, q]);

  const paged = useMemo(() => filtered.slice((page - 1) * pageSize, page * pageSize), [filtered, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <div className="row gap8" style={{ flexWrap: "wrap" }}>
            <select className="input" value={cat1} onChange={(e) => { setCat1(e.target.value); setCat2(""); setPage(1); }} style={{ width: 130 }}>
              <option value="">全部分类</option>
              {cats1.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <select className="input" value={cat2} onChange={(e) => { setCat2(e.target.value); setPage(1); }} style={{ width: 130 }}>
              <option value="">全部二级</option>
              {cats2.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <input className="input" style={{ width: 190 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="搜代码 / 名称 / 简称" />
          </div>
        }
        right={<span className="tiny muted">共 {filtered.length} 只 ETF</span>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载 ETF 行情…" /> : null}
      <SiteCard title="ETF 实时行情">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>简称</th><th>分类</th><th>二级分类</th>
                <th>最新价</th><th>涨跌幅</th><th>成交额</th><th>开盘</th><th>更新时间</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => {
                const code = String(r.code ?? "");
                const key = `${code.startsWith("5") ? "sh" : "sz"}${code}`;
                return (
                  <tr key={code} className="clickable" onClick={() => p.onPickFund(key)} onContextMenu={(e) => ctx.open(e, code, r.name, "fund")}>
                    <td className="mono">{code}</td>
                    <td><b>{r.name}</b></td>
                    <td className="tiny muted">{r.short_name || "-"}</td>
                    <td className="tiny muted">{r.category_1 || "-"}</td>
                    <td className="tiny muted">{r.category_2 || "-"}</td>
                    <td>{fnum(r.close, 3)}</td>
                    <td className={chgClass(r.pct_change)}>{r.pct_change != null ? `${Number(r.pct_change) >= 0 ? "+" : ""}${fnum(r.pct_change)}%` : "-"}</td>
                    <td>{money(num(r.amount))}</td>
                    <td>{fnum(r.open, 3)}</td>
                    <td className="tiny muted">{r.update_time || r.trade_date || "-"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Pager total={filtered.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 2. 股票行情（StocksView.DXFXAKVk.js 1:1 移植：行业聚合 + 港股 + 美股） */
export function StocksPanel(p: QuoteProps) {
  const [mkt, setMkt] = useState<"industries" | "hk" | "us">("industries");
  const [indRows, setIndRows] = useState<R[]>([]);
  const [hkRows, setHkRows] = useState<R[]>([]);
  const [usRows, setUsRows] = useState<R[]>([]);
  const [level1, setLevel1] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useQuoteCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      if (mkt === "industries") {
        const r = await v300Get("/api/stocks/industries");
        setIndRows(unwrap<R>(r)?.industries ?? []);
      } else if (mkt === "hk") {
        const r = await v300Get("/api/hk-stocks", { page: 1, page_size: 100 });
        setHkRows(unwrap<R>(r)?.data ?? []);
      } else {
        const r = await v300Get("/api/us-stocks", { page: 1, page_size: 100 });
        setUsRows(unwrap<R>(r)?.data ?? []);
      }
      setPage(1);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [mkt]);

  useEffect(() => { void load(); }, [load]);

  const l1List = useMemo(() => Array.from(new Set(indRows.map((x) => x.level1).filter(Boolean))), [indRows]);
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    if (mkt === "industries") {
      return indRows.filter((r) => (!level1 || r.level1 === level1) && (!ql || `${r.industry_name ?? ""} ${r.level2 ?? ""}`.toLowerCase().includes(ql)));
    }
    const base = mkt === "hk" ? hkRows : usRows;
    return base.filter((r) => !ql || `${r.code ?? ""} ${r.name ?? ""}`.toLowerCase().includes(ql));
  }, [mkt, indRows, hkRows, usRows, level1, q]);

  const paged = useMemo(() => rows.slice((page - 1) * pageSize, page * pageSize), [rows, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <RadioBtns value={mkt} options={[{ value: "industries", label: "A股行业估值聚合" }, { value: "hk", label: "港股行情" }, { value: "us", label: "美股行情" }]} onChange={(v) => { setMkt(v as any); setLevel1(""); }} />
        }
        right={
          <div className="row gap8">
            {mkt === "industries" ? (
              <select className="input" value={level1} onChange={(e) => { setLevel1(e.target.value); setPage(1); }} style={{ width: 130 }}>
                <option value="">全部分类</option>
                {l1List.map((l) => <option key={l} value={l}>{l}</option>)}
              </select>
            ) : null}
            <input className="input" style={{ width: 180 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="搜代码 / 名称" />
          </div>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载股票行情…" /> : null}
      <SiteCard title="股票行情">
        <div style={{ overflowX: "auto" }}>
          {mkt === "industries" ? (
            <table className="site-table">
              <thead>
                <tr>
                  <th>序号</th><th>行业名称</th><th>一级分类</th><th>二级分类</th>
                  <th>总市值(亿)</th><th>总利润(亿)</th><th>总现金流(亿)</th>
                  <th>估值分</th><th>基本面</th><th>综合分</th>
                </tr>
              </thead>
              <tbody>
                {paged.map((r, i) => (
                  <tr key={r.industry_id ?? i}>
                    <td>{(page - 1) * pageSize + i + 1}</td>
                    <td><b>{r.industry_name}</b></td>
                    <td className="tiny muted">{r.level1 || "-"}</td>
                    <td className="tiny muted">{r.level2 || "-"}</td>
                    <td>{fnum(r.total_market_cap, 1)}</td>
                    <td>{fnum(r.total_profit, 1)}</td>
                    <td>{fnum(r.total_cash_flow, 1)}</td>
                    <td>{fnum(r.market_cap_score, 1)}</td>
                    <td>{fnum(r.profit_score, 1)}</td>
                    <td><Badge tone="info">{fnum(r.total_score, 1)}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <table className="site-table">
              <thead>
                <tr><th>代码</th><th>名称</th><th>板块/二级分类</th><th>最新价</th><th>涨跌幅</th><th>成交额</th><th>总市值</th><th>更新时间</th></tr>
              </thead>
              <tbody>
                {paged.map((r, i) => (
                  <tr key={(r.code ?? "") + i} onContextMenu={(e) => ctx.open(e, r.code, r.name, "stock")}>
                    <td className="mono">{r.code}</td>
                    <td><b>{r.name}</b></td>
                    <td className="tiny muted">{r.level2_category || r.market || "-"}</td>
                    <td>{fnum(r.price)}</td>
                    <td className={chgClass(r.pct_change)}>{r.pct_change != null ? `${Number(r.pct_change) >= 0 ? "+" : ""}${fnum(r.pct_change)}%` : "-"}</td>
                    <td>{money(num(r.turnover))}</td>
                    <td>{money(num(r.market_cap_usd ?? r.market_cap))}</td>
                    <td className="tiny muted">{r.updated_at || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <Pager total={rows.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 3. 场外基金（FundListView.Dvl324gG.js 1:1 移植） */
export function FundListPanel(p: QuoteProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [totalUniv, setTotalUniv] = useState(0);
  const [ftype, setFtype] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useQuoteCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/funds/all", { page: 1, page_size: 100 });
      const d = unwrap<R>(r);
      setTotalUniv(d?.total ?? 0);
      setRows(d?.data ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const ftypes = useMemo(() => Array.from(new Set(rows.map((x) => x.fund_type_category || x.fund_type).filter(Boolean))), [rows]);
  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return rows.filter((r) => {
      const t = r.fund_type_category || r.fund_type;
      if (ftype && t !== ftype) return false;
      if (ql && !`${r.code ?? ""} ${r.name ?? ""}`.toLowerCase().includes(ql)) return false;
      return true;
    });
  }, [rows, ftype, q]);

  const paged = useMemo(() => filtered.slice((page - 1) * pageSize, page * pageSize), [filtered, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <div className="row gap8" style={{ flexWrap: "wrap" }}>
            <select className="input" value={ftype} onChange={(e) => { setFtype(e.target.value); setPage(1); }} style={{ width: 150 }}>
              <option value="">全部分类</option>
              {ftypes.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
            <input className="input" style={{ width: 200 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="搜基金代码 / 名称" />
          </div>
        }
        right={<span className="tiny muted">全库 {totalUniv || rows.length} 只 · 当前筛选 {filtered.length} 只</span>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载全量场外基金库…" /> : null}
      <SiteCard title="场外基金全景排名">
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>代码</th><th>名称</th><th>分类</th><th>评级</th>
                <th>1 年收益</th><th>3 年收益</th><th>5 年收益</th><th>5 年回撤</th><th>5 年夏普</th><th>5 年波动</th>
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.code} className="clickable" onClick={() => p.onPickFund(`of${r.code}`)} onContextMenu={(e) => ctx.open(e, r.code, r.name, "otc")}>
                  <td className="mono">{r.code}</td>
                  <td><b>{r.name}</b></td>
                  <td className="tiny muted">{r.fund_type_category || r.fund_type || "-"}</td>
                  <td><Badge tone="info">{r.rating || "-"}</Badge></td>
                  <td className={chgClass(r.return_1y)}>{r.return_1y != null ? `${fnum(r.return_1y)}%` : "-"}</td>
                  <td className={chgClass(r.return_3y)}>{r.return_3y != null ? `${fnum(r.return_3y)}%` : "-"}</td>
                  <td className={chgClass(r.return_5y)}>{r.return_5y != null ? `${fnum(r.return_5y)}%` : "-"}</td>
                  <td className="down">{r.max_drawdown_5y != null ? `${fnum(r.max_drawdown_5y)}%` : "-"}</td>
                  <td>{fnum(r.sharpe_5y, 2)}</td>
                  <td>{r.volatility_5y != null ? `${fnum(r.volatility_5y)}%` : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager total={filtered.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 4. 行情热力图（MarketHeatmapView.DZw23Ir8.js 1:1 移植：真 ECharts Treemap） */
export function HeatmapPanel(p: QuoteProps) {
  const [kind, setKind] = useState<"stock" | "etf" | "hk" | "us">("stock");
  const [rows, setRows] = useState<R[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const ep = kind === "etf" ? "/api/etfs/heatmap" : kind === "hk" ? "/api/hk-stocks/heatmap" : kind === "us" ? "/api/us-stocks/heatmap" : "/api/a-stocks/heatmap";
      const r = await v300Get(ep);
      const d = unwrap<R>(r);
      setRows(d?.data ?? (Array.isArray(d) ? d : []));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [kind]);

  useEffect(() => { void load(); }, [load]);

  const stats = useMemo(() => {
    let up = 0, down = 0, flat = 0, amt = 0;
    for (const r of rows) {
      const c = num(r.pct_change ?? r.change_pct) ?? 0;
      if (c > 0) up++; else if (c < 0) down++; else flat++;
      amt += num(r.amount ?? r.market_cap_usd) ?? 0;
    }
    return { total: rows.length, up, down, flat, amt };
  }, [rows]);

  const colorOf = (pct: number) => {
    if (pct >= 5) return "#b71c1c";
    if (pct >= 2) return "#d32f2f";
    if (pct > 0.1) return "#ef5350";
    if (pct <= -5) return "#1b5e20";
    if (pct <= -2) return "#2e7d32";
    if (pct < -0.1) return "#14b143";
    return "#455a64";
  };

  const option = useMemo<EChartsOption | null>(() => {
    if (!rows.length) return null;
    const data = rows.slice(0, 80).map((r) => {
      const pct = num(r.pct_change ?? r.change_pct) ?? 0;
      const val = Math.max(1, num(r.amount ?? r.market_cap_usd) ?? 1);
      return {
        name: r.short_name || r.name || r.code,
        code: r.code,
        pct,
        value: val,
        itemStyle: { color: colorOf(pct), borderColor: "#080b10", borderWidth: 1.5 },
      };
    });
    return {
      tooltip: {
        backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" },
        formatter: (info: any) => {
          const d = info?.data;
          if (!d) return "";
          return `<b>${d.name}</b> (${d.code})<br/>涨跌幅: <b>${d.pct >= 0 ? "+" : ""}${d.pct.toFixed(2)}%</b><br/>规模/成交额: ${money(d.value)}`;
        },
      },
      series: [{
        type: "treemap",
        roam: false,
        nodeClick: false,
        breadcrumb: { show: false },
        label: {
          show: true,
          formatter: (info: any) => `${info.data.name}\n${info.data.pct >= 0 ? "+" : ""}${info.data.pct.toFixed(2)}%`,
          fontSize: 12,
          color: "#fff",
        },
        data,
      }],
    };
  }, [rows]);

  return (
    <div className="stack">
      <MetricBar
        metrics={[
          { label: "涨跌统计", value: `${stats.total} 只` },
          { label: "上涨", value: stats.up, colorClass: "up" },
          { label: "平", value: stats.flat },
          { label: "下跌", value: stats.down, colorClass: "down" },
          { label: "总成交额/规模", value: money(stats.amt) },
        ]}
      />
      <Toolbar
        left={<RadioBtns value={kind} options={[{ value: "stock", label: "A股" }, { value: "etf", label: "ETF" }, { value: "hk", label: "港股" }, { value: "us", label: "美股" }]} onChange={(v) => setKind(v as any)} />}
        right={<button className="btn ghost sm" onClick={load} disabled={loading}>刷新数据</button>}
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载行情热力图…" /> : null}
      <SiteCard>
        {option ? (
          <EChart
            option={option}
            height={520}
            onReady={(c) => {
              c.off("click");
              c.on("click", (params: any) => {
                const code = params?.data?.code;
                if (!code) return;
                if (kind === "etf") p.onPickFund(`${String(code).startsWith("5") ? "sh" : "sz"}${code}`);
                else if (kind === "stock") p.onPick(code);
              });
            }}
          />
        ) : null}
      </SiteCard>
    </div>
  );
}

/** 5. LOF 溢价套利（LofListView.DzpIKWhJ.js 1:1 移植） */
export function LofPanel(p: QuoteProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [onlyArb, setOnlyArb] = useState(false);
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useQuoteCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/lofs");
      setRows(unwrap<R[]>(r) ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return [...rows]
      .filter((r) => {
        if (onlyArb && !((num(r.premium_rate) ?? -999) > 3 && (num(r.volume) ?? 0) > 300)) return false;
        if (ql && !`${r.code ?? ""} ${r.name ?? ""}`.toLowerCase().includes(ql)) return false;
        return true;
      })
      .sort((a, b) => (num(b.premium_rate) ?? -999) - (num(a.premium_rate) ?? -999));
  }, [rows, onlyArb, q]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <label className="tiny row gap6" style={{ cursor: "pointer" }}>
            <input type="checkbox" checked={onlyArb} onChange={() => setOnlyArb((v) => !v)} />
            <span>仅看套利机会（溢价率 &gt; 3% 且 交易额 &gt; 300万）</span>
          </label>
        }
        right={
          <div className="row gap8">
            <input className="input" style={{ width: 170 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜 LOF 代码 / 名称" />
            <button className="btn ghost sm" onClick={load}>刷新</button>
          </div>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载 LOF 溢价率…" /> : null}
      <SiteCard title={`LOF 溢价率（${filtered.length} 只）`}>
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr><th>代码</th><th>名称</th><th>溢价率</th><th>交易额 (万)</th><th>现价</th><th>净值</th><th>涨幅</th><th>申购状态</th><th>更新时间</th></tr>
            </thead>
            <tbody>
              {filtered.map((r) => {
                const code = String(r.code ?? "");
                const key = `${code.startsWith("5") ? "sh" : "sz"}${code}`;
                const prem = num(r.premium_rate);
                return (
                  <tr key={code} className="clickable" onClick={() => p.onPickFund(key)} onContextMenu={(e) => ctx.open(e, code, r.name, "fund")}>
                    <td className="mono">{code}</td>
                    <td><b>{r.name}</b></td>
                    <td className={chgClass(prem)}><b>{prem != null ? `${prem >= 0 ? "+" : ""}${prem.toFixed(2)}%` : "-"}</b></td>
                    <td>{fnum(r.volume, 1)}</td>
                    <td>{fnum(r.price, 3)}</td>
                    <td className="muted">{fnum(r.nav, 4)}</td>
                    <td className={chgClass(r.pct_chg)}>{r.pct_chg != null ? `${Number(r.pct_chg) >= 0 ? "+" : ""}${fnum(r.pct_chg)}%` : "-"}</td>
                    <td><Badge tone={r.daily_limit ? "warn" : "info"}>{r.status || (r.daily_limit ? `限购${r.daily_limit}` : "正常")}</Badge></td>
                    <td className="tiny muted">{r.update_time || "-"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}

/** 6. 可转债（CbListView.DTiUsWZC.js 1:1 移植 + 本地东财全量融合兜底） */
export function CbPanel(p: QuoteProps) {
  const [rows, setRows] = useState<R[]>([]);
  const [compact, setCompact] = useState(false);
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ctx = useQuoteCtx(p);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await api.v300ConvertibleBonds(200);
      setRows(r.rows ?? []);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const filtered = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return rows.filter((r) => !ql || `${r.code ?? ""} ${r.name ?? ""} ${r.stock_code ?? ""} ${r.stock_name ?? ""}`.toLowerCase().includes(ql));
  }, [rows, q]);

  const paged = useMemo(() => filtered.slice((page - 1) * pageSize, page * pageSize), [filtered, page, pageSize]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <button className={`pick-chip${compact ? " on" : ""}`} onClick={() => setCompact((v) => !v)}>
            {compact ? "已开启精简模式（点击展开全列）" : "完整条款模式（点击切换精简）"}
          </button>
        }
        right={
          <div className="row gap8">
            <input className="input" style={{ width: 180 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="搜转债 / 正股" />
            <button className="btn ghost sm" onClick={load}>刷新</button>
          </div>
        }
      />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !rows.length ? <Loading text="正在加载可转债数据…" /> : null}
      <SiteCard title={`可转债（${filtered.length} 只 · 默认按双低值升序）`}>
        <div style={{ overflowX: "auto" }}>
          <table className="site-table">
            <thead>
              <tr>
                <th>转债</th><th>转债评分</th><th>正股</th><th>转债/涨跌</th>
                <th>转股价</th><th>转股价值</th><th>溢价率</th><th>双低值</th>
                {!compact ? (
                  <>
                    <th>发行规模</th><th>剩余年限</th><th>上市日</th><th>开始转股</th><th>到期日</th><th>强赎触发</th><th>下修触发</th>
                  </>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {paged.map((r) => (
                <tr key={r.code} className={r.stock_code ? "clickable" : undefined} onClick={() => r.stock_code && p.onPick(r.stock_code)} onContextMenu={(e) => ctx.open(e, r.stock_code || r.code, r.stock_name || r.name, "stock")}>
                  <td><b>{r.name}</b> <span className="tiny muted mono">{r.code}</span></td>
                  <td><Badge tone="info">{fnum(r.score, 1)}</Badge></td>
                  <td>{r.stock_name || "-"} <span className="tiny muted mono">{r.stock_code || ""}</span></td>
                  <td>
                    <b>{fnum(r.price, 3)}</b>{" "}
                    <span className={chgClass(r.change_pct)}>{r.change_pct != null ? `${Number(r.change_pct) >= 0 ? "+" : ""}${fnum(r.change_pct)}%` : ""}</span>
                  </td>
                  <td>{fnum(r.conv_price)}</td>
                  <td>{fnum(r.conversion_value)}</td>
                  <td>{r.premium_pct != null ? `${fnum(r.premium_pct)}%` : "-"}</td>
                  <td><b>{fnum(r.double_low)}</b></td>
                  {!compact ? (
                    <>
                      <td>{r.issue_size != null ? `${fnum(r.issue_size)}亿` : "-"}</td>
                      <td>{r.remaining_years != null ? `${fnum(r.remaining_years)}年` : "-"}</td>
                      <td className="tiny muted">{r.listing_date || "-"}</td>
                      <td className="tiny muted">{r.conv_start_date || "-"}</td>
                      <td className="tiny muted">{r.maturity_date || "-"}</td>
                      <td>{fnum(r.redeem_trigger_price)}</td>
                      <td>{fnum(r.down_revision_trigger_price)}</td>
                    </>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager total={filtered.length} page={page} size={pageSize} onPage={setPage} onSize={(s) => { setPageSize(s); setPage(1); }} sizes={[20, 50, 100]} />
      </SiteCard>
      {ctx.menu ? <ContextMenu x={ctx.menu.x} y={ctx.menu.y} items={ctx.menu.items} onClose={() => ctx.setMenu(null)} /> : null}
    </div>
  );
}
