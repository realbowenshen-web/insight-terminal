import * as echarts from "echarts";
import { useEffect, useRef } from "react";

/** ECharts 容器：option 变化即 setOption(notMerge)，自适应 resize，卸载销毁。 */
export function EChart({
  option,
  height = 420,
  onReady,
  style,
}: {
  option: echarts.EChartsOption | null;
  height?: number | string;
  onReady?: (chart: echarts.ECharts) => void;
  style?: React.CSSProperties;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current, undefined, { renderer: "canvas" });
    chartRef.current = chart;
    onReady?.(chart);
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(ref.current);
    return () => {
      ro.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (option) chart.setOption(option, true);
    else chart.clear();
  }, [option]);

  return <div ref={ref} style={{ width: "100%", height, ...style }} />;
}
