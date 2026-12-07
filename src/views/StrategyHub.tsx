import { useEffect, useState } from "react";
import { api } from "../api";
import { SubTabBar, type TabDef } from "../components/SubTabBar";
import { Badge, Loading, Panel } from "../components/ui";
import { BacktestView } from "./Backtest";
import { TimingView } from "./Timing";

export type StrategyTabId = "pool" | "backtest" | "timing";

const STRATEGY_TABS: TabDef[] = [
  { id: "pool", label: "策略池", hint: "11 套内置策略（含洞见财富 App 动能/情绪/KD 判据）" },
  { id: "backtest", label: "策略回测", hint: "A股硬约束 + 样本内外 + 多策略/多标的横向对比" },
  { id: "timing", label: "择时矩阵", hint: "6 大宽基指数 × 11 策略多空票数共振" },
];

type StratItem = {
  key: string;
  name: string;
  desc: string;
  params: Record<string, number>;
};

function StrategyPoolPanel({ onGoBacktest }: { onGoBacktest: () => void }) {
  const [list, setList] = useState<StratItem[] | null>(null);

  useEffect(() => {
    api.strategies()
      .then((r) => setList(r.rows))
      .catch(() => setList([]));
  }, []);

  if (!list) return <Loading text="正在加载策略引擎清单…" />;

  return (
    <Panel
      title={`策略池（共 ${list.length} 套可回测策略）`}
      extra={<span className="muted tiny">纯函数无未来函数 · 统一接入回测引擎与择时矩阵</span>}
    >
      <table className="tbl">
        <thead>
          <tr>
            <th>策略名</th>
            <th>键名</th>
            <th>核心规则与口径</th>
            <th>默认参数</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {list.map((s) => (
            <tr key={s.key}>
              <td><b>{s.name}</b></td>
              <td className="mono muted tiny">{s.key}</td>
              <td className="tiny">{s.desc}</td>
              <td>
                {Object.keys(s.params || {}).length ? (
                  <Badge>{Object.entries(s.params).map(([k, v]) => `${k}=${v}`).join(", ")}</Badge>
                ) : <span className="muted tiny">无参</span>}
              </td>
              <td>
                <button className="linkbtn" onClick={onGoBacktest}>去回测 →</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

export function StrategyHub({
  activeTab,
  onSelectTab,
  symbol,
  onPick,
}: {
  activeTab: StrategyTabId;
  onSelectTab: (tab: StrategyTabId) => void;
  symbol: string;
  onPick: (code: string) => void;
}) {
  return (
    <div>
      <SubTabBar
        tabs={STRATEGY_TABS}
        activeId={activeTab}
        onSelect={(id) => onSelectTab(id as StrategyTabId)}
        storageKey="insight.tabOrder.strategy.v1"
      />
      {activeTab === "pool" ? <StrategyPoolPanel onGoBacktest={() => onSelectTab("backtest")} /> : null}
      {activeTab === "backtest" ? <BacktestView symbol={symbol} onPick={onPick} /> : null}
      {activeTab === "timing" ? <TimingView /> : null}
    </div>
  );
}
