import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type WatchRow } from "../api";
import { Badge, Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money } from "../lib/format";

const KIND_LABEL: Record<string, string> = {
  stock: "股票", etf: "ETF", lof: "LOF", index: "指数", fund_otc: "场外",
};

const BUCKETS = [
  { key: "", label: "未标", cls: "" },
  { key: "活钱", label: "活钱", cls: "live" },
  { key: "稳钱", label: "稳钱", cls: "steady" },
  { key: "长钱", label: "长钱", cls: "long" },
  { key: "进攻钱", label: "进攻钱", cls: "attack" },
];

function bucketClass(b?: string): string {
  return BUCKETS.find((x) => x.key === (b || ""))?.cls ?? "";
}

export function WatchlistView({
  onPick,
  onPickFund,
  onBacktest,
  notify,
}: {
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest?: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [rows, setRows] = useState<WatchRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [quoteErr, setQuoteErr] = useState<string | null>(null);
  const [quoteNote, setQuoteNote] = useState<string | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);

  // App 我的池能力：分组筛选 + 四笔钱筛选 + 搜索 + 右侧 Master-Detail 预览
  const [groupFilter, setGroupFilter] = useState<string>("全部");
  const [bucketFilter, setBucketFilter] = useState<string>("全部");
  const [query, setQuery] = useState("");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await api.watchlist();
      setRows(d.rows);
      setQuoteErr(d.quote_error);
      setQuoteNote(d.quote_note ?? null);
      setMissing(d.missing);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(() => void load(), 30_000);
    return () => clearInterval(t);
  }, [load]);

  const groups = useMemo(() => {
    const s = new Set<string>(["默认"]);
    for (const r of rows ?? []) s.add(r.group_name || "默认");
    return ["全部", ...Array.from(s)];
  }, [rows]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (rows ?? []).filter((r) => {
      if (groupFilter !== "全部" && (r.group_name || "默认") !== groupFilter) return false;
      if (bucketFilter !== "全部" && (r.bucket || "") !== bucketFilter) return false;
      if (q && !r.code.toLowerCase().includes(q) && !(r.name || "").toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [rows, groupFilter, bucketFilter, query]);

  const selected = useMemo(
    () => filtered.find((r) => r.key === selectedKey) ?? filtered[0] ?? null,
    [filtered, selectedKey]
  );

  const summary = useMemo(() => {
    const valid = filtered.filter((r) => r.change_pct !== null);
    const avgChg = valid.length
      ? valid.reduce((a, b) => a + (b.change_pct ?? 0), 0) / valid.length
      : null;
    const up = valid.filter((r) => (r.change_pct ?? 0) > 0).length;
    const down = valid.filter((r) => (r.change_pct ?? 0) < 0).length;
    return { total: filtered.length, avgChg, up, down };
  }, [filtered]);

  const add = async () => {
    const v = code.trim();
    if (!v) return;
    setBusy(true);
    try {
      const r = await api.watchAdd(v);
      notify(r.already ? `${v} 已在自选池` : `已加入 ${r.name ?? v}`, "ok");
      setCode("");
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    } finally {
      setBusy(false);
    }
  };

  const del = async (c: string) => {
    try {
      await api.watchDel(c);
      notify("已移出自选池", "ok");
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const updateMeta = async (key: string, patch: { group_name?: string; bucket?: string; note?: string }) => {
    try {
      await api.watchPatch(key, patch);
      notify("已更新标签", "ok");
      await load();
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const openDetail = (r: WatchRow) => {
    if (r.kind === "fund_otc" || r.kind === "etf" || r.kind === "lof") onPickFund(r.key);
    else onPick(r.key);
  };

  return (
    <div className="stack">
      <Panel
        title="我的池 · 自选盯盘（股票 + ETF/LOF + 场外基金同池）"
        extra={<span className="muted tiny">每 30 秒同源刷新 · 支持分组与四笔钱分类</span>}
      >
        <div className="row between gap8 mb8" style={{ flexWrap: "wrap" }}>
          <div className="add-row" style={{ flex: 1, minWidth: 280, marginBottom: 0 }}>
            <input
              value={code}
              placeholder="加入自选：600519 / 510300 / of000001"
              onChange={(e) => setCode(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void add(); }}
            />
            <button className="btn" onClick={add} disabled={busy}>
              {busy ? "加入中…" : "加入自选"}
            </button>
          </div>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="池内过滤（代码/名称）"
            style={{ width: 180, height: 32, padding: "0 10px", background: "var(--bg-2)", border: "1px solid var(--border-2)", borderRadius: 7, color: "var(--text)" }}
          />
          <button className="btn ghost sm" onClick={() => void load()}>刷新</button>
        </div>

        {/* 分组 & 四笔钱筛选条 */}
        <div className="row between gap8 mb8" style={{ flexWrap: "wrap" }}>
          <div className="pick-list">
            {groups.map((g) => (
              <button
                key={g}
                className={`pick-chip${groupFilter === g ? " on" : ""}`}
                onClick={() => setGroupFilter(g)}
              >
                {g}
              </button>
            ))}
          </div>
          <div className="pick-list">
            <span className="muted tiny" style={{ alignSelf: "center" }}>四笔钱：</span>
            {["全部", "活钱", "稳钱", "长钱", "进攻钱"].map((b) => (
              <button
                key={b}
                className={`pick-chip${bucketFilter === b ? " on" : ""}`}
                onClick={() => setBucketFilter(b)}
              >
                {b}
              </button>
            ))}
          </div>
        </div>

        {/* 分组汇总行（App 我的池核心能力） */}
        <div className="group-summary-bar mb8">
          <span>当前视图 <b className="num">{summary.total}</b> 只</span>
          <span>
            平均涨跌：
            {summary.avgChg !== null ? <Chg value={summary.avgChg} /> : <span className="muted">—</span>}
          </span>
          <span className="up num">涨 {summary.up}</span>
          <span className="down num">跌 {summary.down}</span>
        </div>

        {err ? <ErrorBox error={err} onRetry={load} /> : null}
        {quoteErr ? <div className="warn-bar mb8">行情获取失败（已保留池内列表）：{quoteErr}</div> : null}
        {quoteNote ? <div className="note-bar mb8">{quoteNote}</div> : null}
        {missing.length ? (
          <div className="warn-bar mb8">未取到报价：{missing.join("、")}</div>
        ) : null}

        {!rows ? (
          <Loading text="正在加载自选池…" />
        ) : !filtered.length ? (
          <Empty>当前分组/筛选下暂无标的。可在上方输入代码加入，或到扫描雷达中一键加自选。</Empty>
        ) : (
          <div className="master-detail">
            <div style={{ overflowX: "auto" }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>标的</th>
                    <th>类别</th>
                    <th>四笔钱</th>
                    <th className="num">现价/净值</th>
                    <th className="num">涨跌幅</th>
                    <th className="num">成交额</th>
                    <th className="num">换手</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((r) => {
                    const isSel = selected?.key === r.key;
                    return (
                      <tr
                        key={r.key}
                        className="clickable"
                        style={isSel ? { background: "#3f7dff16" } : undefined}
                        onClick={() => setSelectedKey(r.key)}
                        onDoubleClick={() => openDetail(r)}
                      >
                        <td>
                          <b>{r.name ?? r.code}</b>{" "}
                          <span className="muted tiny mono">{r.code}</span>
                        </td>
                        <td><Badge>{KIND_LABEL[r.kind] ?? r.kind}</Badge></td>
                        <td>
                          {r.bucket ? (
                            <span className={`bucket-tag ${bucketClass(r.bucket)}`}>{r.bucket}</span>
                          ) : <span className="muted tiny">—</span>}
                        </td>
                        <td className="num">
                          {fmt(r.price, r.kind === "stock" ? 2 : 4)}
                          <span className="muted tiny"> {r.price_label === "净值" ? "净" : ""}</span>
                        </td>
                        <td className="num"><Chg value={r.change_pct} /></td>
                        <td className="num muted">{money(r.amount)}</td>
                        <td className="num muted">{r.turnover != null ? `${r.turnover.toFixed(2)}%` : "—"}</td>
                        <td>
                          <button
                            className="linkbtn"
                            onClick={(e) => { e.stopPropagation(); openDetail(r); }}
                          >
                            详情
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* 桌面端 Master-Detail 右侧联动预览 */}
            {selected ? (
              <div style={{ background: "var(--panel-2)", border: "1px solid var(--border)", borderRadius: 10, padding: 12 }}>
                <div className="row between mb8">
                  <div>
                    <div style={{ fontSize: 15, fontWeight: 650 }}>{selected.name ?? selected.code}</div>
                    <div className="muted tiny mono">{selected.key} · {KIND_LABEL[selected.kind] ?? selected.kind}</div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div className="num" style={{ fontSize: 18, fontWeight: 650 }}>
                      {fmt(selected.price, selected.kind === "stock" ? 2 : 4)}
                    </div>
                    <div className="num"><Chg value={selected.change_pct} /></div>
                  </div>
                </div>

                <div className="mini-grid mb8" style={{ gridTemplateColumns: "1fr 1fr" }}>
                  <Stat label="成交额" value={money(selected.amount)} />
                  <Stat label="量比 / 换手" value={`${fmt(selected.volume_ratio, 2)} / ${selected.turnover != null ? `${selected.turnover.toFixed(1)}%` : "—"}`} />
                  <Stat label="市盈率 PE" value={fmt(selected.pe, 1)} />
                  <Stat label="主力净流入" value={selected.main_inflow != null ? money(selected.main_inflow) : "—"}
                    tone={(selected.main_inflow ?? 0) >= 0 ? "up" : "down"} />
                </div>

                <div className="mb8">
                  <div className="tiny muted mb8">四笔钱属性（点击切换）</div>
                  <div className="pick-list">
                    {BUCKETS.map((b) => (
                      <button
                        key={b.key || "none"}
                        className={`pick-chip${(selected.bucket || "") === b.key ? " on" : ""}`}
                        onClick={() => void updateMeta(selected.key, { bucket: b.key })}
                      >
                        {b.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="mb8">
                  <div className="tiny muted mb8">所属分组</div>
                  <div className="pick-list">
                    {["默认", "核心宽基", "行业进攻", "红利防守", "海外QDII"].map((g) => (
                      <button
                        key={g}
                        className={`pick-chip${(selected.group_name || "默认") === g ? " on" : ""}`}
                        onClick={() => void updateMeta(selected.key, { group_name: g })}
                      >
                        {g}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="row gap8 mt12" style={{ flexWrap: "wrap" }}>
                  <button className="btn sm" onClick={() => openDetail(selected)}>
                    打开完整详情页
                  </button>
                  {onBacktest && selected.kind !== "fund_otc" ? (
                    <button className="btn ghost sm" onClick={() => onBacktest(selected.code)}>
                      一键策略回测
                    </button>
                  ) : null}
                  <button
                    className="btn ghost sm"
                    style={{ marginLeft: "auto", color: "var(--up)" }}
                    onClick={() => void del(selected.key)}
                  >
                    移出自选
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </Panel>
    </div>
  );
}
