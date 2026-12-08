import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { API_BASE, api } from "../../api";
import { ContextMenu, type MenuItem } from "../../components/ContextMenu";
import { EChart } from "../../components/EChart";
import { MetricBar, RadioBtns, SiteCard, Toolbar } from "../../components/SiteUI";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { money } from "../../lib/format";
import { chgClass, FALL, fnum, RISE } from "../../lib/macroCharts";
import { unwrap, v300Get } from "../../lib/v300";

type R = Record<string, any>;

function num(v: any): number | null {
  if (v === null || v === undefined || v === "" || v === "-") return null;
  const n = typeof v === "string" ? parseFloat(v) : Number(v);
  return Number.isFinite(n) ? n : null;
}

const CYCLES = [
  { key: "recovery", label: "复苏期" },
  { key: "overheat", label: "扩张期" },
  { key: "stagflation", label: "滞胀期" },
  { key: "recession", label: "衰退期" },
  { key: "uncategorized", label: "未分类" },
];

const SECTOR_CN: Record<string, string> = {
  energy: "能源", materials: "材料", industrial: "工业", finance: "金融",
  tech: "科技", consumer: "消费", healthcare: "医疗", utilities: "公用事业",
};

/** 1. 产业链（IndustryChainView + IndustryChainGraph 1:1 移植） */
export function ChainsPanel({
  onPick,
  onBacktest,
  notify,
}: {
  onPick: (code: string) => void;
  onPickFund?: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [grouped, setGrouped] = useState<R>({});
  const [phase, setPhase] = useState("recovery");
  const [detail, setDetail] = useState<R | null>(null);
  const [loading, setLoading] = useState(false);
  const [detBusy, setDetBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const r = await v300Get("/api/industry-chain/grouped");
      setGrouped(unwrap<R>(r) ?? {});
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const openChain = async (id: number) => {
    setDetBusy(true);
    try {
      const r = await fetch(`${API_BASE}/api/v300/chains/detail?chain_id=${id}`);
      setDetail(await r.json());
    } catch (e) {
      notify(`加载产业链失败：${String(e)}`, "warn");
    } finally {
      setDetBusy(false);
    }
  };

  const openCtx = (e: React.MouseEvent, code: string, name: string) => {
    e.preventDefault();
    if (!code) return;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: `打开 ${name} (${code}) 个股详情`, onClick: () => onPick(code) },
        { label: "+ 加入自选池", onClick: async () => { await api.watchAdd(code); notify(`已将 ${name} (${code}) 加入自选池`); } },
        { label: "一键策略回测", onClick: () => onBacktest(code) },
        { label: "复制代码", onClick: () => { void navigator.clipboard?.writeText(code); notify(`已复制 ${code}`); } },
      ],
    });
  };

  const phaseSectors = grouped[phase] ?? {};
  const nodes: R[] = detail?.nodes ?? [];
  const edges: R[] = detail?.edges ?? [];
  const stockNodes = nodes.filter((n) => n.stock_code);

  // 使用节点存储坐标或树形自动布局
  const svgGraph = useMemo(() => {
    if (!nodes.length) return null;
    const byId = new Map<number, R>();
    const children = new Map<number, number[]>();
    const hasParent = new Set<number>();
    nodes.forEach((n) => byId.set(Number(n.id), n));
    edges.forEach((e) => {
      const s = Number(e.source_node_id), t = Number(e.target_node_id);
      if (byId.has(s) && byId.has(t)) {
        children.set(s, [...(children.get(s) ?? []), t]);
        hasParent.add(t);
      }
    });
    nodes.forEach((n) => {
      if (n.parent_id != null && byId.has(Number(n.parent_id)) && !hasParent.has(Number(n.id))) {
        children.set(Number(n.parent_id), [...(children.get(Number(n.parent_id)) ?? []), Number(n.id)]);
        hasParent.add(Number(n.id));
      }
    });
    const roots = nodes.map((n) => Number(n.id)).filter((id) => !hasParent.has(id));
    if (!roots.length) roots.push(Number(nodes[0].id));
    const pos = new Map<number, { x: number; y: number; depth: number; node: R }>();
    const links: { from: number; to: number }[] = [];
    let cy = 34;
    const seen = new Set<number>();
    const visit = (id: number, d: number): number => {
      if (seen.has(id)) return cy;
      seen.add(id);
      const kids = children.get(id) ?? [];
      if (!kids.length) {
        const y = cy;
        cy += 42;
        pos.set(id, { x: 24 + d * 235, y, depth: d, node: byId.get(id)! });
        return y;
      }
      const ys = kids.map((k) => { links.push({ from: id, to: k }); return visit(k, d + 1); });
      const mid = (ys[0] + ys[ys.length - 1]) / 2;
      pos.set(id, { x: 24 + d * 235, y: mid, depth: d, node: byId.get(id)! });
      return mid;
    };
    roots.forEach((r) => visit(r, 0));
    for (const id of byId.keys()) if (!seen.has(id)) visit(id, 1);
    const w = Math.max(760, ...Array.from(pos.values()).map((p) => p.x + 210));
    const h = Math.max(240, cy + 24);
    return { pos, links, w, h };
  }, [nodes, edges]);

  return (
    <div className="stack">
      <Toolbar left={<RadioBtns value={phase} options={CYCLES.map((c) => ({ value: c.key, label: c.label }))} onChange={setPhase} />} />
      {err ? <ErrorBox error={err} onRetry={load} /> : null}
      {loading && !Object.keys(grouped).length ? <Loading text="正在加载五大周期产业链…" /> : null}
      <SiteCard title={`产业链图谱 · ${CYCLES.find((c) => c.key === phase)?.label ?? ""}`}>
        <div className="stack" style={{ gap: 12 }}>
          {Object.entries(phaseSectors).map(([secKey, arr]) => {
            const list = (arr as R[]) ?? [];
            if (!list.length) return null;
            return (
              <div key={secKey} style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
                <div className="row gap8 mb8"><Badge tone="info">{SECTOR_CN[secKey] || secKey}</Badge><span className="tiny muted">{list.length} 条</span></div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))", gap: 8 }}>
                  {list.map((c) => (
                    <div
                      key={c.id}
                      className="clickable"
                      onClick={() => void openChain(Number(c.id))}
                      style={{
                        padding: "10px 12px", borderRadius: 8,
                        background: Number(detail?.id) === Number(c.id) ? "rgba(64,158,255,0.14)" : "var(--panel)",
                        border: `1px solid ${Number(detail?.id) === Number(c.id) ? "#409eff" : "var(--border)"}`,
                      }}
                    >
                      <b>{c.name}</b>
                      {c.description ? <div className="tiny muted mt4">{String(c.description).slice(0, 48)}</div> : null}
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </SiteCard>

      {detBusy ? <Loading text="正在加载产业链节点图…" /> : null}

      {detail && svgGraph && !detBusy ? (
        <SiteCard title={`${detail.name} · 产业链节点图谱（共 ${nodes.length} 节点）`}>
          <div style={{ overflow: "auto", maxHeight: 500, background: "var(--bg)", borderRadius: 8 }}>
            <svg width={svgGraph.w} height={svgGraph.h} viewBox={`0 0 ${svgGraph.w} ${svgGraph.h}`}>
              {svgGraph.links.map((lk, i) => {
                const a = svgGraph.pos.get(lk.from), b = svgGraph.pos.get(lk.to);
                if (!a || !b) return null;
                const x1 = a.x + 178, y1 = a.y, x2 = b.x, y2 = b.y, mx = (x1 + x2) / 2;
                return <path key={i} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" stroke="#334155" strokeWidth="1.5" />;
              })}
              {Array.from(svgGraph.pos.values()).map((p) => {
                const sc = p.node.stock_code ? String(p.node.stock_code) : "";
                const chg = num(p.node.change_pct);
                return (
                  <g
                    key={p.node.id}
                    transform={`translate(${p.x}, ${p.y - 15})`}
                    style={{ cursor: sc ? "pointer" : "default" }}
                    onClick={() => sc && onPick(sc)}
                    onContextMenu={(e) => sc && openCtx(e, sc, p.node.node_name)}
                  >
                    <rect width="178" height="30" rx="6" fill={p.depth === 0 ? "#1e3a8a" : "var(--panel)"} stroke={sc ? (chg != null ? (chg >= 0 ? RISE : FALL) : "#409eff") : "var(--border)"} strokeWidth="1.3" />
                    <text x="10" y="19" fontSize="11.5" fontWeight={p.depth === 0 ? "700" : "500"} fill={p.depth === 0 ? "#fff" : "var(--text)"}>{String(p.node.node_name || "").slice(0, 11)}</text>
                    {sc ? <text x="170" y="19" textAnchor="end" fontSize="10.5" fill={chg == null ? "#8a9bb0" : chg >= 0 ? RISE : FALL}>{chg != null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : sc}</text> : null}
                  </g>
                );
              })}
            </svg>
          </div>
          {stockNodes.length ? (
            <table className="site-table mt8">
              <thead><tr><th>代码</th><th>龙头股</th><th>备注</th><th>最新价</th><th>涨跌幅</th><th>总市值</th></tr></thead>
              <tbody>
                {stockNodes.map((n, i) => (
                  <tr key={n.stock_code + i} className="clickable" onClick={() => onPick(n.stock_code)} onContextMenu={(e) => openCtx(e, n.stock_code, n.node_name)}>
                    <td className="mono">{n.stock_code}</td>
                    <td><b>{n.node_name}</b></td>
                    <td className="tiny muted">{n.remark || "-"}</td>
                    <td>{fnum(n.price)}</td>
                    <td className={chgClass(n.change_pct)}>{n.change_pct != null ? `${Number(n.change_pct) >= 0 ? "+" : ""}${fnum(n.change_pct)}%` : "-"}</td>
                    <td>{money(num(n.market_cap))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </SiteCard>
      ) : null}

      {menu ? <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} /> : null}
    </div>
  );
}

/** 通用桌面端资讯原文阅读弹窗（支持文章/博客拉取完整正文，以及快讯/早报大图与全文查看） */
export function ArticleReaderModal({
  item,
  onClose,
}: {
  item: {
    title: string;
    time?: string;
    tag?: string;
    content?: string;
    source_url?: string;
    imgs?: string[];
    fetchPath?: string;
  } | null;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<R | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setDetail(null);
    setCopied(false);
    if (!item?.fetchPath) return;
    setBusy(true);
    v300Get(item.fetchPath)
      .then((r) => setDetail(unwrap<R>(r)))
      .catch(() => {})
      .finally(() => setBusy(false));
  }, [item]);

  if (!item) return null;
  const title = detail?.title || item.title;
  const time = detail?.created_at || detail?.published_at || item.time || "";
  const url = detail?.source_url || item.source_url || "";
  const rawBody = detail?.content || detail?.summary || item.content || "";
  const imgs: string[] = item.imgs?.length ? item.imgs : (detail?.cover_image ? [detail.cover_image] : []);

  return (
    <div className="modal-mask" onClick={onClose}>
      <div
        className="modal-card"
        style={{ width: "min(760px, 92vw)", maxHeight: "84vh", display: "flex", flexDirection: "column" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="row between gap8 mb8" style={{ borderBottom: "1px solid var(--border)", paddingBottom: 10 }}>
          <div style={{ flex: 1 }}>
            <div className="row gap8 mb4">
              {item.tag ? <Badge tone="info">{item.tag}</Badge> : null}
              {time ? <span className="tiny muted mono">{time}</span> : null}
            </div>
            <b style={{ fontSize: 16, lineHeight: 1.4 }}>{title}</b>
          </div>
          <button className="btn ghost sm" onClick={onClose}>关闭</button>
        </div>

        <div style={{ overflow: "auto", flex: 1, padding: "4px 2px", lineHeight: 1.75, fontSize: 13.5 }}>
          {busy ? <Loading text="正在加载完整正文…" /> : null}
          {imgs.length ? (
            <div className="row gap8 mb12" style={{ flexWrap: "wrap" }}>
              {imgs.map((src, i) => (
                <img key={i} src={src} alt="" style={{ maxWidth: "100%", maxHeight: 280, borderRadius: 8, border: "1px solid var(--border)" }} />
              ))}
            </div>
          ) : null}
          {rawBody ? (
            /<[a-z][\s\S]*>/i.test(rawBody) ? (
              <div dangerouslySetInnerHTML={{ __html: rawBody }} />
            ) : (
              <div style={{ whiteSpace: "pre-wrap" }}>{rawBody}</div>
            )
          ) : !busy ? (
            <div className="tiny muted">该条资讯仅提供标题与摘要，可点击下方链接查看原网页。</div>
          ) : null}
        </div>

        <div className="row between gap8 mt12" style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
          <span className="tiny muted mono" style={{ overflow: "hidden", textOverflow: "ellipsis", maxWidth: "60%" }}>
            {url || "洞见终端 · 本地原文阅读"}
          </span>
          <div className="row gap8">
            {url ? (
              <>
                <button
                  className="btn ghost sm"
                  onClick={() => { void navigator.clipboard?.writeText(url); setCopied(true); }}
                >
                  {copied ? "✓ 已复制链接" : "复制原文链接"}
                </button>
                <a className="btn sm" href={url} target="_blank" rel="noreferrer">浏览器打开 ↗</a>
              </>
            ) : null}
            <button className="btn ghost sm" onClick={onClose}>完成</button>
          </div>
        </div>
      </div>
    </div>
  );
}

/** 2. 财经早餐（CjzcNewsView.B1PUSMYb.js 1:1 移植 + 原文弹窗） */
export function BreakfastPanel() {
  const [dist, setDist] = useState<R | null>(null);
  const [zt, setZt] = useState<R[]>([]);
  const [focus, setFocus] = useState<R[]>([]);
  const [cal, setCal] = useState<R | null>(null);
  const [posts, setPosts] = useState<R[]>([]);
  const [loading, setLoading] = useState(false);
  const [reader, setReader] = useState<{ title: string; time?: string; tag?: string; content?: string; source_url?: string; imgs?: string[] } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [dR, zR, fR, cR, nR] = await Promise.all([
        v300Get("/api/tools/market-distribution").catch(() => ({ data: null })),
        v300Get("/api/macro/stock-zt-review/trend").catch(() => ({ data: null })),
        v300Get("/api/tools/tomorrow-focus").catch(() => ({ data: null })),
        v300Get("/api/tools/invest-calendar").catch(() => ({ data: null })),
        v300Get("/api/tools/cjzc-news").catch(() => ({ data: null })),
      ]);
      setDist(unwrap<R>(dR));
      setZt(unwrap<R[]>(zR) ?? []);
      setFocus(unwrap<R>(fR)?.dates ?? []);
      setCal(unwrap<R>(cR));
      const rawEl = unwrap<R>(nR)?.elements ?? [];
      const arr: R[] = [];
      for (const el of rawEl.slice(0, 12)) for (const it of (el.data ?? [])) arr.push(it);
      setPosts(arr.slice(0, 15));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const distOpt = useMemo<EChartsOption | null>(() => {
    const buckets: R[] = dist?.buckets ?? [];
    if (!buckets.length) return null;
    return {
      animation: false,
      tooltip: { trigger: "axis", backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      grid: { left: 40, right: 16, top: 20, bottom: 28 },
      xAxis: { type: "category", data: buckets.map((b) => `${Number(b.b) >= 0 ? "+" : ""}${b.b}%`), axisLabel: { color: "#8a9bb0" } },
      yAxis: { type: "value", splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0" } },
      series: [{ type: "bar", data: buckets.map((b) => ({ value: b.count, itemStyle: { color: Number(b.b) >= 0 ? RISE : FALL } })) }],
    };
  }, [dist]);

  const ztOpt = useMemo<EChartsOption | null>(() => {
    if (!zt.length) return null;
    return {
      animation: false,
      tooltip: { trigger: "axis", backgroundColor: "#101720", borderColor: "#26333f", textStyle: { color: "#dbe4f0" } },
      legend: { data: ["涨停家数", "连板家数"], textStyle: { color: "#9db0c6" }, top: 2 },
      grid: { left: 40, right: 16, top: 32, bottom: 28 },
      xAxis: { type: "category", data: zt.map((x) => String(x.trade_date).slice(5)), axisLabel: { color: "#8a9bb0" } },
      yAxis: { type: "value", splitLine: { lineStyle: { color: "#1f2b3a" } }, axisLabel: { color: "#8a9bb0" } },
      series: [
        { name: "涨停家数", type: "bar", data: zt.map((x) => x.zt_count), itemStyle: { color: RISE } },
        { name: "连板家数", type: "bar", data: zt.map((x) => x.consecutive_board), itemStyle: { color: "#fac858" } },
      ],
    };
  }, [zt]);

  if (loading && !dist && !zt.length && !posts.length) return <Loading text="正在加载财经早餐…" />;

  return (
    <div className="stack">
      <div className="grid2">
        <SiteCard title={`全盘涨跌分布（${dist?.trade_date ?? "最新"}）`}>
          {dist ? (
            <MetricBar
              metrics={[
                { label: "上涨", value: dist.up_count ?? "-", colorClass: "up" },
                { label: "平盘", value: dist.flat_count ?? "-" },
                { label: "下跌", value: dist.down_count ?? "-", colorClass: "down" },
              ]}
            />
          ) : null}
          {distOpt ? <EChart option={distOpt} height={220} /> : null}
        </SiteCard>

        <SiteCard title="涨停家数趋势">
          {ztOpt ? <EChart option={ztOpt} height={265} /> : <div className="tiny muted">暂无涨停趋势</div>}
        </SiteCard>
      </div>

      <div className="grid2">
        <SiteCard title="🔥 明天炒什么">
          <div className="stack" style={{ maxHeight: 360, overflow: "auto", gap: 8 }}>
            {focus.flatMap((d) => (d.events ?? []).map((ev: R) => ({ ...ev, _date: d.date }))).slice(0, 20).map((ev, i) => (
              <div
                key={ev.id ?? i}
                className="clickable"
                onClick={() => setReader({
                  title: ev.title,
                  time: ev._date,
                  tag: ev.direction || "明日主线",
                  content: ev.summary || ev.content || ev.reason || `题材方向：${ev.direction || "—"} · 市场热度：${ev.heat ?? "—"}`,
                  source_url: ev.url || ev.source_url,
                })}
                style={{ padding: "8px 10px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}
              >
                <div className="row between"><Badge tone="up">{ev.direction || "题材"}</Badge><span className="tiny muted">热度 {ev.heat ?? "-"} · {ev._date}</span></div>
                <div className="mt4 row between gap8">
                  <span style={{ fontWeight: 600 }}>{ev.title}</span>
                  <span className="tiny" style={{ color: "#409eff", flexShrink: 0 }}>看详情 →</span>
                </div>
              </div>
            ))}
          </div>
        </SiteCard>

        <SiteCard title={`📅 投资日历（${cal?.month ?? "本月"}）`}>
          <div className="stack" style={{ maxHeight: 360, overflow: "auto", gap: 8 }}>
            {(cal?.days ?? []).slice(0, 18).map((d: R, i: number) => (
              <div key={d.date ?? i} style={{ padding: "8px 10px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}>
                <div className="tiny muted mb4"><b>{d.date}</b> {d.week}</div>
                {(d.events ?? []).map((ev: R, j: number) => <div key={j} className="tiny">• {ev.title}</div>)}
              </div>
            ))}
          </div>
        </SiteCard>
      </div>

      {posts.length ? (
        <SiteCard title="☀️ 财经早餐精选（点击查看全文与配图）">
          <div className="stack" style={{ gap: 8 }}>
            {posts.map((p, i) => (
              <div
                key={i}
                className="clickable"
                onClick={() => setReader({
                  title: p.title || "财经早餐",
                  time: p.showTime || p.createTime || "",
                  tag: "财经早餐",
                  content: p.content || p.summary || "",
                  source_url: p.url || p.source_url,
                  imgs: Array.isArray(p.imgs) ? p.imgs : [],
                })}
                style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}
              >
                <div className="row between mb4">
                  <b>{p.title || "财经早餐"}</b>
                  <span className="tiny" style={{ color: "#409eff" }}>阅读全文 →</span>
                </div>
                <div className="tiny muted" style={{ lineHeight: 1.6 }}>{String(p.summary || p.content || "").slice(0, 140)}</div>
              </div>
            ))}
          </div>
        </SiteCard>
      ) : null}
      <ArticleReaderModal item={reader} onClose={() => setReader(null)} />
    </div>
  );
}

/** 3. 投研文章与量化专栏博客（支持桌面端内嵌阅读完整原文） */
export function ArticlesPanel() {
  const [articles, setArticles] = useState<R[]>([]);
  const [blogs, setBlogs] = useState<R[]>([]);
  const [loading, setLoading] = useState(false);
  const [reader, setReader] = useState<{ title: string; time?: string; tag?: string; content?: string; source_url?: string; fetchPath?: string } | null>(null);

  useEffect(() => {
    setLoading(true);
    Promise.all([
      v300Get("/api/articles/list", { page: 1, page_size: 30 }).catch(() => ({ data: null })),
      v300Get("/api/blogs").catch(() => ({ data: null })),
    ]).then(([aR, bR]) => {
      setArticles(unwrap<R[]>(aR) ?? []);
      setBlogs(unwrap<R[]>(bR) ?? []);
    }).finally(() => setLoading(false));
  }, []);

  if (loading && !articles.length && !blogs.length) return <Loading text="正在加载投研文章与专栏…" />;

  return (
    <>
      <div className="grid2">
        <SiteCard title={`深度投研文章（${articles.length} 篇 · 点击查看原文）`}>
          <div className="stack" style={{ gap: 8, maxHeight: 560, overflow: "auto" }}>
            {articles.map((a, i) => (
              <div
                key={a.id ?? i}
                className="clickable"
                onClick={() => setReader({
                  title: a.title,
                  time: a.created_at,
                  tag: "深度投研",
                  source_url: a.source_url,
                  fetchPath: a.id ? `/api/articles/${a.id}` : undefined,
                })}
                style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}
              >
                <div style={{ fontWeight: 600, marginBottom: 4 }}>{a.title}</div>
                <div className="row between tiny muted">
                  <span>{a.created_at}</span>
                  <span style={{ color: "#409eff" }}>阅读全文 ↗</span>
                </div>
              </div>
            ))}
          </div>
        </SiteCard>

        <SiteCard title={`量化专栏博客（${blogs.length} 篇 · 点击阅读全文）`}>
          <div className="stack" style={{ gap: 8, maxHeight: 560, overflow: "auto" }}>
            {blogs.map((b, i) => (
              <div
                key={b.id ?? i}
                className="clickable"
                onClick={() => setReader({
                  title: b.title,
                  time: b.published_at || b.created_at,
                  tag: b.category_name || "量化专栏",
                  content: b.summary,
                  fetchPath: b.id ? `/api/blogs/${b.id}` : undefined,
                })}
                style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}
              >
                <div className="row between mb4"><b>{b.title}</b><span className="tiny" style={{ color: "#409eff" }}>阅读全文 →</span></div>
                <div className="tiny muted" style={{ whiteSpace: "pre-wrap", lineHeight: 1.6 }}>{String(b.summary || "").slice(0, 120)}</div>
              </div>
            ))}
          </div>
        </SiteCard>
      </div>
      <ArticleReaderModal item={reader} onClose={() => setReader(null)} />
    </>
  );
}

/** 4. 会员中心（membershipTiers.4aWuEEz8.js + VipView 1:1 移植） */
const VIP_MATRIX = [
  { feature: "价值投资（宏观8类/估值/产业链）", free: "✓", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "技术分析（K线/指标/情绪周期）", free: "✓", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "公开策略（全天候/沪深300趋势）", free: "✓", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "多多养基（场外基金/LOF套利/额度宝）", free: "✓", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "策略开发（动量+网格）", free: "—", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "微信推送网格交易信号", free: "—", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "策略运行与策略订阅", free: "—", lite: "—", pro: "✓", ultra: "✓" },
  { feature: "QMT自动交易（动量）", free: "—", lite: "—", pro: "✓", ultra: "✓" },
  { feature: "QMT自动交易（东财组合）", free: "—", lite: "—", pro: "✓", ultra: "✓" },
  { feature: "QMT自动交易（打板）", free: "—", lite: "—", pro: "—", ultra: "✓" },
  { feature: "资产管理与持仓穿透", free: "✓", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "财富训练营（每月4次）", free: "—", lite: "—", pro: "—", ultra: "✓" },
  { feature: "微信投研社群", free: "—", lite: "✓", pro: "✓", ultra: "✓" },
  { feature: "专属客服支持", free: "基础", lite: "优先", pro: "专属", ultra: "1对1尊享" },
];

export function VipCenterPanel({ notify }: { notify: (m: string, t?: "ok" | "warn") => void }) {
  const [tier, setTier] = useState<string>(() => localStorage.getItem("insight.vip.tier") || "pro");

  const activate = (id: string, name: string) => {
    setTier(id);
    localStorage.setItem("insight.vip.tier", id);
    notify(`已激活桌面端会员档位：${name}`);
  };

  return (
    <SiteCard title="会员中心（洞见终端 × 多多量化全系权益）" extra={<Badge tone="up">当前档位：{tier.toUpperCase()}</Badge>}>
      <div className="grid3 mb12">
        {[
          { id: "lite", name: "会员 Lite", badge: "量化入门", desc: "量化策略开发与信号推送：包含免费功能 + 策略开发（动量+网格）+ 微信推送网格交易信号" },
          { id: "pro", name: "会员 Pro", badge: "最受欢迎", desc: "组合跟单与自动化交易：包含 Lite 版功能 + QMT自动交易（动量）+ QMT自动交易（东财组合）" },
          { id: "ultra", name: "会员 Ultra", badge: "尊享", desc: "专属咨询与QMT自动交易（打板）：包含 Pro 版功能 + QMT自动交易（打板）+ 财富训练营（每月4次）" },
        ].map((c) => {
          const active = tier === c.id;
          return (
            <div key={c.id} style={{ padding: 14, borderRadius: 10, background: active ? "rgba(64,158,255,0.12)" : "var(--panel-2)", border: `1.5px solid ${active ? "#409eff" : "var(--border)"}` }}>
              <div className="row between mb6"><b style={{ fontSize: 15 }}>{c.name}</b><Badge tone={c.id === "ultra" ? "warn" : c.id === "pro" ? "up" : "info"}>{c.badge}</Badge></div>
              <div className="tiny muted mb12" style={{ minHeight: 40, lineHeight: 1.55 }}>{c.desc}</div>
              <button className={active ? "btn sm" : "btn ghost sm"} onClick={() => activate(c.id, c.name)}>{active ? "✓ 当前已开通" : "立即开通"}</button>
            </div>
          );
        })}
      </div>
      <table className="site-table">
        <thead><tr><th>权益项目</th><th className="c">免费版</th><th className="c">会员 Lite</th><th className="c">会员 Pro</th><th className="c">会员 Ultra</th></tr></thead>
        <tbody>
          {VIP_MATRIX.map((r) => (
            <tr key={r.feature}>
              <td><b>{r.feature}</b></td>
              <td className="c muted">{r.free}</td>
              <td className="c">{r.lite}</td>
              <td className="c up">{r.pro}</td>
              <td className="c up"><b>{r.ultra}</b></td>
            </tr>
          ))}
        </tbody>
      </table>
    </SiteCard>
  );
}
