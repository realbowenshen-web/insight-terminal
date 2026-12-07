import { useCallback, useEffect, useState } from "react";
import { api, type BottomLight, type RegimePosition } from "../api";
import { BandChart } from "../components/Charts";
import { Badge, ErrorBox, Loading, Panel, Stat } from "../components/ui";
import { fmt, pctPlain } from "../lib/format";

function lightValue(l: BottomLight): string {  if (!l.available) return "—";
  if (l.value === null || l.value === undefined) return "—";
  if (l.unit === "%") return pctPlain(l.value, 2);
  if (l.unit === "倍") return `${fmt(l.value, 2)} 倍`;
  return fmt(l.value, 4);
}

function LightCard({ l }: { l: BottomLight }) {
  const pctTxt = l.percentile === null || l.percentile === undefined
    ? null : pctPlain(l.percentile * 100, 1);
  return (
    <div className={`light-card ${l.on ? "on" : ""} ${l.available ? "" : "off"}`}>
      <div className="light-top">
        <span className="light-name">{l.name}</span>
        <Badge tone={l.on ? "warn" : ""}>{l.available ? (l.on ? "命中" : "未命中") : "无数据"}</Badge>
      </div>
      <div className="light-value num">{lightValue(l)}</div>
      <div className="light-meta">
        <span className="muted tiny">{l.group} · 规则 {l.rule}</span>
        {pctTxt ? <span className="muted tiny">分位 {pctTxt}</span> : null}
      </div>
      {l.note ? <div className="light-note">{l.note}</div> : null}
    </div>
  );
}

export function RegimeView({ section = "all" }: { section?: "all" | "golden_pit" | "macro" }) {
  const [data, setData] = useState<RegimePosition | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api.regime());
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setData(null);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (busy && !data) return <Loading text="正在计算市场位置（估值 / 两融 / 期货 / 股债 / 风格）…" />;
  if (err) return <ErrorBox error={err} onRetry={() => void load()} />;
  if (!data) return null;

  const { lights, equity_bond: eb, equity_bond_fund: ebf, style: st } = data;
  const ebPoints = eb.series ?? [];
  const ebBands = [
    { value: eb.q05 as number, label: "5%", tone: "low" as const },
    { value: eb.q15 as number, label: "15%", tone: "low" as const },
    { value: eb.q50 as number, label: "50%", tone: "mid" as const },
  ].filter((b) => Number.isFinite(b.value));

  const ebfPoints = ebf?.series ?? [];
  const ebfBands = [
    { value: ebf?.q15 as number, label: "15%", tone: "low" as const },
    { value: ebf?.q50 as number, label: "50%", tone: "mid" as const },
    { value: ebf?.q85 as number, label: "85%", tone: "high" as const },
  ].filter((b) => Number.isFinite(b.value));

  const stBands = [
    { value: st.q15 as number, label: "15%", tone: "low" as const },
    { value: st.q50 as number, label: "50%", tone: "mid" as const },
    { value: st.q85 as number, label: "85%", tone: "high" as const },
  ].filter((b) => Number.isFinite(b.value));

  return (
    <div className="stack">
      <div className="note-bar">
        市场位置看的是「现在贵不贵、慌不慌」，输出历史分位与同类位置之后的走势分布，
        不是买卖指令。截至 <b>{data.as_of}</b>
        <button className="btn ghost sm" style={{ marginLeft: 10 }}
          onClick={() => void load()} disabled={busy}>
          {busy ? "刷新中…" : "刷新"}
        </button>
      </div>

      {section !== "macro" ? (
      <Panel
        title="黄金坑 · 8 盏底部信号灯"
        extra={
          <span className="row gap8">
            <Badge tone={lights.lit >= 4 ? "warn" : ""}>
              {lights.lit} / {lights.available} 盏亮
            </Badge>
            {lights.tier ? <Badge tone={lights.tier.tone === "warn" ? "warn" : ""}>{lights.tier.level}</Badge> : null}
            {lights.errors.length ? (
              <span className="muted tiny" title={lights.errors.join("；")}>
                {lights.lights.filter((l) => !l.available).map((l) => l.name).join("、") || "部分指标"} 取数失败
              </span>
            ) : null}
          </span>
        }
      >
        {lights.resonance ? (
          <div className="group-summary-bar mb8">
            <b>三线共振旁证：</b>
            <span>{lights.resonance.summary}</span>
            {lights.tier ? <span className="muted">· {lights.tier.desc}</span> : null}
          </div>
        ) : null}
        <div className="light-grid">
          {lights.lights.map((l) => <LightCard key={l.key} l={l} />)}
        </div>
        {lights.errors.length ? (
          <div className="warn-bar mt12">
            {lights.errors.join("；")}
          </div>
        ) : null}
        <div className="muted tiny mt8">
          每盏灯独立取数（含 P14 期权链 PCR 与 52 周净新高），某一项源不可用时只影响该灯，不参与亮灯分母。
        </div>
      </Panel>
      ) : null}

      {section !== "golden_pit" ? (
      <>
      <Panel
        title="股债性价比（主口径）"
        className="span-6"
        extra={<span className="muted tiny">沪深300全收益 ÷ 中证全债</span>}
      >
        <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
          <Stat label="当前比值" value={fmt(eb.ratio, 4)}
            hint={eb.as_of ? `截至 ${eb.as_of}` : undefined} />
          <Stat label="历史分位" value={eb.percentile === null ? "—" : pctPlain(eb.percentile * 100, 1)}
            hint={`${eb.samples} 个交易日`} />
          <Stat label="近 5 年分位" value={eb.percentile_5y === null ? "—" : pctPlain(eb.percentile_5y * 100, 1)} />
          <Stat label="距 15% 分位线"
            value={eb.distance_to_q15 === null ? "—" : pctPlain(eb.distance_to_q15 * 100, 1)}
            hint="正数=还需下跌的空间" />
        </div>
        <div className="mt12">
          <BandChart points={ebPoints} bands={ebBands} height={220}
            fmtY={(v) => v.toFixed(2)} />
        </div>
        <div className="muted tiny mt8">
          5% / 15% / 50% 分位线 · {eb.triggers.length} 次落入 15% 分位以下（图中标点）
        </div>
      </Panel>

      <Panel title="触底之后" className="span-6"
        extra={<span className="muted tiny">落入 15% 分位后持有一段时间</span>}>
        <table className="tbl metric-tbl">
          <thead>
            <tr><th>持有期</th><th>样本</th><th>正收益概率</th><th>平均收益</th></tr>
          </thead>
          <tbody>
            {(["6m", "1y", "2y"] as const).map((k) => {
              const f = eb.forward?.[k];
              return (
                <tr key={k}>
                  <td>{k === "6m" ? "6 个月" : k === "1y" ? "1 年" : "2 年"}</td>
                  <td className="num muted">{f?.n ?? "—"}</td>
                  <td><span className="num">{f ? pctPlain(f.win_rate * 100, 1) : "—"}</span></td>
                  <td><span className={`num ${(f?.avg ?? 0) > 0 ? "up" : "down"}`}>
                    {f ? pctPlain(f.avg * 100, 1) : "—"}
                  </span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="muted tiny mt8">
          {eb.note} · 起点 {eb.base_date ?? "—"}
        </div>
      </Panel>

      <Panel
        title="风格轮动（红利 / 成长）"
        extra={
          <span className="row gap8">
            <Badge tone={st.zone === "成长极值" ? "up" : st.zone === "红利极值" ? "down" : "info"}>
              {st.zone}
            </Badge>
            <span className="muted tiny">中证红利 ÷ 创业板指</span>
          </span>
        }
      >
        <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
          <Stat label="当前比值" value={fmt(st.ratio, 4)}
            hint={st.as_of ? `截至 ${st.as_of}` : undefined} />
          <Stat label="历史分位" value={st.percentile === null ? "—" : pctPlain(st.percentile * 100, 1)}
            hint={`${st.samples} 个交易日`} />
          <Stat label="85% 分位（偏红利）" value={fmt(st.q85, 3)} />
          <Stat label="15% 分位（偏成长）" value={fmt(st.q15, 3)} />
        </div>
        <div className="mt12">
          <BandChart points={st.series ?? []} bands={stBands} height={220}
            fmtY={(v) => v.toFixed(2)} color="var(--ma60)" />
        </div>
        <table className="tbl metric-tbl mt12">
          <thead>
            <tr><th>极值</th><th>次数</th><th>之后 1 年跑赢概率</th><th>平均超额</th></tr>
          </thead>
          <tbody>
            <tr>
              <td>上极值（红利拥挤）</td>
              <td className="num muted">{st.high_forward?.n ?? "—"}</td>
              <td className="num">{st.high_forward ? pctPlain(st.high_forward.win_rate * 100, 1) : "—"}</td>
              <td className="num">{st.high_forward ? pctPlain(st.high_forward.avg * 100, 1) : "—"}</td>
            </tr>
            <tr>
              <td>下极值（成长拥挤）</td>
              <td className="num muted">{st.low_forward?.n ?? "—"}</td>
              <td className="num">{st.low_forward ? pctPlain(st.low_forward.win_rate * 100, 1) : "—"}</td>
              <td className="num">{st.low_forward ? pctPlain(st.low_forward.avg * 100, 1) : "—"}</td>
            </tr>
          </tbody>
        </table>
        <div className="muted tiny mt8">
          {st.note} · 起点 {st.start ?? "—"} · 上极值 {st.high_triggers?.length ?? 0} 次 /
          下极值 {st.low_triggers?.length ?? 0} 次
        </div>
      </Panel>

      {ebf && !ebf.error && ebfPoints.length ? (
        <Panel
          title="宏观对照 · 沪深300全收益 ÷ 偏股基金指数"
          className="span-12"
          extra={<span className="muted tiny">对齐洞见财富 App 宏观择时对照口径</span>}
        >
          <div className="mini-grid" style={{ gridTemplateColumns: "repeat(4, 1fr)" }}>
            <Stat label="当前比值" value={fmt(ebf.ratio, 4)} hint={ebf.as_of ? `截至 ${ebf.as_of}` : undefined} />
            <Stat label="历史分位" value={ebf.percentile == null ? "—" : pctPlain(ebf.percentile * 100, 1)}
              hint={`${ebf.samples ?? 0} 个交易日`} />
            <Stat label="15% 分位线" value={fmt(ebf.q15, 4)} />
            <Stat label="85% 分位线" value={fmt(ebf.q85, 4)} />
          </div>
          <div className="mt12">
            <BandChart points={ebfPoints} bands={ebfBands} height={200} fmtY={(v) => v.toFixed(2)} />
          </div>
          <div className="muted tiny mt8">{ebf.note}</div>
        </Panel>
      ) : null}
      </>
      ) : null}
    </div>
  );
}
