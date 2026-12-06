/** 数值格式化。铁律：null 一律显示 "—"，绝不显示 0。 */

export function isNil(v: unknown): boolean {
  return v === null || v === undefined || (typeof v === "number" && Number.isNaN(v));
}

export function fmt(v: number | null | undefined, digits = 2): string {
  if (isNil(v)) return "—";
  return (v as number).toFixed(digits);
}

/** 涨跌幅：带符号 + 百分号。 */
export function pct(v: number | null | undefined, digits = 2): string {
  if (isNil(v)) return "—";
  const n = v as number;
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

/** 比例/占比：**不带符号**，因为"上涨占比 +8.24%"是错的语义。
 *  后端这类字段已是百分数口径（8.24 = 8.24%），null 显示 "—" 而不是 "—%"。 */
export function pctPlain(v: number | null | undefined, digits = 2): string {
  if (isNil(v)) return "—";
  return `${(v as number).toFixed(digits)}%`;
}

/** 涨红跌绿（A 股惯例）。 */
export function trendClass(v: number | null | undefined): string {
  if (isNil(v) || (v as number) === 0) return "flat";
  return (v as number) > 0 ? "up" : "down";
}

/** 金额：元 -> 亿/万，保留可读精度。 */
export function money(v: number | null | undefined, digits = 2): string {
  if (isNil(v)) return "—";
  const n = v as number;
  const abs = Math.abs(n);
  if (abs >= 1e8) return `${(n / 1e8).toFixed(digits)} 亿`;
  if (abs >= 1e4) return `${(n / 1e4).toFixed(digits)} 万`;
  return n.toFixed(digits);
}

/** 量：股 -> 手（1 手 = 100 股）。 */
export function hands(v: number | null | undefined): string {
  if (isNil(v)) return "—";
  const n = (v as number) / 100;
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)} 亿手`;
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(2)} 万手`;
  return `${n.toFixed(0)} 手`;
}

export function ratio(v: number | null | undefined, digits = 2): string {
  if (isNil(v)) return "—";
  return `${((v as number) * 100).toFixed(digits)}%`;
}

export function signed(n: number | null | undefined, digits = 2): string {
  if (isNil(n)) return "—";
  const v = n as number;
  return `${v > 0 ? "+" : ""}${v.toFixed(digits)}`;
}

/** 涨跌幅后端的口径是百分数（1.89 = 1.89%）。 */
export function pct100(v: number | null | undefined, digits = 2): string {
  return pct(v, digits);
}

export function dateOnly(s: string | null | undefined): string {
  if (!s) return "—";
  return s.length >= 10 ? s.slice(0, 10) : s;
}

/** 从 "2026-12-04T15:00:00+08:00" 取时间部分。 */
export function clock(s: string | null | undefined): string {
  if (!s) return "";
  const m = s.match(/T(\d{2}:\d{2}:\d{2})/);
  return m ? m[1] : s;
}
