import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { RadioBtns, SiteCard, Toolbar } from "../components/SiteUI";
import { Badge, Loading } from "../components/ui";
import { unwrap, v300Get } from "../lib/v300";
import { ArticleReaderModal, ArticlesPanel, BreakfastPanel, ChainsPanel, VipCenterPanel } from "./v300/ChainsNews";

export { ChainsPanel as Chains5Panel };

/** 资讯主视图：财经早餐 │ 7×24快讯 │ 投研文章与专栏博客 */
export function NewsView() {
  const [sub, setSub] = useState<"breakfast" | "flash" | "blogs">("breakfast");
  const [flash, setFlash] = useState<{ source: string; items: { id: string; time: string; title: string; summary: string }[] } | null>(null);
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [reader, setReader] = useState<{ title: string; time?: string; tag?: string; content?: string } | null>(null);

  const loadFlash = useCallback(async () => {
    setLoading(true);
    try {
      setFlash(await api.v300News(50));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (sub === "flash" && !flash) void loadFlash();
  }, [sub, flash, loadFlash]);

  return (
    <div className="stack">
      <Toolbar
        left={
          <RadioBtns
            value={sub}
            options={[
              { value: "breakfast", label: "☀️ 财经早餐" },
              { value: "flash", label: "⚡ 7×24 实时快讯" },
              { value: "blogs", label: "📚 投研文章与专栏" },
            ]}
            onChange={(v) => setSub(v as any)}
          />
        }
        right={
          sub === "flash" ? (
            <div className="row gap8">
              <input className="input" style={{ width: 170 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="关键词过滤快讯" />
              <button className="btn ghost sm" onClick={loadFlash}>刷新</button>
            </div>
          ) : null
        }
      />
      {sub === "breakfast" ? <BreakfastPanel /> : null}
      {sub === "blogs" ? <ArticlesPanel /> : null}
      {sub === "flash" ? (
        loading && !flash ? <Loading text="正在加载 7×24 实时快讯…" /> : flash ? (
          <SiteCard title={`7×24 实时快讯（数据源：${flash.source} · 点击看全文）`}>
            <div className="stack" style={{ gap: 8, maxHeight: 620, overflow: "auto" }}>
              {flash.items
                .filter((it) => !q.trim() || `${it.title} ${it.summary}`.toLowerCase().includes(q.trim().toLowerCase()))
                .map((it) => (
                  <div
                    key={it.id}
                    className="clickable"
                    onClick={() => setReader({ title: it.title || "实时快讯", time: it.time, tag: "7×24 快讯", content: it.summary })}
                    style={{ padding: "10px 12px", borderRadius: 8, background: "var(--panel-2)", border: "1px solid var(--border)" }}
                  >
                    <div className="row between mb4"><b>{it.title || "实时快讯"}</b><span className="tiny muted mono">{it.time}</span></div>
                    <div className="tiny muted" style={{ lineHeight: 1.6 }}>{it.summary}</div>
                  </div>
                ))}
            </div>
          </SiteCard>
        ) : null
      ) : null}
      <ArticleReaderModal item={reader} onClose={() => setReader(null)} />
    </div>
  );
}

/** 会员中心 + 全平台多活数据源备灾监控 */
export function VipAndResiliencePanel({ notify }: { notify: (m: string, t?: "ok" | "warn") => void }) {
  const [health, setHealth] = useState<{
    providers: Record<string, { label?: string; healthy: boolean; cooldown_remaining_s: number; avg_ms: number | null; ok_count: number; fails: number; last_ok_at?: string; last_error?: string }>;
    cache?: { cached_entries: number; latest_updated_at: string | null };
  } | null>(null);

  const loadHealth = useCallback(async () => {
    try { setHealth(await api.resilienceHealth()); } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    void loadHealth();
    // 顺带触发一次 raw 探针
    v300Get("/api/macro/three-engines/data").then((r) => unwrap(r)).catch(() => {});
  }, [loadHealth]);

  const clearCache = async () => {
    try {
      const r = await api.resilienceClearCache();
      notify(`已清理 ${r.removed} 条本地备灾缓存`);
      void loadHealth();
    } catch (e) {
      notify(`清理失败：${String(e)}`, "warn");
    }
  };

  return (
    <div className="stack">
      <VipCenterPanel notify={notify} />
      <SiteCard
        title="全平台数据源多活备灾监控（自动择优 + 180s 短熔断 + DuckDB 持久化快照）"
        extra={
          <div className="row gap8">
            <span className="tiny muted">已缓存快照：{health?.cache?.cached_entries ?? 0} 条</span>
            <button className="btn ghost sm" onClick={clearCache}>清空缓存</button>
            <button className="btn ghost sm" onClick={loadHealth}>刷新状态</button>
          </div>
        }
      >
        <table className="site-table">
          <thead>
            <tr>
              <th>数据源通道</th><th className="c">健康状态</th><th>平均延迟</th>
              <th>成功次数</th><th>连续失败</th><th>最近成功</th><th style={{ textAlign: "left" }}>最近异常</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(health?.providers ?? {}).map(([k, v]) => (
              <tr key={k}>
                <td><b>{v.label || k}</b> <span className="tiny muted mono">({k})</span></td>
                <td className="c"><Badge tone={v.healthy ? "down" : "warn"}>{v.healthy ? "健康在线" : `熔断(${v.cooldown_remaining_s}s)`}</Badge></td>
                <td>{v.avg_ms != null && v.ok_count > 0 ? `${v.avg_ms} ms` : "待采样"}</td>
                <td>{v.ok_count}</td>
                <td>{v.fails}</td>
                <td className="tiny muted">{v.last_ok_at ?? "—"}</td>
                <td style={{ textAlign: "left" }} className="tiny muted">{v.last_error ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </SiteCard>
    </div>
  );
}
