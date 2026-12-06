/** 数值格式化。铁律：null 一律显示 "—"，绝不显示 0。
 *
 * 这里所有入口都收 `unknown` 而不是 `number | null`。原因不是"宽松"，
 * 而是 TypeScript 的类型只在编译期存在：接口声明写 `number`、服务端
 * 实际回 `"399.10亿(23只基金)"` 时，tsc 一声不响，运行时 `toFixed`
 * 直接抛错，整棵 React 树被卸载——用户看到的是白屏，不是报错。
 * 所以格式化层必须自己判断值真的是数字，否则一律 "—"。
 */

function num(v: unknown): number | null {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  // 字符串数字（如 "1.4049"）按数字处理；带单位的字符串不猜，交给调用方预处理。
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

export function isNil(v: unknown): boolean {
  return v === null || v === undefined || (typeof v === "number" && Number.isNaN(v));
}

export function fmt(v: unknown, digits = 2): string {
  const n = num(v);
  return n === null ? "—" : n.toFixed(digits);
}

/** 涨跌幅：带符号 + 百分号。 */
export function pct(v: unknown, digits = 2): string {
  const n = num(v);
  if (n === null) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

/** 比例/占比：**不带符号**，因为"上涨占比 +8.24%"是错的语义。
 *  后端这类字段已是百分数口径（8.24 = 8.24%），null 显示 "—" 而不是 "—%"。 */
export function pctPlain(v: unknown, digits = 2): string {
  const n = num(v);
  return n === null ? "—" : `${n.toFixed(digits)}%`;
}

/** 涨红跌绿（A 股惯例）。 */
export function trendClass(v: unknown): string {
  const n = num(v);
  if (n === null || n === 0) return "flat";
  return n > 0 ? "up" : "down";
}

/** 金额：元 -> 亿/万，保留可读精度。 */
export function money(v: unknown, digits = 2): string {
  const n = num(v);
  if (n === null) return "—";
  const abs = Math.abs(n);
  if (abs >= 1e8) return `${(n / 1e8).toFixed(digits)} 亿`;
  if (abs >= 1e4) return `${(n / 1e4).toFixed(digits)} 万`;
  return n.toFixed(digits);
}

/** 量：股 -> 手（1 手 = 100 股）。 */
export function hands(v: unknown): string {
  const raw = num(v);
  if (raw === null) return "—";
  const n = raw / 100;
  if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)} 亿手`;
  if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(2)} 万手`;
  return `${n.toFixed(0)} 手`;
}

export function ratio(v: unknown, digits = 2): string {
  const n = num(v);
  return n === null ? "—" : `${(n * 100).toFixed(digits)}%`;
}

export function signed(n: unknown, digits = 2): string {
  const v = num(n);
  if (v === null) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(digits)}`;
}

/** 涨跌幅后端的口径是百分数（1.89 = 1.89%）。 */
export function pct100(v: unknown, digits = 2): string {
  return pct(v, digits);
}

export function dateOnly(s: unknown): string {
  if (typeof s !== "string" || !s) return "—";
  return s.length >= 10 ? s.slice(0, 10) : s;
}

/** 从 "2026-12-04T15:00:00+08:00" 取时间部分。 */
export function clock(s: unknown): string {
  if (typeof s !== "string" || !s) return "";
  const m = s.match(/T(\d{2}:\d{2}:\d{2})/);
  return m ? m[1] : s;
}
