import { useCallback, useEffect, useState } from "react";
import {
  api,
  type PremiumFundRow,
  type V300ChainCategory,
  type V300MacroCard,
  type V300NewsItem,
  type V300Tool,
} from "../api";
import { ContextMenu, type ContextMenuState } from "../components/ContextMenu";
import { SubTabBar, type TabDef } from "../components/SubTabBar";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel } from "../components/ui";
import { fmt, money } from "../lib/format";

export type Value300TabId =
  | "toolbox"
  | "industry_breadth"
  | "lof_arb"
  | "cb_radar"
  | "macro"
  | "chains"
  | "news"
  | "vip";

const V300_TABS: TabDef[] = [
  { id: "toolbox", label: "数据(13工具箱)", hint: "13 个投研工具箱全景入口" },
  { id: "industry_breadth", label: "行业宽度", hint: "全市场行业涨跌家数比与强弱矩阵" },
  { id: "lof_arb", label: "LOF溢价套利", hint: "场内 LOF/QDII 实时折溢价套利雷达" },
  { id: "cb_radar", label: "可转债", hint: "可转债实时行情与成交额排行" },
  { id: "macro", label: "宏观(8类)", hint: "CPI/PPI/PMI/M1M2/GDP/利率/汇率/商品" },
  { id: "chains", label: "产业链(5类)", hint: "5 大核心产业链上中下游龙头与ETF" },
  { id: "news", label: "资讯·财经早餐", hint: "7×24 财经快讯与每日早盘摘要" },
  { id: "vip", label: "会员中心", hint: "本地专业版权益与数据源备灾状态" },
];

export function Value300Hub({
  activeTab,
  onSelectTab,
  onNavigate,
  onPick,
  onPickFund,
  onBacktest,
  notify,
}: {
  activeTab: Value300TabId;
  onSelectTab: (tab: Value300TabId) => void;
  onNavigate: (domain: string, subTab?: string) => void;
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [tools, setTools] = useState<V300Tool[] | null>(null);
  const [breadth, setBreadth] = useState<{ source: string; note: string; rows: Record<string, unknown>[] } | null>(null);
  const [lofs, setLofs] = useState<{ source: string; note: string; rows: PremiumFundRow[] } | null>(null);
  const [cbs, setCbs] = useState<{ rows: { code: string; name: string; price: number | null; change_pct: number | null; amount: number | null }[]; note?: string; error?: string } | null>(null);
  const [macro, setMacro] = useState<{ as_of: string; cards: V300MacroCard[] } | null>(null);
  const [chains, setChains] = useState<{ categories: V300ChainCategory[]; note: string } | null>(null);
  const [news, setNews] = useState<{ source: string; breakfast: V300NewsItem[]; items: V300NewsItem[] } | null>(null);
  const [vip, setVip] = useState<boolean>(() => window.localStorage.getItem("insight.vip.pro") === "1");
  const [menu, setMenu] = useState<ContextMenuState | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const loadTab = useCallback(async (tab: Value300TabId) => {
    setErr(null);
    try {
      if (tab === "toolbox" && !tools) setTools((await api.v300Toolbox()).tools);
      if (tab === "industry_breadth" && !breadth) setBreadth(await api.v300IndustryBreadth());
      if (tab === "lof_arb" && !lofs) setLofs(await api.v300LofArbitrage(50));
      if (tab === "cb_radar" && !cbs) setCbs(await api.v300ConvertibleBonds(50));
      if (tab === "macro" && !macro) setMacro(await api.v300Macro());
      if (tab === "chains" && !chains) setChains(await api.v300Chains());
      if (tab === "news" && !news) setNews(await api.v300News(30));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, [tools, breadth, lofs, cbs, macro, chains, news]);

  useEffect(() => { void loadTab(activeTab); }, [activeTab, loadTab]);

  const addWatch = async (key: string, name: string) => {
    try {
      const r = await api.watchAdd(key);
      notify(r.already ? `${name} 已在自选池` : `已将 ${name} 加入自选池`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const openTool = (target: string) => {
    if (target.includes(":")) {
      const [dom, sub] = target.split(":");
      onNavigate(dom, sub);
    } else {
      onSelectTab(target as Value300TabId);
    }
  };

  return (
    <div>
      <SubTabBar
        tabs={V300_TABS}
        activeId={activeTab}
        onSelect={(id) => onSelectTab(id as Value300TabId)}
        storageKey="insight.tabOrder.v300.v1"
        rightSlot={
          <Badge tone={vip ? "warn" : ""}>{vip ? "PRO 专业版" : "免费版"}</Badge>
        }
      />

      {err ? <ErrorBox error={err} onRetry={() => void loadTab(activeTab)} /> : null}

      {activeTab === "toolbox" ? (
        <Panel title="数据中心 · 13 个投研工具箱" extra={<span className="muted tiny">多源备灾 · 点击直达对应分析模块</span>}>
          {!tools ? <Loading text="加载工具箱…" /> : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 10 }}>
              {tools.map((t) => (
                <div
                  key={t.id}
                  className="clickable"
                  onClick={() => openTool(t.target)}
                  style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 9, padding: 12 }}
                >
                  <div className="row between mb8">
                    <b>{t.name}</b>
                    <Badge>{t.cat}</Badge>
                  </div>
                  <div className="tiny muted">{t.desc}</div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      ) : null}

      {activeTab === "industry_breadth" ? (
        <Panel title="行业宽度矩阵" extra={breadth ? <span className="tiny muted">源：{breadth.source}</span> : null}>
          {!breadth ? <Loading text="正在加载行业宽度…" /> : (
            <>
              <div className="note-bar mb8">{breadth.note}</div>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>行业板块</th>
                    <th className="num">涨跌幅</th>
                    <th className="num">上涨家数</th>
                    <th className="num">下跌家数</th>
                    <th className="num">上涨宽度</th>
                    <th>领涨股</th>
                  </tr>
                </thead>
                <tbody>
                  {breadth.rows.map((r, i) => (
                    <tr key={String(r.code ?? i)}>
                      <td><b>{String(r.name ?? "—")}</b></td>
                      <td className="num"><Chg value={r.change_pct as number | null} /></td>
                      <td className="num up">{r.up_count != null ? String(r.up_count) : "—"}</td>
                      <td className="num down">{r.down_count != null ? String(r.down_count) : "—"}</td>
                      <td className="num">{r.breadth_pct != null ? `${r.breadth_pct}%` : "—"}</td>
                      <td>{String(r.leader ?? "—")} <Chg value={r.leader_pct as number | null} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Panel>
      ) : null}

      {activeTab === "lof_arb" ? (
        <Panel title="LOF 溢价套利雷达（支持右键加自选）" extra={lofs ? <span className="tiny muted">源：{lofs.source}</span> : null}>
          {!lofs ? <Loading text="正在计算 LOF 折溢价…" /> : (
            <>
              <div className="note-bar mb8">{lofs.note}</div>
              {lofs.rows.length ? (
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>基金</th>
                      <th className="num">现价</th>
                      <th className="num">参考净值</th>
                      <th className="num">溢价率</th>
                      <th className="num">涨跌幅</th>
                      <th className="num">成交额</th>
                      <th>口径</th>
                    </tr>
                  </thead>
                  <tbody>
                    {lofs.rows.map((r) => (
                      <tr
                        key={r.key}
                        className="clickable"
                        onClick={() => onPickFund(r.key)}
                        onContextMenu={(e) => {
                          e.preventDefault();
                          setMenu({ x: e.clientX, y: e.clientY, key: r.key, code: r.code, name: r.name, kind: "fund" });
                        }}
                      >
                        <td><b>{r.name}</b> <span className="muted tiny mono">{r.code}</span></td>
                        <td className="num">{fmt(r.price, 4)}</td>
                        <td className="num muted">{fmt(r.iopv, 4)}</td>
                        <td className={`num ${(r.premium_pct ?? 0) >= 1 ? "warn" : (r.premium_pct ?? 0) >= 0 ? "up" : "down"}`}>
                          {r.premium_pct != null ? `${r.premium_pct >= 0 ? "+" : ""}${r.premium_pct.toFixed(2)}%` : "—"}
                        </td>
                        <td className="num"><Chg value={r.change_pct} /></td>
                        <td className="num muted">{money(r.amount)}</td>
                        <td className="tiny muted">{r.basis}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <Empty>暂无 LOF 折溢价数据</Empty>}
            </>
          )}
        </Panel>
      ) : null}

      {activeTab === "cb_radar" ? (
        <Panel title="可转债实时雷达">
          {!cbs ? <Loading text="正在加载可转债行情…" /> : (
            <>
              {cbs.note ? <div className="note-bar mb8">{cbs.note}</div> : null}
              {cbs.error ? <div className="warn-bar mb8">{cbs.error}</div> : null}
              <table className="tbl">
                <thead>
                  <tr><th>转债名称</th><th className="num">现价</th><th className="num">涨跌幅</th><th className="num">成交额</th></tr>
                </thead>
                <tbody>
                  {cbs.rows.map((r) => (
                    <tr key={r.code}>
                      <td><b>{r.name}</b> <span className="muted tiny mono">{r.code}</span></td>
                      <td className="num">{fmt(r.price, 3)}</td>
                      <td className="num"><Chg value={r.change_pct} /></td>
                      <td className="num muted">{money(r.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Panel>
      ) : null}

      {activeTab === "macro" ? (
        <Panel title="宏观数据中心（8 大核心维度）" extra={macro ? <span className="tiny muted">截至 {macro.as_of.slice(0, 16)}</span> : null}>
          {!macro ? <Loading text="正在聚合 8 类宏观数据…" /> : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 10 }}>
              {macro.cards.map((c) => (
                <div
                  key={c.id}
                  className={c.id === "macro_timing" ? "clickable" : undefined}
                  onClick={() => { if (c.id === "macro_timing") onNavigate("market", "macro"); }}
                  style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 9, padding: 12 }}
                >
                  <div className="tiny muted mb8">{c.name}</div>
                  <div className="num" style={{ fontSize: 17, fontWeight: 650, marginBottom: 6 }}>{c.value}</div>
                  <div className="row between tiny muted">
                    <span>{c.date || "—"}</span>
                    <span>{c.source}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>
      ) : null}

      {activeTab === "chains" ? (
        <Panel title="产业链图谱（5 大核心赛道 · 支持右键加自选）">
          {!chains ? <Loading text="正在加载产业链…" /> : (
            <div className="stack" style={{ gap: 12 }}>
              <div className="note-bar">{chains.note}</div>
              {chains.categories.map((cat) => (
                <Panel
                  key={cat.id}
                  title={cat.name}
                  extra={
                    <span className="row gap8">
                      {cat.etfs.map((e) => (
                        <button
                          key={e.code}
                          className="pick-chip"
                          onClick={() => onPickFund(`${e.code.startsWith("5") ? "sh" : "sz"}${e.code}`)}
                          onContextMenu={(ev) => {
                            ev.preventDefault();
                            setMenu({
                              x: ev.clientX, y: ev.clientY,
                              key: `${e.code.startsWith("5") ? "sh" : "sz"}${e.code}`,
                              code: e.code, name: e.name, kind: "fund",
                            });
                          }}
                        >
                          {e.name} ({e.code})
                        </button>
                      ))}
                    </span>
                  }
                >
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10 }}>
                    {cat.stages.map((st) => (
                      <div key={st.stage} style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 8, padding: 10 }}>
                        <div className="tiny muted mb8"><b>{st.stage}</b></div>
                        <div className="pick-list">
                          {st.stocks.map((s) => (
                            <button
                              key={s.code}
                              className="pick-chip"
                              onClick={() => onPick(s.code)}
                              onContextMenu={(ev) => {
                                ev.preventDefault();
                                setMenu({
                                  x: ev.clientX, y: ev.clientY,
                                  key: `${s.code.startsWith("6") ? "sh" : "sz"}${s.code}`,
                                  code: s.code, name: s.name, kind: "stock",
                                });
                              }}
                            >
                              {s.name} ({s.code})
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </Panel>
              ))}
            </div>
          )}
        </Panel>
      ) : null}

      {activeTab === "news" ? (
        <Panel title="财经早餐 & 7×24 投资资讯" extra={news ? <span className="tiny muted">源：{news.source}</span> : null}>
          {!news ? <Loading text="正在拉取财经快讯…" /> : (
            <div className="stack">
              {news.breakfast.length ? (
                <Panel title="今日财经早餐摘要">
                  <div className="stack" style={{ gap: 8 }}>
                    {news.breakfast.map((b) => (
                      <div key={b.id} style={{ padding: "6px 10px", background: "var(--panel-2)", borderRadius: 8 }}>
                        <div className="row between mb8">
                          <b>{b.title}</b>
                          <span className="tiny muted">{b.time}</span>
                        </div>
                        {b.summary ? <div className="tiny muted">{b.summary}</div> : null}
                      </div>
                    ))}
                  </div>
                </Panel>
              ) : null}
              <Panel title="7×24 实时快讯">
                <table className="tbl">
                  <thead><tr><th style={{ width: 130 }}>时间</th><th>快讯内容</th></tr></thead>
                  <tbody>
                    {news.items.map((it) => (
                      <tr key={it.id}>
                        <td className="tiny muted mono">{it.time}</td>
                        <td>
                          <div><b>{it.title}</b></div>
                          {it.summary ? <div className="tiny muted">{it.summary}</div> : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Panel>
            </div>
          )}
        </Panel>
      ) : null}

      {activeTab === "vip" ? (
        <Panel title="会员中心与专业权益">
          <div className="group-summary-bar mb8">
            <span>当前状态：</span>
            <Badge tone={vip ? "warn" : ""}>{vip ? "洞见终端 PRO 专业版（全量解锁）" : "基础免费版"}</Badge>
            <button
              className="btn sm"
              style={{ marginLeft: "auto" }}
              onClick={() => {
                const next = !vip;
                setVip(next);
                window.localStorage.setItem("insight.vip.pro", next ? "1" : "0");
                notify(next ? "已激活本地 PRO 专业版" : "已切换回免费版", "ok");
              }}
            >
              {vip ? "切换为免费版" : "一键体验 PRO 专业版"}
            </button>
          </div>
          <div className="tiny muted">
            桌面端所有本地计算引擎（8 盏黄金坑、四大基金并发扫描、A 股约束回测、交易账本、多源备灾）均在本地运行，不依赖云端鉴权。
          </div>
        </Panel>
      ) : null}

      <ContextMenu
        menu={menu}
        onClose={() => setMenu(null)}
        onAddWatch={addWatch}
        onOpenDetail={(m) => { if (m.kind === "fund") onPickFund(m.key); else onPick(m.key); }}
        onBacktest={onBacktest}
        onCopy={(c) => { void navigator.clipboard?.writeText(c); notify(`已复制代码 ${c}`, "ok"); }}
      />
    </div>
  );
}
