import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api, type FundDetail, type RankRow,
} from "../api";
import { LineChart } from "../components/Charts";
import {
  AddPosition, Badge, Chg, Empty, ErrorBox, Loading, Panel, Segmented, Stat,
} from "../components/ui";
import { fmt, money, pct, pctPlain } from "../lib/format";

/** 基金类型筛选。取值必须与后端 `fund_type` 的 pattern 一致，否则 422。 */
const TYPES = [
  { value: "all", label: "全部" },
  { value: "gp", label: "股票型" },
  { value: "hh", label: "混合型" },
  { value: "zq", label: "债券型" },
  { value: "zs", label: "指数型" },
  { value: "qdii", label: "QDII" },
  { value: "etf", label: "ETF" },
  { value: "lof", label: "LOF" },
];

const SORTS = [
  { value: "1nzf", label: "近1年" },
  { value: "3yzf", label: "近3月" },
  { value: "6yzf", label: "近6月" },
  { value: "jnzf", label: "今年以来" },
  { value: "zzf", label: "成立以来" },
];

const KIND_LABEL: Record<string, string> = {
  fund_otc: "场外基金",
  etf: "场内 ETF",
  lof: "场内 LOF",
};

/** 分位条：0~100% 的绝对刻度 + 指针。 */
function PercentileBar({ v }: { v: number | null }) {
  if (v === null) return <div className="muted tiny">分位数据不足</div>;
  return (
    <>
      <div className="pct-track">
        <div className="pct-pin" style={{ left: `${Math.max(0, Math.min(100, v * 100))}%` }} />
      </div>
      <div className="pct-scale"><span>低估</span><span>中性</span><span>高估</span></div>
    </>
  );
}

function PeriodGrid({ period }: { period?: Record<string, number | null> }) {
  const keys: { k: string; label: string }[] = [
    { k: "1w", label: "近1周" }, { k: "1m", label: "近1月" },
    { k: "3m", label: "近3月" }, { k: "6m", label: "近6月" },
    { k: "1y", label: "近1年" }, { k: "3y", label: "近3年" },
    { k: "since", label: "成立以来" },
  ];
  return (
    <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
      {keys.map(({ k, label }) => {
        const v = period?.[k] ?? null;
        return (
          <div className="mini" key={k}>
            <div className="mini-label">{label}</div>
            <div className={`mini-value num ${v === null ? "null" : v > 0 ? "up" : v < 0 ? "down" : "flat"}`}>
              {v === null ? "—" : pct(v * 100, 2)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function FundView({
  fundKey, onPickFund, onPick, notify,
}: {
  fundKey: string | null;
  onPickFund: (key: string) => void;
  onPick: (symbol: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [type, setType] = useState("all");
  const [sort, setSort] = useState("1nzf");
  const [rank, setRank] = useState<RankRow[] | null>(null);
  const [rankErr, setRankErr] = useState<string | null>(null);
  const [detail, setDetail] = useState<FundDetail | null>(null);
  const [detErr, setDetErr] = useState<string | null>(null);
  const [loadingDet, setLoadingDet] = useState(false);

  const loadRank = useCallback(async () => {
    setRankErr(null);
    try {
      const d = await api.fundRank(type, sort, "desc", 1, 40);
      setRank(d.rows);
    } catch (e) {
      setRankErr(e instanceof Error ? e.message : String(e));
      setRank([]);
    }
  }, [type, sort]);

  useEffect(() => { void loadRank(); }, [loadRank]);

  const loadDetail = useCallback(async () => {
    if (!fundKey) { setDetail(null); return; }
    setLoadingDet(true);
    try {
      setDetail(await api.fund(fundKey));
      setDetErr(null);
    } catch (e) {
      setDetErr(e instanceof Error ? e.message : String(e));
      setDetail(null);
    } finally {
      setLoadingDet(false);
    }
  }, [fundKey]);

  useEffect(() => { void loadDetail(); }, [loadDetail]);

  const points = useMemo(() => {
    const pts = detail?.nav.points ?? [];
    // 复权净值优先：单位净值会把分红扣掉，长期收益会被严重低估（血证见后端口径注释）
    return pts
      .filter((p) => (p.adj ?? p.nav) !== null)
      .map((p) => ({ date: p.date, value: (p.adj ?? p.nav) as number }));
  }, [detail]);

  const addWatch = async () => {
    if (!fundKey) return;
    try {
      const r = await api.watchAdd(fundKey);
      notify(r.already ? "已在自选池中" : `已加入自选：${r.name ?? fundKey}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const addPortfolio = async (shares: number, cost: number) => {
    if (!fundKey) return;
    try {
      await api.portfolioUpsert({ code: fundKey, shares, cost });
      notify(`已加入组合：${detail?.name ?? fundKey}`, "ok");
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), "warn");
    }
  };

  const m = detail?.metrics;

  return (
    <div className="stack">
      {/* ---------------- 详情 ---------------- */}
      {fundKey ? (
        loadingDet && !detail ? <Loading text={`正在取 ${fundKey} 的净值与持仓…`} /> :
        detErr ? <ErrorBox error={detErr} onRetry={() => void loadDetail()} /> :
        detail ? (
          <>
            <div className="fund-head">
              <div>
                <div className="fund-id row gap8">
                  <h1>{detail.name ?? detail.key}</h1>
                  <Badge tone="info">{KIND_LABEL[detail.kind] ?? detail.kind}</Badge>
                  <span className="stock-code">{detail.key}</span>
                </div>
                <div className="row gap8 mt8">
                  <button className="btn ghost sm" onClick={addWatch}>加入自选</button>
                  <AddPosition onAdd={addPortfolio} />
                  <button className="btn ghost sm" onClick={() => void loadDetail()}>刷新</button>
                </div>
              </div>
              <div className="fund-nav">
                <div>
                  <div className="mini-label">{detail.market === "of" ? "单位净值" : "最新价"}</div>
                  <div className="v num">{fmt(detail.nav.latest, detail.market === "of" ? 4 : 3)}</div>
                </div>
                <div className="tiny muted">
                  {detail.nav.latest_date ?? "—"} · 共 {detail.nav.total} 条净值
                </div>
              </div>
            </div>

            <Panel
              title="风险收益（口径：复权净值 · 分红再投）"
              extra={<span className="muted tiny">
                {m?.basis === "adj" ? "复权" : "单位净值"} · 样本 {m?.samples ?? 0} 个交易日
              </span>}
            >
              <div className="mini-grid">
                <Stat label="年化收益" value={m?.annual_return === null ? "—" : pct((m?.annual_return ?? 0) * 100)}
                  tone={(m?.annual_return ?? 0) >= 0 ? "up" : "down"}
                  hint="几何年化，非日均×252" />
                <Stat label="最大回撤" value={m?.max_drawdown === null ? "—" : pct((m?.max_drawdown ?? 0) * 100)}
                  tone="down" hint="历史峰值到谷底" />
                <Stat label="年化波动" value={m?.volatility === null ? "—" : pct((m?.volatility ?? 0) * 100)} />
                <Stat label="夏普" value={fmt(m?.sharpe)} hint="rf=2%" />
                <Stat label="索提诺" value={fmt(m?.sortino)} hint="只惩罚下行波动" />
                <Stat label="卡玛" value={fmt(m?.calmar)} hint="年化 / 最大回撤" />
                <Stat label="日胜率" value={m?.win_rate === null ? "—" : pctPlain((m?.win_rate ?? 0) * 100, 1)} />
                <Stat label="近1年" value={m?.period?.["1y"] === null ? "—" : pct((m?.period?.["1y"] ?? 0) * 100)}
                  tone={(m?.period?.["1y"] ?? 0) >= 0 ? "up" : "down"} />
              </div>
              {m?.basis === "adj" ? (
                <div className="honest mt12">
                  基金长期业绩必须用<b>复权净值</b>（分红再投）。用单位净值会把分红扣掉 ——
                  华夏成长 25 年单位净值只从 1.0 到 1.03（+3%），复权净值是 6.71（+571%）。
                  用错口径会把好基金显示成垃圾，直接误导卖出。
                </div>
              ) : null}
            </Panel>

            <Panel title="净值走势" extra={
              <span className="muted tiny">
                源 {detail.source} · {points.length} 个点
                {detail.source_period ? " · 阶段收益源方口径见下" : ""}
              </span>
            }>
              <LineChart points={points} height={230} fmtY={(v) => v.toFixed(3)} />
            </Panel>

            <Panel title="阶段收益（本地口径：日历区间）" className="span-6">
              <PeriodGrid period={(m?.period ?? undefined) as Record<string, number | null>} />
              <div className="muted tiny mt8">
                按自然日历回溯（近1月 = 今天往前推一月），不用"最后 N 根"——
                基金与股票交易日不同，按根数对齐会让两个标的的"近一月"覆盖不同区间。
              </div>
            </Panel>

            <Panel title="源方阶段收益（仅对照，不与本地混算）" className="span-6">
              {detail.source_period ? (
                <div className="kv-grid">
                  {(["1m", "3m", "6m", "1y"] as const).map((k) => (
                    <div key={k}>
                      <span className="muted tiny">{k === "1m" ? "近1月" : k === "3m" ? "近3月" : k === "6m" ? "近6月" : "近1年"}</span>
                      <b className={`num ${(detail.source_period?.[k] ?? 0) >= 0 ? "up" : "down"}`}>
                        {detail.source_period?.[k] === null || detail.source_period?.[k] === undefined
                          ? "—" : pct((detail.source_period?.[k] as number) * 100)}
                      </b>
                    </div>
                  ))}
                </div>
              ) : <Empty>该源未提供阶段收益</Empty>}
              <div className="muted tiny mt8">
                源方用"近 N 月自然日整除"，本地用"日历回溯"，边界可能差 1~3 天。
                同屏并列的两个数字若不同，以本地口径做横向比较。
              </div>
            </Panel>

            {detail.evaluation?.items?.length ? (
              <Panel title="能力评分（源方五维）" className="span-6"
                extra={<Badge tone="info">综合 {fmt(detail.evaluation.avg, 1)}</Badge>}>
                {detail.evaluation.items.map((it) => (
                  <div className="score-row" key={it.name}>
                    <div className="score-top">
                      <span>{it.name}</span>
                      <span className="num muted">{fmt(it.score, 1)}</span>
                    </div>
                    <div className="score-bar">
                      <div className="score-fill" style={{ width: `${Math.max(0, Math.min(100, it.score))}%` }} />
                    </div>
                    {it.desc ? <div className="muted tiny">{it.desc}</div> : null}
                  </div>
                ))}
              </Panel>
            ) : null}

            {detail.managers?.length ? (
              <Panel title="基金经理" className="span-6">
                {detail.managers.map((mg) => (
                  <div key={mg.name} className="signal-item" style={{ marginBottom: 8 }}>
                    <div className="signal-top">
                      <span className="signal-name">{mg.name}</span>
                      <span className="row gap8">
                        <Badge tone="warn">{mg.star ?? "—"} 星</Badge>
                        <span className="muted tiny">从业 {mg.work_time ?? "—"}</span>
                      </span>
                    </div>
                    <div className="tiny muted mt8">
                      在管规模 {mg.fund_size === null ? "—" : `${fmt(mg.fund_size)} 亿`}
                      {mg.score !== null ? ` · 评分 ${fmt(mg.score, 1)}` : ""}
                    </div>
                    {mg.tenure_vs?.length ? (
                      <table className="tbl metric-tbl" style={{ marginTop: 6 }}>
                        <tbody>
                          <tr>
                            {mg.tenure_vs.map((t) => (
                              <td key={t.name} style={{ textAlign: "left" }}>
                                <div className="muted tiny">{t.name}</div>
                                <Chg value={t.ret === null ? null : t.ret * 100} />
                              </td>
                            ))}
                          </tr>
                        </tbody>
                      </table>
                    ) : null}
                  </div>
                ))}
              </Panel>
            ) : null}

            {detail.asset_allocation?.categories?.length ? (
              <Panel title="资产配置与规模" className="span-6">
                <table className="tbl metric-tbl">
                  <thead>
                    <tr><th>报告期</th><th>股票</th><th>债券</th><th>现金</th><th>净资产(亿)</th></tr>
                  </thead>
                  <tbody>
                    {detail.asset_allocation.categories.slice(-6).reverse().map((c, i, arr) => {
                      const idx = detail.asset_allocation!.categories.length - 1 - i;
                      return (
                        <tr key={c}>
                          <td>{c}</td>
                          <td><Chg value={detail.asset_allocation!.stock[idx]} /></td>
                          <td><Chg value={detail.asset_allocation!.bond[idx]} /></td>
                          <td><Chg value={detail.asset_allocation!.cash[idx]} /></td>
                          <td className="num muted">{fmt(detail.asset_allocation!.net_assets[idx])}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {detail.holder?.categories?.length ? (
                  <div className="muted tiny mt8">
                    持有人结构（{detail.holder.categories.slice(-1)[0]}）：
                    机构 {fmt(detail.holder.institution.slice(-1)[0])}% ·
                    个人 {fmt(detail.holder.individual.slice(-1)[0])}%
                    {detail.holder.internal?.slice(-1)[0] ? ` · 内部 ${fmt(detail.holder.internal.slice(-1)[0])}%` : ""}
                  </div>
                ) : null}
              </Panel>
            ) : null}

            {detail.holdings?.length ? (
              <Panel title="前十大持仓（点击进入个股）" className="span-6"
                extra={<span className="muted tiny">按报告期披露，滞后于行情</span>}>
                <div className="chips" style={{ justifyContent: "flex-start", gap: 6 }}>
                  {detail.holdings.map((h) => (
                    <button key={h.key} className="badge info" style={{ cursor: "pointer", border: 0 }}
                      onClick={() => onPick(h.key)}>
                      {h.name ?? h.code}
                    </button>
                  ))}
                </div>
                <div className="muted tiny mt8">
                  基金持仓是季度披露的，只能看"上一季在买什么"，不能当实时仓位。
                </div>
              </Panel>
            ) : null}

            <Panel title="费率与交易" className="span-6">
              <div className="mini-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
                <Stat label="原申购费" value={detail.fees?.source_rate === null || detail.fees?.source_rate === undefined
                  ? "—" : pctPlain(detail.fees.source_rate)} />
                <Stat label="当前申购费" value={detail.fees?.current_rate === null || detail.fees?.current_rate === undefined
                  ? "—" : pctPlain(detail.fees.current_rate)} />
                <Stat label="起购金额" value={detail.fees?.min_purchase === null || detail.fees?.min_purchase === undefined
                  ? "—" : `¥${fmt(detail.fees.min_purchase, 0)}`} />
              </div>
              {detail.quote ? (
                <div className="muted tiny mt8">
                  场内行情：{fmt(detail.quote.price, 3)}（{pct(detail.quote.change_pct)}）·
                  成交额 {money(detail.quote.amount)}
                </div>
              ) : null}
              <div className="muted tiny mt8">
                费率随申购金额/渠道变化，这里取的是源方默认档，实际以销售平台为准。
              </div>
            </Panel>
          </>
        ) : null
      ) : (
        <div className="note-bar">
          在右上角搜索框输入基金代码或名称（如 <b>510300</b> / <b>创新药</b> / <b>华夏成长</b>），
          或点下方排行里的任意一只，即可查看净值、风险指标、经理、持仓与费率。
        </div>
      )}

      {/* ---------------- 排行 ---------------- */}
      <Panel
        title="基金排行"
        extra={
          <div className="row gap8">
            <Segmented options={TYPES} value={type} onChange={setType} />
            <select className="minput" style={{ width: 96 }} value={sort}
              onChange={(e) => setSort(e.target.value)}>
              {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </select>
          </div>
        }
        dense
      >
        {rankErr ? <div style={{ padding: 12 }}><ErrorBox error={rankErr} onRetry={loadRank} /></div> : null}
        {rank === null ? <div style={{ padding: 12 }}><Loading text="正在取基金排行…" /></div>
          : rank.length === 0 ? <Empty>该分类下没有取到数据</Empty> : (
            <div className="scroll-y" style={{ maxHeight: 420 }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>基金</th><th>单位净值</th><th>近1周</th><th>近1月</th>
                    <th>近3月</th><th>近1年</th><th>近3年</th><th>费率</th>
                    <th>规模(亿)</th><th>评分</th>
                  </tr>
                </thead>
                <tbody>
                  {rank.map((r) => (
                    <tr key={r.code} className="clickable" onClick={() => onPickFund(`of${r.code}`)}>
                      <td>
                        <div className="cell-name">{r.name}</div>
                        <div className="cell-code">{r.code} · {r.established ?? "—"} 成立</div>
                      </td>
                      <td className="num">{fmt(r.nav, 4)}</td>
                      <td><Chg value={r.ret_1w === null ? null : r.ret_1w * 100} /></td>
                      <td><Chg value={r.ret_1m === null ? null : r.ret_1m * 100} /></td>
                      <td><Chg value={r.ret_3m === null ? null : r.ret_3m * 100} /></td>
                      <td><Chg value={r.ret_1y === null ? null : r.ret_1y * 100} /></td>
                      <td><Chg value={r.ret_3y === null ? null : r.ret_3y * 100} /></td>
                      <td className="num muted">{rate(r.fee_current)}</td>
                      <td className="num muted">{fmt(r.scale)}</td>
                      <td className="num muted">{fmt(r.score, 1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
      </Panel>
      <div className="muted tiny">
        排行来自东财基金排行接口，按所选区间涨幅降序。点任意一行进入详情；
        场外基金代码会补 `of` 前缀，避免与同码股票冲突（000001 是平安银行，of000001 是华夏成长）。
      </div>
    </div>
  );
}

function rate(v: number | null): string {
  return v === null ? "—" : pctPlain(v);
}
