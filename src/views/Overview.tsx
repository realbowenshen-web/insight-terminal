import { useCallback, useEffect, useState } from "react";
import { api, type IndexValuation, type Overview, type SectorRow,
  type SpreadRow } from "../api";
import { Chg, Empty, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, money, pctPlain } from "../lib/format";

function tempTone(t: number): string {
  if (t >= 75) return "up";
  if (t >= 60) return "warm";
  if (t >= 40) return "flat";
  if (t >= 25) return "cool";
  return "down";
}

/** 指数代码 → 蛋卷（雪球）指数估值代码。
 *  为什么不能直接拼 `sh`+code：深证成指 399001 / 创业板指 399006 在深市，
 *  其余中证与上证系列在沪市。指数不在 `market_of_code` 的适用范围内
 *  （那个函数只判个股，000001 会被判成 sz = 平安银行）。 */
function evaCode(indexCode: string): string {
  return (indexCode.startsWith("39") ? "SZ" : "SH") + indexCode;
}

/** 估值分档 → 颜色档位。**低估不是"跌"，所以不用 up/down 那套红绿**：
 *  便宜是好买点（ok），贵是风险（warn）。 */
function gradeTone(grade: string | null | undefined): string {
  if (!grade) return "flat";
  if (grade === "低估" || grade === "偏低") return "ok";
  if (grade === "高估" || grade === "偏高") return "warn";
  return "flat";
}

/** 数据来源标签。兜底到新浪时字段会缺，必须让用户看见"这份数从哪来、缺了什么"，
 *  否则一串 "—" 只会被当成平台坏了。 */
function SrcTag({ blk }: { blk: { source: string | null; note: string | null } }) {
  const name = blk.source === "sina" ? "新浪"
    : blk.source === "eastmoney" ? "东财"
    : "未知";
  return (
    <span className={blk.source === "eastmoney" ? "muted tiny" : "warn tiny"}
      title={blk.note ?? ""}>
      源 {name}{blk.note ? " · 已降级" : ""}
    </span>
  );
}

function SectorList({ rows, onPickFund }: { rows: SectorRow[]; onPickFund?: (key: string) => void }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.change_pct ?? 0)));
  return (
    <div className="sector-list">
      {rows.map((r) => {
        const v = r.change_pct ?? 0;
        return (
          <div className="sector-row" key={r.code}>
            <div className="sector-name" title={r.name}>
              {r.name}
              {r.etfs && r.etfs.length && onPickFund ? (
                <span style={{ marginLeft: 5 }}>
                  {r.etfs.slice(0, 1).map((e) => (
                    <button
                      key={e.code}
                      className="linkbtn"
                      title={`打开关联场内 ETF：${e.name}（${e.code}）`}
                      onClick={(ev) => {
                        ev.stopPropagation();
                        onPickFund(`${e.code.startsWith("5") ? "sh" : "sz"}${e.code}`);
                      }}
                    >
                      [{e.name}]
                    </button>
                  ))}
                </span>
              ) : null}
            </div>
            <div className="sector-bar">
              <div
                className={`sector-fill ${v >= 0 ? "up-bg" : "down-bg"}`}
                style={{ width: `${Math.min(100, (Math.abs(v) / max) * 100)}%` }}
              />
            </div>
            <div className="sector-pct"><Chg value={r.change_pct} /></div>
            <div className="sector-leader" title={r.leader ?? ""}>
              {r.leader ?? "—"}
              <Chg value={r.leader_pct} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** 全市场估值温度：把"贵不贵"压缩成一眼能读的两块。
 *  左边是**分布**（多少指数便宜、多少贵），右边是**关键宽基的绝对水平 + 股债性价比**。
 *  为什么两块都要：只看分布会漏掉"沪深300 也在偏高"这件事，
 *  只看沪深300 又会误以为"全市场都贵"。 */
const GRADE_ORDER = ["低估", "偏低", "中性", "偏高", "高估"];
const KEY_INDICES: { code: string; label: string }[] = [
  { code: "SH000300", label: "沪深300" },
  { code: "SH000905", label: "中证500" },
  { code: "SH000852", label: "中证1000" },
  { code: "SZ399006", label: "创业板指" },
  { code: "SH000016", label: "上证50" },
];

function ValGlance({ items, spread, onGoto }: {
  items: IndexValuation[];
  spread: SpreadRow[] | null;
  onGoto: () => void;
}) {
  if (!items.length) {
    return (
      <Empty>
        指数估值暂不可用。估值源（蛋卷/雪球）与行情源是两家，互不影响 ——
        上方行情与情绪仍是实时的，可稍后重试或到「估值与性价比」页查看。
      </Empty>
    );
  }
  const dist = GRADE_ORDER.map((g) => ({
    g, n: items.filter((x) => x.grade === g).length,
  }));
  const total = dist.reduce((s, d) => s + d.n, 0) || 1;
  const ranked = items
    .filter((x) => x.pe_percentile !== null && x.pe !== null)
    .sort((a, b) => (a.pe_percentile ?? 1) - (b.pe_percentile ?? 1));
  const cheap = ranked.slice(0, 3);
  const rich = ranked.slice(-3).reverse();
  const spreadMap = new Map((spread ?? []).map((r) => [r.code, r]));

  return (
    <div className="val-glance">
      <div className="val-left">
        <div className="val-dist-bar">
          {dist.map((d) => (
            <div key={d.g} className={`vd-seg ${gradeTone(d.g)}`}
              style={{ width: `${(d.n / total) * 100}%` }}
              title={`${d.g} ${d.n} 只（${((d.n / total) * 100).toFixed(0)}%）`} />
          ))}
        </div>
        <div className="val-dist-legend">
          {dist.map((d) => (
            <span key={d.g} className="vd-item">
              <i className={`vd-dot ${gradeTone(d.g)}`} />
              {d.g} <b className="num">{d.n}</b>
            </span>
          ))}
          <span className="muted tiny">共 {items.length} 只指数</span>
        </div>

        <div className="val-mini-grid">
          <div>
            <div className="mini-title ok">最便宜的 3 只</div>
            {cheap.map((x) => (
              <div className="val-mini-row" key={x.code}>
                <span className="vn">{x.name ?? x.code}</span>
                <span className="num muted">PE {fmt(x.pe, 1)}</span>
                <b className="num ok">
                  {pctPlain(x.pe_percentile === null ? null : x.pe_percentile * 100, 0)}
                </b>
              </div>
            ))}
            {!cheap.length ? <div className="muted tiny">无可用分位</div> : null}
          </div>
          <div>
            <div className="mini-title warn">最贵的 3 只</div>
            {rich.map((x) => (
              <div className="val-mini-row" key={x.code}>
                <span className="vn">{x.name ?? x.code}</span>
                <span className="num muted">PE {fmt(x.pe, 1)}</span>
                <b className="num warn">
                  {pctPlain(x.pe_percentile === null ? null : x.pe_percentile * 100, 0)}
                </b>
              </div>
            ))}
            {!rich.length ? <div className="muted tiny">无可用分位</div> : null}
          </div>
        </div>
      </div>

      <div className="val-right">
        <table className="tbl compact">
          <thead>
            <tr>
              <th>宽基指数</th><th>PE</th><th>PE 分位</th>
              <th>档位</th><th>股债性价比</th>
            </tr>
          </thead>
          <tbody>
            {KEY_INDICES.map((k) => {
              const v = items.find((x) => x.code === k.code);
              const s = spreadMap.get(k.code);
              return (
                <tr key={k.code}>
                  <td>{v?.name ?? k.label}</td>
                  <td className="num">{fmt(v?.pe ?? null, 2)}</td>
                  <td className="num">
                    {v?.pe_percentile === null || v?.pe_percentile === undefined
                      ? "—" : `${(v.pe_percentile * 100).toFixed(0)}%`}
                  </td>
                  <td className={gradeTone(v?.grade)}>{v?.grade ?? "—"}</td>
                  <td className="num">
                    {s?.erp === null || s?.erp === undefined
                      ? "—" : `${(s.erp * 100).toFixed(2)}%`}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="val-note muted tiny">
          股债性价比（ERP）= 指数盈利收益率 1/PE − 10 年期国债收益率，越高说明股票相对债券越划算。
          {spread === null ? " 国债或估值数据暂不可用，该列显示 —。" : ""}
          <button className="linkbtn" onClick={onGoto}>看完整口径与全部指数 →</button>
        </div>
      </div>
    </div>
  );
}


/** 首页要回答四个问题，缺一个用户就得自己去别的页面找：
 *  ① 市场现在什么状态（指数/情绪/板块）② 贵不贵（指数 PE 分位 + 股债性价比）
 *  ③ 钱在往哪去（资金面入口）④ 我的仓位怎么样（组合入口）。
 *  所以这里不是"行情列表"，而是**全平台的动线起点**。 */
export function OverviewView({
  onPick, onPickFund, onGoto, onRefresh,
}: {
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onGoto: (v: "valuation" | "flow" | "portfolio" | "fund") => void;
  onRefresh?: () => void;
}) {
  const [data, setData] = useState<Overview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // 估值层单独取、单独容错：估值源（蛋卷）与行情源（东财/新浪）是两家，
  // 一家挂了不该让首页整屏变报错框。取不到就整块显示"估值源不可用"。
  const [eva, setEva] = useState<IndexValuation[]>([]);
  const [spread, setSpread] = useState<SpreadRow[] | null>(null);
  const [evaErr, setEvaErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const d = await api.overview();
      setData(d);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadVal = useCallback(async () => {
    try {
      const r = await api.valIndices(200);
      setEva(r.items);
      setEvaErr(null);
    } catch (e) {
      setEvaErr(e instanceof Error ? e.message : String(e));
    }
    try {
      const s = await api.valSpread();
      setSpread(s.rows);
    } catch {
      setSpread(null);   // 股债性价比取不到不影响指数分位展示
    }
  }, []);

  useEffect(() => {
    void load();
    void loadVal();
    // 估值一天只更一次（指数 PE 是日频），没必要跟行情一样 60 秒刷。
    const t = setInterval(() => void load(), 60_000);
    const t2 = setInterval(() => void loadVal(), 30 * 60_000);
    return () => { clearInterval(t); clearInterval(t2); };
  }, [load, loadVal]);

  if (!data && loading) return <Loading text="正在拉取全市场行情…" />;
  if (!data) return <ErrorBox error={err} onRetry={load} />;

  const b = data.breadth;
  const snap = data.snapshot;
  const evaMap = new Map(eva.map((x) => [x.code, x]));

  return (
    <div className="stack">
      <div className="toolbar">
        <div className="toolbar-left">
          <span className={`dot ${snap.complete ? "ok" : "warn"}`} />
          全市场 <b className="num">{snap.fetched}</b> 只
          <span className="muted">
            （源 {snap.source ?? "—"}，{snap.age_seconds ?? "—"} 秒前）
          </span>
          {!snap.complete ? (
            <span className="warn-text">
              快照不完整：源报 {snap.total} 只，缺 {snap.missing} 只
            </span>
          ) : null}
        </div>
        <div className="toolbar-right">
          <span className="muted">更新 {data.as_of.slice(11, 19)}</span>
          <button className="btn ghost sm" onClick={() => { void load(); onRefresh?.(); }}>
            刷新
          </button>
        </div>
      </div>

      {data.warning ? <div className="warn-bar">{data.warning}</div> : null}
      {snap.note ? <div className="note-bar">{snap.note}</div> : null}

      {/* 动线入口：看市场 → 判贵贱 → 追资金 → 管自己的钱 */}
      <div className="quick-row">
        <button className="quick-chip" onClick={() => onGoto("valuation")}>
          <b>估值与性价比</b>
          <span>
            {spread?.find((r) => r.code === "SH000300")?.erp != null
              ? `沪深300 股债性价比 ${(
                  (spread.find((r) => r.code === "SH000300")!.erp as number) * 100
                ).toFixed(2)}%`
              : "指数 PE 分位 · 股债性价比 · 国债收益率"}
          </span>
        </button>
        <button className="quick-chip" onClick={() => onGoto("flow")}>
          <b>资金面</b>
          <span>北向 / 龙虎榜 / 大宗交易 / 机构调研 / 宽基 ETF</span>
        </button>
        <button className="quick-chip" onClick={() => onGoto("portfolio")}>
          <b>我的组合</b>
          <span>盈亏 / 集中度 / 相关性 / 行业暴露 / 收益归因</span>
        </button>
        <button className="quick-chip" onClick={() => onGoto("fund")}>
          <b>基金</b>
          <span>场内 ETF/LOF + 场外基金净值、评级、持仓</span>
        </button>
      </div>

      <Panel
        title="指数"
        className="span-12"
        extra={
          <button className="btn ghost sm" onClick={() => onGoto("valuation")}>
            全部指数估值分位 →
          </button>
        }
      >
        {data.indices_error ? (
          <ErrorBox error={data.indices_error} onRetry={load} />
        ) : (
          <div className="index-strip">
            {(data.indices ?? []).map((x) => {
              const v = evaMap.get(evaCode(x.code));
              const pct = v?.pe_percentile ?? null;
              return (
                <div className="index-card clickable" key={x.code}
                  onClick={() => onGoto("valuation")}
                  title={pct === null ? "该指数暂无估值数据" : "点击查看估值分位详情"}>
                  <div className="index-name">{x.name}</div>
                  <div className={`index-price num ${(x.change_pct ?? 0) >= 0 ? "up" : "down"}`}>
                    {fmt(x.price)}
                  </div>
                  <div className="index-chg">
                    <Chg value={x.change_pct} />
                    <span className="muted num">
                      {x.change === null ? "" : (x.change > 0 ? "+" : "") + fmt(x.change)}
                    </span>
                  </div>
                  <div className="index-amt muted">成交 {money(x.amount)}</div>
                  {/* 指数卡片上直接给 PE 分位 —— 用户看指数时第一反应就是"贵不贵"，
                      让他为了这个数跳一次页面，等于把这个能力藏起来。 */}
                  <div className={`index-val ${gradeTone(v?.grade)}`}>
                    {pct === null ? (
                      /* 蛋卷收录 63 只指数，**不含上证综指**（实测 SH000001 直接无数据，
                         雪球指数 PE 列也全为 None，中证/韭圈儿接口均不可用）。
                         这是"该指数没有公开的免费估值序列"，不是取数失败 ——
                         所以写清原因，而不是留一个会被当成故障的破折号。 */
                      <span className="muted tiny" title="该指数暂无公开的免费估值序列（估值源不收录）">
                        估值分位 无公开序列
                      </span>
                    ) : (
                      <>
                        <span className="tiny">PE 分位</span>
                        <b className="num">{(pct * 100).toFixed(0)}%</b>
                        <span className="tiny">{v?.grade ?? ""}</span>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Panel>

      {evaErr ? (
        <div className="note-bar span-12">
          指数估值数据暂不可用，卡片上的分位已隐藏：{evaErr}。
          行情主线不受影响，可到「估值与性价比」页重试。
        </div>
      ) : null}

      <Panel
        title="全市场估值温度"
        className="span-12"
        extra={<span className="muted tiny">分位 = 当前 PE 在自身历史中的位置，越低越便宜</span>}
      >
        <ValGlance items={eva} spread={spread} onGoto={() => onGoto("valuation")} />
      </Panel>

      <Panel
        title="市场情绪"
        className="span-5"
        extra={<span className="muted tiny">全市场快照实算，非第三方情绪值</span>}
      >
        {b ? (
          <>
            <div className="temp-head">
              <div className={`temp-value ${tempTone(b.temperature)}`}>
                {b.temperature.toFixed(1)}
              </div>
              <div className="temp-meta">
                <div className={`temp-state ${tempTone(b.temperature)}`}>{b.state}</div>
                <div className="muted tiny">0 冰点 · 50 中性 · 100 过热</div>
              </div>
            </div>
            <div className="temp-track">
              <div className="temp-zone z1" /><div className="temp-zone z2" />
              <div className="temp-zone z3" /><div className="temp-zone z4" />
              <div className="temp-zone z5" />
              <div className="temp-marker" style={{ left: `${Math.min(100, b.temperature)}%` }} />
            </div>
            <div className="temp-advice">{b.advice}</div>

            <div className="breadth-grid">
              <Stat label="上涨" value={b.breadth.up} tone="up" />
              <Stat label="下跌" value={b.breadth.down} tone="down" />
              <Stat label="平盘" value={b.breadth.flat} />
              <Stat label="涨停" value={b.breadth.limit_up} tone="up" />
              <Stat label="跌停" value={b.breadth.limit_down} tone="down" />
              <Stat label="两市成交" value={`${b.amount_in_yi.toFixed(0)} 亿`} />
            </div>

            <div className="ratio-bar" title={`上涨 ${b.breadth.up} / 有效 ${b.breadth.valid}`}>
              <div className="ratio-up"
                style={{ width: `${b.breadth.up_ratio * 100}%` }} />
            </div>
            <div className="ratio-legend">
              <span className="up">涨 {pctPlain(b.breadth.up_ratio * 100)}</span>
              <span className="down">跌 {pctPlain((1 - b.breadth.up_ratio) * 100)}</span>
              <span className="muted tiny">
                有效报价 {b.breadth.valid} 只（跌超 5% {b.breadth.down_5pct}）
              </span>
            </div>

            {data.greed ? (
              <div className="mt12" style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
                <div className="row between">
                  <b style={{ fontSize: 12.5 }}>{data.greed.title}</b>
                  <span className={`num ${data.greed.score !== null ? tempTone(data.greed.score) : "muted"}`} style={{ fontWeight: 650 }}>
                    {data.greed.score !== null ? `${data.greed.score.toFixed(1)} · ${data.greed.state}` : "无数据"}
                  </span>
                </div>
                <div className="stack mt8" style={{ gap: 5 }}>
                  {data.greed.parts.map((p) => (
                    <div key={p.name} className="row between tiny" style={{ gap: 8 }}>
                      <span className="muted" style={{ width: 62 }}>{p.name}</span>
                      <div className="pct-bar-track">
                        {p.score !== null ? (
                          <div
                            className={`pct-bar-fill ${p.score >= 70 ? "high" : p.score <= 30 ? "low" : ""}`}
                            style={{ width: `${Math.min(100, p.score)}%` }}
                          />
                        ) : null}
                      </div>
                      <span className="num" style={{ width: 34, textAlign: "right" }}>
                        {p.score !== null ? p.score.toFixed(0) : "—"}
                      </span>
                      <span className="muted" style={{ width: 120, textAlign: "right", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={p.evidence}>
                        {p.evidence}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <ErrorBox error={data.breadth_error} onRetry={load} />
        )}
      </Panel>

      <Panel
        title="行业板块"
        className="span-7"
        extra={data.sectors_industry
          ? <SrcTag blk={data.sectors_industry} />
          : <span className="muted tiny">按涨跌幅排序</span>}
      >
        {data.sectors_industry ? (
          <SectorList rows={data.sectors_industry.rows} onPickFund={onPickFund} />
        ) : (
          <ErrorBox error={data.sectors_industry_error} onRetry={load} />
        )}
      </Panel>

      <Panel title="涨幅榜" className="span-6" dense>
        {data.gainers ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>涨幅</th><th>成交额</th><th>换手</th></tr>
            </thead>
            <tbody>
              {data.gainers.map((r) => (
                <tr key={r.code} className="clickable"
                  onClick={() => onPick(r.market ? `${r.market}${r.code}` : r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="num muted">{pctPlain(r.turnover)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.breadth_error} onRetry={load} />}
      </Panel>

      <Panel title="跌幅榜" className="span-6" dense>
        {data.losers ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>跌幅</th><th>成交额</th><th>换手</th></tr>
            </thead>
            <tbody>
              {data.losers.map((r) => (
                <tr key={r.code} className="clickable"
                  onClick={() => onPick(r.market ? `${r.market}${r.code}` : r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">{r.code}</div>
                  </td>
                  <td className="num">{fmt(r.price)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                  <td className="num muted">{pctPlain(r.turnover)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.breadth_error} onRetry={load} />}
      </Panel>

      <Panel
        title="概念板块"
        className="span-6"
        extra={data.sectors_concept ? <SrcTag blk={data.sectors_concept} /> : null}
      >
        {data.sectors_concept ? (
          <SectorList rows={data.sectors_concept.rows} />
        ) : (
          <ErrorBox error={data.sectors_concept_error} onRetry={load} />
        )}
      </Panel>

      <Panel title="场内基金（ETF/LOF）" className="span-6" dense
        extra={data.funds ? <SrcTag blk={data.funds} /> : null}>
        {data.funds ? (
          <table className="tbl">
            <thead>
              <tr><th>名称</th><th>现价</th><th>涨幅</th><th>成交额</th></tr>
            </thead>
            <tbody>
              {data.funds.rows.map((r) => (
                /* 这里必须进**基金页**，不能进个股页：ETF 的用户要看的是
                   净值/规模/跟踪指数/前十大持仓，个股页给的是 K 线与个股信号。
                   点 ETF 掉进个股页，正是"只支持股票"的观感来源。 */
                <tr key={r.code} className="clickable"
                  onClick={() => onPickFund(r.market ? `${r.market}${r.code}` : r.code)}>
                  <td>
                    <div className="cell-name">{r.name}</div>
                    <div className="cell-code">
                      {r.code}
                      <span className="hit-kind">{r.kind === "lof" ? "LOF" : "ETF"}</span>
                    </div>
                  </td>
                  <td className="num">{fmt(r.price, 3)}</td>
                  <td><Chg value={r.change_pct} /></td>
                  <td className="num muted">{money(r.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <ErrorBox error={data.funds_error} onRetry={load} />}
      </Panel>

      {!data.gainers && !data.sectors_industry && !data.funds ? (
        <Empty>所有行情分块都取不到，请到「诊断」页逐项自检数据源。</Empty>
      ) : null}
    </div>
  );
}
