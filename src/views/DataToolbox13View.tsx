import { useState } from "react";
import {
  HotStocksTool,
  IndustryBreadthTool,
  MarginHistoryTool,
  SentimentTool,
  SocialSecurityTool,
  StockMarginTool,
  type ToolProps,
} from "./v300/ToolsA";
import {
  AiEtfPredictionTool,
  AiStockPickTool,
  AllWeatherTool,
  Hs300StrategyTool,
  InvestmentOpportunityTool,
  MapMarkerTool,
  ModelBenchmarkTool,
} from "./v300/ToolsB";

const TOOLS_13: { id: string; label: string; cat: string }[] = [
  { id: "sentiment", label: "情绪周期", cat: "量价情绪" },
  { id: "margin_history", label: "大盘资金", cat: "两融杠杆" },
  { id: "industry_breadth", label: "行业宽度", cat: "行业矩阵" },
  { id: "margin_trading", label: "个股资金", cat: "融资排行" },
  { id: "hot_stocks", label: "个股热度", cat: "人气榜单" },
  { id: "social_security", label: "机构动向", cat: "财报重仓" },
  { id: "ai_stock_pick", label: "行业机会", cat: "AI量价" },
  { id: "investment_opportunity", label: "个股机会", cat: "多池共振" },
  { id: "all_weather", label: "全天候策略", cat: "资产配置" },
  { id: "hs300_strategy", label: "大盘趋势", cat: "指数择时" },
  { id: "ai_etf_prediction", label: "指数趋势", cat: "AI预测" },
  { id: "model_benchmark", label: "大模型测评", cat: "AI基准" },
  { id: "map_markers", label: "地图标注", cat: "地缘宏观" },
];

/** 13 个数据工具箱总入口（1:1 移植多多量化前端逻辑与交互）。 */
export function DataToolbox13View({
  initialTool = "sentiment",
  onPick,
  onPickFund,
  onBacktest,
  notify,
}: {
  initialTool?: string;
  onPick: (code: string) => void;
  onPickFund: (key: string) => void;
  onBacktest: (code: string) => void;
  notify: (msg: string, tone?: "ok" | "warn") => void;
}) {
  const [toolId, setToolId] = useState(initialTool);
  const props: ToolProps = { onPick, onPickFund, onBacktest, notify };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "184px minmax(0, 1fr)", gap: 14, alignItems: "start" }}>
      <aside style={{
        position: "sticky", top: 12,
        background: "var(--panel)", border: "1px solid var(--border)", borderRadius: 10, padding: "10px 8px",
      }}>
        <div style={{ fontWeight: 700, fontSize: 13.5, padding: "4px 8px 10px", borderBottom: "1px solid var(--border)", marginBottom: 6 }}>
          数据工具箱 (13)
        </div>
        <div className="stack" style={{ gap: 3 }}>
          {TOOLS_13.map((t, i) => (
            <button
              key={t.id}
              onClick={() => setToolId(t.id)}
              style={{
                display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%", textAlign: "left",
                padding: "8px 9px", borderRadius: 7, border: "none", cursor: "pointer", fontSize: 12.5,
                background: toolId === t.id ? "rgba(64,158,255,0.16)" : "transparent",
                color: toolId === t.id ? "#409eff" : "var(--text)",
                fontWeight: toolId === t.id ? 600 : 400,
              }}
            >
              <span>{i + 1}. {t.label}</span>
              <span className="tiny muted">{t.cat}</span>
            </button>
          ))}
        </div>
      </aside>

      <div className="stack">
        {toolId === "sentiment" ? <SentimentTool {...props} /> : null}
        {toolId === "margin_history" ? <MarginHistoryTool /> : null}
        {toolId === "industry_breadth" ? <IndustryBreadthTool {...props} /> : null}
        {toolId === "margin_trading" ? <StockMarginTool {...props} /> : null}
        {toolId === "hot_stocks" ? <HotStocksTool {...props} /> : null}
        {toolId === "social_security" ? <SocialSecurityTool {...props} /> : null}
        {toolId === "ai_stock_pick" ? <AiStockPickTool {...props} /> : null}
        {toolId === "investment_opportunity" ? <InvestmentOpportunityTool {...props} /> : null}
        {toolId === "all_weather" ? <AllWeatherTool /> : null}
        {toolId === "hs300_strategy" ? <Hs300StrategyTool /> : null}
        {toolId === "ai_etf_prediction" ? <AiEtfPredictionTool /> : null}
        {toolId === "model_benchmark" ? <ModelBenchmarkTool /> : null}
        {toolId === "map_markers" ? <MapMarkerTool /> : null}
      </div>
    </div>
  );
}
